from django.db import models


class TypeInscription(models.TextChoices):
    NOUVELLE = "NOUVELLE", "Nouvelle inscription"
    REINSCRIPTION = "REINSCRIPTION", "Réinscription"


class StatutInscription(models.TextChoices):
    EN_COURS_SAISIE = "EN_COURS_SAISIE", "En cours de saisie"
    EN_ATTENTE_PIECES = "EN_ATTENTE_PIECES", "En attente de pièces"
    EN_ATTENTE_PAIEMENT = "EN_ATTENTE_PAIEMENT", "En attente de paiement"
    VALIDE = "VALIDE", "Validée"
    REFUSE = "REFUSE", "Refusée"
    LISTE_ATTENTE = "LISTE_ATTENTE", "Liste d'attente"


class TypeDocument(models.TextChoices):
    ACTE_NAISSANCE = "ACTE_NAISSANCE", "Acte de naissance"
    CERTIFICAT_MEDICAL = "CERTIFICAT_MEDICAL", "Certificat médical"
    CARNET_VACCINATION = "CARNET_VACCINATION", "Carnet de vaccination"
    BULLETIN = "BULLETIN", "Bulletin"
    PHOTO = "PHOTO", "Photo"


class StatutPiece(models.TextChoices):
    EN_ATTENTE = "EN_ATTENTE", "En attente"
    VALIDEE = "VALIDEE", "Validée"
    REJETEE = "REJETEE", "Rejetée"


class DecisionFinAnnee(models.TextChoices):
    ADMIS = "ADMIS", "Admis"
    REDOUBLE = "REDOUBLE", "Redouble"
    REFUSE = "REFUSE", "Refusé"

