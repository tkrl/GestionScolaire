"""Services métier des inscriptions et réinscriptions.

Les vues REST restent fines : toute la logique (contrôle du quota, pièces,
workflow, réinscription par matricule, notifications, audit) est centralisée
ici pour être testable et réutilisable.
"""

import secrets
import uuid
from decimal import Decimal
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import get_valid_filename

from apps.academics.models import AnneeScolaire, Classe, OptionAnnexe, Tarif
from apps.accounts.choices import Role
from apps.audit.models import JournalActivite
from apps.core.choices import Canal
from apps.core.exceptions import MetierError
from apps.enrollment.choices import (
    DecisionFinAnnee,
    StatutInscription,
    StatutPiece,
    TypeDocument,
    TypeInscription,
)
from apps.enrollment.models import (
    Inscription,
    InscriptionOption,
    PieceJustificative,
)
from apps.notifications.models import EnvoiNotification, Notification
from apps.students.models import Eleve, Tuteur, TuteurEleve

# ---------------------------------------------------------------------------
# Constantes métier
# ---------------------------------------------------------------------------

TAILLE_MAX_PIECE = 5 * 1024 * 1024  # 5 Mo
TYPES_MIME_AUTORISES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
}

# Pièces exigées selon le type de dossier.
PIECES_REQUISES = {
    TypeInscription.NOUVELLE: (
        TypeDocument.ACTE_NAISSANCE,
        TypeDocument.CERTIFICAT_MEDICAL,
        TypeDocument.CARNET_VACCINATION,
        TypeDocument.PHOTO,
    ),
    TypeInscription.REINSCRIPTION: (TypeDocument.ACTE_NAISSANCE,),
}


# ---------------------------------------------------------------------------
# Helpers internes
# ---------------------------------------------------------------------------


def annee_courante():
    annee = AnneeScolaire.objects.filter(est_courante=True).first()
    if annee is None:
        raise MetierError(
            "Aucune année scolaire courante n'est configurée.",
            code="ANNEE_INTROUVABLE",
            status_code=400,
        )
    return annee


def journaliser(user, action, entite, entite_id, nouvelles=None, anciennes=None, ip=None):
    utilisateur = user if getattr(user, "is_authenticated", False) else None
    return JournalActivite.objects.create(
        utilisateur=utilisateur,
        action=action,
        entite_concernee=entite,
        entite_id=str(entite_id),
        nouvelles_valeurs=nouvelles,
        anciennes_valeurs=anciennes,
        adresse_ip=ip,
    )


def notifier(inscription, type_notification, message):
    """Crée une notification pour le tuteur + un envoi email en attente."""
    destinataire = inscription.tuteur.utilisateur
    notification = Notification.objects.create(
        destinataire=destinataire,
        inscription=inscription,
        type_notification=type_notification,
        message=message,
    )
    if destinataire.email:
        EnvoiNotification.objects.create(
            notification=notification,
            canal=Canal.EMAIL,
            destinataire=destinataire.email,
        )
    return notification


def resoudre_tuteur(user, tuteur=None):
    """Détermine le tuteur du dossier selon l'utilisateur connecté."""
    if tuteur is not None:
        if user.role == Role.PARENT and tuteur.utilisateur_id != user.id:
            raise MetierError(
                "Vous ne pouvez pas déposer un dossier pour un autre tuteur.",
                code="TUTEUR_NON_AUTORISE",
                status_code=403,
            )
        return tuteur

    if user.role == Role.PARENT:
        profil, _ = Tuteur.objects.get_or_create(utilisateur=user)
        return profil

    raise MetierError(
        "Le tuteur est obligatoire pour déposer un dossier.",
        code="TUTEUR_OBLIGATOIRE",
        status_code=400,
    )


def creer_eleve(donnees):
    """Crée un élève à partir des données validées du formulaire."""
    try:
        return Eleve.objects.create(**donnees)
    except (ValidationError, IntegrityError) as exc:  # pragma: no cover - filet
        raise MetierError(
            "Les informations de l'élève sont invalides.",
            code="ELEVE_INVALIDE",
            details={"erreurs": str(exc)},
        ) from exc


