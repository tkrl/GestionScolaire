"""Services métier des paiements et de la validation d'inscription."""

import uuid
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.academics.models import Tarif
from apps.core.exceptions import MetierError
from apps.enrollment import services as enrollment_services
from apps.enrollment.choices import StatutInscription
from apps.payments.choices import ModePaiement, StatutPaiement, TypePaiement
from apps.payments.models import JournalWebhookPaiement, Paiement, Recu

MODES_EN_LIGNE = {
    ModePaiement.MTN_MOMO,
    ModePaiement.ORANGE_MONEY,
    ModePaiement.CARTE,
}


def _decimal(valeur):
    try:
        return Decimal(str(valeur))
    except (InvalidOperation, TypeError) as exc:
        raise MetierError("Montant invalide.", code="MONTANT_INVALIDE") from exc


def _montant_du(inscription):
    try:
        return inscription.montant_total_du()
    except Tarif.DoesNotExist as exc:
        raise MetierError(
            "Aucun tarif n'est défini pour cette inscription.",
            code="TARIF_ABSENT",
            status_code=400,
        ) from exc


def _reference(prefixe):
    return f"{prefixe}-{uuid.uuid4().hex[:12].upper()}"


def _verifier_inscription_payable(inscription):
    if inscription.statut != StatutInscription.EN_ATTENTE_PAIEMENT:
        raise MetierError(
            "Le dossier doit être en attente de paiement pour être réglé.",
            code="INSCRIPTION_NON_PAYABLE",
            status_code=409,
            details={"statut": inscription.statut},
        )


def _verifier_montant(inscription, montant):
    montant = _decimal(montant)
    if montant <= 0:
        raise MetierError(
            "Le montant doit être strictement positif.",
            code="MONTANT_INVALIDE",
        )
    du = _montant_du(inscription)
    solde = du - inscription.montant_paye()
    if montant > solde:
        raise MetierError(
            "Le montant dépasse le solde restant du dossier.",
            code="MONTANT_SUPERIEUR_AU_SOLDE",
            status_code=400,
            details={"solde_restant": str(solde)},
        )
    return montant


# ---------------------------------------------------------------------------
# Paiement en ligne
# ---------------------------------------------------------------------------


@transaction.atomic
def initier_paiement_en_ligne(
    *,
    inscription,
    montant,
    mode_paiement,
    user,
    type_paiement=TypePaiement.INSCRIPTION,
    tranche=None,
    reference_transaction=None,
):
    """Crée un paiement en ligne EN_ATTENTE et retourne les instructions."""
    _verifier_inscription_payable(inscription)
    if mode_paiement not in MODES_EN_LIGNE:
        raise MetierError(
            "Ce mode de paiement n'est pas disponible en ligne.",
            code="MODE_PAIEMENT_INVALIDE",
            status_code=400,
        )

    montant = _verifier_montant(inscription, montant)
    reference = (reference_transaction or "").strip() or _reference("PAY")
    if Paiement.objects.filter(reference_transaction=reference).exists():
        raise MetierError(
            "Cette référence de transaction est déjà utilisée.",
            code="REFERENCE_DEJA_UTILISEE",
            status_code=409,
        )

    try:
        paiement = Paiement.objects.create(
            inscription=inscription,
            tranche=tranche,
            montant=montant,
            devise="XAF",
            type_paiement=type_paiement,
            mode_paiement=mode_paiement,
            statut=StatutPaiement.EN_ATTENTE,
            reference_transaction=reference,
        )
    except IntegrityError as exc:
        raise MetierError(
            "Cette référence de transaction est déjà utilisée.",
            code="REFERENCE_DEJA_UTILISEE",
            status_code=409,
        ) from exc

    enrollment_services.journaliser(
        user,
        "PAIEMENT_INITIE",
        "Paiement",
        paiement.id,
        nouvelles={
            "reference": reference,
            "montant": str(montant),
            "mode": mode_paiement,
        },
    )
    return paiement


def instructions_paiement(paiement):
    """Données à renvoyer au frontend pour finaliser le paiement."""
    return {
        "reference_transaction": paiement.reference_transaction,
        "montant": str(paiement.montant),
        "devise": paiement.devise,
        "mode_paiement": paiement.mode_paiement,
        "statut": paiement.statut,
        # En développement, aucun agrégateur réel n'est branché : le webhook
        # de simulation ci-dessous confirme le paiement.
        "url_confirmation": "/api/paiements/webhook/",
    }


# ---------------------------------------------------------------------------
# Webhook / confirmation
# ---------------------------------------------------------------------------


def _finaliser_paiement(paiement, user=None):
    """Crée le reçu et valide l'inscription si le solde est soldé."""
    recu, _ = Recu.objects.get_or_create(
        paiement=paiement, defaults={"pdf_cle": ""}
    )

    inscription = paiement.inscription
    if inscription.statut != StatutInscription.EN_ATTENTE_PAIEMENT:
        return recu, inscription

    du = _montant_du(inscription)
    if du - inscription.montant_paye() > 0:
        return recu, inscription

    enrollment_services.assigner_matricule(inscription)
    try:
        inscription.valider()
    except Exception as exc:  # pragma: no cover - filet de sécurité
        raise MetierError(
            "Le paiement est enregistré mais la validation du dossier a échoué.",
            code="VALIDATION_IMPOSSIBLE",
            status_code=500,
        ) from exc

    enrollment_services.notifier(
        inscription,
        "INSCRIPTION_VALIDEE",
        f"Le dossier {inscription.numero_dossier} est validé. "
        f"Matricule de l'élève : {inscription.eleve.matricule}.",
    )
    enrollment_services.journaliser(
        user,
        "INSCRIPTION_VALIDEE",
        "Inscription",
        inscription.id,
        nouvelles={"matricule": inscription.eleve.matricule},
    )
    return recu, inscription


