from rest_framework.permissions import BasePermission

from .models import APIKey, Membership

SERVICE = "service"
ADMIN = Membership.Role.ADMIN.value
REVIEWER = Membership.Role.REVIEWER.value
VIEWER = Membership.Role.VIEWER.value
EVERYONE = {ADMIN, REVIEWER, VIEWER, SERVICE}


def resolve_org(request) -> bool:
    """Attach request.org / request.role from an API key or X-Org-Slug membership."""
    if isinstance(request.auth, APIKey):
        request.org, request.role = request.auth.org, SERVICE
        return True
    user = request.user
    if not (user and user.is_authenticated):
        return False
    slug = request.headers.get("X-Org-Slug")
    if not slug:
        return False
    membership = Membership.objects.select_related("org").filter(user=user, org__slug=slug).first()
    if membership is None:
        return False
    request.org, request.role = membership.org, membership.role
    return True


class OrgRolePermission(BasePermission):
    """Views declare `required_roles = {action: {roles}}`; unlisted actions are denied."""

    message = "Valid credentials and org membership with a sufficient role are required."

    def has_permission(self, request, view):
        if not resolve_org(request):
            return False
        allowed = getattr(view, "required_roles", {}).get(view.action, set())
        return request.role in allowed
