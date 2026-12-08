"""Routes REST des inscriptions, pièces et réinscriptions."""

from django.urls import path

from apps.enrollment import views

urlpatterns = [
    # Référentiel
    path("classes/", views.ClasseListView.as_view(), name="classes-liste"),
    # Inscriptions
    path(
        "inscriptions/",
        views.InscriptionListCreateView.as_view(),
        name="inscriptions-liste-creation",
    ),
    path(
        "inscriptions/<uuid:pk>/",
        views.InscriptionDetailView.as_view(),
        name="inscription-detail",
    ),
    path(
        "inscriptions/<uuid:pk>/soumettre/",
        views.InscriptionSoumettreView.as_view(),
        name="inscription-soumettre",
    ),
    path(
        "inscriptions/<uuid:pk>/verifier/",
        views.InscriptionVerifierView.as_view(),
        name="inscription-verifier",
    ),
    path(
        "inscriptions/<uuid:pk>/refuser/",
        views.InscriptionRefuserView.as_view(),
        name="inscription-refuser",
    ),
    path(
        "inscriptions/<uuid:pk>/liste-attente/",
        views.InscriptionListeAttenteView.as_view(),
        name="inscription-liste-attente",
    ),
    path(
        "inscriptions/<uuid:pk>/promouvoir/",
        views.InscriptionPromouvoirView.as_view(),
        name="inscription-promouvoir",
    ),
    path(
        "inscriptions/<uuid:pk>/pieces/",
        views.PieceListCreateView.as_view(),
        name="inscription-pieces",
    ),
    path(
        "pieces/<uuid:pk>/verifier/",
        views.PieceVerifyView.as_view(),
        name="piece-verifier",
    ),
    # Réinscriptions
    path(
        "reinscriptions/rechercher/",
        views.ReinscriptionRechercheView.as_view(),
        name="reinscription-rechercher",
    ),
    path(
        "reinscriptions/",
        views.ReinscriptionCreateView.as_view(),
        name="reinscription-creer",
    ),
]
