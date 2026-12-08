import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Max, Q, Sum
from django.utils import timezone

from apps.academics.models import AnneeScolaire, Classe, OptionAnnexe, Tarif
from apps.core.models import BaseModel, montant_field
from apps.enrollment.choices import (
    DecisionFinAnnee,
    StatutInscription,
    StatutPiece,
    TypeDocument,
    TypeInscription,
)
from apps.students.models import Eleve, Tuteur

S = StatutInscription

# Transitions autorisées (à ajuster selon vos règles métier)
TRANSITIONS = {
    S.EN_COURS_SAISIE: {S.EN_ATTENTE_PIECES, S.LISTE_ATTENTE},
    S.EN_ATTENTE_PIECES: {S.EN_ATTENTE_PAIEMENT, S.LISTE_ATTENTE, S.REFUSE},
    S.EN_ATTENTE_PAIEMENT: {S.VALIDE, S.LISTE_ATTENTE, S.REFUSE},
    S.LISTE_ATTENTE: {S.EN_ATTENTE_PAIEMENT, S.REFUSE},
    S.VALIDE: set(),
    S.REFUSE: set(),
}


class Inscription(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    numero_dossier = models.CharField(max_length=30, blank=True)
    eleve = models.ForeignKey(Eleve, on_delete=models.PROTECT, related_name="inscriptions")
    tuteur = models.ForeignKey(  # « dépose »
        Tuteur, on_delete=models.PROTECT, related_name="inscriptions"
    )
    annee_scolaire = models.ForeignKey(
        AnneeScolaire, on_delete=models.PROTECT, related_name="inscriptions"
    )
    classe = models.ForeignKey(  # AJOUT hors diagramme
        Classe, on_delete=models.PROTECT, related_name="inscriptions"
    )
    type_inscription = models.CharField(
        max_length=20, choices=TypeInscription.choices, default=TypeInscription.NOUVELLE
    )
    statut = models.CharField(
        max_length=30, choices=StatutInscription.choices, default=S.EN_COURS_SAISIE
    )
    motif_refus = models.TextField(blank=True)
    rang_liste_attente = models.PositiveIntegerField(null=True, blank=True)
    etablissement_origine = models.CharField(max_length=200, blank=True)
    date_soumission = models.DateTimeField(null=True, blank=True)
    decision_fin_annee = models.CharField(
        max_length=20, choices=DecisionFinAnnee.choices, blank=True
    )
    motif_decision = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["statut", "annee_scolaire"])]
        constraints = [
            models.UniqueConstraint(
                fields=["numero_dossier"],
                condition=Q(is_deleted=False),
                name="uniq_inscription_numero_dossier_actif",
            ),
            # Une inscription active par élève et par année (les refusées ne comptent pas)
            models.UniqueConstraint(
                fields=["eleve", "annee_scolaire"],
                condition=Q(is_deleted=False) & ~Q(statut=S.REFUSE),
                name="uniq_inscription_eleve_annee_active",
            ),
        ]

    def __str__(self):
        return f"{self.numero_dossier} - {self.eleve}"

    def clean(self):
        super().clean()
        if (
            self.classe_id
            and self.annee_scolaire_id
            and self.classe.annee_scolaire_id != self.annee_scolaire_id
        ):
            raise ValidationError(
                {"classe": "La classe n'appartient pas à l'année scolaire de l'inscription."}
            )

    def save(self, *args, **kwargs):
        if not self.numero_dossier:
            self.numero_dossier = f"INS-{uuid.uuid4().hex[:10].upper()}"  # format à définir
        super().save(*args, **kwargs)

    # --- Workflow -------------------------------------------------------

    @transaction.atomic
    def changer_statut(self, nouveau, motif="", **champs):
        """Applique une transition autorisée et l'historise."""
        nouveau = StatutInscription(nouveau)
        if nouveau not in TRANSITIONS[StatutInscription(self.statut)]:
            raise ValidationError(f"Transition interdite : {self.statut} → {nouveau.value}.")
        ancien = self.statut
        self.statut = nouveau
        for nom, valeur in champs.items():
            setattr(self, nom, valeur)
        self.save(update_fields=["statut", "updated_at", *champs])
        HistoriqueStatut.objects.create(
            inscription=self, ancien_statut=ancien, nouveau_statut=nouveau, motif=motif
        )

    def soumettre(self):
        self.changer_statut(S.EN_ATTENTE_PIECES, date_soumission=timezone.now())

    def valider(self):
        self.changer_statut(S.VALIDE)

    def refuser(self, motif: str):
        if not motif or not motif.strip():
            raise ValidationError("Le motif du refus est obligatoire.")
        self.changer_statut(S.REFUSE, motif=motif, motif_refus=motif)

    def mettre_en_liste_attente(self):
        dernier = Inscription.objects.filter(
            classe=self.classe, annee_scolaire=self.annee_scolaire, statut=S.LISTE_ATTENTE
        ).aggregate(m=Max("rang_liste_attente"))["m"] or 0
        self.changer_statut(S.LISTE_ATTENTE, rang_liste_attente=dernier + 1)

    # --- Montants -------------------------------------------------------

    def montant_total_du(self) -> Decimal:
        """Frais du tarif (selon le type) + options choisies.

        Lève Tarif.DoesNotExist si aucun tarif n'existe pour ce niveau et cette année.
        """
        tarif = Tarif.objects.get(
            niveau_id=self.classe.niveau_id, annee_scolaire_id=self.annee_scolaire_id
        )
        frais = (
            tarif.frais_inscription
            if self.type_inscription == TypeInscription.NOUVELLE
            else tarif.frais_reinscription
        )
        options = self.options_choisies.aggregate(
            total=Sum(
                ExpressionWrapper(
                    F("prix_applique") * F("quantite"),
                    output_field=DecimalField(max_digits=14, decimal_places=2),
                )
            )
        )["total"] or Decimal("0")
        return frais + options

    def montant_paye(self) -> Decimal:
        from apps.payments.choices import StatutPaiement

        total = self.paiements.filter(statut=StatutPaiement.REUSSI).aggregate(
            total=Sum("montant")
        )["total"]
        return total or Decimal("0")

    def solde_restant(self) -> Decimal:
        return self.montant_total_du() - self.montant_paye()


