from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import APIKey, Membership
from agents.models import AgentRun, Draft
from dashboard import metrics
from knowledge.models import KnowledgeDoc
from tests.factories import MembershipFactory, OrganizationFactory, TicketFactory, UserFactory
from tests.helpers import PASSWORD_DOC, ingest
from tickets.models import Ticket

pytestmark = pytest.mark.django_db


def login(client, role="admin", org=None):
    kwargs = {"role": role, **({"org": org} if org else {})}
    membership = MembershipFactory(**kwargs)
    client.force_login(membership.user)
    return membership


def make_awaiting(org, body="Open Settings and click Forgot password.", confidence=0.6, doc=None):
    ticket = TicketFactory(
        org=org, status=Ticket.Status.AWAITING_APPROVAL, category="account", subject="Cannot sign in"
    )
    steps = [
        {
            "node": "triage",
            "duration_ms": 1.2,
            "input_tokens": 10,
            "output_tokens": 5,
            "summary": {"category": "account"},
        },
        {
            "node": "retrieve",
            "duration_ms": 8.5,
            "input_tokens": 0,
            "output_tokens": 0,
            "summary": {"found": 1, "usable": 1},
        },
    ]
    run = AgentRun.objects.create(
        org=org,
        ticket=ticket,
        status=AgentRun.Status.SUCCEEDED,
        steps=steps,
        input_tokens=10,
        output_tokens=5,
        finished_at=timezone.now(),
    )
    sources = [{"doc_id": doc.pk, "chunk_id": 1, "score": 0.63}] if doc else []
    draft = Draft.objects.create(
        org=org, ticket=ticket, run=run, body=body, confidence=confidence, sources=sources
    )
    return ticket, draft


# ---------- authentication ----------
def test_dashboard_requires_login(client):
    res = client.get("/app/")
    assert res.status_code == 302 and res["Location"].startswith("/app/login/?next=/app/")


def test_sign_in_with_email_then_sign_out(client):
    m = MembershipFactory(role="admin")
    m.user.set_password("pw-123456-x")
    m.user.save()
    bad = client.post("/app/login/", {"username": m.user.email, "password": "wrong"})
    assert bad.status_code == 200 and "not right" in bad.content.decode()
    ok = client.post("/app/login/", {"username": m.user.email.upper(), "password": "pw-123456-x"})
    assert ok.status_code == 302 and ok["Location"] == "/app/"
    assert client.get("/app/").status_code == 200
    assert client.post("/app/logout/").status_code == 302
    assert client.get("/app/").status_code == 302


def test_inactive_user_cannot_sign_in(client):
    m = MembershipFactory(role="admin")
    m.user.set_password("pw-123456-x")
    m.user.is_active = False
    m.user.save()
    assert (
        client.post("/app/login/", {"username": m.user.email, "password": "pw-123456-x"}).status_code == 200
    )
    assert client.get("/app/").status_code == 302


def test_user_without_an_organisation_gets_an_explanation(client):
    client.force_login(UserFactory())
    res = client.get("/app/")
    assert res.status_code == 403 and "No organisation yet" in res.content.decode()


def test_post_without_csrf_token_is_rejected():
    m = MembershipFactory(role="admin")
    ticket, _ = make_awaiting(m.org)
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(m.user)
    assert strict.post(f"/app/tickets/{ticket.pk}/approve/").status_code == 403
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.AWAITING_APPROVAL


# ---------- every page renders ----------
def test_all_pages_render_with_data(client):
    m = login(client, "admin")
    doc = ingest(m.org, "Passwords", PASSWORD_DOC)
    ticket, _ = make_awaiting(m.org, doc=doc)
    APIKey.issue(m.org, "ingest")
    for url in [
        "/app/",
        "/app/queue/",
        "/app/tickets/",
        f"/app/tickets/{ticket.pk}/",
        "/app/tickets/new/",
        "/app/knowledge/",
        "/app/knowledge/?q=reset+password",
        "/app/keys/",
        "/app/tickets/?status=resolved&q=x",
    ]:
        res = client.get(url)
        assert res.status_code == 200, url
    body = client.get(f"/app/tickets/{ticket.pk}/").content.decode()
    assert "Find knowledge" in body and "Passwords" in body and "Approve and resolve" in body


