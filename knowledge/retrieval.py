from pgvector.django import CosineDistance

from core.embeddings import get_embedder

from .models import Chunk


def search(org_id: int, query: str, k: int = 4, embedder=None) -> list[dict]:
    """Top-k chunks for one org by cosine similarity. The org filter is the tenant boundary."""
    embedder = embedder or get_embedder()
    qvec = embedder.embed([query])[0]
    rows = (
        Chunk.objects.filter(org_id=org_id)
        .select_related("doc")
        .annotate(distance=CosineDistance("embedding", qvec))
        .order_by("distance")[:k]
    )
    return [
        {
            "chunk_id": c.pk,
            "doc_id": c.doc_id,
            "title": c.doc.title,
            "text": c.text,
            "score": round(1 - c.distance, 4),
        }
        for c in rows
    ]
