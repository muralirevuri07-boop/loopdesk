"""Operational endpoint for the scheduled GitHub Action: one POST = sweep + health report."""

import hmac
import logging
from datetime import timedelta

import redis
from django.conf import settings
from django.db.models import Count
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from agents.models import AgentRun
from tickets.models import Ticket
from tickets.tasks import run_sweep

logger = logging.getLogger(__name__)
MAX_QUEUE_AGE = timedelta(minutes=15)
MAX_FAILED_RUNS_PER_HOUR = 5


def broker_ok() -> bool:
    try:
        return bool(redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=3).ping())
    except Exception:
        return False


@csrf_exempt
@require_POST
def loop_tick(request):
    token = settings.LOOP_TOKEN
    supplied = request.headers.get("X-Loop-Token", "")
    if not token or not hmac.compare_digest(supplied, token):
        return JsonResponse({"detail": "forbidden"}, status=403)

    if not broker_ok():
        body = {"ok": False, "problems": ["message broker unreachable"]}
        logger.error("loop tick failed", extra={"ctx": body})
        return JsonResponse(body)

    sweep = run_sweep()
    now = timezone.now()
    oldest = (
        Ticket.objects.filter(status=Ticket.Status.NEW)
        .order_by("created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    oldest_age = round((now - oldest).total_seconds()) if oldest else None
    failed = AgentRun.objects.filter(
        status=AgentRun.Status.FAILED, started_at__gte=now - timedelta(hours=1)
    ).count()

    problems = []
    if oldest_age is not None and oldest_age > MAX_QUEUE_AGE.total_seconds():
        problems.append(f"oldest unprocessed ticket is {oldest_age // 60} min old: is the worker consuming?")
    if failed >= MAX_FAILED_RUNS_PER_HOUR:
        problems.append(f"{failed} agent runs failed in the last hour")

    body = {
        "ok": not problems,
        "problems": problems,
        "sweep": sweep,
        "oldest_new_age_seconds": oldest_age,
        "failed_runs_last_hour": failed,
        "tickets": {r["status"]: r["n"] for r in Ticket.objects.values("status").annotate(n=Count("id"))},
    }
    logger.info("loop tick", extra={"ctx": body})
    return JsonResponse(body)
