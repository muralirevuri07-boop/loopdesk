import logging
from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import APIKey
from core.enqueue import safe_enqueue
from knowledge.models import KnowledgeDoc
from tests.factories import OrganizationFactory, TicketFactory
from tickets.models import Ticket
from tickets.tasks import run_sweep

pytestmark = pytest.mark.django_db


def broker_down(*args, **kwargs):
    raise ConnectionError("Error 111 connecting to the broker")


def test_safe_enqueue_returns_true_and_false_and_logs(caplog):
    class Task:
        name = "demo.task"

        def __init__(self, fail):
            self.fail = fail

        def delay(self, *args):
            if self.fail:
                raise ConnectionError("down")

    assert safe_enqueue(Task(False), 1) is True
    with caplog.at_level(logging.ERROR):
        assert safe_enqueue(Task(True), 1) is False
    assert "enqueue failed" in caplog.text


def test_ticket_api_stays_up_when_the_broker_is_down(api, django_capture_on_commit_callbacks, monkeypatch):
    monkeypatch.setattr("tickets.views.process_ticket.delay", broker_down)
    org = OrganizationFactory()
    _, raw = APIKey.issue(org, "ingest")
    with django_capture_on_commit_callbacks(execute=True):
        res = api.post(
            "/api/tickets/",
            {"subject": "x", "body": "y", "requester_email": "a@b.com"},
            format="json",
            HTTP_AUTHORIZATION=f"Api-Key {raw}",
        )
    assert res.status_code == 201  # was a 500 before
    assert Ticket.objects.get(pk=res.json()["id"]).status == Ticket.Status.NEW  # sweeper will pick it up


def test_knowledge_api_stays_up_when_the_broker_is_down(api, django_capture_on_commit_callbacks, monkeypatch):
    monkeypatch.setattr("knowledge.views.embed_document.delay", broker_down)
    org = OrganizationFactory()
    _, raw = APIKey.issue(org, "ingest")
    with django_capture_on_commit_callbacks(execute=True):
        res = api.post(
            "/api/knowledge/",
            {"title": "t", "content": "c"},
            format="json",
            HTTP_AUTHORIZATION=f"Api-Key {raw}",
        )
    assert res.status_code == 201
    assert KnowledgeDoc.objects.get(pk=res.json()["id"]).status == KnowledgeDoc.Status.PENDING


def test_sweeper_recovers_stale_pending_docs_only(monkeypatch):
    embedded, queued = [], []
    monkeypatch.setattr("tickets.tasks.embed_document.delay", lambda pk: embedded.append(pk))
    monkeypatch.setattr("tickets.tasks.process_ticket.delay", lambda pk: queued.append(pk))
    org = OrganizationFactory()
    old = timezone.now() - timedelta(minutes=10)
    stale = KnowledgeDoc.objects.create(org=org, title="stale", content="c")
    fresh = KnowledgeDoc.objects.create(org=org, title="fresh", content="c")
    ready = KnowledgeDoc.objects.create(org=org, title="ready", content="c", status=KnowledgeDoc.Status.READY)
    failed = KnowledgeDoc.objects.create(
        org=org, title="failed", content="c", status=KnowledgeDoc.Status.FAILED
    )
    KnowledgeDoc.objects.filter(pk__in=[stale.pk, ready.pk, failed.pk]).update(created_at=old)
    result = run_sweep()
    assert embedded == [stale.pk] and result["docs_requeued"] == 1 and fresh.pk not in embedded
    assert queued == []


def test_sweep_counts_only_successful_enqueues(monkeypatch):
    monkeypatch.setattr("tickets.tasks.process_ticket.delay", broker_down)
    ticket = TicketFactory()
    Ticket.objects.filter(pk=ticket.pk).update(created_at=timezone.now() - timedelta(minutes=10))
    assert run_sweep()["requeued"] == 0  # failed enqueue is logged, not counted, and does not raise


def test_health_endpoints(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/healthz").json() == {"status": "ok"}
