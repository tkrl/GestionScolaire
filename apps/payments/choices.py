from django.db import models


class ModePaiement(models.TextChoices):
    MTN_MOMO = "MTN_MOMO", "MTN Mobile Money"
    ORANGE_MONEY = "ORANGE_MONEY", "Orange Money"
    CARTE = "CARTE", "Carte bancaire"
    ESPECES = "ESPECES", "Espèces"


class StatutPaiement(models.TextChoices):
    EN_ATTENTE = "EN_ATTENTE", "En attente"
    REUSSI = "REUSSI", "Réussi"
    ECHOUE = "ECHOUE", "Échoué"
    ANNULE = "ANNULE", "Annulé"


class TypePaiement(models.TextChoices):
    INSCRIPTION = "INSCRIPTION", "Frais d'inscription"
    TRANCHE = "TRANCHE", "Tranche"
    OPTION = "OPTION", "Option"
