"""Offline evaluation of a tenant's issue tree.

    python ml/eval_tree.py --tenant tunewave [--version N] [--markdown]
    python ml/eval_tree.py --csv infra/seed/tunewave_tickets.csv [--embedder hashing]

Database mode reads the tenant's published tree (or version N) as the owner role
(MIGRATION_DATABASE_URL, which RLS doesn't restrict) and recomputes the numbers from the
stored ticket assignments. CSV mode runs the generator on a ticket export, without a
database, using the column names of the Tunewave seed file.

Prints coverage (share of all historical tickets assigned to a leaf), HDBSCAN noise
before and after noise attachment, leaf counts, and department purity (share of a leaf's
tickets in its majority department): the mean over leaves and the ticket-weighted mean.
"""

import argparse
import csv
import os
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def _db_url() -> str:
    url = os.environ.get(
        "MIGRATION_DATABASE_URL",
        "postgresql+psycopg://relay_owner:relay_owner@localhost:5432/relay",
    )
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def from_database(slug: str, version_no: int | None) -> dict[str, Any]:
    import psycopg

    with psycopg.connect(_db_url()) as conn:
        row = conn.execute(
            "SELECT id, name FROM tenant WHERE slug = %s", (slug,)
        ).fetchone()
        if row is None:
            sys.exit(f"No tenant with slug {slug!r}")
        tenant_id, name = row
        q = "SELECT id, version_no, status, source, stats FROM issue_tree_version WHERE tenant_id = %s "
        args: tuple[Any, ...] = (tenant_id,)
        if version_no is None:
            q += "AND status = 'published'"
        else:
            q += "AND version_no = %s"
            args = (tenant_id, version_no)
        version = conn.execute(q, args).fetchone()
        if version is None:
            sys.exit("No such tree version (is a tree published?)")
        version_id, number, status, source, stats = version
        total = conn.execute(
            "SELECT count(*) FROM historical_ticket WHERE tenant_id = %s", (tenant_id,)
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT a.issue_node_id, n.is_active, h.department_id FROM issue_node_ticket a "
            "JOIN issue_node n ON n.id = a.issue_node_id "
            "JOIN historical_ticket h ON h.id = a.historical_ticket_id WHERE a.version_id = %s",
            (version_id,),
        ).fetchall()
        leaf_rows = conn.execute(
            "SELECT id, is_active FROM issue_node WHERE version_id = %s AND depth = 3",
            (version_id,),
        ).fetchall()
    by_leaf: dict[Any, list[Any]] = defaultdict(list)
    active_leaf = {row[0]: row[1] for row in leaf_rows}
    for leaf_id, _active, department in rows:
        by_leaf[leaf_id].append(department)
    return _summarise(
        title=f"{name} ({slug}), tree v{number} ({status}, {source})",
        total=total,
        by_leaf=by_leaf,
        active={k for k, v in active_leaf.items() if v},
        leaf_count=len(leaf_rows),
        stats=stats or {},
    )


def from_csv(path: Path, embedder_name: str) -> dict[str, Any]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from relay_ml.embed import get_embedder
    from relay_ml.pipeline import TicketRecord, generate_tree

    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    tickets = [
        TicketRecord(
            id=str(i),
            subject=r.get("Subject"),
            body=r.get("Description") or r.get("Body") or "",
            department_id=(r.get("Team") or "").strip().casefold() or None,
            priority=r.get("Priority"),
            resolved=bool(r.get("Resolved")),
        )
        for i, r in enumerate(rows)
    ]
    department = {t.id: t.department_id for t in tickets}
    draft = generate_tree(tickets, get_embedder(embedder_name))
    by_leaf = {
        i: [department[t] for t in leaf.ticket_ids]
        for i, leaf in enumerate(draft.leaves())
    }
    return _summarise(
        title=f"{path.name} (offline, {embedder_name}; raw team spellings, so purity is a lower bound)",
        total=len(tickets),
        by_leaf=by_leaf,
        active=set(by_leaf),
        leaf_count=len(by_leaf),
        stats=draft.stats,
    )


