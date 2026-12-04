from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.choices import Canal
from apps.core.models import BaseModel
from apps.enrollment.models import Inscription
from apps.notifications.choices import StatutEnvoi


class Notification(BaseModel):
    destinataire = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    inscription = models.ForeignKey(  # « concerne »
        Inscription, on_delete=models.SET_NULL, null=True, blank=True, related_name="notifications"
    )
    type_notification = models.CharField(max_length=50)  # ex. INSCRIPTION_VALIDEE
    message = models.TextField()
    lue = models.BooleanField(default=False)
    date_creation = models.DateTimeField(default=timezone.now)  # redondant avec created_at

    class Meta:
        ordering = ["-date_creation"]
        indexes = [models.Index(fields=["destinataire", "lue"])]

    def __str__(self):
        return f"{self.type_notification} → {self.destinataire_id}"


class EnvoiNotification(BaseModel):
    notification = models.ForeignKey(  # composition « est envoyée via »
        Notification, on_delete=models.CASCADE, related_name="envois"
    )
    canal = models.CharField(max_length=10, choices=Canal.choices)
    destinataire = models.CharField(max_length=255)  # numéro ou adresse email
    fournisseur = models.CharField(max_length=50, blank=True)
    reference_fournisseur = models.CharField(max_length=100, blank=True)
    statut = models.CharField(
        max_length=20, choices=StatutEnvoi.choices, default=StatutEnvoi.EN_ATTENTE
    )
    nombre_tentatives = models.PositiveSmallIntegerField(default=0)
    message_erreur = models.TextField(blank=True)
    date_envoi = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["statut"])]
        verbose_name = "envoi de notification"
        verbose_name_plural = "envois de notification"

    def __str__(self):
        return f"{self.canal} → {self.destinataire} ({self.statut})"

    def renvoyer(self):
        """Remet un envoi en échec dans la file, pour reprise par la tâche d'envoi."""
        if self.statut != StatutEnvoi.ECHEC:
            raise ValueError("Seul un envoi en échec peut être renvoyé.")
        self.statut = StatutEnvoi.EN_ATTENTE
        self.save(update_fields=["statut", "updated_at"])

    def marquer_envoye(self, reference_fournisseur=""):
        self.statut = StatutEnvoi.ENVOYE
        self.nombre_tentatives += 1
        self.date_envoi = timezone.now()
        self.message_erreur = ""
        if reference_fournisseur:
            self.reference_fournisseur = reference_fournisseur
        self.save(
            update_fields=[
                "statut", "nombre_tentatives", "date_envoi",
                "message_erreur", "reference_fournisseur", "updated_at",
            ]
        )

    def marquer_echec(self, message_erreur=""):
        self.statut = StatutEnvoi.ECHEC
        self.nombre_tentatives += 1
        self.message_erreur = message_erreur
        self.save(update_fields=["statut", "nombre_tentatives", "message_erreur", "updated_at"])
