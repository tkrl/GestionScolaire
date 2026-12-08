"""Permissions DRF basées sur le rôle de l'utilisateur.

L'administrateur (et le superutilisateur) est toujours autorisé.
Chaque vue peut surcharger ``roles_autorises`` pour préciser ses rôles.
"""

from rest_framework.permissions import BasePermission

from apps.accounts.choices import Role


class RoleAutorise(BasePermission):
    """Autorise les rôles listés dans ``roles_autorises`` (ou ``roles``)."""

    roles = ()
    message = "Votre rôle ne permet pas d'effectuer cette action."

    def has_permission(self, request, view):
        utilisateur = getattr(request, "user", None)
        if not utilisateur or not utilisateur.is_authenticated:
            return False
        if utilisateur.is_superuser or utilisateur.role == Role.ADMINISTRATEUR:
            return True
        roles = getattr(view, "roles_autorises", self.roles)
        return utilisateur.role in roles


class EstParent(RoleAutorise):
    roles = (Role.PARENT,)


class EstSecretariat(RoleAutorise):
    roles = (Role.SECRETARIAT,)


class EstCaisse(RoleAutorise):
    roles = (Role.CAISSE,)


class EstSecretariatOuCaisse(RoleAutorise):
    roles = (Role.SECRETARIAT, Role.CAISSE)


class EstStaffInscription(RoleAutorise):
    """Rôles habilités à contrôler/valider un dossier d'inscription."""

    roles = (Role.SECRETARIAT, Role.CAISSE)
