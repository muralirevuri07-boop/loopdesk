import hmac

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from .models import APIKey, hash_key


class APIKeyUser:
    """Minimal user stand-in so DRF treats an API key request as authenticated."""

    is_authenticated = True
    is_anonymous = False
    is_active = True
    pk = None

    def __init__(self, api_key):
        self.api_key = api_key

    def __str__(self):
        return f"apikey:{self.api_key.prefix}"


class APIKeyAuthentication(BaseAuthentication):
    keyword = "Api-Key"

    def authenticate(self, request):
        header = get_authorization_header(request).decode()
        if not header.startswith(f"{self.keyword} "):
            return None
        raw = header[len(self.keyword) + 1 :].strip()
        parts = raw.split("_", 2)
        if len(parts) != 3 or parts[0] != "ld":
            raise AuthenticationFailed("Malformed API key.")
        try:
            key = APIKey.objects.select_related("org").get(prefix=parts[1], revoked_at__isnull=True)
        except APIKey.DoesNotExist:
            raise AuthenticationFailed("Invalid API key.") from None
        if not hmac.compare_digest(key.key_hash, hash_key(raw)):
            raise AuthenticationFailed("Invalid API key.")
        APIKey.objects.filter(pk=key.pk).update(last_used_at=timezone.now())
        return APIKeyUser(key), key

    def authenticate_header(self, request):
        return self.keyword
