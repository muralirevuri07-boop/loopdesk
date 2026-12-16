import logging

from django.db import transaction
from django.utils import timezone

from core.embeddings import get_embedder
from core.llm import get_llm
from tickets.models import Ticket

from .graph import build_graph
from .models import AgentRun, Draft

logger = logging.getLogger(__name__)

_TICKET_STATUS = {
    "auto_resolve": Ticket.Status.RESOLVED,
    "needs_approval": Ticket.Status.AWAITING_APPROVAL,
    "escalate": Ticket.Status.ESCALATED,
}


def run_pipeline(ticket: Ticket) -> dict:
    graph = build_graph(get_llm(), get_embedder())
    state = {
        "ticket": {
            "subject": ticket.subject,
            "body": ticket.body,
            "requester_email": ticket.requester_email,
        },
        "org_id": ticket.org_id,
        "steps": [],
    }
    return graph.invoke(state)


def process(ticket_id: int) -> AgentRun | None:
    """Claim a NEW ticket, run the agent graph, and persist ticket, draft and trace.

    The claim is an atomic UPDATE ... WHERE status='new', so concurrent workers or the sweeper can
    never process the same ticket twice. On failure the ticket returns to NEW for a retry.
    """
    claimed = Ticket.objects.filter(pk=ticket_id, status=Ticket.Status.NEW).update(
        status=Ticket.Status.PROCESSING, updated_at=timezone.now()
    )
    if not claimed:
        return None
    ticket = Ticket.objects.get(pk=ticket_id)
    run = AgentRun.objects.create(org=ticket.org, ticket=ticket)
    ctx = {"ticket_id": ticket.pk, "org_id": ticket.org_id, "run_id": run.pk}
    try:
        result = run_pipeline(ticket)
    except Exception as exc:
        run.status, run.error, run.finished_at = AgentRun.Status.FAILED, repr(exc), timezone.now()
        run.save(update_fields=["status", "error", "finished_at"])
        Ticket.objects.filter(pk=ticket.pk).update(status=Ticket.Status.NEW, updated_at=timezone.now())
        logger.exception("agent run failed", extra={"ctx": ctx})
        raise

    decision = result["decision"]
    with transaction.atomic():
        ticket.category, ticket.priority = result["category"], result["priority"]
        ticket.status = _TICKET_STATUS[decision]
        ticket.save(update_fields=["category", "priority", "status", "updated_at"])
        if result.get("reply"):
            Draft.objects.create(
                org=ticket.org,
                ticket=ticket,
                run=run,
                body=result["reply"],
                confidence=result["confidence"],
                sources=[{"doc_id": p["doc_id"], "chunk_id": p["chunk_id"], "score": p["score"]}
                         for p in result.get("passages", [])],
                status=Draft.Status.AUTO_APPROVED if decision == "auto_resolve" else Draft.Status.PENDING,
            )  # fmt: skip
        steps = result["steps"]
        run.steps = steps
        run.input_tokens = sum(s["input_tokens"] for s in steps)
        run.output_tokens = sum(s["output_tokens"] for s in steps)
        run.status, run.finished_at = AgentRun.Status.SUCCEEDED, timezone.now()
        run.save()
    logger.info(
        "agent run complete",
        extra={"ctx": {**ctx, "decision": decision, "reason": result["reason"], "category": ticket.category}},
    )
    return run
