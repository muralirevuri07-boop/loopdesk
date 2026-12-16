from rest_framework import serializers

from .models import Ticket


class TicketSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ticket
        fields = [
            "id", "subject", "body", "requester_email",
            "status", "category", "priority", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = ["status", "category", "priority", "created_at", "updated_at"]
