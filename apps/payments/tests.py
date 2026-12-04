"""
Tests métier du paiement et de la validation d'inscription.

Ces tests couvrent la séquence « Inscription (3/3) : paiement et validation » :
  - Choix du mode de paiement (en ligne / opérateur téléphonique / guichet)
  - Création du paiement (statut EN_ATTENTE)
  - Confirmation / webhook de résultat (REUSSI / ECHOUE)
  - Journalisation du webhook
  - Génération du reçu (QR code) après paiement réussi
  - Mise à jour du statut de l'inscription (EN_ATTENTE_PAIEMENT -> VALIDE)
  - Règle les frais (paiement au guichet / espèce)

Lancement :
    cd inscription-univ
    .venv/bin/python manage.py test apps.payments
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.db import IntegrityError
from django.utils import timezone

from apps.accounts.models import Utilisateur
from apps.students.models import Eleve, Tuteur
from apps.academics.models import AnneeScolaire, Niveau, Classe, Tarif, Tranche
from apps.enrollment.models import Inscription
from apps.enrollment.choices import StatutInscription, TypeInscription
from apps.payments.models import Paiement, Recu, JournalWebhookPaiement
from apps.payments.choices import (
    ModePaiement,
    StatutPaiement,
    TypePaiement,
)


class BasePaiementSetup(TestCase):
    """Jeu de données commun pour les tests de paiement."""

    def setUp(self):
        # Utilisateur tuteur (parent)
        self.tuteur_user = Utilisateur.objects.create_user(
            email="tuteur@example.com",
            password="Motdepasse123!",
            nom="Dupont",
            prenom="Jean",
            role="PARENT",
        )
        self.tuteur = Tuteur.objects.create(
            utilisateur=self.tuteur_user,
            profession="Ingénieur",
            consentement_donnees=True,
        )

        # Élève
        self.eleve = Eleve.objects.create(
            nom="Dupont",
            prenom="Marie",
            date_naissance=date(2015, 6, 15),
            lieu_naissance="Paris",
            sexe="F",
            nationalite="Française",
        )

        # Année scolaire
        self.annee = AnneeScolaire.objects.create(
            libelle="2025-2026",
            date_debut=date(2025, 9, 1),
            date_fin=date(2026, 6, 30),
            est_courante=True,
        )

        # Niveau, classe et tarif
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

        # Inscription en attente de paiement (étape précédente du flux)
        self.inscription = Inscription.objects.create(
            eleve=self.eleve,
            tuteur=self.tuteur,
            annee_scolaire=self.annee,
            classe=self.classe,
            type_inscription=TypeInscription.NOUVELLE,
        )
        self.inscription.soumettre()
        self.inscription.changer_statut(StatutInscription.EN_ATTENTE_PAIEMENT)

    def creer_paiement(self, **kwargs):
        defaults = dict(
            inscription=self.inscription,
            tranche=self.tranche,
            montant=Decimal("100.00"),
            devise="XAF",
            type_paiement=TypePaiement.INSCRIPTION,
            mode_paiement=ModePaiement.MTN_MOMO,
            statut=StatutPaiement.EN_ATTENTE,
        )
        defaults.update(kwargs)
        return Paiement.objects.create(**defaults)


class PaiementCreationTests(BasePaiementSetup):
    """Tests de création d'un paiement (séquence 3/3, étapes 2-3)."""

    def test_creation_paiement_en_ligne_statut_en_attente(self):
        """Un paiement en ligne est créé avec le statut EN_ATTENTE."""
        paiement = self.creer_paiement()
        self.assertEqual(paiement.statut, StatutPaiement.EN_ATTENTE)
        self.assertIsNone(paiement.date_paiement)
        self.assertEqual(paiement.mode_paiement, ModePaiement.MTN_MOMO)

    def test_creation_paiement_guichet_especes(self):
        """Paiement au guichet en espèces (règle les frais, étape 15)."""
        paiement = self.creer_paiement(
            mode_paiement=ModePaiement.ESPECES,
            statut=StatutPaiement.REUSSI,
        )
        self.assertEqual(paiement.mode_paiement, ModePaiement.ESPECES)
        self.assertEqual(paiement.statut, StatutPaiement.REUSSI)

    def test_montant_paiement_doit_etre_positif(self):
        """Le montant d'un paiement doit être strictement positif (contrainte DB)."""
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            Paiement.objects.create(
                inscription=self.inscription,
                montant=Decimal("0.00"),
                devise="XAF",
                type_paiement=TypePaiement.INSCRIPTION,
                mode_paiement=ModePaiement.MTN_MOMO,
                statut=StatutPaiement.EN_ATTENTE,
            )