def libelle_type_document(valeur):
    try:
        return TypeDocument(valeur).label
    except ValueError:
        return str(valeur)


def pieces_manquantes(inscription):
    """Retourne les types de pièces requis non encore validés."""
    requises = PIECES_REQUISES.get(
        inscription.type_inscription, (TypeDocument.ACTE_NAISSANCE,)
    )
    validees = set(
        inscription.pieces.filter(statut=StatutPiece.VALIDEE).values_list(
            "type_document", flat=True
        )
    )
    return [libelle_type_document(t) for t in requises if t not in validees]


# ---------------------------------------------------------------------------
# Options annexes
# ---------------------------------------------------------------------------


def _tarif_pour(classe, annee):
    try:
        return Tarif.objects.get(niveau=classe.niveau, annee_scolaire=annee)
    except Tarif.DoesNotExist as exc:
        raise MetierError(
            "Aucun tarif n'est défini pour ce niveau et cette année.",
            code="TARIF_ABSENT",
            status_code=400,
        ) from exc


def ajouter_options(inscription, options):
    """Ajoute/remplace les options annexes d'une inscription."""
    if options is None:
        return
    tarif = _tarif_pour(inscription.classe, inscription.annee_scolaire)
    inscription.options_choisies.all().delete()  # suppression logique
    for choix in options:
        option = choix["option"]
        if not isinstance(option, OptionAnnexe):
            option = OptionAnnexe.objects.get(pk=option)
        if option.tarif_id != tarif.id:
            raise MetierError(
                f"L'option « {option.libelle} » n'est pas proposée pour cette classe.",
                code="OPTION_INVALIDE",
                status_code=400,
            )
        quantite = int(choix.get("quantite") or 1)
        taille = choix.get("taille") or ""
        try:
            InscriptionOption.objects.create(
                inscription=inscription,
                option=option,
                quantite=quantite,
                taille=taille,
            )
        except IntegrityError as exc:
            raise MetierError(
                f"L'option « {option.libelle} » (taille {taille or 'unique'}) est déjà choisie.",
                code="OPTION_DUPLIQUEE",
                status_code=400,
            ) from exc


# ---------------------------------------------------------------------------
# Création / mise à jour
# ---------------------------------------------------------------------------


@transaction.atomic
def creer_inscription(
    *,
    user,
    eleve,
    tuteur,
    classe,
    annee_scolaire=None,
    type_inscription=TypeInscription.NOUVELLE,
    etablissement_origine="",
    accepter_liste_attente=False,
    options=None,
):
    """Crée un dossier d'inscription en appliquant les règles de quota."""
    annee = annee_scolaire or annee_courante()
    if classe.annee_scolaire_id != annee.id:
        raise MetierError(
            "La classe n'appartient pas à l'année scolaire sélectionnée.",
            code="CLASSE_ANNEE_INCOHERENTE",
            status_code=400,
        )

    # Verrou pessimiste : évite deux dossiers pour la dernière place.
    classe = Classe.objects.select_for_update().get(pk=classe.pk)

    existante = (
        Inscription.objects.filter(eleve=eleve, annee_scolaire=annee)
        .exclude(statut=StatutInscription.REFUSE)
        .first()
    )
    if existante is not None:
        raise MetierError(
            "Cet élève possède déjà un dossier actif pour cette année scolaire.",
            code="INSCRIPTION_EXISTANTE",
            status_code=409,
            details={"numero_dossier": existante.numero_dossier},
        )

    if type_inscription == TypeInscription.REINSCRIPTION and not eleve.matricule:
        raise MetierError(
            "Une réinscription exige un élève déjà admis (matricule).",
            code="MATRICULE_REQUIS",
            status_code=400,
        )

    classe_pleine = classe.places_restantes() <= 0
    if classe_pleine and not accepter_liste_attente:
        raise MetierError(
            f"La classe « {classe.nom_classe} » est complète. "
            "Acceptez la liste d'attente pour continuer.",
            code="CLASSE_PLEINE",
            status_code=409,
            details={"places_restantes": 0},
        )

    try:
        inscription = Inscription.objects.create(
            eleve=eleve,
            tuteur=tuteur,
            annee_scolaire=annee,
            classe=classe,
            type_inscription=type_inscription,
            etablissement_origine=etablissement_origine or "",
        )
    except IntegrityError as exc:
        raise MetierError(
            "Un dossier actif existe déjà pour cet élève et cette année.",
            code="INSCRIPTION_EXISTANTE",
            status_code=409,
        ) from exc

    ajouter_options(inscription, options)

    if classe_pleine:
        inscription.mettre_en_liste_attente()
        notifier(
            inscription,
            "LISTE_ATTENTE",
            f"La classe « {classe.nom_classe} » est complète. "
            f"Votre dossier {inscription.numero_dossier} est en liste d'attente "
            f"(rang {inscription.rang_liste_attente}).",
        )

    journaliser(
        user,
        "INSCRIPTION_CREEE",
        "Inscription",
        inscription.id,
        nouvelles={
            "numero_dossier": inscription.numero_dossier,
            "type_inscription": inscription.type_inscription,
            "statut": inscription.statut,
            "classe": str(classe.id),
        },
    )
    return inscription


