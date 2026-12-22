from django.db import transaction
from django.utils import timezone

from tickets.models import Ticket

from .models import Draft


class ReviewError(Exception):
    """The ticket is not in a state where it can be reviewed."""


def review(ticket: Ticket, user, *, approve: bool, edited_body: str | None = None) -> Draft:
    """Approve (optionally with an edited reply) or reject the pending draft on a ticket.

    Row-locked so two reviewers cannot both act on the same ticket."""
    with transaction.atomic():
        locked = Ticket.objects.select_for_update().get(pk=ticket.pk)
        draft = locked.drafts.filter(status=Draft.Status.PENDING).first()
        if locked.status != Ticket.Status.AWAITING_APPROVAL or draft is None:
            raise ReviewError("Ticket is not awaiting approval.")
        if approve and edited_body and edited_body.strip():
            draft.body = edited_body.strip()
        draft.status = Draft.Status.APPROVED if approve else Draft.Status.REJECTED
        draft.reviewed_by, draft.reviewed_at = user, timezone.now()
        draft.save()
        locked.status = Ticket.Status.RESOLVED if approve else Ticket.Status.ESCALATED
        locked.save(update_fields=["status", "updated_at"])
    return draft
