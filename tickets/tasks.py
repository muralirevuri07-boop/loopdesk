import logging
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import Ticket

logger = logging.getLogger(__name__)
NEW_GRACE = timedelta(minutes=5)
PROCESSING_TIMEOUT = timedelta(minutes=10)


@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def process_ticket(ticket_id: int) -> None:
    from agents.service import process  # local import: agents depends on tickets

    process(ticket_id)


def run_sweep() -> dict:
    """Recover (1) tickets whose enqueue was lost and (2) tickets whose worker died mid-run, then
    re-enqueue them. Safe to run any time: processing is claim-based, so duplicates are harmless."""
    now = timezone.now()
    reset = Ticket.objects.filter(
        status=Ticket.Status.PROCESSING, updated_at__lt=now - PROCESSING_TIMEOUT
    ).update(status=Ticket.Status.NEW, updated_at=now)
    ids = list(
        Ticket.objects.filter(status=Ticket.Status.NEW, created_at__lt=now - NEW_GRACE).values_list(
            "pk", flat=True
        )
    )
    for ticket_id in ids:
        process_ticket.delay(ticket_id)
    logger.info("sweep complete", extra={"ctx": {"requeued": len(ids), "reset_stuck": reset}})
    return {"requeued": len(ids), "reset_stuck": reset}


@shared_task
def sweep_stuck_tickets() -> int:
    """Celery Beat entrypoint (every 5 minutes)."""
    return run_sweep()["requeued"]
