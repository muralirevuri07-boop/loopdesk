from rest_framework import serializers

from .models import KnowledgeDoc


class KnowledgeDocSerializer(serializers.ModelSerializer):
    chunk_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = KnowledgeDoc
        fields = ["id", "title", "content", "status", "chunk_count", "created_at"]
        read_only_fields = ["status", "chunk_count", "created_at"]


class SearchSerializer(serializers.Serializer):
    query = serializers.CharField(max_length=2000)
    k = serializers.IntegerField(min_value=1, max_value=10, default=4)
