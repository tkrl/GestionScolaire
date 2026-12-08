"""Sérialiseurs REST des paiements et reçus."""

from decimal import Decimal

from rest_framework import serializers

from apps.academics.models import Tranche
from apps.enrollment.models import Inscription
from apps.payments.choices import ModePaiement, StatutPaiement, TypePaiement
from apps.payments.models import Paiement, Recu


class RecuSerializer(serializers.ModelSerializer):
    url_verification = serializers.SerializerMethodField()

    class Meta:
        model = Recu
        fields = (
            "id",
            "numero_recu",
            "jeton_verification",
            "pdf_cle",
            "date_emission",
            "url_verification",
        )

    def get_url_verification(self, obj):
        return f"/api/recus/verifier/{obj.jeton_verification}/"


class PaiementSerializer(serializers.ModelSerializer):
    inscription_numero = serializers.CharField(
        source="inscription.numero_dossier", read_only=True
    )
    statut_display = serializers.CharField(source="get_statut_display", read_only=True)
    mode_paiement_display = serializers.CharField(
        source="get_mode_paiement_display", read_only=True
    )
    type_paiement_display = serializers.CharField(
        source="get_type_paiement_display", read_only=True
    )
    eleve = serializers.SerializerMethodField()
    recu = serializers.SerializerMethodField()

    class Meta:
        model = Paiement
        fields = (
            "id",
            "inscription",
            "inscription_numero",
            "eleve",
            "tranche",
            "montant",
            "devise",
            "type_paiement",
            "type_paiement_display",
            "mode_paiement",
            "mode_paiement_display",
            "statut",
            "statut_display",
            "reference_transaction",
            "date_paiement",
            "recu",
            "created_at",
        )

    def get_eleve(self, obj):
        eleve = obj.inscription.eleve
        return {
            "id": str(eleve.id),
            "matricule": eleve.matricule,
            "nom": eleve.nom,
            "prenom": eleve.prenom,
        }

    def get_recu(self, obj):
        recu = getattr(obj, "recu", None)
        return RecuSerializer(recu).data if recu is not None else None


class PaiementInitierSerializer(serializers.Serializer):
    inscription = serializers.PrimaryKeyRelatedField(queryset=Inscription.objects.all())
    montant = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )
    mode_paiement = serializers.ChoiceField(choices=ModePaiement.choices)
    type_paiement = serializers.ChoiceField(
        choices=TypePaiement.choices, default=TypePaiement.INSCRIPTION
    )
    tranche = serializers.PrimaryKeyRelatedField(
        queryset=Tranche.objects.all(), required=False, allow_null=True
    )
    reference_transaction = serializers.CharField(
        max_length=100, required=False, allow_blank=True
    )


class PaiementGuichetSerializer(serializers.Serializer):
    inscription = serializers.PrimaryKeyRelatedField(queryset=Inscription.objects.all())
    montant = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )
    mode_paiement = serializers.ChoiceField(
        choices=ModePaiement.choices, default=ModePaiement.ESPECES
    )
    type_paiement = serializers.ChoiceField(
        choices=TypePaiement.choices, default=TypePaiement.INSCRIPTION
    )
    tranche = serializers.PrimaryKeyRelatedField(
        queryset=Tranche.objects.all(), required=False, allow_null=True
    )


class WebhookPaiementSerializer(serializers.Serializer):
    reference_transaction = serializers.CharField(max_length=100)
    statut = serializers.ChoiceField(
        choices=[StatutPaiement.REUSSI, StatutPaiement.ECHOUE]
    )
    operateur = serializers.CharField(max_length=50, required=False, default="SIMULATION")
    signature_valide = serializers.BooleanField(required=False, default=True)
    contenu = serializers.JSONField(required=False)
