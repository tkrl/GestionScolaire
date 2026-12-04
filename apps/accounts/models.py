import hmac
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.utils import timezone

from apps.accounts.choices import Role
from apps.core.choices import Canal
from apps.core.models import BaseModel, SoftDeleteManager


class UtilisateurManager(SoftDeleteManager, BaseUserManager):
    def _creer(self, email, password, **extra):
        if not email:
            raise ValueError("L'adresse email est obligatoire.")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()  # compte OAuth
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_superuser", False)
        return self._creer(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault("is_superuser", True)
        extra.setdefault("role", Role.ADMINISTRATEUR)
        if extra["is_superuser"] is not True:
            raise ValueError("Un superuser doit avoir is_superuser=True.")
        return self._creer(email, password, **extra)


class Utilisateur(AbstractBaseUser, PermissionsMixin, BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    telephone = models.CharField(max_length=20, blank=True, db_index=True)
    nom = models.CharField(max_length=100)
    prenom = models.CharField(max_length=100)
    # motDePasseHash  -> champ `password` d'AbstractBaseUser
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.PARENT)
    a2fa_active = models.BooleanField(default=False)
    fournisseur_oauth = models.CharField(max_length=50, blank=True)  # ex. "google"
    is_active = models.BooleanField(default=True)  # estActif
    # derniereConnexion -> champ `last_login` d'AbstractBaseUser

    objects = UtilisateurManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["nom", "prenom"]

    class Meta:
        ordering = ["nom", "prenom"]
        indexes = [models.Index(fields=["role"])]

    def __str__(self):
        return f"{self.prenom} {self.nom}".strip() or self.email

    @property
    def est_actif(self):
        return self.is_active

    @property
    def derniere_connexion(self):
        return self.last_login

    @property
    def is_staff(self):
        """Accès à l'admin Django réservé aux administrateurs."""
        return self.is_superuser or self.role == Role.ADMINISTRATEUR

    def authentifier(self, mot_de_passe: str) -> bool:
        """Vérifie le mot de passe (faux si compte inactif, supprimé ou sans mot de passe)."""
        return (
            self.is_active
            and not self.is_deleted
            and self.has_usable_password()
            and self.check_password(mot_de_passe)
        )

    def verifier_otp(self, code: str) -> bool:
        """Compare `code` au dernier OTP valide ; l'OTP est consommé en cas de succès."""
        otp = (
            self.codes_otp.filter(est_utilise=False, date_expiration__gt=timezone.now())
            .order_by("-created_at")
            .first()
        )
        if otp is None or not hmac.compare_digest(otp.code_hash, CodeOtp.hash_code(code)):
            return False
        otp.est_utilise = True
        otp.save(update_fields=["est_utilise", "updated_at"])
        return True


class CodeOtp(BaseModel):
    utilisateur = models.ForeignKey(
        Utilisateur, on_delete=models.CASCADE, related_name="codes_otp"
    )
    code_hash = models.CharField(max_length=64)
    canal = models.CharField(max_length=10, choices=Canal.choices)
    date_expiration = models.DateTimeField()
    est_utilise = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["utilisateur", "est_utilise", "date_expiration"])]

    def __str__(self):
        return f"OTP {self.canal} de {self.utilisateur_id}"

    @property
    def est_valide(self) -> bool:
        return not self.est_utilise and self.date_expiration > timezone.now()

    @staticmethod
    def hash_code(code: str) -> str:
        return hmac.new(settings.SECRET_KEY.encode(), code.encode(), "sha256").hexdigest()

    @classmethod
    def generer(cls, utilisateur, canal, duree=timedelta(minutes=5), longueur=6):
        """Crée un OTP. Retourne (otp, code_en_clair) ; le clair n'est jamais stocké."""
        utilisateur.codes_otp.filter(est_utilise=False).update(
            est_utilise=True, updated_at=timezone.now()
        )
        code = "".join(secrets.choice("0123456789") for _ in range(longueur))
        otp = cls.objects.create(
            utilisateur=utilisateur,
            code_hash=cls.hash_code(code),
            canal=canal,
            date_expiration=timezone.now() + duree,
        )
        return otp, code
