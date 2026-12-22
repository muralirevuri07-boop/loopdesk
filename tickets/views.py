from django.db import transaction
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import ADMIN, EVERYONE, REVIEWER, SERVICE, OrgRolePermission
from agents.review import ReviewError, review
from agents.serializers import AgentRunSerializer, ApproveSerializer, DraftSerializer
from core.enqueue import safe_enqueue

from .models import Ticket
from .serializers import TicketSerializer
from .tasks import process_ticket


class TicketViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = TicketSerializer
    permission_classes = [OrgRolePermission]
    required_roles = {
        "list": EVERYONE,
        "retrieve": EVERYONE,
        "runs": EVERYONE,
        "drafts": EVERYONE,
        "create": {ADMIN, REVIEWER, SERVICE},
        "approve": {ADMIN, REVIEWER},
        "reject": {ADMIN, REVIEWER},
        "destroy": {ADMIN},
    }

    def get_queryset(self):
        return Ticket.objects.filter(org=self.request.org)  # tenant isolation lives here

    def perform_create(self, serializer):
        ticket = serializer.save(org=self.request.org)
        transaction.on_commit(lambda: safe_enqueue(process_ticket, ticket.pk))

    @action(detail=True, methods=["get"])
    def runs(self, request, pk=None):
        return Response(AgentRunSerializer(self.get_object().runs.all(), many=True).data)

    @action(detail=True, methods=["get"])
    def drafts(self, request, pk=None):
        return Response(DraftSerializer(self.get_object().drafts.all(), many=True).data)

    def _review(self, request, *, approve, edited_body=None):
        try:
            draft = review(self.get_object(), request.user, approve=approve, edited_body=edited_body)
        except ReviewError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(DraftSerializer(draft).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        body = ApproveSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._review(request, approve=True, edited_body=body.validated_data.get("reply"))

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        return self._review(request, approve=False)
