import json

from core.llm import LLMResult
from knowledge.models import KnowledgeDoc
from knowledge.tasks import embed_document


def ingest(org, title, content):
    doc = KnowledgeDoc.objects.create(org=org, title=title, content=content)
    embed_document(doc.pk)
    doc.refresh_from_db()
    return doc


class StubLLM:
    """Scripted LLM: returns fixed triage/draft answers so decision logic is tested exactly."""

    name = "stub"

    def __init__(
        self, category="account", priority="medium", confidence=0.95, reply="Try resetting it.", fail=None
    ):
        self.answers = {
            "triage": {"category": category, "priority": priority, "confidence": 0.9},
            "draft": {"reply": reply, "confidence": confidence},
        }
        self.fail = fail
        self.calls = []

    def complete(self, *, task, system, user):
        self.calls.append(task)
        if self.fail == task:
            raise RuntimeError(f"{task} exploded")
        return LLMResult(json.dumps(self.answers[task]), input_tokens=10, output_tokens=5)


PASSWORD_DOC = (
    "To reset your password open Settings, choose Security and click Forgot password. "
    "We email a reset link that expires after one hour."
)
BILLING_DOC = (
    "Refunds are issued to the original payment method within five business days. "
    "Invoices can be downloaded from the Billing page."
)
