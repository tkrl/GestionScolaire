"""Tests de l'API REST paiements (en ligne, webhook, guichet, reçus).

Lancement :
    cd inscription-univ
    .venv/bin/python manage.py test apps.payments.tests_api
"""

from datetime import date
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APITestCase

from apps.academics.models import AnneeScolaire, Classe, Niveau, Tarif, Tranche
from apps.accounts.models import Utilisateur
from apps.enrollment.choices import StatutInscription, TypeInscription
from apps.enrollment.models import Inscription
from apps.notifications.models import Notification
from apps.payments.choices import ModePaiement, StatutPaiement, TypePaiement
from apps.payments.models import JournalWebhookPaiement, Paiement, Recu
from apps.students.models import Eleve, Tuteur


class BasePaiementApiTests(APITestCase):
    def setUp(self):
        self.parent = Utilisateur.objects.create_user(
            email="parent@example.com",
            password="Motdepasse123!",
            nom="Dupont",
            prenom="Jean",
            role="PARENT",
        )
        self.tuteur = Tuteur.objects.create(
            utilisateur=self.parent, consentement_donnees=True
        )
        self.caisse = Utilisateur.objects.create_user(
            email="caisse@example.com",
            password="Motdepasse123!",
            nom="Caisse",
            prenom="École",
            role="CAISSE",
        )
        self.autre_parent = Utilisateur.objects.create_user(
            email="autre@example.com",
            password="Motdepasse123!",
            nom="Autre",
            prenom="Parent",
            role="PARENT",
        )
        self.autre_tuteur = Tuteur.objects.create(utilisateur=self.autre_parent)

        self.annee = AnneeScolaire.objects.create(
            libelle="2025-2026",
            date_debut=date(2025, 9, 1),
            date_fin=date(2026, 6, 30),
            est_courante=True,
        )
        self.niveau = Niveau.objects.create(libelle="CP", ordre=1)
        self.classe = Classe.objects.create(
            niveau=self.niveau,
            annee_scolaire=self.annee,
            nom_classe="CP A",
            capacite_max=25,
        )
        self.tarif = Tarif.objects.create(
            niveau=self.niveau,
            annee_scolaire=self.annee,
            frais_inscription=Decimal("200.00"),
            frais_reinscription=Decimal("100.00"),
        )
        self.tranche = Tranche.objects.create(
            tarif=self.tarif,
            libelle="1ère tranche",
            ordre=1,
            montant=Decimal("100.00"),
            date_limite=date(2025, 10, 15),
        )
        self.eleve = Eleve.objects.create(
            nom="Martin",
            prenom="Alice",
            date_naissance=date(2015, 6, 15),
            lieu_naissance="Douala",
            sexe="F",
            nationalite="Camerounaise",
        )
        self.inscription = Inscription.objects.create(
            eleve=self.eleve,
            tuteur=self.tuteur,
            annee_scolaire=self.annee,
            classe=self.classe,
            type_inscription=TypeInscription.NOUVELLE,
            statut=StatutInscription.EN_ATTENTE_PAIEMENT,
            date_soumission=timezone.now(),
        )

    # --- Helpers -------------------------------------------------------

    def initier(self, montant="200.00", mode=ModePaiement.MTN_MOMO, **extra):
        payload = {
            "inscription": str(self.inscription.id),
            "montant": montant,
            "mode_paiement": mode,
        }
        payload.update(extra)
        self.client.force_authenticate(self.parent)
        return self.client.post("/api/paiements/initier/", payload, format="json")

    def webhook(self, reference, statut=StatutPaiement.REUSSI, **extra):
        payload = {
            "reference_transaction": reference,
            "statut": statut,
            "operateur": "MTN Mobile Money",
            "contenu": {"provider_status": statut},
        }
        payload.update(extra)
        return self.client.post("/api/paiements/webhook/", payload, format="json")


