import threading
import urllib.request
from datetime import timedelta

import environ
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from agents.models import AgentRun
from core.dbconfig import database_config
from core.worker_entry import make_health_server
from tests.factories import TicketFactory
from tickets.models import Ticket

URL = "/internal/loop"


@pytest.fixture(autouse=True)
def loop_env(settings, monkeypatch):
    settings.LOOP_TOKEN = "s3cret-loop-token"
    monkeypatch.setattr("core.ops.broker_ok", lambda: True)
    monkeypatch.setattr("tickets.tasks.process_ticket.delay", lambda pk: None)


def tick(client, token="s3cret-loop-token"):
    return client.post(URL, HTTP_X_LOOP_TOKEN=token)


@pytest.mark.django_db
class TestLoopEndpoint:
    def test_rejects_missing_or_wrong_token(self, client):
        assert client.post(URL).status_code == 403
        assert tick(client, "nope").status_code == 403

    def test_disabled_when_no_token_configured(self, client, settings):
        settings.LOOP_TOKEN = ""
        assert tick(client, "").status_code == 403

    def test_get_not_allowed(self, client):
        assert client.get(URL, HTTP_X_LOOP_TOKEN="s3cret-loop-token").status_code == 405

    def test_healthy_system_reports_ok_and_counts(self, client):
        TicketFactory(status=Ticket.Status.RESOLVED)
        body = tick(client).json()
        assert body["ok"] is True and body["problems"] == []
        assert body["tickets"] == {"resolved": 1} and body["oldest_new_age_seconds"] is None

    def test_sweeps_and_flags_a_backed_up_queue(self, client):
        old = TicketFactory()
        Ticket.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(minutes=20))
        body = tick(client).json()
        assert body["sweep"]["requeued"] == 1
        assert body["ok"] is False and "worker consuming" in body["problems"][0]

    def test_flags_repeated_agent_failures(self, client):
        ticket = TicketFactory()
        for _ in range(5):
            AgentRun.objects.create(org=ticket.org, ticket=ticket, status=AgentRun.Status.FAILED)
        body = tick(client).json()
        assert body["ok"] is False and "5 agent runs failed" in body["problems"][0]

    def test_broker_down_reports_problem_without_sweeping(self, client, monkeypatch):
        monkeypatch.setattr("core.ops.broker_ok", lambda: False)
        old = TicketFactory()
        Ticket.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(minutes=20))
        body = tick(client).json()
        assert body == {"ok": False, "problems": ["message broker unreachable"]}


def test_broker_ok_false_when_unreachable(settings, monkeypatch):
    from core import ops

    monkeypatch.undo()  # use the real function against an unreachable port
    settings.CELERY_BROKER_URL = "redis://127.0.0.1:1/0"
    assert ops.broker_ok() is False


def test_database_config_uses_cloud_sql_socket(monkeypatch):
    monkeypatch.setenv("CLOUD_SQL_CONNECTION_NAME", "proj:asia-south1:db")
    monkeypatch.setenv("DB_PASSWORD", "pw")
    cfg = database_config(environ.Env())
    assert cfg["HOST"] == "/cloudsql/proj:asia-south1:db" and cfg["PASSWORD"] == "pw"
    assert (cfg["NAME"], cfg["USER"]) == ("loopdesk", "loopdesk")


def test_database_config_requires_password_for_cloud_sql(monkeypatch):
    monkeypatch.setenv("CLOUD_SQL_CONNECTION_NAME", "proj:r:db")
    monkeypatch.delenv("DB_PASSWORD", raising=False)
    with pytest.raises(ImproperlyConfigured):
        database_config(environ.Env())


def test_database_config_falls_back_to_database_url(monkeypatch):
    monkeypatch.delenv("CLOUD_SQL_CONNECTION_NAME", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@dbhost:5433/mydb")
    cfg = database_config(environ.Env())
    assert (cfg["HOST"], cfg["PORT"], cfg["NAME"]) == ("dbhost", 5433, "mydb")


def test_worker_health_listener_answers_200():
    server = make_health_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/", timeout=3) as resp:
            assert resp.status == 200 and resp.read() == b"ok"
    finally:
        server.shutdown()
        server.server_close()
