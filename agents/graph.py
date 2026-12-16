"""The ticket-resolution agent graph (LangGraph).

START -> triage -> (legal? escalate) -> retrieve -> (nothing relevant? escalate) -> draft -> decide -> END
Every node appends a trace step (name, duration, tokens, summary) so runs are inspectable.
"""

import json
import operator
import time
from typing import Annotated, TypedDict

from django.conf import settings
from langgraph.graph import END, START, StateGraph

from core.llm import parse_json
from knowledge import retrieval

CATEGORIES = {"billing", "account", "technical", "legal", "general"}
PRIORITIES = {"low", "medium", "high"}
ALWAYS_ESCALATE = {"legal"}

TRIAGE_SYSTEM = (
    "You triage customer support tickets. Reply with ONLY a JSON object: "
    '{"category": one of billing|account|technical|legal|general, '
    '"priority": one of low|medium|high, "confidence": number 0-1}.'
)
DRAFT_SYSTEM = (
    "You write customer support replies using ONLY the provided knowledge passages. "
    "If the passages do not answer the question, say so and give a low confidence. "
    'Reply with ONLY a JSON object: {"reply": string, "confidence": number 0-1}.'
)


class TicketState(TypedDict, total=False):
    ticket: dict
    org_id: int
    category: str
    priority: str
    passages: list[dict]
    reply: str
    confidence: float
    decision: str  # auto_resolve | needs_approval | escalate
    reason: str
    steps: Annotated[list, operator.add]


def _clamp(value, default=0.0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def build_graph(llm, embedder):
    def step(name, started, summary, result=None):
        return {
            "node": name,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            "input_tokens": getattr(result, "input_tokens", 0),
            "output_tokens": getattr(result, "output_tokens", 0),
            "summary": summary,
        }

    def triage(state: TicketState):
        t0 = time.perf_counter()
        result = llm.complete(task="triage", system=TRIAGE_SYSTEM, user=json.dumps(state["ticket"]))
        data = parse_json(result.text)
        category = data.get("category") if data.get("category") in CATEGORIES else "general"
        priority = data.get("priority") if data.get("priority") in PRIORITIES else "medium"
        return {
            "category": category,
            "priority": priority,
            "steps": [step("triage", t0, {"category": category, "priority": priority}, result)],
        }

    def retrieve(state: TicketState):
        t0 = time.perf_counter()
        query = f"{state['ticket']['subject']}\n{state['ticket']['body']}"
        found = retrieval.search(state["org_id"], query, k=4, embedder=embedder)
        usable = [p for p in found if p["score"] >= settings.MIN_RETRIEVAL_SCORE]
        summary = {
            "found": len(found),
            "usable": len(usable),
            "top_score": found[0]["score"] if found else None,
        }
        return {"passages": usable, "steps": [step("retrieve", t0, summary)]}

    def draft(state: TicketState):
        t0 = time.perf_counter()
        payload = {"ticket": state["ticket"], "passages": state["passages"]}
        # The fake provider reads subject/body at top level for triage only; draft uses passages.
        result = llm.complete(
            task="draft",
            system=DRAFT_SYSTEM,
            user=json.dumps({**payload, "passages": state["passages"]}),
        )
        data = parse_json(result.text)
        reply = str(data.get("reply", "")).strip()
        confidence = _clamp(data.get("confidence"))
        return {
            "reply": reply,
            "confidence": confidence,
            "steps": [step("draft", t0, {"confidence": confidence, "chars": len(reply)}, result)],
        }

    def decide(state: TicketState):
        t0 = time.perf_counter()
        if not state.get("reply"):
            decision, reason = "escalate", "model returned an empty reply"
        elif state["confidence"] >= settings.AUTO_RESOLVE_THRESHOLD and state["priority"] != "high":
            decision, reason = "auto_resolve", "high confidence, non-high priority"
        else:
            decision, reason = "needs_approval", "below auto-resolve bar or high priority"
        return {"decision": decision, "reason": reason, "steps": [step("decide", t0, {"decision": decision})]}

    def escalate(state: TicketState):
        t0 = time.perf_counter()
        if state.get("category") in ALWAYS_ESCALATE:
            reason = f"category '{state['category']}' always goes to a human"
        else:
            reason = "no relevant knowledge found"
        return {"decision": "escalate", "reason": reason, "steps": [step("escalate", t0, {"reason": reason})]}

    graph = StateGraph(TicketState)
    graph.add_node("triage", triage)
    graph.add_node("retrieve", retrieve)
    graph.add_node("draft", draft)
    graph.add_node("decide", decide)
    graph.add_node("escalate", escalate)
    graph.add_edge(START, "triage")
    graph.add_conditional_edges(
        "triage", lambda s: "escalate" if s["category"] in ALWAYS_ESCALATE else "retrieve",
        {"escalate": "escalate", "retrieve": "retrieve"},
    )  # fmt: skip
    graph.add_conditional_edges(
        "retrieve", lambda s: "draft" if s["passages"] else "escalate",
        {"draft": "draft", "escalate": "escalate"},
    )  # fmt: skip
    graph.add_edge("draft", "decide")
    graph.add_edge("decide", END)
    graph.add_edge("escalate", END)
    return graph.compile()
