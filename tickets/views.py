from django.db import transaction
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import ADMIN, EVERYONE, REVIEWER, SERVICE, OrgRolePermission
from agents.models import Draft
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

    def _review(self, request, new_draft_status, new_ticket_status, edited_body=None):
        with transaction.atomic():
            ticket = Ticket.objects.select_for_update().get(pk=self.get_object().pk)
            draft = ticket.drafts.filter(status=Draft.Status.PENDING).first()
            if ticket.status != Ticket.Status.AWAITING_APPROVAL or draft is None:
                return Response(
                    {"detail": "Ticket is not awaiting approval."}, status=status.HTTP_409_CONFLICT
                )
            if edited_body:
                draft.body = edited_body
            draft.status, draft.reviewed_by, draft.reviewed_at = (
                new_draft_status,
                request.user,
                timezone.now(),
            )
            draft.save()
            ticket.status = new_ticket_status
            ticket.save(update_fields=["status", "updated_at"])
        return Response(DraftSerializer(draft).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        body = ApproveSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._review(
            request, Draft.Status.APPROVED, Ticket.Status.RESOLVED, body.validated_data.get("reply")
        )

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        return self._review(request, Draft.Status.REJECTED, Ticket.Status.ESCALATED)
