"""Routes REST des paiements et reçus."""

from django.urls import path

from apps.payments import views

urlpatterns = [
    path("paiements/", views.PaiementListView.as_view(), name="paiements-liste"),
    path(
        "paiements/initier/",
        views.PaiementInitierView.as_view(),
        name="paiement-initier",
    ),
    path(
        "paiements/webhook/",
        views.PaiementWebhookView.as_view(),
        name="paiement-webhook",
    ),
    path(
        "paiements/guichet/",
        views.PaiementGuichetView.as_view(),
        name="paiement-guichet",
    ),
    path("recus/<uuid:pk>/", views.RecuDetailView.as_view(), name="recu-detail"),
    path(
        "recus/verifier/<str:jeton>/",
        views.RecuVerificationView.as_view(),
        name="recu-verifier",
    ),
]
