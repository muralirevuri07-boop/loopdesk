import logging
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from core.enqueue import safe_enqueue
from knowledge.models import KnowledgeDoc
from knowledge.tasks import embed_document

from .models import Ticket

logger = logging.getLogger(__name__)
NEW_GRACE = timedelta(minutes=5)
PROCESSING_TIMEOUT = timedelta(minutes=10)


@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def process_ticket(ticket_id: int) -> None:
    from agents.service import process  # local import: agents depends on tickets

    process(ticket_id)


def run_sweep() -> dict:
    """Recover work that fell through: tickets whose enqueue was lost, tickets whose worker died
    mid-run, and knowledge docs never embedded. Safe to run any time: processing is claim-based and
    embedding is idempotent, so duplicates are harmless."""
    now = timezone.now()
    reset = Ticket.objects.filter(
        status=Ticket.Status.PROCESSING, updated_at__lt=now - PROCESSING_TIMEOUT
    ).update(status=Ticket.Status.NEW, updated_at=now)
    ticket_ids = list(
        Ticket.objects.filter(status=Ticket.Status.NEW, created_at__lt=now - NEW_GRACE).values_list(
            "pk", flat=True
        )
    )
    doc_ids = list(
        KnowledgeDoc.objects.filter(
            status=KnowledgeDoc.Status.PENDING, created_at__lt=now - NEW_GRACE
        ).values_list("pk", flat=True)
    )
    # Docs first: a ticket re-queued in the same tick should find its knowledge already embedded.
    docs_requeued = sum(safe_enqueue(embed_document, pk) for pk in doc_ids)
    result = {
        "requeued": sum(safe_enqueue(process_ticket, pk) for pk in ticket_ids),
        "reset_stuck": reset,
        "docs_requeued": docs_requeued,
    }
    logger.info("sweep complete", extra={"ctx": result})
    return result


@shared_task
def sweep_stuck_tickets() -> int:
    """Celery Beat entrypoint (every 5 minutes)."""
    return run_sweep()["requeued"]
