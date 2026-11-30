"""Sentence embeddings.

The default model, paraphrase-multilingual-MiniLM-L12-v2, gives 384-dimensional vectors
and handles Hindi and Hinglish as well as English. `HashingEmbedder` is a deterministic,
dependency-light stand-in with the same dimension for tests and CI, where downloading
the model isn't wanted. Vectors are always L2-normalised, so a dot product is a cosine
similarity.
"""

import logging
import threading
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Protocol

import numpy as np
import numpy.typing as npt

logger = logging.getLogger("apuris_ml.embed")

DIM = 384
DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

Matrix = npt.NDArray[np.float32]
Progress = Callable[[int, int], None]


class Embedder(Protocol):
    name: str
    dim: int

    def embed(
        self, texts: Sequence[str], batch_size: int = 64, progress: Progress | None = None
    ) -> Matrix:
        """Return one L2-normalised row per text, shape (len(texts), dim)."""


def _normalise(matrix: Matrix) -> Matrix:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (matrix / norms).astype(np.float32)


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str = DEFAULT_MODEL, device: str = "cpu") -> None:
        self.name = model_name
        self.dim = DIM
        self._device = device
        self._model: object | None = None
        self._lock = threading.Lock()

    def _load(self) -> object:
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                logger.info("embedding_model_loading", extra={"model": self.name})
                model = SentenceTransformer(self.name, device=self._device)
                # Ticket text beyond ~128 word pieces adds little and costs a lot.
                model.max_seq_length = 128
                self._model = model
        return self._model

    def embed(
        self, texts: Sequence[str], batch_size: int = 64, progress: Progress | None = None
    ) -> Matrix:
        model = self._load()
        total = len(texts)
        out = np.zeros((total, self.dim), dtype=np.float32)
        # Chunks larger than one batch keep the progress callback cheap but frequent.
        chunk = max(batch_size * 8, 256)
        for start in range(0, total, chunk):
            part = list(texts[start : start + chunk])
            vectors = model.encode(  # type: ignore[attr-defined]
                part,
                batch_size=batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            out[start : start + len(part)] = vectors
            if progress:
                progress(min(start + len(part), total), total)
        return out


class HashingEmbedder:
    """Character and word n-gram feature hashing, projected to DIM. Deterministic."""

    def __init__(self, dim: int = DIM, seed: int = 13) -> None:
        self.name = f"hashing-{dim}"
        self.dim = dim
        self._seed = seed
        self._projection: Matrix | None = None

    def _project(self) -> Matrix:
        if self._projection is None:
            rng = np.random.default_rng(self._seed)
            self._projection = rng.standard_normal((2**15, self.dim)).astype(np.float32)
        return self._projection

    def embed(
        self, texts: Sequence[str], batch_size: int = 64, progress: Progress | None = None
    ) -> Matrix:
        from sklearn.feature_extraction.text import HashingVectorizer

        words = HashingVectorizer(
            n_features=2**14, analyzer="word", ngram_range=(1, 2), alternate_sign=False
        )
        chars = HashingVectorizer(
            n_features=2**14, analyzer="char_wb", ngram_range=(3, 4), alternate_sign=False
        )
        lowered = [t.lower() for t in texts]
        from scipy.sparse import hstack

        features = hstack([words.transform(lowered), chars.transform(lowered)]).tocsr()
        dense = np.asarray(features @ self._project(), dtype=np.float32)
        if progress:
            progress(len(texts), len(texts))
        return _normalise(dense)


@lru_cache(maxsize=4)
def get_embedder(name: str = DEFAULT_MODEL) -> Embedder:
    """`hashing` (or `hashing-<dim>`) for the test stand-in, otherwise a model name."""
    if name.startswith("hashing"):
        dim = int(name.split("-", 1)[1]) if "-" in name else DIM
        return HashingEmbedder(dim)
    return SentenceTransformerEmbedder(name)