def mettre_a_jour_inscription(inscription, user, eleve_donnees=None, options=None):
    """Met à jour l'élève et/ou les options tant que le dossier est en saisie."""
    if inscription.statut != StatutInscription.EN_COURS_SAISIE:
        raise MetierError(
            "Seul un dossier en cours de saisie peut être modifié.",
            code="DOSSIER_VERROUILLE",
            status_code=409,
        )

    if eleve_donnees:
        eleve = inscription.eleve
        champs = []
        for nom, valeur in eleve_donnees.items():
            if hasattr(eleve, nom) and valeur is not None:
                setattr(eleve, nom, valeur)
                champs.append(nom)
        if champs:
            eleve.save(update_fields=[*champs, "updated_at"])

    if options is not None:
        ajouter_options(inscription, options)

    journaliser(user, "INSCRIPTION_MODIFIEE", "Inscription", inscription.id)
    return inscription


# ---------------------------------------------------------------------------
# Workflow
# ---------------------------------------------------------------------------


def soumettre_inscription(inscription, user):
    """Passe le dossier de EN_COURS_SAISIE à EN_ATTENTE_PIECES."""
    if inscription.statut == StatutInscription.EN_ATTENTE_PIECES:
        return inscription
    if inscription.statut != StatutInscription.EN_COURS_SAISIE:
        raise MetierError(
            "Ce dossier n'est plus modifiable.",
            code="STATUT_INVALIDE",
            status_code=409,
            details={"statut": inscription.statut},
        )
    try:
        inscription.soumettre()
    except ValidationError as exc:
        raise MetierError(
            str(exc.message if hasattr(exc, "message") else exc),
            code="TRANSITION_INTERDITE",
            status_code=409,
        ) from exc

    notifier(
        inscription,
        "DOSSIER_SOUMIS",
        f"Votre dossier {inscription.numero_dossier} a été soumis. "
        "Veuillez déposer les pièces justificatives.",
    )
    journaliser(user, "INSCRIPTION_SOUMISE", "Inscription", inscription.id)
    return inscription


def mettre_en_liste_attente(inscription, user):
    if inscription.statut == StatutInscription.LISTE_ATTENTE:
        return inscription
    try:
        inscription.mettre_en_liste_attente()
    except ValidationError as exc:
        raise MetierError(
            "Ce dossier ne peut pas être placé en liste d'attente depuis son statut actuel.",
            code="TRANSITION_INTERDITE",
            status_code=409,
            details={"statut": inscription.statut},
        ) from exc
    notifier(
        inscription,
        "LISTE_ATTENTE",
        f"Votre dossier {inscription.numero_dossier} est en liste d'attente "
        f"(rang {inscription.rang_liste_attente}).",
    )
    journaliser(user, "INSCRIPTION_LISTE_ATTENTE", "Inscription", inscription.id)
    return inscription


