from django.db import transaction
from django.db.models import Count
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import ADMIN, EVERYONE, REVIEWER, SERVICE, OrgRolePermission
from core.enqueue import safe_enqueue

from . import retrieval
from .models import KnowledgeDoc
from .serializers import KnowledgeDocSerializer, SearchSerializer
from .tasks import embed_document


class KnowledgeDocViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = KnowledgeDocSerializer
    permission_classes = [OrgRolePermission]
    required_roles = {
        "list": EVERYONE,
        "retrieve": EVERYONE,
        "search": EVERYONE,
        "create": {ADMIN, REVIEWER, SERVICE},
        "destroy": {ADMIN},
    }

    def get_queryset(self):
        return (
            KnowledgeDoc.objects.filter(org=self.request.org)
            .annotate(chunk_count=Count("chunks"))
            .order_by("-created_at", "-id")
        )

    def perform_create(self, serializer):
        doc = serializer.save(org=self.request.org)
        transaction.on_commit(lambda: safe_enqueue(embed_document, doc.pk))

    @action(detail=False, methods=["post"])
    def search(self, request):
        data = SearchSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        results = retrieval.search(request.org.pk, data.validated_data["query"], data.validated_data["k"])
        return Response({"results": results})
