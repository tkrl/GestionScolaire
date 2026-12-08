from rest_framework import serializers

from apps.accounts.models import Utilisateur


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = Utilisateur
        fields = ("id", "email", "nom", "prenom", "role", "telephone", "fournisseur_oauth", "is_active", "a2fa_active")
        read_only_fields = ("id", "role", "is_active", "a2fa_active", "fournisseur_oauth")


class UserCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = Utilisateur
        fields = ("email", "password", "nom", "prenom")
        extra_kwargs = {"password": {"write_only": True}}

    def create(self, validated_data):
        password = validated_data.pop("password")
        return Utilisateur.objects.create_user(
            email=validated_data["email"],
            password=password,
            nom=validated_data.get("nom", ""),
            prenom=validated_data.get("prenom", ""),
        )