@transaction.atomic
def traiter_webhook(
    *,
    reference_transaction,
    succes,
    operateur="SIMULATION",
    contenu=None,
    signature_valide=True,
):
    """Traite la notification d'un opérateur de paiement (idempotent)."""
    paiement = (
        Paiement.objects.select_for_update()
        .filter(reference_transaction=reference_transaction)
        .first()
    )

    journal = JournalWebhookPaiement.objects.create(
        paiement=paiement,
        operateur=operateur or "SIMULATION",
        reference_transaction=reference_transaction,
        contenu_recu=contenu or {},
        signature_valide=bool(signature_valide),
    )

    if not signature_valide:
        journal.statut_traitement = "REJETE"
        journal.save(update_fields=["statut_traitement", "updated_at"])
        return {
            "journal": journal,
            "paiement": paiement,
            "recu": None,
            "statut_traitement": "REJETE",
            "detail": "Signature du webhook invalide.",
            "code": "SIGNATURE_INVALIDE",
        }

    if paiement is None:
        journal.statut_traitement = "REFERENCE_INCONNUE"
        journal.save(update_fields=["statut_traitement", "updated_at"])
        return {
            "journal": journal,
            "paiement": None,
            "recu": None,
            "statut_traitement": "REFERENCE_INCONNUE",
            "detail": "Référence de transaction inconnue.",
            "code": "REFERENCE_INCONNUE",
        }

    if paiement.statut != StatutPaiement.EN_ATTENTE:
        journal.statut_traitement = "DEJA_TRAITE"
        journal.save(update_fields=["statut_traitement", "updated_at"])
        return {
            "journal": journal,
            "paiement": paiement,
            "recu": getattr(paiement, "recu", None),
            "statut_traitement": "DEJA_TRAITE",
            "detail": "Ce paiement a déjà été traité.",
            "code": "DEJA_TRAITE",
        }

    if not succes:
        paiement.statut = StatutPaiement.ECHOUE
        paiement.save(update_fields=["statut", "updated_at"])
        journal.statut_traitement = "TRAITE"
        journal.save(update_fields=["statut_traitement", "updated_at"])
        enrollment_services.notifier(
            paiement.inscription,
            "PAIEMENT_ECHOUE",
            f"Le paiement de {paiement.montant} {paiement.devise} pour le dossier "
            f"{paiement.inscription.numero_dossier} a échoué.",
        )
        return {
            "journal": journal,
            "paiement": paiement,
            "recu": None,
            "statut_traitement": "TRAITE",
            "detail": "Paiement marqué comme échoué.",
            "code": "PAIEMENT_ECHOUE",
        }

    paiement.statut = StatutPaiement.REUSSI
    paiement.save(update_fields=["statut", "date_paiement", "updated_at"])
    recu, inscription = _finaliser_paiement(paiement)
    journal.statut_traitement = "TRAITE"
    journal.save(update_fields=["statut_traitement", "updated_at"])

    return {
        "journal": journal,
        "paiement": paiement,
        "recu": recu,
        "inscription": inscription,
        "statut_traitement": "TRAITE",
        "detail": "Paiement confirmé.",
        "code": "PAIEMENT_REUSSI",
    }


# ---------------------------------------------------------------------------
# Paiement au guichet
# ---------------------------------------------------------------------------


@transaction.atomic
def payer_au_guichet(
    *,
    inscription,
    montant,
    mode_paiement,
    encaisse_par,
    type_paiement=TypePaiement.INSCRIPTION,
    tranche=None,
):
    """Enregistre un paiement immédiat au guichet et délivre le reçu."""
    _verifier_inscription_payable(inscription)
    montant = _verifier_montant(inscription, montant)

    reference = _reference("GUI")
    try:
        paiement = Paiement.objects.create(
            inscription=inscription,
            tranche=tranche,
            montant=montant,
            devise="XAF",
            type_paiement=type_paiement,
            mode_paiement=mode_paiement,
            statut=StatutPaiement.REUSSI,
            encaisse_par=encaisse_par,
            reference_transaction=reference,
        )
    except IntegrityError as exc:  # pragma: no cover - référence aléatoire
        raise MetierError(
            "Impossible d'enregistrer le paiement.",
            code="PAIEMENT_IMPOSSIBLE",
            status_code=500,
        ) from exc

    recu, inscription = _finaliser_paiement(paiement, user=encaisse_par)
    enrollment_services.journaliser(
        encaisse_par,
        "PAIEMENT_GUICHET",
        "Paiement",
        paiement.id,
        nouvelles={
            "reference": reference,
            "montant": str(montant),
            "mode": mode_paiement,
        },
    )
    return paiement, recu, inscription