def verifier_dossier(inscription, user):
    """Contrôle les pièces puis passe le dossier en attente de paiement."""
    if inscription.statut == StatutInscription.EN_ATTENTE_PAIEMENT:
        return inscription
    if inscription.statut != StatutInscription.EN_ATTENTE_PIECES:
        raise MetierError(
            "Le dossier doit être soumis et en attente de pièces pour être vérifié.",
            code="STATUT_INVALIDE",
            status_code=409,
            details={"statut": inscription.statut},
        )

    manquantes = pieces_manquantes(inscription)
    if manquantes:
        raise MetierError(
            "Toutes les pièces obligatoires doivent être validées.",
            code="PIECES_MANQUANTES",
            status_code=400,
            details={"pieces_manquantes": manquantes},
        )

    try:
        inscription.changer_statut(
            StatutInscription.EN_ATTENTE_PAIEMENT,
            motif="Vérification des pièces effectuée",
        )
    except ValidationError as exc:
        raise MetierError(
            "Transition impossible depuis le statut actuel.",
            code="TRANSITION_INTERDITE",
            status_code=409,
        ) from exc

    try:
        montant = inscription.montant_total_du()
    except Tarif.DoesNotExist:
        montant = "à définir"
    notifier(
        inscription,
        "INSCRIPTION_A_PAYER",
        f"Le dossier {inscription.numero_dossier} est vérifié. "
        f"Montant à régler : {montant} XAF.",
    )
    journaliser(user, "INSCRIPTION_VERIFIEE", "Inscription", inscription.id)
    return inscription


def refuser_inscription(inscription, motif, user):
    try:
        inscription.refuser(motif)
    except ValidationError as exc:
        raise MetierError(
            "Le refus est impossible depuis le statut actuel.",
            code="TRANSITION_INTERDITE",
            status_code=409,
            details={"statut": inscription.statut},
        ) from exc

    notifier(
        inscription,
        "INSCRIPTION_REFUSEE",
        f"Votre dossier {inscription.numero_dossier} a été refusé. Motif : {motif}",
    )
    journaliser(
        user,
        "INSCRIPTION_REFUSEE",
        "Inscription",
        inscription.id,
        nouvelles={"motif": motif},
    )
    return inscription


def promouvoir_liste_attente(inscription, user):
    """Attribue une place libérée à un dossier en liste d'attente."""
    if inscription.statut != StatutInscription.LISTE_ATTENTE:
        raise MetierError(
            "Seul un dossier en liste d'attente peut être promu.",
            code="STATUT_INVALIDE",
            status_code=409,
        )
    if inscription.classe.places_restantes() <= 0:
        raise MetierError(
            "Aucune place n'est disponible dans cette classe.",
            code="CLASSE_PLEINE",
            status_code=409,
        )
    manquantes = pieces_manquantes(inscription)
    if manquantes:
        raise MetierError(
            "Les pièces obligatoires doivent être validées avant la promotion.",
            code="PIECES_MANQUANTES",
            status_code=400,
            details={"pieces_manquantes": manquantes},
        )
    try:
        inscription.changer_statut(
            StatutInscription.EN_ATTENTE_PAIEMENT,
            motif="Place attribuée depuis la liste d'attente",
            rang_liste_attente=None,
        )
    except ValidationError as exc:
        raise MetierError(
            "Transition impossible depuis le statut actuel.",
            code="TRANSITION_INTERDITE",
            status_code=409,
        ) from exc

    notifier(
        inscription,
        "PLACE_ATTRIBUEE",
        f"Une place s'est libérée : votre dossier {inscription.numero_dossier} "
        "passe en attente de paiement.",
    )
    journaliser(user, "LISTE_ATTENTE_PROMUE", "Inscription", inscription.id)
    return inscription


