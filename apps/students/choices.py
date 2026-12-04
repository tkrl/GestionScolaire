from django.db import models


class Sexe(models.TextChoices):
    M = "M", "Masculin"
    F = "F", "Féminin"
