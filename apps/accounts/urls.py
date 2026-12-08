from django.urls import include, path

urlpatterns = [
    path("auth/", include("djoser.urls")),        # inscription, activation, reset password, /users/me/
    path("auth/", include("djoser.urls.jwt")),    # /jwt/create/, /jwt/refresh/, /jwt/verify/
    path("auth/", include("djoser.social.urls")),  # /o/<provider>/ : Google OAuth2 (GET + POST)
]
