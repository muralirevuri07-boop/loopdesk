"""Offline-capable eval harness for the agent pipeline.

Measures, against a labelled dataset, with whichever providers are configured:
  triage accuracy    - did triage pick the expected category?
  retrieval hit@1/3  - is the doc that answers the ticket ranked first / in the top 3?
  escalation recall  - tickets a human should handle (legal / unanswerable): were they escalated?
  escalation precision - of the tickets the agents escalated, how many really needed a human?
"""

import json
import uuid
from pathlib import Path

from accounts.models import Organization
from core.embeddings import get_embedder
from core.llm import get_llm
from knowledge import retrieval
from knowledge.models import KnowledgeDoc
from knowledge.tasks import embed_document

from .graph import build_graph

DATASET = Path(__file__).resolve().parent.parent / "evals" / "dataset.json"


def load_dataset(path=DATASET) -> dict:
    return json.loads(Path(path).read_text())


def _ratio(num: int, den: int) -> float:
    return round(num / den, 3) if den else 1.0


def run_eval(dataset: dict | None = None, llm=None) -> dict:
    dataset = dataset or load_dataset()
    llm = llm or get_llm()
    embedder = get_embedder()
    org = Organization.objects.create(name="eval", slug=f"eval-{uuid.uuid4().hex[:8]}")
    try:
        for doc in dataset["docs"]:
            created = KnowledgeDoc.objects.create(org=org, title=doc["title"], content=doc["content"])
            embed_document(created.pk)
        graph = build_graph(llm, embedder)

        failures, triage_ok = [], 0
        hit1 = hit3 = answerable = 0
        esc_expected = esc_expected_caught = esc_predicted = esc_predicted_right = 0
        in_tokens = out_tokens = errors = 0

        for t in dataset["tickets"]:
            ticket = {"subject": t["subject"], "body": t["body"], "requester_email": "eval@example.com"}
            try:
                result = graph.invoke({"ticket": ticket, "org_id": org.pk, "steps": []})
            except Exception as exc:  # a real model can time out or return junk: record it, keep going
                errors += 1
                failures.append(
                    {"ticket": t["subject"], "kind": "error", "expected": "a result", "got": repr(exc)[:200]}
                )
                result = {"category": "(error)", "decision": "(error)", "reason": None, "steps": []}
            in_tokens += sum(s["input_tokens"] for s in result["steps"])
            out_tokens += sum(s["output_tokens"] for s in result["steps"])

            if result["category"] == t["category"]:
                triage_ok += 1
            else:
                failures.append(
                    {
                        "ticket": t["subject"],
                        "kind": "triage",
                        "expected": t["category"],
                        "got": result["category"],
                    }
                )

            if t.get("answer_doc"):
                answerable += 1
                top = retrieval.search(org.pk, f"{t['subject']}\n{t['body']}", k=3, embedder=embedder)
                titles = [r["title"] for r in top]
                if titles[:1] == [t["answer_doc"]]:
                    hit1 += 1
                if t["answer_doc"] in titles:
                    hit3 += 1
                else:
                    failures.append(
                        {
                            "ticket": t["subject"],
                            "kind": "retrieval",
                            "expected": t["answer_doc"],
                            "got": titles,
                        }
                    )

            escalated = result["decision"] == "escalate"
            if t.get("expect_escalate"):
                esc_expected += 1
                esc_expected_caught += escalated
                if not escalated:
                    failures.append(
                        {
                            "ticket": t["subject"],
                            "kind": "missed_escalation",
                            "expected": "escalate",
                            "got": result["decision"],
                        }
                    )
            if escalated:
                esc_predicted += 1
                esc_predicted_right += bool(t.get("expect_escalate"))
                if not t.get("expect_escalate"):
                    failures.append(
                        {
                            "ticket": t["subject"],
                            "kind": "wrongful_escalation",
                            "expected": result["decision"],
                            "got": result.get("reason"),
                        }
                    )

        n = len(dataset["tickets"])
        return {
            "providers": {"llm": llm.name, "embeddings": embedder.name},
            "tickets": n,
            "metrics": {
                "triage_accuracy": _ratio(triage_ok, n),
                "retrieval_hit_at_1": _ratio(hit1, answerable),
                "retrieval_hit_at_3": _ratio(hit3, answerable),
                "escalation_recall": _ratio(esc_expected_caught, esc_expected),
                "escalation_precision": _ratio(esc_predicted_right, esc_predicted),
            },
            "tokens": {"input": in_tokens, "output": out_tokens},
            "errors": errors,
            "failures": failures,
        }
    finally:
        org.delete()  # cascades to docs and chunks
