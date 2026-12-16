import pytest
from django.utils import timezone

from accounts.models import APIKey
from tests.factories import OrganizationFactory, TicketFactory

pytestmark = pytest.mark.django_db
URL = "/api/tickets/"
PAYLOAD = {"subject": "Help", "body": "Broken", "requester_email": "a@b.com"}


@pytest.fixture(autouse=True)
def no_celery(monkeypatch):
    monkeypatch.setattr("tickets.views.process_ticket.delay", lambda *_: None)


def test_issue_stores_hash_not_raw_key():
    org = OrganizationFactory()
    key, raw = APIKey.issue(org, "ingest")
    assert raw.startswith(f"ld_{key.prefix}_")
    assert raw not in key.key_hash and len(key.key_hash) == 64


def test_key_creates_ticket_in_its_own_org(api, django_capture_on_commit_callbacks):
    org = OrganizationFactory()
    _, raw = APIKey.issue(org, "ingest")
    with django_capture_on_commit_callbacks(execute=True):
        res = api.post(URL, PAYLOAD, format="json", HTTP_AUTHORIZATION=f"Api-Key {raw}")
    assert res.status_code == 201
    assert org.tickets.count() == 1
    assert APIKey.objects.get(org=org).last_used_at is not None


def test_key_is_scoped_to_its_org(api):
    org = OrganizationFactory()
    TicketFactory(org=org)
    TicketFactory(org=OrganizationFactory())
    _, raw = APIKey.issue(org, "ingest")
    res = api.get(URL, HTTP_AUTHORIZATION=f"Api-Key {raw}")
    assert res.json()["count"] == 1


def test_key_cannot_delete(api):
    org = OrganizationFactory()
    ticket = TicketFactory(org=org)
    _, raw = APIKey.issue(org, "ingest")
    res = api.delete(f"{URL}{ticket.pk}/", HTTP_AUTHORIZATION=f"Api-Key {raw}")
    assert res.status_code == 403


def test_revoked_key_rejected(api):
    key, raw = APIKey.issue(OrganizationFactory(), "ingest")
    key.revoked_at = timezone.now()
    key.save()
    assert api.get(URL, HTTP_AUTHORIZATION=f"Api-Key {raw}").status_code == 401


@pytest.mark.parametrize("bad", ["Api-Key garbage", "Api-Key ld_deadbeef_wrong"])
def test_malformed_or_unknown_key_rejected(api, bad):
    assert api.get(URL, HTTP_AUTHORIZATION=bad).status_code == 401


def test_wrong_secret_with_valid_prefix_rejected(api):
    key, _ = APIKey.issue(OrganizationFactory(), "ingest")
    res = api.get(URL, HTTP_AUTHORIZATION=f"Api-Key ld_{key.prefix}_forged")
    assert res.status_code == 401
