from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.audit.choices import StatutSauvegarde
from apps.core.models import BaseModel


class JournalConnexion(BaseModel):
    utilisateur = models.ForeignKey(  # « ouvre » : vide si l'email est inconnu
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="journaux_connexion",
    )
    email_tente = models.CharField(max_length=254)
    methode = models.CharField(max_length=30)  # ex. EMAIL_MOT_DE_PASSE, GOOGLE, OTP
    adresse_ip = models.GenericIPAddressField(null=True, blank=True)
    navigateur = models.CharField(max_length=255, blank=True)
    succes = models.BooleanField(default=False)
    date_connexion = models.DateTimeField(default=timezone.now)
    date_deconnexion = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date_connexion"]
        indexes = [models.Index(fields=["email_tente", "date_connexion"])]
        verbose_name = "journal de connexion"
        verbose_name_plural = "journaux de connexion"

    def __str__(self):
        return f"{self.email_tente} ({'OK' if self.succes else 'échec'})"


class JournalActivite(BaseModel):
    utilisateur = models.ForeignKey(  # « effectue » : vide pour une action système
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="journaux_activite",
    )
    action = models.CharField(max_length=100)
    entite_concernee = models.CharField(max_length=100)
    entite_id = models.CharField(max_length=64)
    anciennes_valeurs = models.JSONField(null=True, blank=True)
    nouvelles_valeurs = models.JSONField(null=True, blank=True)
    adresse_ip = models.GenericIPAddressField(null=True, blank=True)
    date_action = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date_action"]
        indexes = [models.Index(fields=["entite_concernee", "entite_id"])]
        verbose_name = "journal d'activité"
        verbose_name_plural = "journaux d'activité"

    def __str__(self):
        return f"{self.action} {self.entite_concernee}#{self.entite_id}"


class Sauvegarde(BaseModel):
    declenchee_par = models.ForeignKey(  # « déclenche » : vide si automatique
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sauvegardes",
    )
    date_debut = models.DateTimeField(default=timezone.now)
    date_fin = models.DateTimeField(null=True, blank=True)
    taille_mo = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    statut = models.CharField(
        max_length=20, choices=StatutSauvegarde.choices, default=StatutSauvegarde.EN_COURS
    )
    cle_fichier = models.CharField(max_length=500, blank=True)
    est_automatique = models.BooleanField(default=False)

    class Meta:
        ordering = ["-date_debut"]

    def __str__(self):
        return f"Sauvegarde {self.date_debut:%Y-%m-%d %H:%M} ({self.statut})"
