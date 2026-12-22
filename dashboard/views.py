from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import APIKey, Membership
from agents.models import Draft
from agents.review import ReviewError, review
from core.enqueue import safe_enqueue
from knowledge import retrieval
from knowledge.models import KnowledgeDoc
from knowledge.tasks import embed_document
from tickets.models import Ticket
from tickets.tasks import process_ticket

from . import metrics
from .access import dashboard_view
from .forms import ApiKeyForm, KnowledgeDocForm, TicketForm

REVIEWER = Membership.Role.REVIEWER
ADMIN = Membership.Role.ADMIN
PAGE_SIZE = 15


def _safe_next(request, default):
    nxt = request.POST.get("next") or ""
    return nxt if nxt.startswith("/app/") and not nxt.startswith("//") else default


@dashboard_view()
def overview(request):
    return render(request, "dashboard/overview.html", {"nav": "overview", **metrics.overview(request.org)})


@dashboard_view()
def queue(request):
    pending = (
        Draft.objects.filter(
            org=request.org, status=Draft.Status.PENDING, ticket__status=Ticket.Status.AWAITING_APPROVAL
        )
        .select_related("ticket")
        .order_by("created_at")
    )
    return render(request, "dashboard/queue.html", {"nav": "queue", "pending": pending})


@dashboard_view()
def ticket_list(request):
    status = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()
    qs = Ticket.objects.filter(org=request.org)
    if status in Ticket.Status.values:
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(subject__icontains=q) | Q(body__icontains=q) | Q(requester_email__icontains=q))
    page = Paginator(qs.order_by("-created_at", "-id"), PAGE_SIZE).get_page(request.GET.get("page"))
    keep = "&".join(f"{k}={v}" for k, v in (("status", status), ("q", q)) if v)
    return render(
        request,
        "dashboard/tickets.html",
        {
            "nav": "tickets",
            "page": page,
            "status": status,
            "q": q,
            "statuses": Ticket.Status.choices,
            "keep": keep,
        },
    )


STEP_LABELS = {
    "triage": "Triage",
    "retrieve": "Find knowledge",
    "draft": "Write reply",
    "decide": "Decide",
    "escalate": "Escalate to a person",
}


def _prepare_steps(run):
    if run is None:
        return []
    out = []
    for step in run.steps:
        out.append(
            {
                "node": step.get("node", "?"),
                "label": STEP_LABELS.get(step.get("node"), step.get("node", "?")),
                "duration_ms": step.get("duration_ms", 0),
                "tokens_in": step.get("input_tokens", 0),
                "tokens_out": step.get("output_tokens", 0),
                "summary": list((step.get("summary") or {}).items()),
            }
        )
    return out


@dashboard_view()
def ticket_detail(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk, org=request.org)
    draft = ticket.drafts.first()
    runs = list(ticket.runs.all())
    latest = runs[0] if runs else None
    sources = []
    if draft:
        ids = {s.get("doc_id") for s in draft.sources}
        titles = dict(KnowledgeDoc.objects.filter(org=request.org, pk__in=ids).values_list("pk", "title"))
        sources = [
            {
                "title": titles.get(s.get("doc_id"), "(deleted document)"),
                "score": s.get("score", 0),
                "pct": int(max(0.0, min(1.0, s.get("score", 0))) * 100),
            }
            for s in draft.sources
        ]
    can_review = (
        ticket.status == Ticket.Status.AWAITING_APPROVAL
        and draft is not None
        and draft.status == Draft.Status.PENDING
        and request.role in (REVIEWER, ADMIN)
    )
    return render(
        request,
        "dashboard/ticket_detail.html",
        {
            "nav": "tickets",
            "ticket": ticket,
            "draft": draft,
            "draft_pct": int(draft.confidence * 100) if draft else 0,
            "sources": sources,
            "runs": runs,
            "latest_run": latest,
            "steps": _prepare_steps(latest),
            "can_review": can_review,
        },
    )