class PaiementEnLigneApiTests(BasePaiementApiTests):
    def test_paiement_en_ligne_reussi_valide_et_attribue_matricule(self):
        initiation = self.initier()
        self.assertEqual(initiation.status_code, 201, initiation.data)
        paiement_id = initiation.data["paiement"]["id"]
        reference = initiation.data["instructions"]["reference_transaction"]
        self.assertEqual(initiation.data["paiement"]["statut"], StatutPaiement.EN_ATTENTE)

        confirmation = self.webhook(reference)
        self.assertEqual(confirmation.status_code, 200, confirmation.data)
        self.assertEqual(confirmation.data["statut_traitement"], "TRAITE")
        self.assertEqual(confirmation.data["code"], "PAIEMENT_REUSSI")

        paiement = Paiement.objects.get(pk=paiement_id)
        self.assertEqual(paiement.statut, StatutPaiement.REUSSI)
        self.assertIsNotNone(paiement.date_paiement)

        self.assertTrue(Recu.objects.filter(paiement=paiement).exists())
        recu = Recu.objects.get(paiement=paiement)
        self.assertTrue(recu.numero_recu.startswith("REC-"))
        self.assertTrue(recu.jeton_verification)

        self.inscription.refresh_from_db()
        self.assertEqual(self.inscription.statut, StatutInscription.VALIDE)
        self.eleve.refresh_from_db()
        self.assertIsNotNone(self.eleve.matricule)
        self.assertTrue(
            Notification.objects.filter(
                type_notification="INSCRIPTION_VALIDEE"
            ).exists()
        )

    def test_webhook_idempotent(self):
        initiation = self.initier()
        reference = initiation.data["instructions"]["reference_transaction"]

        premier = self.webhook(reference)
        deuxieme = self.webhook(reference)

        self.assertEqual(premier.status_code, 200)
        self.assertEqual(deuxieme.status_code, 200)
        self.assertEqual(deuxieme.data["code"], "DEJA_TRAITE")
        self.assertEqual(Paiement.objects.count(), 1)
        self.assertEqual(Recu.objects.count(), 1)
        self.assertEqual(JournalWebhookPaiement.objects.count(), 2)

    def test_paiement_partiel_puis_solde(self):
        premiere = self.initier(montant="100.00")
        self.assertEqual(premiere.status_code, 201, premiere.data)
        self.webhook(premiere.data["instructions"]["reference_transaction"])

        self.inscription.refresh_from_db()
        self.assertEqual(
            self.inscription.statut, StatutInscription.EN_ATTENTE_PAIEMENT
        )
        self.assertEqual(self.inscription.solde_restant(), Decimal("100.00"))
        self.assertIsNone(self.inscription.eleve.matricule)

        seconde = self.initier(montant="100.00")
        self.assertEqual(seconde.status_code, 201, seconde.data)
        self.webhook(seconde.data["instructions"]["reference_transaction"])

        self.inscription.refresh_from_db()
        self.assertEqual(self.inscription.statut, StatutInscription.VALIDE)
        self.assertEqual(self.inscription.solde_restant(), Decimal("0.00"))

    def test_webhook_echec(self):
        initiation = self.initier()
        reference = initiation.data["instructions"]["reference_transaction"]

        response = self.webhook(reference, statut=StatutPaiement.ECHOUE)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["code"], "PAIEMENT_ECHOUE")
        paiement = Paiement.objects.get(
            reference_transaction=reference
        )
        self.assertEqual(paiement.statut, StatutPaiement.ECHOUE)
        self.assertFalse(Recu.objects.filter(paiement=paiement).exists())

        self.inscription.refresh_from_db()
        self.assertEqual(
            self.inscription.statut, StatutInscription.EN_ATTENTE_PAIEMENT
        )

    def test_webhook_reference_inconnue(self):
        response = self.webhook("REF-INCONNUE")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data["code"], "REFERENCE_INCONNUE")
        self.assertTrue(
            JournalWebhookPaiement.objects.filter(
                reference_transaction="REF-INCONNUE",
                statut_traitement="REFERENCE_INCONNUE",
            ).exists()
        )

    def test_webhook_signature_invalide(self):
        initiation = self.initier()
        reference = initiation.data["instructions"]["reference_transaction"]

        response = self.webhook(reference, signature_valide=False)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "SIGNATURE_INVALIDE")
        paiement = Paiement.objects.get(reference_transaction=reference)
        self.assertEqual(paiement.statut, StatutPaiement.EN_ATTENTE)
        self.assertEqual(
            JournalWebhookPaiement.objects.get(
                reference_transaction=reference
            ).statut_traitement,
            "REJETE",
        )

    def test_montant_superieur_au_solde(self):
        response = self.initier(montant="250.00")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data["code"], "MONTANT_SUPERIEUR_AU_SOLDE")

    def test_mode_especes_refuse_en_ligne(self):
        response = self.initier(mode=ModePaiement.ESPECES)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data["code"], "MODE_PAIEMENT_INVALIDE")

    def test_parent_ne_peut_pas_payer_le_dossier_d_un_autre(self):
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/paiements/initier/",
            {
                "inscription": str(self.inscription.id),
                "montant": "200.00",
                "mode_paiement": ModePaiement.MTN_MOMO,
            },
            format="json",
        )
        # Le dossier appartient bien au parent : on vérifie d'abord le cas autorisé.
        self.assertEqual(response.status_code, 201, response.data)

        eleve_autre = Eleve.objects.create(
            nom="Autre",
            prenom="Élève",
            date_naissance=date(2014, 1, 10),
            lieu_naissance="Yaoundé",
            sexe="M",
            nationalite="Camerounaise",
        )
        inscription_autre = Inscription.objects.create(
            eleve=eleve_autre,
            tuteur=self.autre_tuteur,
            annee_scolaire=self.annee,
            classe=self.classe,
            statut=StatutInscription.EN_ATTENTE_PAIEMENT,
        )
        response = self.client.post(
            "/api/paiements/initier/",
            {
                "inscription": str(inscription_autre.id),
                "montant": "200.00",
                "mode_paiement": ModePaiement.MTN_MOMO,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 404, response.data)
        self.assertEqual(response.data["code"], "INSCRIPTION_INTROUVABLE")

    def test_verification_publique_du_recu(self):
        initiation = self.initier()
        self.webhook(initiation.data["instructions"]["reference_transaction"])
        recu = Recu.objects.get()
        self.client.force_authenticate(user=None)
        response = self.client.get(f"/api/recus/verifier/{recu.jeton_verification}/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["valide"])
        self.assertEqual(
            response.data["recu"]["numero_recu"], recu.numero_recu
        )


class PaiementGuichetApiTests(BasePaiementApiTests):
    def test_paiement_guichet_valide_immediatement(self):
        self.client.force_authenticate(self.caisse)
        response = self.client.post(
            "/api/paiements/guichet/",
            {
                "inscription": str(self.inscription.id),
                "montant": "200.00",
                "mode_paiement": ModePaiement.ESPECES,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["paiement"]["statut"], StatutPaiement.REUSSI)
        self.assertTrue(response.data["recu"]["numero_recu"].startswith("REC-"))
        self.assertEqual(response.data["inscription"]["statut"], StatutInscription.VALIDE)
        self.assertIsNotNone(response.data["inscription"]["matricule"])

        paiement = Paiement.objects.get()
        self.assertEqual(paiement.mode_paiement, ModePaiement.ESPECES)
        self.assertEqual(paiement.encaisse_par_id, self.caisse.id)
        self.assertTrue(Recu.objects.filter(paiement=paiement).exists())

    def test_guichet_interdit_au_parent(self):
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/paiements/guichet/",
            {
                "inscription": str(self.inscription.id),
                "montant": "200.00",
                "mode_paiement": ModePaiement.ESPECES,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_guichet_tranche(self):
        self.client.force_authenticate(self.caisse)
        response = self.client.post(
            "/api/paiements/guichet/",
            {
                "inscription": str(self.inscription.id),
                "montant": "100.00",
                "mode_paiement": ModePaiement.ESPECES,
                "type_paiement": TypePaiement.TRANCHE,
                "tranche": str(self.tranche.id),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        paiement = Paiement.objects.get()
        self.assertEqual(paiement.type_paiement, TypePaiement.TRANCHE)
        self.assertEqual(paiement.tranche_id, self.tranche.id)

        self.inscription.refresh_from_db()
        self.assertEqual(
            self.inscription.statut, StatutInscription.EN_ATTENTE_PAIEMENT
        )
        self.assertEqual(self.inscription.solde_restant(), Decimal("100.00"))

    def test_liste_paiements_parent_limitee_a_ses_dossiers(self):
        self.client.force_authenticate(self.parent)
        response = self.client.get("/api/paiements/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [])
