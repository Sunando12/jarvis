"""Advanced local memory utilities: embeddings and retrieval evaluations."""
from core.memory.embeddings import cosine_similarity, embed_text_local, pack_embedding, unpack_embedding
from core.memory.eval import RetrievalEvalCase, RetrievalEvalReport, evaluate_retrieval

__all__ = [
    "RetrievalEvalCase",
    "RetrievalEvalReport",
    "cosine_similarity",
    "embed_text_local",
    "evaluate_retrieval",
    "pack_embedding",
    "unpack_embedding",
]
