from rest_framework import serializers

from .models import AgentRun, Draft


class DraftSerializer(serializers.ModelSerializer):
    class Meta:
        model = Draft
        fields = ["id", "body", "confidence", "sources", "status", "reviewed_at", "created_at"]


class AgentRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentRun
        fields = [
            "id", "status", "steps", "error", "input_tokens", "output_tokens",
            "started_at", "finished_at",
        ]  # fmt: skip


class ApproveSerializer(serializers.Serializer):
    reply = serializers.CharField(required=False, allow_blank=False)