def _review(request, pk, approve):
    ticket = get_object_or_404(Ticket, pk=pk, org=request.org)
    try:
        review(ticket, request.user, approve=approve, edited_body=request.POST.get("reply"))
    except ReviewError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            "Reply approved and ticket resolved."
            if approve
            else "Draft rejected; the ticket needs a human reply.",
        )
    return redirect(_safe_next(request, f"/app/tickets/{ticket.pk}/"))


@require_POST
@dashboard_view(REVIEWER)
def ticket_approve(request, pk):
    return _review(request, pk, True)


@require_POST
@dashboard_view(REVIEWER)
def ticket_reject(request, pk):
    return _review(request, pk, False)


@require_POST
@dashboard_view(ADMIN)
def ticket_delete(request, pk):
    get_object_or_404(Ticket, pk=pk, org=request.org).delete()
    messages.success(request, "Ticket deleted.")
    return redirect("dashboard:tickets")


@dashboard_view(REVIEWER)
def ticket_new(request):
    form = TicketForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ticket = Ticket.objects.create(org=request.org, **form.cleaned_data)
        transaction.on_commit(lambda: safe_enqueue(process_ticket, ticket.pk))
        messages.success(request, "Ticket created. The agents will pick it up in a moment.")
        return redirect("dashboard:ticket", pk=ticket.pk)
    return render(request, "dashboard/ticket_new.html", {"nav": "tickets", "form": form})


@dashboard_view()
def knowledge(request):
    docs = (
        KnowledgeDoc.objects.filter(org=request.org)
        .annotate(chunk_count=Count("chunks"))
        .order_by("-created_at", "-id")
    )
    q = request.GET.get("q", "").strip()
    results = retrieval.search(request.org.pk, q, k=5) if q else None
    for r in results or []:
        r["pct"] = int(max(0.0, min(1.0, r["score"])) * 100)
    return render(
        request,
        "dashboard/knowledge.html",
        {"nav": "knowledge", "docs": docs, "q": q, "results": results, "form": KnowledgeDocForm()},
    )


@require_POST
@dashboard_view(REVIEWER)
def knowledge_add(request):
    form = KnowledgeDocForm(request.POST)
    if form.is_valid():
        doc = KnowledgeDoc.objects.create(org=request.org, **form.cleaned_data)
        transaction.on_commit(lambda: safe_enqueue(embed_document, doc.pk))
        messages.success(
            request, "Document added. It becomes searchable once it has been embedded (a few seconds)."
        )
    else:
        messages.error(request, "Please give the document a title and some content.")
    return redirect("dashboard:knowledge")


@require_POST
@dashboard_view(ADMIN)
def knowledge_delete(request, pk):
    get_object_or_404(KnowledgeDoc, pk=pk, org=request.org).delete()
    messages.success(request, "Document deleted.")
    return redirect("dashboard:knowledge")


@dashboard_view(ADMIN)
def api_keys(request):
    new_key = None
    if request.method == "POST":
        form = ApiKeyForm(request.POST)
        if form.is_valid():
            _, new_key = APIKey.issue(request.org, form.cleaned_data["name"], created_by=request.user)
    keys = APIKey.objects.filter(org=request.org).order_by("-created_at")
    return render(
        request,
        "dashboard/keys.html",
        {"nav": "keys", "keys": keys, "new_key": new_key, "form": ApiKeyForm()},
    )


@require_POST
@dashboard_view(ADMIN)
def api_key_revoke(request, pk):
    key = get_object_or_404(APIKey, pk=pk, org=request.org)
    if key.revoked_at is None:
        key.revoked_at = timezone.now()
        key.save(update_fields=["revoked_at"])
        messages.success(request, f"Key {key.prefix} revoked.")
    return redirect("dashboard:keys")


@require_POST
@dashboard_view()
def switch_org(request):
    slug = request.POST.get("slug", "")
    if any(m.org.slug == slug for m in request.memberships):
        request.session["org_slug"] = slug
    else:
        messages.error(request, "You are not a member of that organisation.")
    return redirect(_safe_next(request, "/app/"))