def _purity(departments: list[Any]) -> float | None:
    known = [d for d in departments if d is not None]
    if not known:
        return None
    return Counter(known).most_common(1)[0][1] / len(known)


def _summarise(
    *,
    title: str,
    total: int,
    by_leaf: dict[Any, list[Any]],
    active: set[Any],
    leaf_count: int,
    stats: dict[str, Any],
) -> dict[str, Any]:
    assigned = sum(len(v) for v in by_leaf.values())
    purities = {k: _purity(v) for k, v in by_leaf.items()}
    known = {k: p for k, p in purities.items() if p is not None}
    active_known = {k: p for k, p in known.items() if k in active}
    weighted = (
        sum(p * len(by_leaf[k]) for k, p in known.items())
        / sum(len(by_leaf[k]) for k in known)
        if known
        else None
    )
    sizes = [len(v) for v in by_leaf.values()]
    return {
        "title": title,
        "tickets": total,
        "assigned": assigned,
        "coverage_pct": round(100 * assigned / total, 2) if total else 0.0,
        "raw_noise_pct": stats.get("raw_noise_pct"),
        "noise_pct": stats.get("noise_pct"),
        "noise_attached": stats.get("noise_attached"),
        "leaves": leaf_count,
        "active_leaves": len(active),
        "categories": stats.get("categories"),
        "groups": stats.get("groups"),
        "leaf_size_min": min(sizes) if sizes else 0,
        "leaf_size_median": int(statistics.median(sizes)) if sizes else 0,
        "leaf_size_max": max(sizes) if sizes else 0,
        "mean_department_purity_pct": (
            round(100 * statistics.mean(known.values()), 2) if known else None
        ),
        "mean_department_purity_active_pct": (
            round(100 * statistics.mean(active_known.values()), 2)
            if active_known
            else None
        ),
        "weighted_department_purity_pct": (
            round(100 * weighted, 2) if weighted is not None else None
        ),
        "embedding_model": stats.get("embedding_model"),
        "llm": stats.get("llm"),
        "generation_seconds": (stats.get("timings") or {}).get("total_s"),
    }


LABELS = {
    "tickets": "Historical tickets",
    "assigned": "Assigned to a leaf",
    "coverage_pct": "Coverage %",
    "raw_noise_pct": "HDBSCAN noise % (before attachment)",
    "noise_pct": "Noise % (after attachment)",
    "noise_attached": "Noise points attached to a leaf",
    "leaves": "Leaves",
    "active_leaves": "Active leaves",
    "categories": "Categories",
    "groups": "Groups",
    "leaf_size_min": "Leaf size: min",
    "leaf_size_median": "Leaf size: median",
    "leaf_size_max": "Leaf size: max",
    "mean_department_purity_pct": "Mean department purity % (all leaves)",
    "mean_department_purity_active_pct": "Mean department purity % (active leaves)",
    "weighted_department_purity_pct": "Ticket-weighted department purity %",
    "embedding_model": "Embedding model",
    "llm": "LLM used",
    "generation_seconds": "Generation time (s)",
}


def render(result: dict[str, Any], markdown: bool) -> str:
    if markdown:
        lines = [f"**{result['title']}**", "", "| Metric | Value |", "| --- | --- |"]
        lines += [f"| {label} | {result[key]} |" for key, label in LABELS.items()]
        return "\n".join(lines)
    width = max(len(label) for label in LABELS.values())
    lines = [result["title"], ""]
    lines += [f"{label:<{width}}  {result[key]}" for key, label in LABELS.items()]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--tenant", help="tenant slug (database mode)")
    source.add_argument("--csv", type=Path, help="ticket export (offline mode)")
    parser.add_argument(
        "--version", type=int, help="tree version number (default: the published one)"
    )
    parser.add_argument(
        "--embedder",
        default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        help="embedding model for --csv, or 'hashing'",
    )
    parser.add_argument(
        "--markdown", action="store_true", help="print a Markdown table"
    )
    args = parser.parse_args()
    result = (
        from_database(args.tenant, args.version)
        if args.tenant
        else from_csv(args.csv, args.embedder)
    )
    print(render(result, args.markdown))


if __name__ == "__main__":
    main()
