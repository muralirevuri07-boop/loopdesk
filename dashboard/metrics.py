from datetime import timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Sum
from django.utils import timezone

from agents.models import AgentRun, Draft
from knowledge.models import KnowledgeDoc
from tickets.models import Ticket

STATUS_ORDER = [
    Ticket.Status.NEW,
    Ticket.Status.PROCESSING,
    Ticket.Status.AWAITING_APPROVAL,
    Ticket.Status.RESOLVED,
    Ticket.Status.ESCALATED,
]
QUEUE_WARN_MINUTES = 15
FAILED_WARN = 5


def overview(org) -> dict:
    now = timezone.now()
    tickets = Ticket.objects.filter(org=org)
    counts = {row["status"]: row["n"] for row in tickets.values("status").annotate(n=Count("id"))}
    total = sum(counts.values())
    status_rows = [
        {
            "key": s.value,
            "label": s.label,
            "n": counts.get(s.value, 0),
            "pct": round(100 * counts.get(s.value, 0) / total) if total else 0,
        }
        for s in STATUS_ORDER
    ]
    processed = total - counts.get("new", 0) - counts.get("processing", 0)
    drafts = Draft.objects.filter(org=org)
    auto = drafts.filter(status=Draft.Status.AUTO_APPROVED).count()
    runs = AgentRun.objects.filter(org=org)
    avg = runs.filter(status=AgentRun.Status.SUCCEEDED, finished_at__isnull=False).aggregate(
        avg=Avg(ExpressionWrapper(F("finished_at") - F("started_at"), output_field=DurationField()))
    )["avg"]
    tokens = runs.aggregate(i=Sum("input_tokens"), o=Sum("output_tokens"))
    failed_24h = runs.filter(status=AgentRun.Status.FAILED, started_at__gte=now - timedelta(hours=24)).count()
    oldest = (
        tickets.filter(status=Ticket.Status.NEW)
        .order_by("created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    oldest_min = round((now - oldest).total_seconds() / 60) if oldest else None
    docs_not_ready = KnowledgeDoc.objects.filter(org=org).exclude(status=KnowledgeDoc.Status.READY).count()
    return {
        "total": total,
        "status_rows": status_rows,
        "awaiting": counts.get("awaiting_approval", 0),
        "auto_rate": round(100 * auto / processed) if processed else None,
        "auto_count": auto,
        "human_approved": drafts.filter(status=Draft.Status.APPROVED).count(),
        "rejected": drafts.filter(status=Draft.Status.REJECTED).count(),
        "avg_seconds": round(avg.total_seconds(), 1) if avg else None,
        "tokens_in": tokens["i"] or 0,
        "tokens_out": tokens["o"] or 0,
        "failed_24h": failed_24h,
        "failed_warn": failed_24h >= FAILED_WARN,
        "oldest_min": oldest_min,
        "queue_warn": oldest_min is not None and oldest_min > QUEUE_WARN_MINUTES,
        "docs_not_ready": docs_not_ready,
        "recent": tickets.order_by("-created_at")[:8],
    }
