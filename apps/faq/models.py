from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class CategorieFaq(BaseModel):
    libelle = models.CharField(max_length=150)
    ordre = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["ordre", "libelle"]
        verbose_name = "catégorie de FAQ"
        verbose_name_plural = "catégories de FAQ"

    def __str__(self):
        return self.libelle


class Faq(BaseModel):
    categorie = models.ForeignKey(
        CategorieFaq, on_delete=models.PROTECT, related_name="questions"
    )
    auteur = models.ForeignKey(  # « rédige »
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="faqs"
    )
    question = models.CharField(max_length=500)
    reponse = models.TextField()
    langue = models.CharField(max_length=5, default="fr")
    est_publie = models.BooleanField(default=False)
    ordre = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["categorie__ordre", "ordre"]
        verbose_name = "FAQ"
        verbose_name_plural = "FAQ"

    def __str__(self):
        return self.question

    def publier(self):
        self.est_publie = True
        self.save(update_fields=["est_publie", "updated_at"])

    def depublier(self):
        self.est_publie = False
        self.save(update_fields=["est_publie", "updated_at"])