def test_empty_organisation_pages_render(client):
    login(client, "admin")
    for url in ["/app/", "/app/queue/", "/app/tickets/", "/app/knowledge/", "/app/keys/"]:
        assert client.get(url).status_code == 200, url
    assert "Getting started" in client.get("/app/").content.decode()


# ---------- tenant isolation ----------
def test_other_organisations_data_is_invisible_and_untouchable(client):
    m = login(client, "admin")
    foreign_org = OrganizationFactory()
    foreign, _ = make_awaiting(foreign_org)
    own = TicketFactory(org=m.org, subject="Mine only")
    assert client.get(f"/app/tickets/{foreign.pk}/").status_code == 404
    assert client.post(f"/app/tickets/{foreign.pk}/approve/").status_code == 404
    assert client.post(f"/app/tickets/{foreign.pk}/delete/").status_code == 404
    listing = client.get("/app/tickets/").content.decode()
    assert own.subject in listing and foreign.subject not in listing
    foreign.refresh_from_db()
    assert foreign.status == Ticket.Status.AWAITING_APPROVAL
    assert metrics.overview(m.org)["total"] == 1


# ---------- roles ----------
@pytest.mark.parametrize("path", ["/app/keys/", "/app/tickets/new/"])
def test_viewer_is_blocked_from_privileged_pages(client, path):
    login(client, "viewer")
    assert client.get(path).status_code == 403


def test_viewer_cannot_approve_but_can_read(client):
    m = login(client, "viewer")
    ticket, _ = make_awaiting(m.org)
    assert client.post(f"/app/tickets/{ticket.pk}/approve/").status_code == 403
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.AWAITING_APPROVAL
    body = client.get(f"/app/tickets/{ticket.pk}/").content.decode()
    assert "Approve and resolve" not in body  # no buttons for read-only users


def test_reviewer_cannot_delete_or_manage_keys_but_admin_can(client):
    m = login(client, "reviewer")
    doc = ingest(m.org, "Passwords", PASSWORD_DOC)
    ticket = TicketFactory(org=m.org)
    assert client.post(f"/app/knowledge/{doc.pk}/delete/").status_code == 403
    assert client.post(f"/app/tickets/{ticket.pk}/delete/").status_code == 403
    assert client.get("/app/keys/").status_code == 403
    admin = Client()
    admin.force_login(MembershipFactory(role="admin", org=m.org).user)
    assert admin.post(f"/app/knowledge/{doc.pk}/delete/").status_code == 302
    assert admin.post(f"/app/tickets/{ticket.pk}/delete/").status_code == 302
    assert (
        not KnowledgeDoc.objects.filter(pk=doc.pk).exists()
        and not Ticket.objects.filter(pk=ticket.pk).exists()
    )


def test_actions_must_be_posts(client):
    m = login(client, "admin")
    ticket, _ = make_awaiting(m.org)
    assert client.get(f"/app/tickets/{ticket.pk}/approve/").status_code == 405
    assert client.get(f"/app/tickets/{ticket.pk}/delete/").status_code == 405


# ---------- approving and rejecting ----------
def test_reviewer_approves_with_an_edit(client):
    m = login(client, "reviewer")
    ticket, draft = make_awaiting(m.org)
    res = client.post(
        f"/app/tickets/{ticket.pk}/approve/", {"reply": "Edited reply for the customer."}, follow=True
    )
    ticket.refresh_from_db()
    draft.refresh_from_db()
    assert ticket.status == Ticket.Status.RESOLVED
    assert draft.status == Draft.Status.APPROVED and draft.body == "Edited reply for the customer."
    assert draft.reviewed_by == m.user and draft.reviewed_at is not None
    assert "Reply approved" in res.content.decode()


def test_reject_sends_the_ticket_to_a_human(client):
    m = login(client, "admin")
    ticket, draft = make_awaiting(m.org)
    client.post(f"/app/tickets/{ticket.pk}/reject/")
    ticket.refresh_from_db()
    draft.refresh_from_db()
    assert ticket.status == Ticket.Status.ESCALATED and draft.status == Draft.Status.REJECTED


def test_second_approval_is_a_friendly_error_not_a_crash(client):
    m = login(client, "reviewer")
    ticket, _ = make_awaiting(m.org)
    client.post(f"/app/tickets/{ticket.pk}/approve/")
    res = client.post(f"/app/tickets/{ticket.pk}/approve/", follow=True)
    assert res.status_code == 200 and "not awaiting approval" in res.content.decode()
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.RESOLVED


def test_next_parameter_cannot_redirect_off_site(client):
    m = login(client, "reviewer")
    t1, _ = make_awaiting(m.org)
    t2, _ = make_awaiting(m.org)
    ok = client.post(f"/app/tickets/{t1.pk}/approve/", {"next": "/app/queue/"})
    assert ok["Location"] == "/app/queue/"
    evil = client.post(f"/app/tickets/{t2.pk}/approve/", {"next": "https://evil.example/"})
    assert evil["Location"] == f"/app/tickets/{t2.pk}/"
    protocol_relative = client.post(f"/app/tickets/{t2.pk}/approve/", {"next": "//evil.example/"})
    assert protocol_relative["Location"] == f"/app/tickets/{t2.pk}/"


def test_queue_lists_only_pending_drafts_of_this_organisation(client):
    m = login(client, "reviewer")
    mine, _ = make_awaiting(m.org)
    other, _ = make_awaiting(OrganizationFactory())
    resolved, _ = make_awaiting(m.org)
    Ticket.objects.filter(pk=resolved.pk).update(status=Ticket.Status.RESOLVED)
    body = client.get("/app/queue/").content.decode()
    assert body.count("Cannot sign in") == 1  # only `mine`
    assert f"/app/tickets/{mine.pk}/" in body and f"/app/tickets/{other.pk}/" not in body


# ---------- creating things ----------
def test_new_ticket_is_created_and_queued(client, monkeypatch, django_capture_on_commit_callbacks):
    queued = []
    monkeypatch.setattr("dashboard.views.safe_enqueue", lambda task, pk: queued.append(pk))
    m = login(client, "reviewer")
    with django_capture_on_commit_callbacks(execute=True):
        res = client.post(
            "/app/tickets/new/", {"subject": "Help", "body": "It broke", "requester_email": "a@b.com"}
        )
    ticket = Ticket.objects.get(org=m.org)
    assert res["Location"] == f"/app/tickets/{ticket.pk}/" and queued == [ticket.pk]
    assert ticket.status == Ticket.Status.NEW


def test_new_ticket_validation(client):
    m = login(client, "reviewer")
    res = client.post("/app/tickets/new/", {"subject": "", "body": "x", "requester_email": "not-an-email"})
    assert res.status_code == 200 and not Ticket.objects.filter(org=m.org).exists()


def test_add_document_is_queued_for_embedding(client, monkeypatch, django_capture_on_commit_callbacks):
    queued = []
    monkeypatch.setattr("dashboard.views.safe_enqueue", lambda task, pk: queued.append(pk))
    m = login(client, "reviewer")
    with django_capture_on_commit_callbacks(execute=True):
        client.post("/app/knowledge/add/", {"title": "Refunds", "content": "Refunds take five days."})
    doc = KnowledgeDoc.objects.get(org=m.org)
    assert queued == [doc.pk] and doc.status == KnowledgeDoc.Status.PENDING
    res = client.post("/app/knowledge/add/", {"title": "", "content": ""}, follow=True)
    assert (
        "give the document a title" in res.content.decode()
        and KnowledgeDoc.objects.filter(org=m.org).count() == 1
    )


