def set_oauth_provider(backend, user=None, *args, **kwargs):
    """Mémorise le fournisseur social utilisé pour la connexion."""
    if not user:
        return

    provider = "google" if backend.name.startswith("google") else backend.name
    if user.fournisseur_oauth != provider:
        user.fournisseur_oauth = provider
        user.save(update_fields=["fournisseur_oauth", "updated_at"])
