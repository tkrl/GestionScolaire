# accounts/serializers.py
from djoser.serializers import UserCreateSerializer as BaseUserCreateSerializer
from djoser.serializers import UserSerializer as BaseUserSerializer
from .models import Utilisateur


class UserCreateSerializer(BaseUserCreateSerializer):
    class Meta(BaseUserCreateSerializer.Meta):
        model = Utilisateur
        fields = ("id", "email", "telephone", "nom", "prenom", "role", "est_actif", "derniere_connexion", "password")


class UserSerializer(BaseUserSerializer):
    class Meta(BaseUserSerializer.Meta):
        model = Utilisateur
        fields = ("id", "email", "telephone", "nom", "prenom", "role", "est_actif", "derniere_connexion") 