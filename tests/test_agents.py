import pytest

from agents.models import AgentRun, Draft
from agents.service import process
from tests.factories import MembershipFactory, OrganizationFactory, TicketFactory
from tests.helpers import BILLING_DOC, PASSWORD_DOC, StubLLM, ingest
from tickets.models import Ticket

pytestmark = pytest.mark.django_db


@pytest.fixture
def org_with_kb():
    org = OrganizationFactory()
    ingest(org, "Passwords", PASSWORD_DOC)
    ingest(org, "Billing", BILLING_DOC)
    return org


def make_ticket(org, subject="Forgot my password", body="I cannot sign in, need a reset link"):
    return TicketFactory(org=org, subject=subject, body=body)


def use_llm(monkeypatch, llm):
    monkeypatch.setattr("agents.service.get_llm", lambda: llm)


def test_full_pipeline_with_default_fake_providers(org_with_kb):
    ticket = make_ticket(org_with_kb)
    run = process(ticket.pk)
    ticket.refresh_from_db()
    assert run.status == AgentRun.Status.SUCCEEDED
    assert [s["node"] for s in run.steps][:3] == ["triage", "retrieve", "draft"]
    assert ticket.category == "account"
    assert ticket.status in {Ticket.Status.RESOLVED, Ticket.Status.AWAITING_APPROVAL}
    draft = ticket.drafts.get()
    assert "reset" in draft.body.lower() and draft.sources[0]["score"] >= 0.15


def test_high_confidence_auto_resolves(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM(confidence=0.95))
    ticket = make_ticket(org_with_kb)
    process(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.RESOLVED
    assert ticket.drafts.get().status == Draft.Status.AUTO_APPROVED


def test_low_confidence_goes_to_approval_queue(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM(confidence=0.5))
    ticket = make_ticket(org_with_kb)
    process(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.AWAITING_APPROVAL
    assert ticket.drafts.get().status == Draft.Status.PENDING


def test_high_priority_never_auto_resolves(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM(priority="high", confidence=0.99))
    ticket = make_ticket(org_with_kb)
    process(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.AWAITING_APPROVAL


def test_legal_is_escalated_without_retrieval_or_draft(org_with_kb, monkeypatch):
    llm = StubLLM(category="legal")
    use_llm(monkeypatch, llm)
    ticket = make_ticket(org_with_kb, "GDPR request", "I want my data deleted")
    run = process(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ESCALATED
    assert [s["node"] for s in run.steps] == ["triage", "escalate"]
    assert llm.calls == ["triage"] and not ticket.drafts.exists()


def test_no_relevant_knowledge_escalates():
    org = OrganizationFactory()  # empty knowledge base
    ticket = make_ticket(org)
    run = process(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ESCALATED
    assert run.steps[-1]["summary"]["reason"] == "no relevant knowledge found"


def test_other_orgs_knowledge_is_invisible(org_with_kb):
    ticket = make_ticket(OrganizationFactory())
    process(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ESCALATED


def test_trace_records_tokens_and_timing(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM())
    ticket = make_ticket(org_with_kb)
    run = process(ticket.pk)
    assert (run.input_tokens, run.output_tokens) == (20, 10)  # two LLM calls x (10, 5)
    assert all(s["duration_ms"] >= 0 for s in run.steps)


def test_empty_model_reply_escalates(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM(reply="  "))
    ticket = make_ticket(org_with_kb)
    process(ticket.pk)
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ESCALATED and not ticket.drafts.exists()


def test_failure_releases_ticket_and_records_error(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM(fail="draft"))
    ticket = make_ticket(org_with_kb)
    with pytest.raises(RuntimeError):
        process(ticket.pk)
    ticket.refresh_from_db()
    run = ticket.runs.get()
    assert ticket.status == Ticket.Status.NEW  # released for retry / sweeper
    assert run.status == AgentRun.Status.FAILED and "draft exploded" in run.error


def test_claim_prevents_double_processing(org_with_kb):
    ticket = make_ticket(org_with_kb)
    assert process(ticket.pk) is not None
    assert process(ticket.pk) is None
    assert ticket.runs.count() == 1


def test_invalid_model_labels_fall_back_safely(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM(category="wizardry", priority="cosmic"))
    ticket = make_ticket(org_with_kb)
    process(ticket.pk)
    ticket.refresh_from_db()
    assert (ticket.category, ticket.priority) == ("general", "medium")


# ---- approval API ----
URL = "/api/tickets/"


@pytest.fixture
def awaiting(org_with_kb, monkeypatch):
    use_llm(monkeypatch, StubLLM(confidence=0.4, reply="Original reply"))
    ticket = make_ticket(org_with_kb)
    process(ticket.pk)
    return ticket


def call(api, ticket, role, verb, data=None):
    m = MembershipFactory(role=role, org=ticket.org)
    api.force_authenticate(m.user)
    return api.post(f"{URL}{ticket.pk}/{verb}/", data or {}, format="json", HTTP_X_ORG_SLUG=ticket.org.slug)


def test_reviewer_can_approve_with_edit(api, awaiting):
    res = call(api, awaiting, "reviewer", "approve", {"reply": "Edited reply"})
    awaiting.refresh_from_db()
    assert res.status_code == 200 and res.json()["body"] == "Edited reply"
    assert awaiting.status == Ticket.Status.RESOLVED
    draft = awaiting.drafts.get()
    assert draft.status == Draft.Status.APPROVED and draft.reviewed_by is not None


def test_reject_escalates(api, awaiting):
    assert call(api, awaiting, "admin", "reject").status_code == 200
    awaiting.refresh_from_db()
    assert awaiting.status == Ticket.Status.ESCALATED
    assert awaiting.drafts.get().status == Draft.Status.REJECTED


def test_viewer_cannot_review(api, awaiting):
    assert call(api, awaiting, "viewer", "approve").status_code == 403
    awaiting.refresh_from_db()
    assert awaiting.status == Ticket.Status.AWAITING_APPROVAL


def test_cannot_review_twice(api, awaiting):
    assert call(api, awaiting, "reviewer", "approve").status_code == 200
    assert call(api, awaiting, "reviewer", "approve").status_code == 409


def test_runs_and_drafts_endpoints(api, awaiting):
    m = MembershipFactory(role="viewer", org=awaiting.org)
    api.force_authenticate(m.user)
    runs = api.get(f"{URL}{awaiting.pk}/runs/", HTTP_X_ORG_SLUG=awaiting.org.slug).json()
    drafts = api.get(f"{URL}{awaiting.pk}/drafts/", HTTP_X_ORG_SLUG=awaiting.org.slug).json()
    assert runs[0]["steps"][0]["node"] == "triage" and drafts[0]["body"] == "Original reply"
