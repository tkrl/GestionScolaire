import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import BaseModel
from apps.students.choices import Sexe


class Eleve(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    matricule = models.CharField(max_length=30, null=True, blank=True)  # attribué après admission
    nom = models.CharField(max_length=100)
    prenom = models.CharField(max_length=100)
    date_naissance = models.DateField()
    lieu_naissance = models.CharField(max_length=150)
    sexe = models.CharField(max_length=1, choices=Sexe.choices)
    nationalite = models.CharField(max_length=100)
    photo_cle = models.CharField(max_length=500, blank=True)  # clé du fichier (S3)

    tuteurs = models.ManyToManyField(
        "students.Tuteur", through="students.TuteurEleve", related_name="eleves"
    )  # « est responsable de »

    class Meta:
        ordering = ["nom", "prenom"]
        constraints = [
            models.UniqueConstraint(
                fields=["matricule"],
                condition=Q(is_deleted=False, matricule__isnull=False),
                name="uniq_eleve_matricule_actif",
            ),
        ]

    def __str__(self):
        return f"{self.prenom} {self.nom}"


class ContactUrgence(BaseModel):
    # Composition : le contact n'existe pas sans l'élève
    eleve = models.ForeignKey(Eleve, on_delete=models.CASCADE, related_name="contacts_urgence")
    nom = models.CharField(max_length=150)
    telephone = models.CharField(max_length=20)
    lien = models.CharField(max_length=50)
    habilite_recuperer = models.BooleanField(default=False)

    class Meta:
        verbose_name = "contact d'urgence"
        verbose_name_plural = "contacts d'urgence"

    def __str__(self):
        return f"{self.nom} ({self.lien})"


class Tuteur(BaseModel):
    """Profil tuteur d'un Utilisateur (spécialisation : même clé primaire)."""

    utilisateur = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="profil_tuteur",
    )
    numero = models.CharField(max_length=30, blank=True)
    profession = models.CharField(max_length=100, blank=True)
    adresse = models.CharField(max_length=255, blank=True)
    consentement_donnees = models.BooleanField(default=False)
    date_consentement = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["utilisateur__nom", "utilisateur__prenom"]

    def __str__(self):
        return str(self.utilisateur)

    def save(self, *args, **kwargs):
        if self.consentement_donnees and self.date_consentement is None:
            self.date_consentement = timezone.now()
        super().save(*args, **kwargs)


class TuteurEleve(BaseModel):
    """Classe d'association Tuteur ↔ Eleve."""

    tuteur = models.ForeignKey(Tuteur, on_delete=models.PROTECT, related_name="liens_eleves")
    eleve = models.ForeignKey(Eleve, on_delete=models.CASCADE, related_name="liens_tuteurs")
    lien_parente = models.CharField(max_length=50)
    est_principal = models.BooleanField(default=False)
    est_payeur = models.BooleanField(default=False)

    class Meta:
        verbose_name = "lien tuteur-élève"
        verbose_name_plural = "liens tuteur-élève"
        constraints = [
            models.UniqueConstraint(
                fields=["tuteur", "eleve"],
                condition=Q(is_deleted=False),
                name="uniq_tuteur_eleve_actif",
            ),
            # Un seul tuteur principal par élève
            models.UniqueConstraint(
                fields=["eleve"],
                condition=Q(est_principal=True, is_deleted=False),
                name="uniq_tuteur_principal_par_eleve",
            ),
        ]

    def __str__(self):
        return f"{self.tuteur} → {self.eleve} ({self.lien_parente})"
