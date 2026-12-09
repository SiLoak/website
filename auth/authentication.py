from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from auth.models import AuthToken


class BearerTokenAuthentication(BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword.lower().encode():
            return None

        if len(parts) != 2:
            raise AuthenticationFailed("Authentication required.")

        try:
            key = parts[1].decode()
        except UnicodeError:
            raise AuthenticationFailed("Authentication required.")

        return self.authenticate_credentials(key)

    def authenticate_credentials(self, key):
        token = AuthToken.objects.select_related("user").filter(key=key).first()
        if token is None or not token.user.is_active:
            raise AuthenticationFailed("Authentication required.")
        return token.user, token

    def authenticate_header(self, request):
        return self.keyword
