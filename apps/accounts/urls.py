from django.contrib import admin
from django.urls import include, path, re_path

from .views import GoogleAuthView

urlpatterns = [
    path("auth/", include("djoser.urls")),        # inscription, activation, reset password, /users/me/
    path("auth/", include("djoser.urls.jwt")),    # /jwt/create/, /jwt/refresh/, /jwt/verify/
    re_path(
        r"^auth/o/google-oauth2/$",
        GoogleAuthView.as_view(),
        name="google-auth",
    ),                                            # échange code Google → tokens JWT
]