# ---------------------------------------------------------------------------
# Pièces justificatives
# ---------------------------------------------------------------------------


def ajouter_piece(inscription, type_document, fichier, user):
    """Valide puis stocke une pièce justificative (PDF/JPEG/PNG, 5 Mo max)."""
    if inscription.statut not in {
        StatutInscription.EN_COURS_SAISIE,
        StatutInscription.EN_ATTENTE_PIECES,
    }:
        raise MetierError(
            "Les pièces ne peuvent plus être modifiées à ce stade.",
            code="DOSSIER_VERROUILLE",
            status_code=409,
        )

    try:
        type_document = TypeDocument(type_document)
    except ValueError as exc:
        raise MetierError(
            "Type de pièce inconnu.",
            code="TYPE_PIECE_INVALIDE",
            status_code=400,
        ) from exc

    type_mime = getattr(fichier, "content_type", "") or ""
    if type_mime not in TYPES_MIME_AUTORISES:
        raise MetierError(
            "Format de fichier non autorisé (PDF, JPEG ou PNG uniquement).",
            code="FORMAT_PIECE_INVALIDE",
            status_code=400,
            details={"type_mime": type_mime},
        )
    if fichier.size > TAILLE_MAX_PIECE:
        raise MetierError(
            "La pièce dépasse la taille maximale de 5 Mo.",
            code="PIECE_TROP_VOLUMINEUSE",
            status_code=400,
        )

    existante = inscription.pieces.filter(type_document=type_document).first()
    if existante is not None and existante.statut == StatutPiece.VALIDEE:
        raise MetierError(
            "Cette pièce a déjà été validée et ne peut plus être remplacée.",
            code="PIECE_DEJA_VALIDEE",
            status_code=409,
        )

    nom = get_valid_filename(Path(fichier.name).name)
    cle = f"pieces/{inscription.numero_dossier}/{uuid.uuid4().hex}_{nom}"
    cle_stockee = default_storage.save(cle, fichier)

    if existante is not None:
        existante.fichier_cle = cle_stockee
        existante.type_mime = type_mime
        existante.taille_octets = fichier.size
        existante.statut = StatutPiece.EN_ATTENTE
        existante.motif_rejet = ""
        existante.date_verification = None
        existante.save(
            update_fields=[
                "fichier_cle",
                "type_mime",
                "taille_octets",
                "statut",
                "motif_rejet",
                "date_verification",
                "updated_at",
            ]
        )
        piece = existante
    else:
        piece = PieceJustificative.objects.create(
            inscription=inscription,
            type_document=type_document,
            fichier_cle=cle_stockee,
            type_mime=type_mime,
            taille_octets=fichier.size,
        )

    journaliser(
        user,
        "PIECE_DEPOSEE",
        "PieceJustificative",
        piece.id,
        nouvelles={"type_document": type_document, "fichier": cle_stockee},
    )
    return piece


def verifier_piece(piece, statut, user, motif=""):
    if statut not in {StatutPiece.VALIDEE, StatutPiece.REJETEE}:
        raise MetierError(
            "Le statut doit être VALIDEE ou REJETEE.",
            code="STATUT_PIECE_INVALIDE",
            status_code=400,
        )
    if statut == StatutPiece.REJETEE and not (motif or "").strip():
        raise MetierError(
            "Un motif est obligatoire pour rejeter une pièce.",
            code="MOTIF_REQUIS",
            status_code=400,
        )
    if piece.inscription.statut in {StatutInscription.VALIDE, StatutInscription.REFUSE}:
        raise MetierError(
            "Le dossier est clôturé : ses pièces ne peuvent plus être contrôlées.",
            code="DOSSIER_VERROUILLE",
            status_code=409,
        )

    piece.statut = statut
    piece.motif_rejet = (motif or "").strip() if statut == StatutPiece.REJETEE else ""
    piece.date_verification = timezone.now()
    piece.save(
        update_fields=["statut", "motif_rejet", "date_verification", "updated_at"]
    )
    journaliser(
        user,
        "PIECE_VERIFIEE",
        "PieceJustificative",
        piece.id,
        nouvelles={"statut": statut, "motif": piece.motif_rejet},
    )
    return piece


