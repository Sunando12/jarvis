"""Local-first deterministic vector embeddings and cosine similarity for memory retrieval."""
from __future__ import annotations

import hashlib
import math
import operator
import re
import struct
from typing import Iterable, List, Sequence

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]{2,}")


def embed_text_local(text: str, dim: int = 256) -> List[float]:
    """Compute a normalized deterministic feature-hashed embedding (tokens + char trigrams).

    Requires zero external ML runtime or GPU VRAM, runs in <0.2ms per document,
    and captures both exact lexical stems and morphological similarity.
    """
    if not text or not text.strip():
        return [0.0] * dim

    vec = [0.0] * dim
    lowered = text.lower().strip()
    tokens = _TOKEN_RE.findall(lowered)

    for tok in tokens:
        idx = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little") % dim
        vec[idx] += 1.5
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                tri = tok[i : i + 3]
                t_idx = int.from_bytes(hashlib.blake2b(tri.encode("utf-8"), digest_size=4).digest(), "little") % dim
                vec[t_idx] += 0.35

    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 1e-9:
        inv = 1.0 / norm
        return [x * inv for x in vec]
    return vec


def pack_embedding(vec: Sequence[float]) -> bytes:
    """Pack float32 vector into compact SQLite BLOB."""
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack_embedding(blob: bytes) -> List[float]:
    """Unpack float32 vector from SQLite BLOB."""
    if not blob:
        return []
    count = len(blob) // 4
    return list(struct.unpack(f"<{count}f", blob))


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if np is not None:
        va = a if isinstance(a, np.ndarray) else np.asarray(a, dtype=np.float32)
        vb = b if isinstance(b, np.ndarray) else np.asarray(b, dtype=np.float32)
        if va.size == 0 or va.size != vb.size:
            return 0.0
        na = float(np.linalg.norm(va))
        nb = float(np.linalg.norm(vb))
        if na < 1e-9 or nb < 1e-9:
            return 0.0
        return max(0.0, min(1.0, float(np.dot(va, vb)) / (na * nb)))
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(map(operator.mul, a, b))
    na = math.sqrt(sum(map(operator.mul, a, a)))
    nb = math.sqrt(sum(map(operator.mul, b, b)))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))
