from django.db import models


class Role(models.TextChoices):
    PARENT = "PARENT", "Parent"
    SECRETARIAT = "SECRETARIAT", "Secrétariat"
    CAISSE = "CAISSE", "Caisse"
    ADMINISTRATEUR = "ADMINISTRATEUR", "Administrateur"
