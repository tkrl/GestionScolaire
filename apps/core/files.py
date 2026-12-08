"""Utilitaires fichiers (URL publique d'une clé de stockage)."""

from django.core.files.storage import default_storage


def url_fichier(cle):
    """Retourne l'URL du fichier si elle est constructible, sinon ``None``."""
    if not cle:
        return None
    try:
        return default_storage.url(cle)
    except (ValueError, NotImplementedError, AttributeError):
        return None
