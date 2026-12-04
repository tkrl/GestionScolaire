import secrets
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.academics.models import Tranche
from apps.core.models import BaseModel, montant_field
from apps.enrollment.models import Inscription
from apps.payments.choices import ModePaiement, StatutPaiement, TypePaiement


class Paiement(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    inscription = models.ForeignKey(
        Inscription, on_delete=models.PROTECT, related_name="paiements"
    )
    tranche = models.ForeignKey(  # « règle »
        Tranche, on_delete=models.PROTECT, null=True, blank=True, related_name="paiements"
    )
    encaisse_par = models.ForeignKey(  # « encaisse » : vide pour un paiement en ligne
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="paiements_encaisses",
    )
    montant = montant_field()
    devise = models.CharField(max_length=3, default="XAF")
    type_paiement = models.CharField(max_length=20, choices=TypePaiement.choices)
    mode_paiement = models.CharField(max_length=20, choices=ModePaiement.choices)
    statut = models.CharField(
        max_length=20, choices=StatutPaiement.choices, default=StatutPaiement.EN_ATTENTE
    )
    reference_transaction = models.CharField(max_length=100, null=True, blank=True)
    date_paiement = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["statut"])]
        constraints = [
            # Garde-fou d'idempotence : une référence ne sert qu'une fois
            models.UniqueConstraint(
                fields=["reference_transaction"],
                condition=Q(is_deleted=False, reference_transaction__isnull=False),
                name="uniq_paiement_reference_actif",
            ),
            models.CheckConstraint(
                condition=Q(montant__gt=0), name="ck_paiement_montant_positif"
            ),
        ]

    def __str__(self):
        return f"{self.montant} {self.devise} ({self.get_statut_display()})"

    def save(self, *args, **kwargs):
        if self.statut == StatutPaiement.REUSSI and self.date_paiement is None:
            self.date_paiement = timezone.now()
        super().save(*args, **kwargs)


def _jeton_verification():
    return secrets.token_urlsafe(32)


class Recu(BaseModel):
    paiement = models.OneToOneField(Paiement, on_delete=models.PROTECT, related_name="recu")
    numero_recu = models.CharField(max_length=50, blank=True)
    jeton_verification = models.CharField(  # encodé dans le QR code
        max_length=64, unique=True, default=_jeton_verification
    )
    pdf_cle = models.CharField(max_length=500, blank=True)
    date_emission = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date_emission"]
        verbose_name = "reçu"
        verbose_name_plural = "reçus"
        constraints = [
            models.UniqueConstraint(
                fields=["numero_recu"],
                condition=Q(is_deleted=False),
                name="uniq_recu_numero_actif",
            ),
        ]

    def __str__(self):
        return self.numero_recu

    def save(self, *args, **kwargs):
        if not self.numero_recu:
            self.numero_recu = f"REC-{timezone.now():%Y%m%d}-{secrets.token_hex(3).upper()}"
        super().save(*args, **kwargs)


class JournalWebhookPaiement(BaseModel):
    paiement = models.ForeignKey(  # « confirmé par » (vide si référence inconnue)
        Paiement, on_delete=models.SET_NULL, null=True, blank=True, related_name="webhooks"
    )
    operateur = models.CharField(max_length=50)
    reference_transaction = models.CharField(max_length=100, db_index=True)
    contenu_recu = models.JSONField(default=dict)
    signature_valide = models.BooleanField(default=False)
    statut_traitement = models.CharField(max_length=30, default="RECU")
    date_reception = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date_reception"]
        verbose_name = "journal webhook paiement"
        verbose_name_plural = "journaux webhook paiement"

    def __str__(self):
        return f"{self.operateur} {self.reference_transaction}"
