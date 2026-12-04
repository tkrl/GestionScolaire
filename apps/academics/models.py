import uuid

from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.core.models import BaseModel, montant_field


class AnneeScolaire(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    libelle = models.CharField(max_length=20)
    date_debut = models.DateField()
    date_fin = models.DateField()
    est_courante = models.BooleanField(default=False)

    class Meta:
        ordering = ["-date_debut"]
        verbose_name = "année scolaire"
        verbose_name_plural = "années scolaires"
        constraints = [
            models.UniqueConstraint(
                fields=["libelle"],
                condition=Q(is_deleted=False),
                name="uniq_annee_scolaire_libelle_actif",
            ),
            # Une seule année courante à la fois
            models.UniqueConstraint(
                fields=["est_courante"],
                condition=Q(est_courante=True, is_deleted=False),
                name="uniq_annee_scolaire_courante",
            ),
            models.CheckConstraint(
                condition=Q(date_fin__gt=F("date_debut")),
                name="ck_annee_scolaire_dates",
            ),
        ]

    def __str__(self):
        return self.libelle

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.est_courante:
                type(self).objects.exclude(pk=self.pk).filter(est_courante=True).update(
                    est_courante=False, updated_at=timezone.now()
                )
            super().save(*args, **kwargs)


class Niveau(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    libelle = models.CharField(max_length=100)
    ordre = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["ordre", "libelle"]
        constraints = [
            models.UniqueConstraint(
                fields=["libelle"],
                condition=Q(is_deleted=False),
                name="uniq_niveau_libelle_actif",
            ),
        ]

    def __str__(self):
        return self.libelle


class Classe(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    niveau = models.ForeignKey(Niveau, on_delete=models.PROTECT, related_name="classes")  # regroupe
    annee_scolaire = models.ForeignKey(
        AnneeScolaire, on_delete=models.PROTECT, related_name="classes"
    )  # contient
    nom_classe = models.CharField(max_length=100)
    capacite_max = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["niveau__ordre", "nom_classe"]
        constraints = [
            models.UniqueConstraint(
                fields=["annee_scolaire", "niveau", "nom_classe"],
                condition=Q(is_deleted=False),
                name="uniq_classe_nom_annee_niveau_actif",
            ),
            models.CheckConstraint(
                condition=Q(capacite_max__gt=0), name="ck_classe_capacite_positive"
            ),
        ]

    def __str__(self):
        return f"{self.nom_classe} ({self.annee_scolaire})"

    def places_restantes(self) -> int:
        """Capacité moins les inscriptions qui occupent une place.

        Règle supposée : une place est occupée dès EN_ATTENTE_PAIEMENT et jusqu'à VALIDE.
        """
        from apps.enrollment.choices import StatutInscription

        occupees = self.inscriptions.filter(
            statut__in=[StatutInscription.EN_ATTENTE_PAIEMENT, StatutInscription.VALIDE]
        ).count()
        return max(self.capacite_max - occupees, 0)


class Tarif(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    niveau = models.ForeignKey(Niveau, on_delete=models.PROTECT, related_name="tarifs")
    annee_scolaire = models.ForeignKey(
        AnneeScolaire, on_delete=models.PROTECT, related_name="tarifs"
    )
    frais_inscription = montant_field()
    frais_reinscription = montant_field()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["niveau", "annee_scolaire"],
                condition=Q(is_deleted=False),
                name="uniq_tarif_niveau_annee_actif",
            ),
        ]

    def __str__(self):
        return f"Tarif {self.niveau} / {self.annee_scolaire}"


class OptionAnnexe(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tarif = models.ForeignKey(Tarif, on_delete=models.PROTECT, related_name="options")  # propose
    libelle = models.CharField(max_length=150)
    prix = montant_field()
    est_obligatoire = models.BooleanField(default=False)

    class Meta:
        ordering = ["libelle"]

    def __str__(self):
        return self.libelle


class Tranche(BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Composition : les tranches disparaissent avec leur tarif (« se paie en », 1..*)
    tarif = models.ForeignKey(Tarif, on_delete=models.CASCADE, related_name="tranches")
    libelle = models.CharField(max_length=100)
    ordre = models.PositiveSmallIntegerField()
    montant = montant_field()
    date_limite = models.DateField()

    class Meta:
        ordering = ["tarif", "ordre"]
        constraints = [
            models.UniqueConstraint(
                fields=["tarif", "ordre"],
                condition=Q(is_deleted=False),
                name="uniq_tranche_ordre_par_tarif_actif",
            ),
        ]

    def __str__(self):
        return f"{self.libelle} ({self.montant})"
