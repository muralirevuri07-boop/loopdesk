from django.db import models

from accounts.models import Organization


class Ticket(models.Model):
    class Status(models.TextChoices):
        NEW = "new"
        PROCESSING = "processing"
        AWAITING_APPROVAL = "awaiting_approval"
        RESOLVED = "resolved"
        ESCALATED = "escalated"

    class Priority(models.TextChoices):
        LOW = "low"
        MEDIUM = "medium"
        HIGH = "high"

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="tickets")
    subject = models.CharField(max_length=300)
    body = models.TextField()
    requester_email = models.EmailField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    category = models.CharField(max_length=50, blank=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["org", "status"])]

    def __str__(self):
        return f"#{self.pk} {self.subject}"
