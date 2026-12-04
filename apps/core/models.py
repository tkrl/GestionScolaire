from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class SoftDeleteQuerySet(models.QuerySet):
    """delete() marque les lignes comme supprimées au lieu de les effacer."""

    def delete(self):
        return self.update(is_deleted=True, updated_at=timezone.now())

    def hard_delete(self):
        return super().delete()

    def restore(self):
        return self.update(is_deleted=False, updated_at=timezone.now())


class SoftDeleteManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    """Manager par défaut : exclut les lignes supprimées."""

    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class AllObjectsManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    """Inclut les lignes supprimées (corbeille, restauration, audit)."""


class BaseModel(models.Model):
    is_deleted = models.BooleanField("supprimé", default=False, db_index=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        """Suppression logique."""
        self.is_deleted = True
        self.save(update_fields=["is_deleted", "updated_at"])
        return 1, {self._meta.label: 1}

    def hard_delete(self, using=None, keep_parents=False):
        """Suppression physique, à réserver aux cas exceptionnels."""
        return super().delete(using=using, keep_parents=keep_parents)

    def restore(self):
        self.is_deleted = False
        self.save(update_fields=["is_deleted", "updated_at"])


def montant_field(**kwargs):
    """Montant décimal positif ou nul (12 chiffres, 2 décimales)."""
    kwargs.setdefault("max_digits", 12)
    kwargs.setdefault("decimal_places", 2)
    kwargs.setdefault("validators", [MinValueValidator(0)])
    return models.DecimalField(**kwargs)
