import pytest

from tests.factories import MembershipFactory, OrganizationFactory, TicketFactory

pytestmark = pytest.mark.django_db
URL = "/api/tickets/"


def test_user_sees_only_their_orgs_tickets(api):
    m = MembershipFactory(role="viewer")
    other = OrganizationFactory()
    mine = TicketFactory(org=m.org)
    TicketFactory(org=other)
    api.force_authenticate(m.user)
    res = api.get(URL, HTTP_X_ORG_SLUG=m.org.slug)
    assert res.status_code == 200
    assert [t["id"] for t in res.json()["results"]] == [mine.pk]


def test_cannot_use_another_orgs_slug(api):
    m = MembershipFactory(role="admin")
    other = OrganizationFactory()
    api.force_authenticate(m.user)
    assert api.get(URL, HTTP_X_ORG_SLUG=other.slug).status_code == 403


def test_cannot_retrieve_other_orgs_ticket(api):
    m = MembershipFactory(role="admin")
    foreign = TicketFactory(org=OrganizationFactory())
    api.force_authenticate(m.user)
    assert api.get(f"{URL}{foreign.pk}/", HTTP_X_ORG_SLUG=m.org.slug).status_code == 404


def test_missing_org_header_is_forbidden(api):
    m = MembershipFactory(role="admin")
    api.force_authenticate(m.user)
    assert api.get(URL).status_code == 403


def test_unauthenticated_is_401(api):
    assert api.get(URL).status_code == 401


@pytest.mark.parametrize(
    "role,can_create,can_delete",
    [("viewer", False, False), ("reviewer", True, False), ("admin", True, True)],
)
def test_role_matrix(api, django_capture_on_commit_callbacks, monkeypatch, role, can_create, can_delete):
    monkeypatch.setattr("tickets.views.process_ticket.delay", lambda *_: None)
    m = MembershipFactory(role=role)
    api.force_authenticate(m.user)
    payload = {"subject": "Help", "body": "Broken", "requester_email": "a@b.com"}
    with django_capture_on_commit_callbacks(execute=True):
        res = api.post(URL, payload, format="json", HTTP_X_ORG_SLUG=m.org.slug)
    assert (res.status_code == 201) is can_create
    ticket = TicketFactory(org=m.org)
    res = api.delete(f"{URL}{ticket.pk}/", HTTP_X_ORG_SLUG=m.org.slug)
    assert (res.status_code == 204) is can_delete
