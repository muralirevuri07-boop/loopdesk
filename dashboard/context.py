from tickets.models import Ticket


def shell(request):
    """Variables the page shell (sidebar) needs on every dashboard page."""
    org = getattr(request, "org", None)
    if org is None:
        return {}
    return {
        "current_org": org,
        "role": request.role,
        "memberships": request.memberships,
        "pending_count": Ticket.objects.filter(org=org, status=Ticket.Status.AWAITING_APPROVAL).count(),
    }
