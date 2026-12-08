"""Sérialiseurs REST pour les inscriptions et réinscriptions."""

from rest_framework import serializers

from apps.academics.models import AnneeScolaire, Classe, OptionAnnexe, Tarif
from apps.core.files import url_fichier
from apps.enrollment.choices import StatutPiece, TypeDocument, TypeInscription
from apps.enrollment.models import (
    HistoriqueStatut,
    Inscription,
    InscriptionOption,
    PieceJustificative,
)
from apps.students.models import Eleve, Tuteur

# ---------------------------------------------------------------------------
# Référentiels
# ---------------------------------------------------------------------------


class AnneeScolaireResumeSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnneeScolaire
        fields = ("id", "libelle", "date_debut", "date_fin", "est_courante")


class NiveauResumeSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    libelle = serializers.CharField(read_only=True)
    ordre = serializers.IntegerField(read_only=True)


class TarifLiteSerializer(serializers.ModelSerializer):
    options = serializers.SerializerMethodField()

    class Meta:
        model = Tarif
        fields = ("id", "frais_inscription", "frais_reinscription", "options")

    def get_options(self, obj):
        return [
            {
                "id": str(option.id),
                "libelle": option.libelle,
                "prix": str(option.prix),
                "est_obligatoire": option.est_obligatoire,
            }
            for option in obj.options.all()
        ]


class ClasseDisponibleSerializer(serializers.ModelSerializer):
    niveau = NiveauResumeSerializer(read_only=True)
    annee_scolaire = AnneeScolaireResumeSerializer(read_only=True)
    places_restantes = serializers.SerializerMethodField()
    tarif = serializers.SerializerMethodField()

    class Meta:
        model = Classe
        fields = (
            "id",
            "nom_classe",
            "niveau",
            "annee_scolaire",
            "capacite_max",
            "places_restantes",
            "tarif",
        )

    def get_places_restantes(self, obj):
        return obj.places_restantes()

    def get_tarif(self, obj):
        tarif = Tarif.objects.filter(
            niveau=obj.niveau, annee_scolaire=obj.annee_scolaire
        ).first()
        if tarif is None:
            return None
        return TarifLiteSerializer(tarif).data


class ClasseResumeSerializer(serializers.ModelSerializer):
    niveau = serializers.CharField(source="niveau.libelle", read_only=True)
    annee_scolaire = serializers.CharField(source="annee_scolaire.libelle", read_only=True)

    class Meta:
        model = Classe
        fields = ("id", "nom_classe", "niveau", "annee_scolaire", "capacite_max")


# ---------------------------------------------------------------------------
# Élève / tuteur
# ---------------------------------------------------------------------------


class EleveSerializer(serializers.ModelSerializer):
    sexe_display = serializers.CharField(source="get_sexe_display", read_only=True)

    class Meta:
        model = Eleve
        fields = (
            "id",
            "matricule",
            "nom",
            "prenom",
            "date_naissance",
            "lieu_naissance",
            "sexe",
            "sexe_display",
            "nationalite",
        )


class EleveCreationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Eleve
        fields = (
            "nom",
            "prenom",
            "date_naissance",
            "lieu_naissance",
            "sexe",
            "nationalite",
        )


class EleveMiseAJourSerializer(serializers.ModelSerializer):
    class Meta:
        model = Eleve
        fields = (
            "nom",
            "prenom",
            "date_naissance",
            "lieu_naissance",
            "sexe",
            "nationalite",
        )
        extra_kwargs = {champ: {"required": False} for champ in fields}


class TuteurResumeSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="utilisateur_id", read_only=True)
    nom = serializers.CharField(source="utilisateur.nom", read_only=True)
    prenom = serializers.CharField(source="utilisateur.prenom", read_only=True)
    email = serializers.EmailField(source="utilisateur.email", read_only=True)
    telephone = serializers.CharField(source="utilisateur.telephone", read_only=True)

    class Meta:
        model = Tuteur
        fields = (
            "id",
            "nom",
            "prenom",
            "email",
            "telephone",
            "numero",
            "profession",
            "adresse",
            "consentement_donnees",
        )


# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------


class OptionChoixSerializer(serializers.Serializer):
    option = serializers.PrimaryKeyRelatedField(queryset=OptionAnnexe.objects.all())
    quantite = serializers.IntegerField(min_value=1, default=1, required=False)
    taille = serializers.CharField(max_length=20, required=False, allow_blank=True)


class InscriptionOptionSerializer(serializers.ModelSerializer):
    option_libelle = serializers.CharField(source="option.libelle", read_only=True)

    class Meta:
        model = InscriptionOption
        fields = ("id", "option", "option_libelle", "quantite", "taille", "prix_applique")


# ---------------------------------------------------------------------------
# Pièces
# ---------------------------------------------------------------------------


class PieceJustificativeSerializer(serializers.ModelSerializer):
    type_document_display = serializers.CharField(
        source="get_type_document_display", read_only=True
    )
    statut_display = serializers.CharField(source="get_statut_display", read_only=True)
    fichier_url = serializers.SerializerMethodField()

    class Meta:
        model = PieceJustificative
        fields = (
            "id",
            "type_document",
            "type_document_display",
            "statut",
            "statut_display",
            "motif_rejet",
            "type_mime",
            "taille_octets",
            "date_verification",
            "fichier_cle",
            "fichier_url",
            "created_at",
        )

    def get_fichier_url(self, obj):
        return url_fichier(obj.fichier_cle)


class PieceUploadSerializer(serializers.Serializer):
    type_document = serializers.ChoiceField(choices=TypeDocument.choices)
    fichier = serializers.FileField()


class VerificationPieceSerializer(serializers.Serializer):
    statut = serializers.ChoiceField(
        choices=[StatutPiece.VALIDEE, StatutPiece.REJETEE]
    )
    motif = serializers.CharField(required=False, allow_blank=True, default="")


# ---------------------------------------------------------------------------
# Inscriptions
# ---------------------------------------------------------------------------


class HistoriqueStatutSerializer(serializers.ModelSerializer):
    ancien_statut_display = serializers.CharField(
        source="get_ancien_statut_display", read_only=True
    )
    nouveau_statut_display = serializers.CharField(
        source="get_nouveau_statut_display", read_only=True
    )

    class Meta:
        model = HistoriqueStatut
        fields = (
            "id",
            "ancien_statut",
            "ancien_statut_display",
            "nouveau_statut",
            "nouveau_statut_display",
            "motif",
            "date_changement",
        )


class InscriptionResumeSerializer(serializers.ModelSerializer):
    annee_scolaire = AnneeScolaireResumeSerializer(read_only=True)
    classe = ClasseResumeSerializer(read_only=True)
    type_inscription_display = serializers.CharField(
        source="get_type_inscription_display", read_only=True
    )
    statut_display = serializers.CharField(source="get_statut_display", read_only=True)

    class Meta:
        model = Inscription
        fields = (
            "id",
            "numero_dossier",
            "type_inscription",
            "type_inscription_display",
            "statut",
            "statut_display",
            "annee_scolaire",
            "classe",
            "date_soumission",
            "created_at",
        )


