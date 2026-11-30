"""Hierarchical clustering of ticket embeddings into category > group > issue.

1. Reduce: UMAP (cosine, ~10 dims) when the dataset is large enough, otherwise PCA.
   Only unique vectors are reduced; duplicates are mapped back, so density still
   counts every ticket.
2. Leaves: HDBSCAN on the reduced vectors. `min_cluster_size` defaults to
   max(15, n / 400). If HDBSCAN finds more than `max_leaves`, the closest leaves are
   merged (average-linkage on centroids); if it finds fewer than `min_leaves`, it is
   re-run with a smaller minimum size.
3. Noise: points HDBSCAN leaves unassigned join their most similar leaf when the
   cosine similarity to its centroid is at least `noise_similarity`. The rest stay
   unassigned. Both the raw and the final noise share are reported.
4. Groups and categories: agglomerative clustering of leaf
   centroids into 4-8 categories (Ward linkage, best silhouette), then 2-4 groups per
   category.
   Depth is always 3.

Everything takes a seed and is deterministic for a given input.
"""

import logging
import math
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from apuris_ml.embed import Matrix

logger = logging.getLogger("apuris_ml.cluster")

Labels = npt.NDArray[np.int64]


@dataclass(frozen=True)
class ClusterParams:
    min_cluster_size: int | None = None
    min_leaves: int = 10
    max_leaves: int = 40
    min_categories: int = 4
    max_categories: int = 8
    max_groups: int = 4
    noise_similarity: float = 0.6
    reduce_dims: int = 10
    # None: UMAP when there are at least `umap_min_points` unique vectors.
    use_umap: bool | None = None
    umap_min_points: int = 1500
    seed: int = 42

    def leaf_min_size(self, n: int) -> int:
        return self.min_cluster_size or max(15, n // 400)


@dataclass
class Hierarchy:
    labels: Labels  # final leaf per point, -1 for unassigned
    raw_labels: Labels  # HDBSCAN's labels after leaf merging, before noise assignment
    centroids: Matrix  # (leaves, dim), normalised
    group_of_leaf: Labels  # (leaves,)
    category_of_group: Labels  # (groups,)
    stats: dict[str, float | int] = field(default_factory=dict)

    @property
    def leaf_count(self) -> int:
        return int(self.centroids.shape[0])

    @property
    def group_count(self) -> int:
        return int(self.category_of_group.shape[0])

    @property
    def category_count(self) -> int:
        return int(self.category_of_group.max()) + 1 if self.group_count else 0


def _normalise(matrix: Matrix) -> Matrix:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (matrix / norms).astype(np.float32)


def reduce(vectors: Matrix, params: ClusterParams) -> Matrix:
    """Lower-dimensional coordinates for density clustering (same row order)."""
    unique, inverse = np.unique(vectors.round(5), axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    n_unique = unique.shape[0]
    dims = max(2, min(params.reduce_dims, n_unique - 2))
    use_umap = params.use_umap
    if use_umap is None:
        use_umap = n_unique >= params.umap_min_points
    if use_umap:
        try:
            import umap

            reducer = umap.UMAP(  # type: ignore[attr-defined,no-untyped-call]
                n_neighbors=15,
                n_components=dims,
                metric="cosine",
                min_dist=0.0,
                random_state=params.seed,
                low_memory=True,
            )
            reduced = np.asarray(
                reducer.fit_transform(unique), dtype=np.float32  # type: ignore[no-untyped-call]
            )
            return reduced[inverse]
        except ImportError:
            logger.warning("umap_unavailable_falling_back_to_pca")
    from sklearn.decomposition import PCA

    if n_unique <= dims:
        return unique[inverse].astype(np.float32)
    pca = PCA(n_components=dims, random_state=params.seed)
    reduced = np.asarray(pca.fit_transform(unique), dtype=np.float32)
    return reduced[inverse]


def _hdbscan(points: Matrix, min_size: int) -> Labels:
    from sklearn.cluster import HDBSCAN

    model = HDBSCAN(
        min_cluster_size=min_size,
        min_samples=max(5, min_size // 3),
        cluster_selection_method="leaf",
        copy=True,
    )
    return np.asarray(model.fit_predict(points), dtype=np.int64)


def _centroids(vectors: Matrix, labels: Labels, k: int) -> Matrix:
    out = np.zeros((k, vectors.shape[1]), dtype=np.float32)
    for i in range(k):
        out[i] = vectors[labels == i].mean(axis=0)
    return _normalise(out)


def _relabel(labels: Labels) -> tuple[Labels, int]:
    """Renumber non-negative labels 0..k-1 by descending size (ties by first label)."""
    ids, counts = np.unique(labels[labels >= 0], return_counts=True)
    order = sorted(zip(ids.tolist(), counts.tolist(), strict=True), key=lambda x: (-x[1], x[0]))
    mapping = {old: new for new, (old, _) in enumerate(order)}
    out = np.full_like(labels, -1)
    for old, new in mapping.items():
        out[labels == old] = new
    return out, len(mapping)


def _agglomerate(centroids: Matrix, k: int, linkage: str = "ward") -> Labels:
    """Ward on unit vectors (euclidean, so cosine-like) gives balanced parents; average
    linkage on cosine distance is used to merge near-duplicate leaves."""
    if centroids.shape[0] <= 1 or k <= 1:
        return np.zeros(centroids.shape[0], dtype=np.int64)
    if k >= centroids.shape[0]:
        return np.arange(centroids.shape[0], dtype=np.int64)
    from sklearn.cluster import AgglomerativeClustering

    metric = "euclidean" if linkage == "ward" else "cosine"
    model = AgglomerativeClustering(n_clusters=k, metric=metric, linkage=linkage)
    return np.asarray(model.fit_predict(centroids), dtype=np.int64)


def _merge_leaves(vectors: Matrix, labels: Labels, k: int, max_leaves: int) -> tuple[Labels, int]:
    """Merge the most similar leaves until there are at most `max_leaves`."""
    if k <= max_leaves:
        return labels, k
    merged_into = _agglomerate(_centroids(vectors, labels, k), max_leaves, linkage="average")
    out = labels.copy()
    mask = labels >= 0
    out[mask] = merged_into[labels[mask]]
    return _relabel(out)


def find_leaves(vectors: Matrix, params: ClusterParams) -> tuple[Labels, int]:
    """HDBSCAN leaves on reduced vectors, merged down to at most `max_leaves`."""
    n = vectors.shape[0]
    reduced = reduce(vectors, params)
    min_size = params.leaf_min_size(n)
    labels, k = _relabel(_hdbscan(reduced, min_size))
    # Too coarse: retry with smaller clusters, but never below 5 points.
    while k < params.min_leaves and min_size > 5:
        min_size = max(5, min_size // 2)
        retry, retry_k = _relabel(_hdbscan(reduced, min_size))
        if retry_k <= k:
            break
        labels, k = retry, retry_k
    return _merge_leaves(vectors, labels, k, params.max_leaves)


def assign_noise(
    vectors: Matrix, labels: Labels, centroids: Matrix, threshold: float
) -> tuple[Labels, int]:
    """Attach unassigned points to their most similar leaf above `threshold`."""
    out = labels.copy()
    noise = np.flatnonzero(labels < 0)
    if noise.size == 0 or centroids.shape[0] == 0:
        return out, 0
    sims = vectors[noise] @ centroids.T
    best = sims.argmax(axis=1)
    ok = sims[np.arange(noise.size), best] >= threshold
    out[noise[ok]] = best[ok]
    return out, int(ok.sum())


def _choose_categories(centroids: Matrix, params: ClusterParams) -> Labels:
    leaves = centroids.shape[0]
    if leaves <= params.min_categories:
        return np.arange(leaves, dtype=np.int64)
    candidates = range(params.min_categories, min(params.max_categories, leaves - 1) + 1)
    best_labels: Labels | None = None
    best_score = -math.inf
    from sklearn.metrics import silhouette_score

    for k in candidates:
        labels = _agglomerate(centroids, k)
        if len(set(labels.tolist())) < 2:
            continue
        score = float(silhouette_score(centroids, labels, metric="cosine"))
        if score > best_score + 1e-9:
            best_score, best_labels = score, labels
    if best_labels is None:
        best_labels = _agglomerate(centroids, params.min_categories)
    return best_labels


def _groups_for(count: int, max_groups: int) -> int:
    if count <= 2:
        return 1
    return int(min(max_groups, max(2, round(count / 3)), count))


def build_hierarchy(vectors: Matrix, params: ClusterParams | None = None) -> Hierarchy:
    params = params or ClusterParams()
    n = vectors.shape[0]
    if n == 0:
        empty = np.zeros(0, dtype=np.int64)
        return Hierarchy(empty, empty, np.zeros((0, vectors.shape[1]), np.float32), empty, empty)
    raw, k = find_leaves(vectors, params)
    if k == 0:
        # Nothing dense enough: one leaf around the mean, filled by the noise rule below.
        k = 1
        centroids = _normalise(vectors.mean(axis=0, keepdims=True))
    else:
        centroids = _centroids(vectors, raw, k)
    labels, attached = assign_noise(vectors, raw, centroids, params.noise_similarity)
    if (labels >= 0).any():
        labels, k = _relabel(labels)
        centroids = _centroids(vectors, labels, k)
    else:
        k = 0
        centroids = np.zeros((0, vectors.shape[1]), dtype=np.float32)
    if k == 0:
        empty = np.zeros(0, dtype=np.int64)
        return Hierarchy(labels, raw, centroids, empty, empty, {"points": n, "leaves": 0})

    category_of_leaf, _ = _relabel(_choose_categories(centroids, params))
    group_of_leaf = np.zeros(k, dtype=np.int64)
    category_of_group: list[int] = []
    for category in range(int(category_of_leaf.max()) + 1):
        members = np.flatnonzero(category_of_leaf == category)
        sub = _agglomerate(centroids[members], _groups_for(members.size, params.max_groups))
        sub, groups = _relabel(sub)
        offset = len(category_of_group)
        group_of_leaf[members] = sub + offset
        category_of_group.extend([category] * groups)

    raw_noise = int((raw < 0).sum())
    final_noise = int((labels < 0).sum())
    stats: dict[str, float | int] = {
        "points": n,
        "leaf_min_cluster_size": params.leaf_min_size(n),
        "leaves": k,
        "groups": len(category_of_group),
        "categories": int(category_of_leaf.max()) + 1,
        "raw_noise_pct": round(100 * raw_noise / n, 2),
        "noise_attached": attached,
        "noise_pct": round(100 * final_noise / n, 2),
    }
    return Hierarchy(
        labels=labels,
        raw_labels=raw,
        centroids=centroids,
        group_of_leaf=group_of_leaf,
        category_of_group=np.asarray(category_of_group, dtype=np.int64),
        stats=stats,
    )
