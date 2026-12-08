"""Exceptions métier partagées par les services.

Les services ne dépendent pas de DRF : ils lèvent ``MetierError`` et les vues
la convertissent en réponse JSON ``{"detail": ..., "code": ...}``.
"""


class MetierError(Exception):
    """Erreur fonctionnelle attendue (règle métier non respectée)."""

    def __init__(self, message, code="ERREUR_METIER", status_code=400, details=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}