class InscriptionReadSerializer(serializers.ModelSerializer):
    eleve = EleveSerializer(read_only=True)
    tuteur = TuteurResumeSerializer(read_only=True)
    classe = ClasseResumeSerializer(read_only=True)
    annee_scolaire = AnneeScolaireResumeSerializer(read_only=True)
    type_inscription_display = serializers.CharField(
        source="get_type_inscription_display", read_only=True
    )
    statut_display = serializers.CharField(source="get_statut_display", read_only=True)
    decision_fin_annee_display = serializers.CharField(
        source="get_decision_fin_annee_display", read_only=True
    )
    pieces = PieceJustificativeSerializer(many=True, read_only=True)
    options_choisies = InscriptionOptionSerializer(many=True, read_only=True)
    historique = HistoriqueStatutSerializer(many=True, read_only=True)
    montant_total_du = serializers.SerializerMethodField()
    montant_paye = serializers.SerializerMethodField()
    solde_restant = serializers.SerializerMethodField()

    class Meta:
        model = Inscription
        fields = (
            "id",
            "numero_dossier",
            "type_inscription",
            "type_inscription_display",
            "statut",
            "statut_display",
            "eleve",
            "tuteur",
            "classe",
            "annee_scolaire",
            "etablissement_origine",
            "motif_refus",
            "rang_liste_attente",
            "date_soumission",
            "decision_fin_annee",
            "decision_fin_annee_display",
            "motif_decision",
            "pieces",
            "options_choisies",
            "historique",
            "montant_total_du",
            "montant_paye",
            "solde_restant",
            "created_at",
            "updated_at",
        )

    def get_montant_total_du(self, obj):
        try:
            return str(obj.montant_total_du())
        except Tarif.DoesNotExist:
            return None

    def get_montant_paye(self, obj):
        return str(obj.montant_paye())

    def get_solde_restant(self, obj):
        try:
            return str(obj.solde_restant())
        except Tarif.DoesNotExist:
            return None


class InscriptionCreateSerializer(serializers.Serializer):
    eleve = EleveCreationSerializer(required=False)
    eleve_id = serializers.PrimaryKeyRelatedField(
        queryset=Eleve.objects.all(), required=False, source="eleve_existant"
    )
    classe = serializers.PrimaryKeyRelatedField(queryset=Classe.objects.all())
    annee_scolaire = serializers.PrimaryKeyRelatedField(
        queryset=AnneeScolaire.objects.all(), required=False
    )
    tuteur = serializers.PrimaryKeyRelatedField(
        queryset=Tuteur.objects.all(), required=False
    )
    type_inscription = serializers.ChoiceField(
        choices=TypeInscription.choices, default=TypeInscription.NOUVELLE
    )
    etablissement_origine = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )
    accepter_liste_attente = serializers.BooleanField(default=False)
    options = OptionChoixSerializer(many=True, required=False)

    def validate(self, attrs):
        if not attrs.get("eleve") and not attrs.get("eleve_existant"):
            raise serializers.ValidationError(
                {"eleve": "Fournissez les informations de l'élève ou un eleve_id."}
            )
        if attrs.get("eleve") and attrs.get("eleve_existant"):
            raise serializers.ValidationError(
                {"eleve": "Fournissez soit les informations de l'élève, soit eleve_id."}
            )
        return attrs


class InscriptionUpdateSerializer(serializers.Serializer):
    eleve = EleveMiseAJourSerializer(required=False)
    options = OptionChoixSerializer(many=True, required=False)


class MotifSerializer(serializers.Serializer):
    motif = serializers.CharField(allow_blank=False)


# ---------------------------------------------------------------------------
# Réinscription
# ---------------------------------------------------------------------------


class ReinscriptionRechercheSerializer(serializers.Serializer):
    matricule = serializers.CharField(max_length=30)
    annee_scolaire = serializers.PrimaryKeyRelatedField(
        queryset=AnneeScolaire.objects.all(), required=False
    )


class ReinscriptionCreateSerializer(serializers.Serializer):
    matricule = serializers.CharField(max_length=30)
    classe = serializers.PrimaryKeyRelatedField(queryset=Classe.objects.all())
    annee_scolaire = serializers.PrimaryKeyRelatedField(
        queryset=AnneeScolaire.objects.all(), required=False
    )
    tuteur = serializers.PrimaryKeyRelatedField(
        queryset=Tuteur.objects.all(), required=False
    )
    eleve = EleveMiseAJourSerializer(required=False)
    options = OptionChoixSerializer(many=True, required=False)
    accepter_liste_attente = serializers.BooleanField(default=False)
