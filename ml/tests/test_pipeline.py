import numpy as np
import pytest

from apuris_ml import naming
from apuris_ml.cluster import ClusterParams, build_hierarchy
from apuris_ml.embed import HashingEmbedder
from apuris_ml.llm import NodeText
from apuris_ml.pipeline import PLACEHOLDER_STEP, generate_tree
from tests.fixtures import dataset

EMBEDDER = HashingEmbedder()
PARAMS = ClusterParams(seed=42)


@pytest.fixture(scope="module")
def tickets():
    return dataset()


@pytest.fixture(scope="module")
def tree(tickets):
    return generate_tree(tickets, EMBEDDER, params=PARAMS)


def test_tree_has_exactly_three_levels(tree):
    assert tree.categories
    for category in tree.categories:
        assert category.groups
        for group in category.groups:
            assert group.leaves
            for leaf in group.leaves:
                assert not hasattr(leaf, "groups")  # leaves have no children: depth 3


def test_category_and_group_counts_are_bounded(tree):
    assert len(tree.categories) <= PARAMS.max_categories
    for category in tree.categories:
        assert 1 <= len(category.groups) <= PARAMS.max_groups


def test_leaf_count_and_sizes_are_bounded(tree, tickets):
    leaves = tree.leaves()
    assert PARAMS.min_leaves <= len(leaves) <= PARAMS.max_leaves
    min_size = PARAMS.leaf_min_size(len(tickets))
    assert all(len(leaf.ticket_ids) >= min_size for leaf in leaves)


def test_max_leaves_merges_closest_clusters(tickets):
    small = generate_tree(tickets, EMBEDDER, params=ClusterParams(seed=42, max_leaves=5))
    assert len(small.leaves()) == 5


def test_coverage_is_share_of_all_tickets_assigned_to_a_leaf(tree, tickets):
    assigned = [tid for leaf in tree.leaves() for tid in leaf.ticket_ids]
    assert len(assigned) == len(set(assigned))  # each ticket in at most one leaf
    assert tree.stats["assigned"] == len(assigned)
    assert tree.stats["tickets"] == len(tickets)
    assert tree.stats["coverage_pct"] == round(100 * len(assigned) / len(tickets), 2)
    assert tree.stats["dropped_near_empty"] == 1
    assert "empty" not in assigned
    assert tree.stats["coverage_pct"] >= 85


def test_vague_tickets_stay_unassigned(tree):
    """Too few to form a leaf, and too unlike any leaf to be attached to one."""
    assigned = {tid for leaf in tree.leaves() for tid in leaf.ticket_ids}
    vague = [f"v{i}" for i in range(12)]
    assert sum(v in assigned for v in vague) <= 2


def test_majority_department_and_purity(tree):
    for leaf in tree.leaves():
        issue = {tid.split("-")[0] for tid in leaf.ticket_ids if tid.startswith("t")}
        if len(issue) != 1:
            continue  # a merged leaf; purity is still a share
        expected = dataset_department(next(iter(issue)))
        assert leaf.department_id == expected
        # 20% of each issue is misfiled, so purity is about 0.8 (small leaves vary).
        assert leaf.department_purity == pytest.approx(0.8, abs=0.12)
        assert leaf.priority == "P3"


def dataset_department(issue: str) -> str:
    from tests.fixtures import ISSUES

    return ISSUES[int(issue[1:])][0]


def test_clusters_recover_the_known_issues(tree):
    """Most leaves should be made of a single known issue."""
    pure = 0
    for leaf in tree.leaves():
        issues = [tid.split("-")[0] for tid in leaf.ticket_ids if tid.startswith("t")]
        if not issues:
            continue
        top = max(set(issues), key=issues.count)
        pure += issues.count(top) / len(issues) >= 0.9
    assert pure >= 0.8 * len(tree.leaves())


def test_titles_are_unique_customer_phrases_and_steps_are_placeholders(tree):
    titles = [leaf.title for leaf in tree.leaves()]
    assert len(titles) == len({t.casefold() for t in titles})
    assert all(title and "[" not in title for title in titles)
    assert all(leaf.steps == [PLACEHOLDER_STEP] for leaf in tree.leaves())
    assert tree.stats["llm"] is False


def test_generation_is_deterministic(tickets, tree):
    again = generate_tree(tickets, EMBEDDER, params=PARAMS)
    assert [leaf.title for leaf in again.leaves()] == [leaf.title for leaf in tree.leaves()]
    assert [leaf.ticket_ids for leaf in again.leaves()] == [
        leaf.ticket_ids for leaf in tree.leaves()
    ]


def test_stored_vectors_are_reused(tickets, tree):
    again = generate_tree(tickets, EMBEDDER, params=PARAMS, existing_vectors=tree.new_vectors)
    assert again.stats["embedded_new"] == 0
    assert [leaf.ticket_ids for leaf in again.leaves()] == [
        leaf.ticket_ids for leaf in tree.leaves()
    ]


class FakeLLM:
    enabled = True

    def __init__(self):
        self.seen: list[str] = []

    def name_node(self, samples, keywords):
        self.seen.extend(samples)
        return NodeText(f"Fake {len(self.seen)}", "A fake description.")

    def draft_steps(self, title, samples):
        return ["Step one.", "Step two.", "Step three.", "Step four."]


def test_llm_names_nodes_and_drafts_at_most_three_steps(tickets):
    llm = FakeLLM()
    tree = generate_tree(tickets, EMBEDDER, params=PARAMS, llm=llm)
    leaves = tree.leaves()
    assert all(leaf.title.startswith("Fake") and leaf.named_by_llm for leaf in leaves)
    assert all(leaf.steps[:3] == ["Step one.", "Step two.", "Step three."] for leaf in leaves)
    # Samples sent to the LLM are redacted.
    assert not any("ORD-" in s for s in llm.seen)


def test_progress_is_reported_in_order(tickets):
    seen: list[tuple[str, float]] = []
    generate_tree(tickets, EMBEDDER, params=PARAMS, progress=lambda s, p: seen.append((s, p)))
    percents = [p for _, p in seen]
    assert percents == sorted(percents)
    assert seen[-1] == ("finishing", 100)
    assert next(s for s, _ in seen) == "cleaning"


def test_empty_input():
    tree = generate_tree([], EMBEDDER, params=PARAMS)
    assert tree.categories == []
    assert tree.stats["coverage_pct"] == 0.0


def test_hierarchy_noise_attachment_respects_threshold():
    rng = np.random.default_rng(0)
    centre = rng.standard_normal(16).astype(np.float32)
    points = centre + 0.05 * rng.standard_normal((60, 16)).astype(np.float32)
    outlier = -centre[None, :]
    vectors = np.vstack([points, outlier])
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    h = build_hierarchy(
        vectors.astype(np.float32), ClusterParams(min_cluster_size=10, min_leaves=1)
    )
    assert h.labels[-1] == -1


def test_class_tfidf_finds_distinguishing_terms():
    keywords = naming.class_tfidf(
        [["refund my payment", "refund please"], ["app crash on start", "crash again"]]
    )
    assert keywords[0][0][0].startswith("refund")
    assert keywords[1][0][0].startswith("crash")


def test_slugify_is_unique_and_ascii():
    taken: set[str] = set()
    assert naming.slugify("Café crashes!", taken) == "cafe-crashes"
    assert naming.slugify("Café crashes", taken) == "cafe-crashes-2"
