"""Vues REST des inscriptions et réinscriptions."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.academics.models import AnneeScolaire, Classe
from apps.accounts.choices import Role
from apps.core.exceptions import MetierError
from apps.core.permissions import EstSecretariat
from apps.enrollment import services
from apps.enrollment.choices import TypeDocument, TypeInscription
from apps.enrollment.models import Inscription, PieceJustificative
from apps.enrollment.serializers import (
    AnneeScolaireResumeSerializer,
    ClasseDisponibleSerializer,
    EleveSerializer,
    InscriptionCreateSerializer,
    InscriptionReadSerializer,
    InscriptionResumeSerializer,
    InscriptionUpdateSerializer,
    MotifSerializer,
    PieceJustificativeSerializer,
    PieceUploadSerializer,
    ReinscriptionCreateSerializer,
    ReinscriptionRechercheSerializer,
    TuteurResumeSerializer,
    VerificationPieceSerializer,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def erreur_metier(exc: MetierError):
    contenu = {"detail": exc.message, "code": exc.code}
    contenu.update(exc.details)
    return Response(contenu, status=exc.status_code)


def inscriptions_visibles(user):
    queryset = Inscription.objects.select_related(
        "eleve", "tuteur__utilisateur", "classe__niveau", "annee_scolaire"
    )
    if user.role == Role.PARENT:
        queryset = queryset.filter(tuteur__utilisateur=user)
    return queryset


def inscription_accessibles(user):
    """Queryset restreint aux dossiers que l'utilisateur peut consulter."""
    return inscriptions_visibles(user)


def obtenir_inscription(user, pk, pour_ecriture=False):
    return get_object_or_404(inscription_accessibles(user), pk=pk)


def obtenir_piece(user, pk):
    queryset = PieceJustificative.objects.select_related(
        "inscription", "inscription__tuteur__utilisateur"
    )
    if user.role == Role.PARENT:
        queryset = queryset.filter(inscription__tuteur__utilisateur=user)
    return get_object_or_404(queryset, pk=pk)


# ---------------------------------------------------------------------------
# Référentiels
# ---------------------------------------------------------------------------


