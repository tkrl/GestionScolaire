from django.db import models


class StatutSauvegarde(models.TextChoices):
    EN_COURS = "EN_COURS", "En cours"
    REUSSIE = "REUSSIE", "Réussie"
    ECHOUEE = "ECHOUEE", "Échouée"