# ---------------------------------------------------------------------------
# Réinscription
# ---------------------------------------------------------------------------


def _annee_cible(eleve, annee_demandee=None):
    """Année visée par la réinscription (fournie ou déduite de l'historique)."""
    if annee_demandee is not None:
        return annee_demandee

    derniere = (
        eleve.inscriptions.exclude(statut=StatutInscription.REFUSE)
        .select_related("annee_scolaire")
        .order_by("-annee_scolaire__date_debut", "-created_at")
        .first()
    )
    if derniere is None:
        raise MetierError(
            "Aucune inscription antérieure : utilisez le parcours de nouvelle inscription.",
            code="REINSCRIPTION_IMPOSSIBLE",
            status_code=400,
        )

    suivante = (
        AnneeScolaire.objects.filter(date_debut__gt=derniere.annee_scolaire.date_debut)
        .order_by("date_debut")
        .first()
    )
    if suivante is not None:
        return suivante
    return annee_courante()


def _eleve_par_matricule(matricule):
    eleve = Eleve.objects.filter(matricule__iexact=(matricule or "").strip()).first()
    if eleve is None:
        # Message volontairement générique : ne pas révéler l'existence d'un élève.
        raise MetierError(
            "Aucun élève ne correspond à ce matricule.",
            code="ELEVE_INTROUVABLE",
            status_code=404,
        )
    return eleve


def _verifier_lien_tuteur(eleve, tuteur):
    if tuteur is None:
        raise MetierError(
            "Aucun tuteur n'est associé à ce dossier.",
            code="TUTEUR_INTROUVABLE",
            status_code=404,
        )
    if not TuteurEleve.objects.filter(tuteur=tuteur, eleve=eleve).exists():
        # 404 générique : un parent ne doit pas pouvoir sonder les matricules.
        raise MetierError(
            "Aucun élève ne correspond à ce matricule.",
            code="ELEVE_INTROUVABLE",
            status_code=404,
        )


def _solde_anterieur(eleve, annee_cible):
    total = Decimal(0)
    anterieures = (
        eleve.inscriptions.exclude(statut=StatutInscription.REFUSE)
        .filter(annee_scolaire__date_debut__lt=annee_cible.date_debut)
    )
    for inscription in anterieures:
        try:
            solde = inscription.solde_restant()
        except Tarif.DoesNotExist:
            # Un tarif manquant ne doit pas bloquer la réinscription.
            solde = Decimal(0)
        if solde > 0:
            total += solde
    return total


def rechercher_reinscription(*, matricule, user, tuteur=None, annee_scolaire=None):
    """Retrouve un élève par matricule et prépare sa réinscription."""
    eleve = _eleve_par_matricule(matricule)

    if user.role == Role.PARENT:
        profil = tuteur or resoudre_tuteur(user)
        _verifier_lien_tuteur(eleve, profil)
    else:
        profil = tuteur

    cible = _annee_cible(eleve, annee_scolaire)

    # Le dossier précédent est le dernier dossier actif antérieur à l'année visée.
    precedente = (
        eleve.inscriptions.exclude(statut=StatutInscription.REFUSE)
        .filter(annee_scolaire__date_debut__lt=cible.date_debut)
        .select_related("annee_scolaire", "classe", "classe__niveau")
        .order_by("-annee_scolaire__date_debut", "-created_at")
        .first()
    )
    if precedente is None:
        raise MetierError(
            "Aucune inscription antérieure : utilisez le parcours de nouvelle inscription.",
            code="REINSCRIPTION_IMPOSSIBLE",
            status_code=400,
        )

    if precedente.decision_fin_annee == DecisionFinAnnee.REFUSE:
        raise MetierError(
            "La décision de fin d'année interdit la réinscription de cet élève.",
            code="DECISION_REFUSEE",
            status_code=409,
            details={"motif": precedente.motif_decision},
        )

    existante = (
        eleve.inscriptions.filter(annee_scolaire=cible)
        .exclude(statut=StatutInscription.REFUSE)
        .first()
    )

    classes = (
        Classe.objects.filter(annee_scolaire=cible)
        .select_related("niveau", "annee_scolaire")
        .order_by("niveau__ordre", "nom_classe")
    )

    options_precedentes = [
        {
            "option": choix.option_id,
            "libelle": choix.option.libelle,
            "quantite": choix.quantite,
            "taille": choix.taille,
            "prix_applique": choix.prix_applique,
        }
        for choix in precedente.options_choisies.select_related("option")
    ]

    return {
        "eleve": eleve,
        "tuteur": profil or precedente.tuteur,
        "inscription_precedente": precedente,
        "annee_scolaire": cible,
        "deja_inscrit": existante is not None,
        "inscription_existante": existante,
        "solde_anterieur": _solde_anterieur(eleve, cible),
        "classes": classes,
        "options_precedentes": options_precedentes,
    }


