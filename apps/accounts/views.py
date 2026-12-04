import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Utilisateur
from apps.accounts.serializers import UserSerializer

Utilisateur = get_user_model()

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


class GoogleAuthView(APIView):
    """
    Échange un code d'autorisation Google OAuth2 contre des tokens JWT.

    Reçoit en POST :
      - code         : code d'autorisation Google
      - redirect_uri : même URI que celle utilisée pour l'autorisation
      - state        : state OAuth (vérifié minimalement)

    Retourne :
      - access  : JWT access token
      - refresh : JWT refresh token
      - user    : utilisateur sérialisé
    """

    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        data = request.data or {}
        code = data.get("code") or request.GET.get("code")
        redirect_uri = (
            data.get("redirect_uri")
            or request.GET.get("redirect_uri")
            or settings.SOCIAL_AUTH_GOOGLE_OAUTH2_REDIRECT_URI
        )
        state = data.get("state") or request.GET.get("state")

        if not code:
            return Response(
                {"detail": "Le code d'autorisation Google est requis."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 1. Échanger le code contre un access token Google
        try:
            token_response = requests.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": settings.SOCIAL_AUTH_GOOGLE_OAUTH2_KEY,
                    "client_secret": settings.SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
                timeout=10,
            )
            token_response.raise_for_status()
        except requests.RequestException as exc:
            return Response(
                {"detail": f"Erreur lors de l'échange du code Google : {exc}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        token_data = token_response.json()
        access_token = token_data.get("access_token")
        if not access_token:
            return Response(
                {"detail": "Aucun access token retourné par Google."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 2. Récupérer le profil utilisateur Google
        try:
            profile_response = requests.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            profile_response.raise_for_status()
        except requests.RequestException as exc:
            return Response(
                {"detail": f"Erreur lors de la récupération du profil Google : {exc}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        profile = profile_response.json()
        email = profile.get("email")
        if not email:
            return Response(
                {"detail": "L'utilisateur Google n'a pas d'email."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 3. Créer ou récupérer l'utilisateur Django
        first_name = profile.get("given_name", "")
        last_name = profile.get("family_name", "")
        user, created = Utilisateur.objects.get_or_create(
            email=email.lower(),
            defaults={
                "nom": last_name,
                "prenom": first_name,
                "fournisseur_oauth": "google",
                "is_active": True,
            },
        )
        if created:
            user.set_unusable_password()
            user.save()

        # 4. Générer les tokens JWT
        refresh = RefreshToken.for_user(user)

        return Response(
            {
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )
