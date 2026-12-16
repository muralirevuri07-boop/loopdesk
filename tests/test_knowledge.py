import pytest

from accounts.models import APIKey
from knowledge import retrieval
from knowledge.models import Chunk, KnowledgeDoc
from knowledge.tasks import embed_document
from tests.factories import MembershipFactory, OrganizationFactory
from tests.helpers import BILLING_DOC, PASSWORD_DOC, ingest

pytestmark = pytest.mark.django_db
URL = "/api/knowledge/"


def test_embed_document_creates_chunks_and_marks_ready():
    doc = ingest(OrganizationFactory(), "Passwords", PASSWORD_DOC)
    assert doc.status == KnowledgeDoc.Status.READY
    assert doc.chunks.count() == 1


def test_embed_is_idempotent_replaces_chunks():
    doc = ingest(OrganizationFactory(), "Passwords", PASSWORD_DOC)
    embed_document(doc.pk)
    assert Chunk.objects.filter(doc=doc).count() == 1


def test_embed_failure_marks_doc_failed(monkeypatch):
    org = OrganizationFactory()
    doc = KnowledgeDoc.objects.create(org=org, title="t", content="some text")
    monkeypatch.setattr("knowledge.tasks.get_embedder", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        embed_document(doc.pk)
    doc.refresh_from_db()
    assert doc.status == KnowledgeDoc.Status.FAILED


def test_search_ranks_relevant_doc_first():
    org = OrganizationFactory()
    ingest(org, "Passwords", PASSWORD_DOC)
    ingest(org, "Billing", BILLING_DOC)
    hits = retrieval.search(org.pk, "I forgot my password and need a reset link")
    assert hits[0]["title"] == "Passwords"
    assert hits[0]["score"] > hits[1]["score"]


def test_search_never_crosses_tenants():
    a, b = OrganizationFactory(), OrganizationFactory()
    ingest(a, "A secret", PASSWORD_DOC)
    assert retrieval.search(b.pk, "reset password") == []


def test_api_create_enqueues_embedding_and_lists(api, django_capture_on_commit_callbacks, monkeypatch):
    queued = []
    monkeypatch.setattr("knowledge.views.embed_document.delay", lambda pk: queued.append(pk))
    org = OrganizationFactory()
    _, raw = APIKey.issue(org, "ingest")
    with django_capture_on_commit_callbacks(execute=True):
        res = api.post(
            URL, {"title": "Pw", "content": PASSWORD_DOC}, format="json", HTTP_AUTHORIZATION=f"Api-Key {raw}"
        )
    assert res.status_code == 201 and queued == [res.json()["id"]]
    embed_document(queued[0])
    listing = api.get(URL, HTTP_AUTHORIZATION=f"Api-Key {raw}").json()["results"]
    assert listing[0]["status"] == "ready" and listing[0]["chunk_count"] == 1


def test_api_search_endpoint_and_validation(api):
    m = MembershipFactory(role="viewer")
    ingest(m.org, "Passwords", PASSWORD_DOC)
    api.force_authenticate(m.user)
    ok = api.post(
        f"{URL}search/", {"query": "reset password", "k": 2}, format="json", HTTP_X_ORG_SLUG=m.org.slug
    )
    assert ok.status_code == 200 and ok.json()["results"][0]["title"] == "Passwords"
    bad = api.post(f"{URL}search/", {"query": "x", "k": 99}, format="json", HTTP_X_ORG_SLUG=m.org.slug)
    assert bad.status_code == 400


@pytest.mark.parametrize("role,expected", [("viewer", 403), ("reviewer", 403), ("admin", 204)])
def test_delete_doc_roles(api, role, expected):
    m = MembershipFactory(role=role)
    doc = KnowledgeDoc.objects.create(org=m.org, title="t", content="c")
    api.force_authenticate(m.user)
    assert api.delete(f"{URL}{doc.pk}/", HTTP_X_ORG_SLUG=m.org.slug).status_code == expected
