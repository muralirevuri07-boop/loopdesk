from django.db import models
from pgvector.django import HnswIndex, VectorField

from accounts.models import Organization
from core.embeddings import DIM


class KnowledgeDoc(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        READY = "ready"
        FAILED = "failed"

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="knowledge_docs")
    title = models.CharField(max_length=300)
    content = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class Chunk(models.Model):
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="chunks")
    doc = models.ForeignKey(KnowledgeDoc, on_delete=models.CASCADE, related_name="chunks")
    ordinal = models.PositiveIntegerField()
    text = models.TextField()
    embedding = VectorField(dimensions=DIM)

    class Meta:
        ordering = ["doc_id", "ordinal"]
        indexes = [
            HnswIndex(
                name="chunk_embedding_hnsw",
                fields=["embedding"],
                m=16,
                ef_construction=64,
                opclasses=["vector_cosine_ops"],
            )
        ]
