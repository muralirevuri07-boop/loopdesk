import json
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from accounts.models import Organization
from agents.evals import load_dataset, run_eval
from core.embeddings import HashEmbedder, _stem
from tests.helpers import BILLING_DOC, PASSWORD_DOC, StubLLM

pytestmark = pytest.mark.django_db

TINY = {
    "docs": [{"title": "Passwords", "content": PASSWORD_DOC}],
    "tickets": [
        {
            "subject": "Forgot password",
            "body": "reset my password",
            "category": "account",
            "answer_doc": "Passwords",
        },
        {"subject": "Lawsuit", "body": "attorney", "category": "legal", "expect_escalate": True},
    ],
}


def test_regression_gate_on_bundled_dataset():
    """Baseline for the offline providers (fake LLM + hash embeddings). A change that makes agents
    measurably worse fails CI here. Real providers should beat these numbers, never fall below."""
    m = run_eval()["metrics"]
    assert m["triage_accuracy"] >= 0.85
    assert m["retrieval_hit_at_1"] >= 0.85
    assert m["retrieval_hit_at_3"] >= 0.95
    assert m["escalation_recall"] >= 0.95
    assert m["escalation_precision"] >= 0.80


def test_metrics_are_computed_correctly_on_a_tiny_dataset():
    report = run_eval(TINY, llm=StubLLM(category="account", confidence=0.95))
    m = report["metrics"]
    assert m["triage_accuracy"] == 0.5  # stub calls the lawsuit 'account'
    assert (m["retrieval_hit_at_1"], m["retrieval_hit_at_3"]) == (1.0, 1.0)
    assert (m["escalation_recall"], m["escalation_precision"]) == (1.0, 1.0)
    assert report["tokens"] == {"input": 30, "output": 15}  # 3 LLM calls: 2 triage + 1 draft
    assert [f["kind"] for f in report["failures"]] == ["triage"]


def test_eval_flags_wrongful_escalation_when_nothing_relevant_is_found():
    bad = {
        "docs": [{"title": "Passwords", "content": PASSWORD_DOC}],
        "tickets": [
            {"subject": "Zebra", "body": "quantum gravity", "category": "general", "answer_doc": "Passwords"}
        ],
    }
    kinds = {f["kind"] for f in run_eval(bad, llm=StubLLM(category="general"))["failures"]}
    assert kinds == {"wrongful_escalation"}  # ranking is fine (1 doc), but the score is below the bar


def test_hit_at_1_and_hit_at_3_differ_when_the_right_doc_is_ranked_second():
    wrong_label = {
        "docs": [
            {"title": "Passwords", "content": PASSWORD_DOC},
            {"title": "Billing", "content": BILLING_DOC},
        ],
        "tickets": [
            {
                "subject": "Refund",
                "body": "refunds payment method",
                "category": "general",
                "answer_doc": "Passwords",
            }
        ],
    }
    m = run_eval(wrong_label, llm=StubLLM(category="general"))["metrics"]
    assert (m["retrieval_hit_at_1"], m["retrieval_hit_at_3"]) == (0.0, 1.0)


def test_eval_org_is_cleaned_up():
    before = Organization.objects.count()
    run_eval(TINY, llm=StubLLM())
    assert Organization.objects.count() == before


def test_command_prints_report_and_writes_json(tmp_path):
    out, path = StringIO(), tmp_path / "report.json"
    call_command("run_evals", "--llm", "fake", "--embeddings", "hash", "--json", str(path), stdout=out)
    assert "triage_accuracy" in out.getvalue() and "Misses:" in out.getvalue()
    assert "failed calls           0" in out.getvalue()
    assert json.loads(path.read_text())["providers"] == {"llm": "fake", "embeddings": "hash"}


def test_command_fails_when_a_gate_is_missed():
    with pytest.raises(CommandError, match="triage_accuracy"):
        call_command("run_evals", "--min-triage", "1.01", stdout=StringIO())
    call_command("run_evals", "--min-triage", "0.5", stdout=StringIO())  # passes


def test_dataset_is_well_formed():
    data = load_dataset()
    titles = {d["title"] for d in data["docs"]}
    for t in data["tickets"]:
        assert bool(t.get("answer_doc")) != bool(t.get("expect_escalate"))
        assert not t.get("answer_doc") or t["answer_doc"] in titles


@pytest.mark.parametrize(
    "word,stem",
    [
        ("refunds", "refund"),
        ("invoices", "invoice"),
        ("policies", "policy"),
        ("passes", "pass"),
        ("boxes", "box"),
        ("class", "class"),
        ("api", "api"),
    ],
)
def test_stemmer(word, stem):
    assert _stem(word) == stem


def test_hash_embedder_matches_plural_forms():
    emb = HashEmbedder()
    a, b = emb.embed(["download the invoice", "Invoices can be downloaded"])
    assert sum(x * y for x, y in zip(a, b, strict=True)) > 0.3


def test_failed_model_calls_are_recorded_not_fatal():
    """A real model can time out or return junk. The eval must report that, not crash."""
    report = run_eval(TINY, llm=StubLLM(fail="triage"))
    assert report["errors"] == 2
    assert {f["kind"] for f in report["failures"]} >= {"error", "triage", "missed_escalation"}
    m = report["metrics"]
    assert m["triage_accuracy"] == 0.0 and m["escalation_recall"] == 0.0
    assert m["retrieval_hit_at_1"] == 1.0  # retrieval does not depend on the LLM
