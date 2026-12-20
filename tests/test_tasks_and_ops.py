from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from accounts.models import APIKey, Membership
from tests.factories import MembershipFactory, TicketFactory
from tickets.models import Ticket
from tickets.tasks import process_ticket, sweep_stuck_tickets

pytestmark = pytest.mark.django_db


def age(ticket, minutes):
    Ticket.objects.filter(pk=ticket.pk).update(
        created_at=timezone.now() - timedelta(minutes=minutes),
        updated_at=timezone.now() - timedelta(minutes=minutes),
    )


def test_create_enqueues_after_commit(api, django_capture_on_commit_callbacks, monkeypatch):
    calls = []
    monkeypatch.setattr("tickets.views.process_ticket.delay", lambda pk: calls.append(pk))
    m = MembershipFactory(role="reviewer")
    api.force_authenticate(m.user)
    with django_capture_on_commit_callbacks(execute=True):
        res = api.post(
            "/api/tickets/",
            {"subject": "x", "body": "y", "requester_email": "a@b.com"},
            format="json",
            HTTP_X_ORG_SLUG=m.org.slug,
        )
    assert calls == [res.json()["id"]]


def test_task_runs_the_agent_pipeline():
    ticket = TicketFactory()  # org has no knowledge base -> escalated
    process_ticket(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ESCALATED


def test_sweeper_requeues_only_old_new_tickets(monkeypatch):
    queued = []
    monkeypatch.setattr("tickets.tasks.process_ticket.delay", lambda pk: queued.append(pk))
    old = TicketFactory()
    age(old, 10)
    TicketFactory()  # fresh: left alone
    done = TicketFactory(status=Ticket.Status.RESOLVED)
    age(done, 60)
    assert sweep_stuck_tickets() == 1
    assert queued == [old.pk]


def test_sweeper_recovers_tickets_abandoned_mid_processing(monkeypatch):
    queued = []
    monkeypatch.setattr("tickets.tasks.process_ticket.delay", lambda pk: queued.append(pk))
    stuck = TicketFactory(status=Ticket.Status.PROCESSING)
    age(stuck, 30)  # worker died 30 minutes ago
    busy = TicketFactory(status=Ticket.Status.PROCESSING)  # genuinely in flight
    assert sweep_stuck_tickets() == 1
    stuck.refresh_from_db()
    busy.refresh_from_db()
    assert queued == [stuck.pk] and stuck.status == Ticket.Status.NEW
    assert busy.status == Ticket.Status.PROCESSING


def test_bootstrap_org_creates_admin_and_key():
    out = StringIO()
    call_command(
        "bootstrap_org", name="Acme", slug="acme",
        admin_email="boss@acme.com", password="s3cret-pass", stdout=out,
    )  # fmt: skip
    assert "API key (shown once): ld_" in out.getvalue()
    assert Membership.objects.get(org__slug="acme").role == "admin"
    assert APIKey.objects.filter(org__slug="acme").count() == 1


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_bootstrap_superuser_flag_grants_admin_access_and_resets_password():
    args = dict(name="Acme", slug="acme", admin_email="boss@acme.com")
    call_command("bootstrap_org", password="first-pass-123", stdout=StringIO(), **args)
    user = Membership.objects.get(org__slug="acme").user
    assert not user.is_staff and not user.is_superuser  # default: API-only user
    call_command("bootstrap_org", password="second-pass-456", superuser=True, stdout=StringIO(), **args)
    user.refresh_from_db()
    assert user.is_staff and user.is_superuser and user.check_password("second-pass-456")


def test_root_describes_the_service(client):
    body = client.get("/").json()
    assert body["name"] == "LoopDesk" and body["health"] == "/health"
