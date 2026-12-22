from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from accounts.models import Membership

RANK = {Membership.Role.VIEWER: 1, Membership.Role.REVIEWER: 2, Membership.Role.ADMIN: 3}


def current_membership(request):
    """The user's active organisation membership (session choice, else the first one)."""
    memberships = list(
        Membership.objects.filter(user=request.user).select_related("org").order_by("org__name")
    )
    if not memberships:
        return None, []
    wanted = request.session.get("org_slug")
    current = next((m for m in memberships if m.org.slug == wanted), memberships[0])
    return current, memberships


def dashboard_view(min_role=Membership.Role.VIEWER):
    """Login + organisation context + minimum-role check, enforced on the server for every view."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(request, *args, **kwargs):
            current, memberships = current_membership(request)
            if current is None:
                return render(request, "dashboard/no_org.html", status=403)
            if RANK[current.role] < RANK[min_role]:
                return render(
                    request,
                    "dashboard/forbidden.html",
                    {"needed": min_role, "role": current.role},
                    status=403,
                )
            request.membership, request.org, request.role = current, current.org, current.role
            request.memberships = memberships
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