class PaiementSuccesTests(BasePaiementSetup):
    """Tests de paiement réussi (séquence 3/3, « Paiement réussi », étapes 7-11)."""

    def test_paiement_reussi_definit_date_paiement(self):
        """Quand le paiement réussit, la date de paiement est renseignée automatiquement."""
        paiement = self.creer_paiement(statut=StatutPaiement.REUSSI)
        self.assertEqual(paiement.statut, StatutPaiement.REUSSI)
        self.assertIsNotNone(paiement.date_paiement)

    def test_paiement_reussi_statut_valide_qr_code(self):
        """
        Paiement [REUSSI], reçu QR code, statut [VALIDE].
        Le paiement réussi doit permettre de générer un reçu avec jeton de vérification.
        """
        paiement = self.creer_paiement(statut=StatutPaiement.REUSSI)

        recu = Recu.objects.create(
            paiement=paiement,
            pdf_cle="reçus/recu_123.pdf",
        )
        self.assertIsNotNone(recu.jeton_verification)
        self.assertIsNotNone(recu.numero_recu)
        self.assertEqual(recu.paiement, paiement)

    def test_un_seul_recu_par_paiement(self):
        """Un reçu est lié à un seul paiement (OneToOne)."""
        paiement = self.creer_paiement(statut=StatutPaiement.REUSSI)
        Recu.objects.create(paiement=paiement, pdf_cle="reçus/a.pdf")
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            Recu.objects.create(paiement=paiement, pdf_cle="reçus/b.pdf")


class PaiementEchecTests(BasePaiementSetup):
    """Tests de paiement échoué (séquence 3/3, « Échec ou délai dépassé », étapes 12-14)."""

    def test_paiement_echoue(self):
        """Un paiement peut passer en statut ECHOUE."""
        paiement = self.creer_paiement(statut=StatutPaiement.ECHOUE)
        self.assertEqual(paiement.statut, StatutPaiement.ECHOUE)
        self.assertIsNone(paiement.date_paiement)

    def test_paiement_annule(self):
        """Un paiement peut être annulé."""
        paiement = self.creer_paiement(statut=StatutPaiement.ANNULE)
        self.assertEqual(paiement.statut, StatutPaiement.ANNULE)


class WebhookPaiementTests(BasePaiementSetup):
    """Tests de journalisation du webhook de paiement (séquence 3/3, étapes 7-8)."""

    def test_journalisation_webhook_reussi(self):
        """Le webhook de résultat est journalisé (opérateur, référence, contenu)."""
        paiement = self.creer_paiement()
        journal = JournalWebhookPaiement.objects.create(
            operateur="MTN Mobile Money",
            reference_transaction="REF-123456",
            contenu_recu={"status": "success", "amount": "100.00"},
            signature_valide=True,
            statut_traitement="TRAITE",
        )
        self.assertEqual(journal.operateur, "MTN Mobile Money")
        self.assertEqual(journal.reference_transaction, "REF-123456")
        self.assertTrue(journal.signature_valide)

    def test_webhook_sans_signature_valide(self):
        """Un webhook avec une signature invalide est journalisé mais non traité."""
        journal = JournalWebhookPaiement.objects.create(
            operateur="Orange Money",
            reference_transaction="REF-789",
            contenu_recu={"status": "failed"},
            signature_valide=False,
            statut_traitement="REJETE",
        )
        self.assertFalse(journal.signature_valide)


class PaiementInscriptionLienTests(BasePaiementSetup):
    """Tests du lien entre paiement et inscription (validation du dossier)."""

    def test_paiement_reussi_valide_inscription(self):
        """
        Quand le paiement est réussi, l'inscription peut passer en VALIDE
        (séquence 3/3, étape 11 : « Inscription validée + reçu »).
        """
        paiement = self.creer_paiement(statut=StatutPaiement.REUSSI)
        # Le paiement réussi permet de valider l'inscription (flux métier)
        self.inscription.valider()
        self.inscription.refresh_from_db()
        self.assertEqual(self.inscription.statut, StatutInscription.VALIDE)
        self.assertEqual(self.inscription.solde_restant(), Decimal("100.00"))

    def test_solde_restant_apres_paiement_partiel(self):
        """Le solde restant = montant dû - montant payé (paiements réussis)."""
        self.creer_paiement(montant=Decimal("50.00"), statut=StatutPaiement.REUSSI)
        self.assertEqual(self.inscription.montant_paye(), Decimal("50.00"))
        self.assertEqual(self.inscription.solde_restant(), Decimal("150.00"))

    def test_paiement_echoue_ne_valide_pas_inscription(self):
        """Un paiement échoué ne doit pas valider l'inscription."""
        self.creer_paiement(statut=StatutPaiement.ECHOUE)
        self.assertEqual(self.inscription.statut, StatutInscription.EN_ATTENTE_PAIEMENT)
