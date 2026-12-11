import hashlib

import numpy as np

from config import settings
from db.connection import get_conn

_model = None


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(settings.embedding_model)
    return _model


_DEFAULT_DIMENSION = 384  # all-MiniLM-L6-v2; used only before the model is loaded
_SQL_CHUNK = 500


def _hash_text(text: str) -> str:
    """The model name is part of the key, so switching EMBEDDING_MODEL never mixes
    vectors from two different models."""
    return hashlib.sha256(f"{settings.embedding_model}\n{text}".encode("utf-8")).hexdigest()


def _dimension() -> int:
    return _model.get_sentence_embedding_dimension() if _model is not None else _DEFAULT_DIMENSION


def embed_texts(texts: list[str]) -> np.ndarray:
    """Embed a list of texts, using an on-disk cache (embedding_cache table) keyed by
    model + text hash so re-matching the same resume against many jobs doesn't
    recompute resume-side embeddings repeatedly."""
    if not texts:
        return np.empty((0, _dimension()), dtype=np.float32)

    hashes = [_hash_text(t) for t in texts]
    unique_hashes = list(dict.fromkeys(hashes))
    cached: dict[str, np.ndarray] = {}
    with get_conn() as conn:
        for start in range(0, len(unique_hashes), _SQL_CHUNK):
            chunk = unique_hashes[start : start + _SQL_CHUNK]
            placeholders = ",".join("?" * len(chunk))
            rows = conn.execute(
                f"SELECT text_hash, embedding FROM embedding_cache WHERE text_hash IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                cached[row["text_hash"]] = np.frombuffer(row["embedding"], dtype=np.float32)

    # Each distinct missing text is encoded once, even if it appears several times.
    missing: dict[str, str] = {}
    for text, text_hash in zip(texts, hashes):
        if text_hash not in cached:
            missing.setdefault(text_hash, text)
    if missing:
        model = _get_model()
        new_embeddings = model.encode(
            list(missing.values()), convert_to_numpy=True, normalize_embeddings=True
        ).astype(np.float32)
        with get_conn() as conn:
            for (text_hash, text), embedding in zip(missing.items(), new_embeddings):
                cached[text_hash] = embedding
                conn.execute(
                    "INSERT OR IGNORE INTO embedding_cache (text_hash, text, embedding) VALUES (?, ?, ?)",
                    (text_hash, text, embedding.tobytes()),
                )

    return np.stack([cached[h] for h in hashes])


def max_cosine_similarity(query_embedding: np.ndarray, candidate_embeddings: np.ndarray) -> tuple[float, int]:
    """Returns (best similarity score, index of best-matching candidate). Embeddings
    must already be normalized (embed_texts does this), so cosine similarity is a dot product."""
    if candidate_embeddings.shape[0] == 0:
        return 0.0, -1
    scores = candidate_embeddings @ query_embedding
    best_idx = int(np.argmax(scores))
    return float(scores[best_idx]), best_idx