def test_retrieval_playground_only_searches_own_organisation(client):
    m = login(client, "viewer")
    ingest(m.org, "Passwords", PASSWORD_DOC)
    ingest(OrganizationFactory(), "Other tenant secret", PASSWORD_DOC)
    body = client.get("/app/knowledge/?q=reset+my+password").content.decode()
    assert "Passwords" in body and "Other tenant secret" not in body
    empty_org = Client()
    login(empty_org, "viewer")
    assert "No documents are searchable yet" in empty_org.get("/app/knowledge/?q=anything").content.decode()


# ---------- API keys ----------
def test_api_key_is_shown_once_stored_hashed_and_revocable(client):
    m = login(client, "admin")
    res = client.post("/app/keys/", {"name": "crm"})
    body = res.content.decode()
    raw = body.split('<div class="secret">')[1].split("</div>")[0]
    key = APIKey.objects.get(org=m.org, name="crm")
    assert raw.startswith(f"ld_{key.prefix}_") and raw not in key.key_hash and key.created_by == m.user
    assert raw not in client.get("/app/keys/").content.decode()  # never shown again
    api = APIClient()
    assert api.get("/api/tickets/", HTTP_AUTHORIZATION=f"Api-Key {raw}").status_code == 200
    client.post(f"/app/keys/{key.pk}/revoke/")
    assert api.get("/api/tickets/", HTTP_AUTHORIZATION=f"Api-Key {raw}").status_code == 401


def test_cannot_revoke_another_organisations_key(client):
    login(client, "admin")
    key, _ = APIKey.issue(OrganizationFactory(), "theirs")
    assert client.post(f"/app/keys/{key.pk}/revoke/").status_code == 404
    key.refresh_from_db()
    assert key.revoked_at is None


# ---------- organisation switching ----------
def test_switching_organisation_changes_what_is_visible(client):
    first = login(client, "admin")
    second_org = OrganizationFactory(name="Second Org")
    Membership.objects.create(user=first.user, org=second_org, role="viewer")
    TicketFactory(org=first.org, subject="First org ticket")
    TicketFactory(org=second_org, subject="Second org ticket")
    names = sorted([first.org.name, second_org.name])
    # the dashboard starts on the first organisation alphabetically
    start = client.get("/app/tickets/").content.decode()
    assert ("First org ticket" in start) == (names[0] == first.org.name)
    client.post("/app/switch/", {"slug": second_org.slug})
    after = client.get("/app/tickets/").content.decode()
    assert "Second org ticket" in after and "First org ticket" not in after
    assert (
        client.get("/app/keys/").status_code == 403
    )  # viewer in the second org: role follows the organisation


def test_cannot_switch_into_an_organisation_you_do_not_belong_to(client):
    m = login(client, "admin")
    stranger = OrganizationFactory()
    TicketFactory(org=stranger, subject="Not yours")
    res = client.post("/app/switch/", {"slug": stranger.slug}, follow=True)
    assert "not a member" in res.content.decode()
    assert "Not yours" not in client.get("/app/tickets/").content.decode()
    assert m.org.name in client.get("/app/").content.decode()


# ---------- list behaviour ----------
def test_ticket_list_filters_search_and_paginates(client):
    m = login(client, "viewer")
    for i in range(20):
        TicketFactory(
            org=m.org,
            subject=f"Ticket number {i}",
            status=Ticket.Status.RESOLVED if i % 2 else Ticket.Status.NEW,
        )
    TicketFactory(org=m.org, subject="Invoice question", requester_email="finance@example.com")
    assert "Page 1 of 2" in client.get("/app/tickets/").content.decode()
    page2 = client.get("/app/tickets/?page=2").content.decode()
    assert "Page 2 of 2" in page2 and "Newer" in page2
    resolved = client.get("/app/tickets/?status=resolved").content.decode()
    assert "Ticket number 1<" not in resolved or "badge-new" not in resolved
    assert resolved.count("badge-resolved") >= 10 and "badge-new" not in resolved.split("<tbody>")[1]
    found = client.get("/app/tickets/?q=finance@example").content.decode()
    assert "Invoice question" in found and "Ticket number 3" not in found
    assert (
        client.get("/app/tickets/?status=bogus").status_code == 200
    )  # unknown filter is ignored, not an error


