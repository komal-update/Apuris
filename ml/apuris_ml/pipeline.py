"""Issue-tree generation: tickets in, a draft category > group > issue tree out.

Pure computation, no database: the backend job loads tickets, calls `generate_tree()`
and stores the result. Stages and their share of the progress bar:

    cleaning 0-5, embedding 5-60, clustering 60-75, naming 75-95, finishing 95-100

Every generated step is marked as needing review by the caller.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from apuris_ml import naming
from apuris_ml.cluster import ClusterParams, Hierarchy, build_hierarchy
from apuris_ml.embed import Embedder, Matrix
from apuris_ml.llm import HeuristicLLM, LLMClient
from apuris_ml.text import clean_ticket, is_near_empty

logger = logging.getLogger("apuris_ml.pipeline")

PLACEHOLDER_STEP = "Our team will help with this."
SAMPLE_SIZE = 12
ProgressFn = Callable[[str, float], None]


@dataclass(frozen=True)
class TicketRecord:
    id: str
    subject: str | None
    body: str
    department_id: str | None = None
    priority: str | None = None
    resolved: bool = False


@dataclass
class LeafDraft:
    title: str
    description: str
    keywords: list[str]
    centroid: list[float]
    ticket_ids: list[str]
    department_id: str | None
    department_purity: float | None  # 0..1 share of the leaf's tickets in that department
    priority: str | None
    steps: list[str]
    named_by_llm: bool = False


@dataclass
class GroupDraft:
    title: str
    description: str
    keywords: list[str]
    leaves: list[LeafDraft] = field(default_factory=list)


@dataclass
class CategoryDraft:
    title: str
    description: str
    keywords: list[str]
    groups: list[GroupDraft] = field(default_factory=list)


@dataclass
class TreeDraft:
    categories: list[CategoryDraft]
    stats: dict[str, Any]
    # Vectors computed in this run (ticket id -> vector), for the caller to store.
    new_vectors: dict[str, list[float]]

    def leaves(self) -> list[LeafDraft]:
        return [leaf for c in self.categories for g in c.groups for leaf in g.leaves]


def _majority(values: Sequence[str | None]) -> tuple[str | None, float | None]:
    known = [v for v in values if v]
    if not known:
        return None, None
    value, count = Counter(known).most_common(1)[0]
    return value, count / len(known)


def _nearest(vectors: Matrix, members: np.ndarray, centroid: np.ndarray, k: int) -> list[int]:
    sims = vectors[members] @ centroid
    order = np.argsort(-sims, kind="stable")[:k]
    return [int(members[i]) for i in order]


def _embed(
    texts: list[str],
    ids: list[str],
    existing: Mapping[str, Sequence[float]],
    embedder: Embedder,
    batch_size: int,
    progress: ProgressFn,
) -> tuple[Matrix, dict[str, list[float]]]:
    """Reuse stored vectors; embed each distinct missing text once."""
    out = np.zeros((len(texts), embedder.dim), dtype=np.float32)
    missing: dict[str, list[int]] = {}
    for i, (tid, text) in enumerate(zip(ids, texts, strict=True)):
        vector = existing.get(tid)
        if vector is not None and len(vector) == embedder.dim:
            out[i] = np.asarray(vector, dtype=np.float32)
        else:
            missing.setdefault(text, []).append(i)
    new: dict[str, list[float]] = {}
    if missing:
        unique = list(missing)

        def report(done: int, total: int) -> None:
            progress("embedding", 5 + 55 * done / max(1, total))

        vectors = embedder.embed(unique, batch_size=batch_size, progress=report)
        for text, vector in zip(unique, vectors, strict=True):
            for i in missing[text]:
                out[i] = vector
                new[ids[i]] = vector.tolist()
    progress("embedding", 60)
    return out, new


def generate_tree(
    tickets: Sequence[TicketRecord],
    embedder: Embedder,
    *,
    llm: LLMClient | None = None,
    params: ClusterParams | None = None,
    existing_vectors: Mapping[str, Sequence[float]] | None = None,
    department_names: Mapping[str, str] | None = None,
    progress: ProgressFn | None = None,
    batch_size: int = 64,
) -> TreeDraft:
    llm = llm or HeuristicLLM()
    params = params or ClusterParams()
    report = progress or (lambda _stage, _pct: None)
    department_names = department_names or {}
    timings: dict[str, float] = {}
    started = time.monotonic()

    # 1. Clean
    report("cleaning", 0)
    kept: list[TicketRecord] = []
    texts: list[str] = []
    for ticket in tickets:
        text = clean_ticket(ticket.subject, ticket.body)
        if is_near_empty(text):
            continue
        kept.append(ticket)
        texts.append(text)
    timings["cleaning_s"] = round(time.monotonic() - started, 2)
    report("cleaning", 5)

    # 2. Embed
    mark = time.monotonic()
    ids = [t.id for t in kept]
    vectors, new_vectors = _embed(texts, ids, existing_vectors or {}, embedder, batch_size, report)
    timings["embedding_s"] = round(time.monotonic() - mark, 2)

    # 3. Cluster
    mark = time.monotonic()
    report("clustering", 60)
    hierarchy: Hierarchy = build_hierarchy(vectors, params)
    timings["clustering_s"] = round(time.monotonic() - mark, 2)
    report("clustering", 75)

    # 4. Name
    mark = time.monotonic()
    categories = _name_tree(kept, texts, vectors, hierarchy, llm, department_names, report)
    timings["naming_s"] = round(time.monotonic() - mark, 2)

    # 5. Stats
    total = len(tickets)
    assigned = int((hierarchy.labels >= 0).sum()) if len(kept) else 0
    leaves = [leaf for c in categories for g in c.groups for leaf in g.leaves]
    purities = [leaf.department_purity for leaf in leaves if leaf.department_purity is not None]
    stats: dict[str, Any] = {
        **hierarchy.stats,
        "tickets": total,
        "dropped_near_empty": total - len(kept),
        "assigned": assigned,
        "coverage_pct": round(100 * assigned / total, 2) if total else 0.0,
        "mean_department_purity_pct": (
            round(100 * sum(purities) / len(purities), 2) if purities else None
        ),
        "embedded_new": len(new_vectors),
        "embedding_model": embedder.name,
        "llm": llm.enabled,
        "seed": params.seed,
        "timings": {**timings, "total_s": round(time.monotonic() - started, 2)},
        "leaf_stats": [
            {
                "title": leaf.title,
                "tickets": len(leaf.ticket_ids),
                "department_id": leaf.department_id,
                "department_purity_pct": (
                    round(100 * leaf.department_purity, 1)
                    if leaf.department_purity is not None
                    else None
                ),
            }
            for leaf in leaves
        ],
    }
    report("finishing", 100)
    return TreeDraft(categories=categories, stats=stats, new_vectors=new_vectors)


def _name_tree(
    tickets: list[TicketRecord],
    texts: list[str],
    vectors: Matrix,
    h: Hierarchy,
    llm: LLMClient,
    department_names: Mapping[str, str],
    report: ProgressFn,
) -> list[CategoryDraft]:
    k = h.leaf_count
    if k == 0:
        return []
    members = [np.flatnonzero(h.labels == leaf) for leaf in range(k)]
    leaf_keywords = naming.class_tfidf([[texts[i] for i in m] for m in members])
    group_docs: list[list[str]] = [[] for _ in range(h.group_count)]
    category_docs: list[list[str]] = [[] for _ in range(h.category_count)]
    for leaf, m in enumerate(members):
        group = int(h.group_of_leaf[leaf])
        docs = [texts[i] for i in m]
        group_docs[group].extend(docs)
        category_docs[int(h.category_of_group[group])].extend(docs)
    group_keywords = naming.class_tfidf(group_docs)
    category_keywords = naming.class_tfidf(category_docs)

    leaf_drafts: list[LeafDraft] = []
    leaf_titles: set[str] = set()
    for leaf, m in enumerate(members):
        nearest = _nearest(vectors, m, h.centroids[leaf], SAMPLE_SIZE)
        samples = [texts[i] for i in nearest]
        keywords = leaf_keywords[leaf]
        subjects = [naming.naming_subject(tickets[i].subject) for i in m]
        title = naming.leaf_title([s for s in subjects if s], keywords, taken=leaf_titles)
        description = naming.first_sentence(
            naming.strip_subject(texts[nearest[0]], tickets[nearest[0]].subject)
        )
        named = False
        suggestion = llm.name_node(samples, [kw for kw, _ in keywords]) if llm.enabled else None
        if suggestion:
            title, description, named = suggestion.title, suggestion.description, True
        department, purity = _majority([tickets[i].department_id for i in m])
        priority, _ = _majority([tickets[i].priority for i in m])
        steps: list[str] = []
        if llm.enabled:
            resolved = [texts[i] for i in nearest if tickets[i].resolved] or samples
            steps = llm.draft_steps(title, resolved)
        leaf_drafts.append(
            LeafDraft(
                title=title,
                description=description,
                keywords=[kw for kw, _ in keywords],
                centroid=h.centroids[leaf].tolist(),
                ticket_ids=[tickets[i].id for i in m],
                department_id=department,
                department_purity=purity,
                priority=priority,
                steps=steps or [PLACEHOLDER_STEP],
                named_by_llm=named,
            )
        )
        report("naming", 75 + 20 * (leaf + 1) / k)

    categories: list[CategoryDraft] = []
    taken: set[str] = set()
    for category in range(h.category_count):
        groups_here = [g for g in range(h.group_count) if int(h.category_of_group[g]) == category]
        cat_members = np.concatenate(
            [
                members[i]
                for i in range(k)
                if int(h.category_of_group[int(h.group_of_leaf[i])]) == category
            ]
        )
        dept, share = _majority([tickets[i].department_id for i in cat_members])
        title = naming.parent_title(
            category_keywords[category],
            department_names.get(dept) if dept else None,
            share or 0.0,
            taken,
        )
        taken.add(title)
        cat = CategoryDraft(
            title=title, description="", keywords=[kw for kw, _ in category_keywords[category]]
        )
        group_taken: set[str] = {title}
        for group in groups_here:
            leaves_here = [leaf_drafts[i] for i in range(k) if int(h.group_of_leaf[i]) == group]
            leaves_here.sort(key=lambda d: -len(d.ticket_ids))
            if len(groups_here) == 1:
                group_title = title
            elif len(leaves_here) == 1:
                group_title = leaves_here[0].title
            else:
                group_title = naming.parent_title(group_keywords[group])
                if group_title in group_taken:
                    group_title = leaves_here[0].title
            group_taken.add(group_title)
            cat.groups.append(
                GroupDraft(
                    title=group_title,
                    description="",
                    keywords=[kw for kw, _ in group_keywords[group]],
                    leaves=leaves_here,
                )
            )
        cat.groups.sort(key=lambda g: -sum(len(leaf.ticket_ids) for leaf in g.leaves))
        all_leaves = [leaf for g in cat.groups for leaf in g.leaves]
        cat.description = ", ".join(leaf.title for leaf in all_leaves[:3])
        if llm.enabled:
            suggestion = llm.name_node([leaf.title for leaf in all_leaves], cat.keywords)
            if suggestion:
                cat.title, cat.description = suggestion.title, suggestion.description
        categories.append(cat)
    categories.sort(key=lambda c: -sum(len(leaf.ticket_ids) for g in c.groups for leaf in g.leaves))
    return categories