class PieceJustificative(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    inscription = models.ForeignKey(  # composition
        Inscription, on_delete=models.CASCADE, related_name="pieces"
    )
    type_document = models.CharField(max_length=30, choices=TypeDocument.choices)
    fichier_cle = models.CharField(max_length=500)  # clé du fichier (S3)
    type_mime = models.CharField(max_length=100)
    taille_octets = models.PositiveBigIntegerField()
    statut = models.CharField(
        max_length=20, choices=StatutPiece.choices, default=StatutPiece.EN_ATTENTE
    )
    motif_rejet = models.TextField(blank=True)
    date_verification = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["type_document", "-created_at"]
        verbose_name = "pièce justificative"
        verbose_name_plural = "pièces justificatives"

    def __str__(self):
        return f"{self.get_type_document_display()} ({self.get_statut_display()})"


class HistoriqueStatut(BaseModel):
    inscription = models.ForeignKey(  # composition
        Inscription, on_delete=models.CASCADE, related_name="historique"
    )
    ancien_statut = models.CharField(
        max_length=30, choices=StatutInscription.choices, blank=True
    )
    nouveau_statut = models.CharField(max_length=30, choices=StatutInscription.choices)
    motif = models.TextField(blank=True)
    date_changement = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["date_changement", "id"]
        verbose_name = "historique de statut"
        verbose_name_plural = "historiques de statut"

    def __str__(self):
        return f"{self.ancien_statut or '∅'} → {self.nouveau_statut}"


class InscriptionOption(BaseModel):
    inscription = models.ForeignKey(
        Inscription, on_delete=models.CASCADE, related_name="options_choisies"
    )
    option = models.ForeignKey(
        OptionAnnexe, on_delete=models.PROTECT, related_name="inscriptions_options"
    )
    quantite = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    taille = models.CharField(max_length=20, blank=True)  # ex. taille d'uniforme
    prix_applique = montant_field(blank=True)  # prix figé au moment du choix

    class Meta:
        verbose_name = "option d'inscription"
        verbose_name_plural = "options d'inscription"
        constraints = [
            models.UniqueConstraint(
                fields=["inscription", "option", "taille"],
                condition=Q(is_deleted=False),
                name="uniq_inscription_option_taille_actif",
            ),
            models.CheckConstraint(
                condition=Q(quantite__gt=0), name="ck_inscription_option_quantite"
            ),
        ]

    def __str__(self):
        return f"{self.option} x{self.quantite}"

    def save(self, *args, **kwargs):
        if self.prix_applique is None:
            self.prix_applique = self.option.prix
        super().save(*args, **kwargs)