# ---------- metrics ----------
def test_overview_metrics():
    org = OrganizationFactory()
    t_auto = TicketFactory(org=org, status=Ticket.Status.RESOLVED)
    t_human = TicketFactory(org=org, status=Ticket.Status.RESOLVED)
    t_wait = TicketFactory(org=org, status=Ticket.Status.AWAITING_APPROVAL)
    TicketFactory(org=org, status=Ticket.Status.ESCALATED)
    stuck = TicketFactory(org=org, status=Ticket.Status.NEW)
    Ticket.objects.filter(pk=stuck.pk).update(created_at=timezone.now() - timedelta(minutes=30))
    Draft.objects.create(org=org, ticket=t_auto, body="a", confidence=0.9, status=Draft.Status.AUTO_APPROVED)
    Draft.objects.create(org=org, ticket=t_human, body="b", confidence=0.5, status=Draft.Status.APPROVED)
    Draft.objects.create(org=org, ticket=t_wait, body="c", confidence=0.5, status=Draft.Status.PENDING)
    start = timezone.now() - timedelta(seconds=10)
    ok = AgentRun.objects.create(
        org=org, ticket=t_auto, status=AgentRun.Status.SUCCEEDED, input_tokens=100, output_tokens=50
    )
    AgentRun.objects.filter(pk=ok.pk).update(started_at=start, finished_at=start + timedelta(seconds=4))
    AgentRun.objects.create(
        org=org, ticket=t_wait, status=AgentRun.Status.FAILED, input_tokens=5, output_tokens=5
    )
    KnowledgeDoc.objects.create(org=org, title="pending", content="c")
    data = metrics.overview(org)
    assert data["total"] == 5 and data["awaiting"] == 1
    assert data["auto_rate"] == 25 and data["auto_count"] == 1  # 1 auto of 4 processed tickets
    assert (data["human_approved"], data["rejected"]) == (1, 0)
    assert data["avg_seconds"] == 4.0 and (data["tokens_in"], data["tokens_out"]) == (105, 55)
    assert data["failed_24h"] == 1 and not data["failed_warn"]
    assert data["oldest_min"] in (30, 31) and data["queue_warn"] and data["docs_not_ready"] == 1
    assert {r["key"]: r["n"] for r in data["status_rows"]}["resolved"] == 2


def test_overview_metrics_for_an_empty_organisation():
    data = metrics.overview(OrganizationFactory())
    assert data["total"] == 0 and data["auto_rate"] is None and data["avg_seconds"] is None
    assert data["oldest_min"] is None and not data["queue_warn"]


# ---------- root ----------
def test_browsers_are_sent_to_the_dashboard_and_api_clients_get_json(client):
    assert client.get("/", HTTP_ACCEPT="text/html,application/xhtml+xml").status_code == 302
    body = client.get("/").json()
    assert body["dashboard"] == "/app/" and body["name"] == "LoopDesk"


# ---------- sample data ----------
def test_seed_demo_fills_an_organisation_once_and_only_that_one():
    from io import StringIO

    from django.core.management import CommandError, call_command

    org, other = OrganizationFactory(slug="demo-org"), OrganizationFactory()
    out = StringIO()
    call_command("seed_demo", org=org.slug, stdout=out)
    assert KnowledgeDoc.objects.filter(org=org, status=KnowledgeDoc.Status.READY).count() == 7
    statuses = set(Ticket.objects.filter(org=org).values_list("status", flat=True))
    assert Ticket.objects.filter(org=org).count() == 20
    assert {"resolved", "awaiting_approval", "escalated"} <= statuses  # a realistic mix for every screen
    assert not statuses & {"new", "processing"}
    assert Ticket.objects.filter(org=other).count() == 0
    call_command("seed_demo", org=org.slug, stdout=out)  # second run adds nothing
    assert Ticket.objects.filter(org=org).count() == 20 and "Added 0 tickets" in out.getvalue()
    with pytest.raises(CommandError):
        call_command("seed_demo", org="does-not-exist", stdout=out)