def creer_reinscription(
    *,
    user,
    matricule,
    classe,
    annee_scolaire=None,
    tuteur=None,
    eleve_donnees=None,
    options=None,
    accepter_liste_attente=False,
):
    """Crée la réinscription d'un élève identifié par son matricule."""
    recherche = rechercher_reinscription(
        matricule=matricule,
        user=user,
        tuteur=tuteur,
        annee_scolaire=annee_scolaire,
    )
    if recherche["deja_inscrit"]:
        existante = recherche["inscription_existante"]
        raise MetierError(
            "Cet élève est déjà réinscrit pour cette année scolaire.",
            code="DEJA_INSCRIT",
            status_code=409,
            details={
                "numero_dossier": existante.numero_dossier,
                "statut": existante.statut,
            },
        )

    eleve = recherche["eleve"]
    if eleve_donnees:
        champs = []
        for nom, valeur in eleve_donnees.items():
            if valeur is not None and hasattr(eleve, nom):
                setattr(eleve, nom, valeur)
                champs.append(nom)
        if champs:
            eleve.save(update_fields=[*champs, "updated_at"])

    tuteur_dossier = tuteur or recherche["inscription_precedente"].tuteur
    if user.role == Role.PARENT:
        tuteur_dossier = resoudre_tuteur(user)
        _verifier_lien_tuteur(eleve, tuteur_dossier)

    inscription = creer_inscription(
        user=user,
        eleve=eleve,
        tuteur=tuteur_dossier,
        classe=classe,
        annee_scolaire=recherche["annee_scolaire"],
        type_inscription=TypeInscription.REINSCRIPTION,
        etablissement_origine=recherche["inscription_precedente"].etablissement_origine,
        accepter_liste_attente=accepter_liste_attente,
        options=options,
    )
    journaliser(
        user,
        "REINSCRIPTION_CREEE",
        "Inscription",
        inscription.id,
        nouvelles={"matricule": eleve.matricule, "annee": str(inscription.annee_scolaire_id)},
    )
    return inscription


# ---------------------------------------------------------------------------
# Matricule
# ---------------------------------------------------------------------------


def assigner_matricule(inscription):
    """Attribue un matricule unique à l'élève lors de la validation."""
    eleve = inscription.eleve
    if eleve.matricule:
        return eleve.matricule

    annee = inscription.annee_scolaire.date_debut.year
    for _ in range(30):
        candidat = f"MAT-{annee}-{secrets.token_hex(3).upper()}"
        if not Eleve.objects.filter(matricule=candidat).exists():
            eleve.matricule = candidat
            eleve.save(update_fields=["matricule", "updated_at"])
            return candidat
    raise MetierError(
        "Impossible de générer un matricule unique.",
        code="MATRICULE_IMPOSSIBLE",
        status_code=500,
    )
