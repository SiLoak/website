from django.contrib import admin
from .models import AuthToken, GoogleIdentity

admin.site.register(GoogleIdentity)
admin.site.register(AuthToken)
