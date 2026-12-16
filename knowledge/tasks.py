import logging

from celery import shared_task
from django.db import transaction

from core.embeddings import get_embedder

from .chunking import chunk_text
from .models import Chunk, KnowledgeDoc

logger = logging.getLogger(__name__)
BATCH = 64


@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def embed_document(doc_id: int) -> int:
    """Chunk + embed a document. Re-running replaces old chunks, so it is safe to retry."""
    doc = KnowledgeDoc.objects.get(pk=doc_id)
    try:
        pieces = chunk_text(doc.content)
        embedder = get_embedder()
        vectors: list[list[float]] = []
        for i in range(0, len(pieces), BATCH):
            vectors.extend(embedder.embed(pieces[i : i + BATCH]))
        with transaction.atomic():
            doc.chunks.all().delete()
            Chunk.objects.bulk_create(
                Chunk(org_id=doc.org_id, doc=doc, ordinal=n, text=text, embedding=vec)
                for n, (text, vec) in enumerate(zip(pieces, vectors, strict=True))
            )
            doc.status = KnowledgeDoc.Status.READY
            doc.save(update_fields=["status"])
    except Exception:
        KnowledgeDoc.objects.filter(pk=doc_id).update(status=KnowledgeDoc.Status.FAILED)
        logger.exception("embedding failed", extra={"ctx": {"doc_id": doc_id}})
        raise
    logger.info("document embedded", extra={"ctx": {"doc_id": doc_id, "chunks": len(pieces)}})
    return len(pieces)