class ClasseListView(APIView):
    """Classes disponibles (avec places restantes et tarif)."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        annee_id = request.query_params.get("annee_scolaire")
        if annee_id:
            annee = get_object_or_404(AnneeScolaire, pk=annee_id)
        else:
            annee = AnneeScolaire.objects.filter(est_courante=True).first()
            if annee is None:
                return Response(
                    {"detail": "Aucune année scolaire courante.", "code": "ANNEE_INTROUVABLE"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        queryset = Classe.objects.filter(annee_scolaire=annee).select_related(
            "niveau", "annee_scolaire"
        )
        niveau_id = request.query_params.get("niveau")
        if niveau_id:
            queryset = queryset.filter(niveau_id=niveau_id)

        classes = list(queryset.order_by("niveau__ordre", "nom_classe"))
        if request.query_params.get("disponibles") in {"1", "true", "True", "oui"}:
            classes = [classe for classe in classes if classe.places_restantes() > 0]

        return Response(
            {
                "annee_scolaire": AnneeScolaireResumeSerializer(annee).data,
                "classes": ClasseDisponibleSerializer(classes, many=True).data,
            }
        )


# ---------------------------------------------------------------------------
# Inscriptions
# ---------------------------------------------------------------------------


class InscriptionListCreateView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        queryset = inscriptions_visibles(request.user)
        statut = request.query_params.get("statut")
        if statut:
            queryset = queryset.filter(statut=statut)
        type_inscription = request.query_params.get("type_inscription")
        if type_inscription:
            queryset = queryset.filter(type_inscription=type_inscription)
        annee_id = request.query_params.get("annee_scolaire")
        if annee_id:
            queryset = queryset.filter(annee_scolaire_id=annee_id)
        return Response(InscriptionReadSerializer(queryset, many=True).data)

    def post(self, request):
        serializer = InscriptionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        donnees = serializer.validated_data

        try:
            with transaction.atomic():
                eleve = donnees.get("eleve_existant")
                if eleve is None:
                    eleve = services.creer_eleve(donnees["eleve"])

                tuteur = services.resoudre_tuteur(request.user, donnees.get("tuteur"))
                inscription = services.creer_inscription(
                    user=request.user,
                    eleve=eleve,
                    tuteur=tuteur,
                    classe=donnees["classe"],
                    annee_scolaire=donnees.get("annee_scolaire"),
                    type_inscription=donnees["type_inscription"],
                    etablissement_origine=donnees.get("etablissement_origine", ""),
                    accepter_liste_attente=donnees.get("accepter_liste_attente", False),
                    options=donnees.get("options"),
                )
        except MetierError as exc:
            return erreur_metier(exc)

        return Response(
            InscriptionReadSerializer(inscription).data,
            status=status.HTTP_201_CREATED,
        )


class InscriptionDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        return Response(InscriptionReadSerializer(inscription).data)

    def patch(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        serializer = InscriptionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        donnees = serializer.validated_data
        try:
            inscription = services.mettre_a_jour_inscription(
                inscription,
                request.user,
                eleve_donnees=donnees.get("eleve"),
                options=donnees.get("options") if "options" in donnees else None,
            )
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(InscriptionReadSerializer(inscription).data)


class InscriptionSoumettreView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        try:
            inscription = services.soumettre_inscription(inscription, request.user)
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(InscriptionReadSerializer(inscription).data)


class InscriptionVerifierView(APIView):
    permission_classes = (EstSecretariat,)

    def post(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        try:
            inscription = services.verifier_dossier(inscription, request.user)
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(InscriptionReadSerializer(inscription).data)


class InscriptionRefuserView(APIView):
    permission_classes = (EstSecretariat,)

    def post(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        serializer = MotifSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            inscription = services.refuser_inscription(
                inscription, serializer.validated_data["motif"], request.user
            )
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(InscriptionReadSerializer(inscription).data)


class InscriptionListeAttenteView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        try:
            inscription = services.mettre_en_liste_attente(inscription, request.user)
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(InscriptionReadSerializer(inscription).data)


class InscriptionPromouvoirView(APIView):
    permission_classes = (EstSecretariat,)

    def post(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        try:
            inscription = services.promouvoir_liste_attente(inscription, request.user)
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(InscriptionReadSerializer(inscription).data)


# ---------------------------------------------------------------------------
# Pièces justificatives
# ---------------------------------------------------------------------------


class PieceListCreateView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        return Response(
            PieceJustificativeSerializer(inscription.pieces.all(), many=True).data
        )

    def post(self, request, pk):
        inscription = obtenir_inscription(request.user, pk)
        serializer = PieceUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            piece = services.ajouter_piece(
                inscription,
                serializer.validated_data["type_document"],
                serializer.validated_data["fichier"],
                request.user,
            )
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(
            PieceJustificativeSerializer(piece).data,
            status=status.HTTP_201_CREATED,
        )


class PieceVerifyView(APIView):
    permission_classes = (EstSecretariat,)

    def post(self, request, pk):
        piece = obtenir_piece(request.user, pk)
        serializer = VerificationPieceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            piece = services.verifier_piece(
                piece,
                serializer.validated_data["statut"],
                request.user,
                serializer.validated_data.get("motif", ""),
            )
        except MetierError as exc:
            return erreur_metier(exc)
        return Response(PieceJustificativeSerializer(piece).data)


# ---------------------------------------------------------------------------
# Réinscription
# ---------------------------------------------------------------------------


class ReinscriptionRechercheView(APIView):
    """Étape 1 : retrouver l'élève par matricule et préremplir le dossier."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = ReinscriptionRechercheSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            resultat = services.rechercher_reinscription(
                matricule=serializer.validated_data["matricule"],
                user=request.user,
                annee_scolaire=serializer.validated_data.get("annee_scolaire"),
            )
        except MetierError as exc:
            return erreur_metier(exc)

        precedente = resultat["inscription_precedente"]
        existante = resultat["inscription_existante"]
        return Response(
            {
                "eleve": EleveSerializer(resultat["eleve"]).data,
                "tuteur": TuteurResumeSerializer(resultat["tuteur"]).data,
                "inscription_precedente": InscriptionResumeSerializer(precedente).data,
                "annee_scolaire": AnneeScolaireResumeSerializer(
                    resultat["annee_scolaire"]
                ).data,
                "deja_inscrit": resultat["deja_inscrit"],
                "inscription_existante": (
                    InscriptionResumeSerializer(existante).data if existante else None
                ),
                "solde_anterieur": str(resultat["solde_anterieur"]),
                "classes": ClasseDisponibleSerializer(
                    resultat["classes"], many=True
                ).data,
                "options_precedentes": [
                    {
                        **option,
                        "option": str(option["option"]),
                        "prix_applique": str(option["prix_applique"]),
                    }
                    for option in resultat["options_precedentes"]
                ],
                "pieces_demandees": [
                    {"value": valeur, "label": TypeDocument(valeur).label}
                    for valeur in services.PIECES_REQUISES[
                        TypeInscription.REINSCRIPTION
                    ]
                ],
            }
        )


class ReinscriptionCreateView(APIView):
    """Étape 2 : créer la réinscription avec la nouvelle classe et les options."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = ReinscriptionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        donnees = serializer.validated_data

        try:
            with transaction.atomic():
                inscription = services.creer_reinscription(
                    user=request.user,
                    matricule=donnees["matricule"],
                    classe=donnees["classe"],
                    annee_scolaire=donnees.get("annee_scolaire"),
                    tuteur=donnees.get("tuteur"),
                    eleve_donnees=donnees.get("eleve"),
                    options=donnees.get("options"),
                    accepter_liste_attente=donnees.get(
                        "accepter_liste_attente", False
                    ),
                )
        except MetierError as exc:
            return erreur_metier(exc)

        return Response(
            InscriptionReadSerializer(inscription).data,
            status=status.HTTP_201_CREATED,
        )
