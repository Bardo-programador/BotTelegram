"""Semantic embedding contract and hybrid similarity scoring utilities."""

import math
import re
from typing import Protocol

_WORD_RE = re.compile(r"[a-z0-9à-ú]{2,}", re.IGNORECASE)
_SPEC_TOKEN_RE = re.compile(r"\b(?=[a-z0-9]*\d)[a-z0-9]{2,}\b", re.IGNORECASE)

_PT_STOPWORDS = {
    "de",
    "da",
    "do",
    "das",
    "dos",
    "para",
    "pra",
    "com",
    "sem",
    "por",
    "em",
    "no",
    "na",
    "nos",
    "nas",
    "um",
    "uma",
    "ao",
    "ou",
    "pc",
}


class EmbeddingClientProtocol(Protocol):
    """Protocol for an async text embedding provider."""

    async def embed_text(self, text: str) -> list[float]:
        """Compute an embedding vector for the given text."""
        ...


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Return cosine similarity in [-1.0, 1.0] between two equal-length vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def _lexical_overlap_ratio(query_text: str, product_text: str) -> float:
    q_tokens = [
        tok.lower()
        for tok in _WORD_RE.findall(query_text)
        if tok.lower() not in _PT_STOPWORDS
    ]
    if not q_tokens:
        return 0.0
    p_tokens = {tok.lower() for tok in _WORD_RE.findall(product_text)}
    if not p_tokens:
        return 0.0

    hits = sum(
        1
        for q_tok in q_tokens
        if q_tok in p_tokens or (len(q_tok) >= 4 and q_tok in product_text)
    )
    return hits / len(q_tokens)


def hybrid_similarity_score(
    query_text: str,
    product_text: str,
    query_embedding: list[float],
    product_embedding: list[float] | None,
) -> float:
    """Combine dense semantic cosine similarity with direct lexical and spec-code boosts."""
    q_norm = query_text.strip().lower()
    p_norm = product_text.strip().lower()
    if not q_norm or not p_norm:
        return 0.0

    exact_substring = q_norm in p_norm
    lexical_ratio = _lexical_overlap_ratio(q_norm, p_norm)

    if product_embedding is None:
        if exact_substring:
            return 0.95
        return 0.75 * lexical_ratio

    semantic = cosine_similarity(query_embedding, product_embedding)
    if exact_substring:
        return max(semantic + 0.25, 0.88)

    score = semantic + (0.14 * lexical_ratio)

    query_codes = {tok.lower() for tok in _SPEC_TOKEN_RE.findall(q_norm)}
    if query_codes and semantic >= 0.35:
        matched_codes = sum(1 for code in query_codes if code in p_norm)
        score += 0.06 * (matched_codes / len(query_codes))

    return score
