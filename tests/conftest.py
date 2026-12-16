import pytest
from rest_framework.test import APIClient

from tests.factories import MembershipFactory


@pytest.fixture(autouse=True)
def offline_providers(settings):
    """Tests never touch the network, whatever the developer's .env says."""
    settings.LLM_PROVIDER = "fake"
    settings.EMBEDDING_PROVIDER = "hash"
    settings.AUTO_RESOLVE_THRESHOLD = 0.85
    settings.MIN_RETRIEVAL_SCORE = 0.15


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def make_member():
    def _make(role, org=None):
        kwargs = {"role": role}
        if org is not None:
            kwargs["org"] = org
        return MembershipFactory(**kwargs)

    return _make
