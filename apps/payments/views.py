"""Vues REST des paiements, webhooks et reçus."""

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.choices import Role
from apps.core.exceptions import MetierError
from apps.core.permissions import EstCaisse
from apps.payments import services
from apps.payments.choices import StatutPaiement
from apps.payments.models import Paiement, Recu
from apps.payments.serializers import (
    PaiementGuichetSerializer,
    PaiementInitierSerializer,
    PaiementSerializer,
    RecuSerializer,
    WebhookPaiementSerializer,
)


def erreur_metier(exc: MetierError):
    contenu = {"detail": exc.message, "code": exc.code}
    contenu.update(exc.details)
    return Response(contenu, status=exc.status_code)


def verifier_visibilite_inscription(user, inscription):
    """Un parent ne peut payer que les dossiers de ses propres enfants."""
    if user.role == Role.PARENT and inscription.tuteur.utilisateur_id != user.id:
        # 404 volontaire : ne pas révéler l'existence du dossier.
        raise MetierError(
            "Dossier introuvable.",
            code="INSCRIPTION_INTROUVABLE",
            status_code=404,
        )
    return inscription


class PaiementListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        queryset = Paiement.objects.select_related(
            "inscription__eleve", "inscription__tuteur__utilisateur", "recu"
        )
        if request.user.role == Role.PARENT:
            queryset = queryset.filter(inscription__tuteur__utilisateur=request.user)
        statut = request.query_params.get("statut")
        if statut:
            queryset = queryset.filter(statut=statut)
        inscription_id = request.query_params.get("inscription")
        if inscription_id:
            queryset = queryset.filter(inscription_id=inscription_id)
        return Response(PaiementSerializer(queryset, many=True).data)


class PaiementInitierView(APIView):
    """Paiement en ligne : crée un paiement EN_ATTENTE + instructions."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = PaiementInitierSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        donnees = serializer.validated_data
        try:
            verifier_visibilite_inscription(request.user, donnees["inscription"])
            paiement = services.initier_paiement_en_ligne(
                inscription=donnees["inscription"],
                montant=donnees["montant"],
                mode_paiement=donnees["mode_paiement"],
                user=request.user,
                type_paiement=donnees["type_paiement"],
                tranche=donnees.get("tranche"),
                reference_transaction=donnees.get("reference_transaction"),
            )
        except MetierError as exc:
            return erreur_metier(exc)

        return Response(
            {
                "paiement": PaiementSerializer(paiement).data,
                "instructions": services.instructions_paiement(paiement),
            },
            status=status.HTTP_201_CREATED,
        )


class PaiementWebhookView(APIView):
    """Webhook de l'opérateur (ou simulation en développement).

    Idempotent : un paiement déjà traité n'est pas rejoué.
    """

    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = WebhookPaiementSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        donnees = serializer.validated_data

        resultat = services.traiter_webhook(
            reference_transaction=donnees["reference_transaction"],
            succes=donnees["statut"] == StatutPaiement.REUSSI,
            operateur=donnees.get("operateur", "SIMULATION"),
            contenu=donnees.get("contenu"),
            signature_valide=donnees.get("signature_valide", True),
        )

        corps = {
            "statut_traitement": resultat["statut_traitement"],
            "detail": resultat["detail"],
            "code": resultat["code"],
        }
        if resultat.get("paiement") is not None:
            corps["paiement"] = PaiementSerializer(resultat["paiement"]).data
        if resultat.get("recu") is not None:
            corps["recu"] = RecuSerializer(resultat["recu"]).data

        if resultat["code"] == "SIGNATURE_INVALIDE":
            return Response(corps, status=status.HTTP_400_BAD_REQUEST)
        if resultat["code"] == "REFERENCE_INCONNUE":
            return Response(corps, status=status.HTTP_404_NOT_FOUND)
        return Response(corps, status=status.HTTP_200_OK)


class PaiementGuichetView(APIView):
    """Paiement immédiat au guichet (caisse) + reçu."""

    permission_classes = (EstCaisse,)

    def post(self, request):
        serializer = PaiementGuichetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        donnees = serializer.validated_data
        try:
            paiement, recu, inscription = services.payer_au_guichet(
                inscription=donnees["inscription"],
                montant=donnees["montant"],
                mode_paiement=donnees["mode_paiement"],
                encaisse_par=request.user,
                type_paiement=donnees["type_paiement"],
                tranche=donnees.get("tranche"),
            )
        except MetierError as exc:
            return erreur_metier(exc)

        return Response(
            {
                "paiement": PaiementSerializer(paiement).data,
                "recu": RecuSerializer(recu).data,
                "inscription": {
                    "id": str(inscription.id),
                    "numero_dossier": inscription.numero_dossier,
                    "statut": inscription.statut,
                    "matricule": inscription.eleve.matricule,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class RecuDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        queryset = Recu.objects.select_related(
            "paiement__inscription__tuteur__utilisateur"
        )
        if request.user.role == Role.PARENT:
            queryset = queryset.filter(
                paiement__inscription__tuteur__utilisateur=request.user
            )
        recu = get_object_or_404(queryset, pk=pk)
        return Response(RecuSerializer(recu).data)


class RecuVerificationView(APIView):
    """Vérification publique d'un reçu via le jeton encodé dans le QR code."""

    permission_classes = (AllowAny,)

    def get(self, request, jeton):
        recu = Recu.objects.filter(jeton_verification=jeton).first()
        if recu is None:
            return Response(
                {"detail": "Reçu introuvable.", "code": "RECU_INTROUVABLE"},
                status=status.HTTP_404_NOT_FOUND,
            )
        paiement = recu.paiement
        return Response(
            {
                "valide": paiement.statut == StatutPaiement.REUSSI,
                "recu": RecuSerializer(recu).data,
                "paiement": {
                    "montant": str(paiement.montant),
                    "devise": paiement.devise,
                    "statut": paiement.statut,
                    "reference_transaction": paiement.reference_transaction,
                    "date_paiement": paiement.date_paiement,
                },
                "inscription": {
                    "numero_dossier": paiement.inscription.numero_dossier,
                    "statut": paiement.inscription.statut,
                    "eleve": {
                        "matricule": paiement.inscription.eleve.matricule,
                        "nom": paiement.inscription.eleve.nom,
                        "prenom": paiement.inscription.eleve.prenom,
                    },
                },
            }
        )
