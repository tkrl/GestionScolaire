"""Tests de l'API REST inscription / réinscription.

Lancement :
    cd inscription-univ
    .venv/bin/python manage.py test apps.enrollment.tests_api
"""

import shutil
import tempfile
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.academics.models import AnneeScolaire, Classe, Niveau, OptionAnnexe, Tarif
from apps.accounts.models import Utilisateur
from apps.audit.models import JournalActivite
from apps.enrollment.choices import (
    DecisionFinAnnee,
    StatutInscription,
    StatutPiece,
    TypeDocument,
    TypeInscription,
)
from apps.enrollment.models import Inscription, PieceJustificative
from apps.notifications.models import Notification
from apps.students.models import Eleve, Tuteur, TuteurEleve


class MediaTestCase(APITestCase):
    """Isole MEDIA_ROOT dans un dossier temporaire."""

    @classmethod
    def setUpClass(cls):
        cls._media_root = tempfile.mkdtemp(prefix="inscription-tests-")
        cls._media_override = override_settings(MEDIA_ROOT=cls._media_root)
        cls._media_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._media_override.disable()
        shutil.rmtree(cls._media_root, ignore_errors=True)


class BaseInscriptionApiTests(MediaTestCase):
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
        self.secretariat = Utilisateur.objects.create_user(
            email="secretariat@example.com",
            password="Motdepasse123!",
            nom="Secrétariat",
            prenom="École",
            role="SECRETARIAT",
        )
        self.caisse = Utilisateur.objects.create_user(
            email="caisse@example.com",
            password="Motdepasse123!",
            nom="Caisse",
            prenom="École",
            role="CAISSE",
        )
        self.autre_parent = Utilisateur.objects.create_user(
            email="autre.parent@example.com",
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
        self.option = OptionAnnexe.objects.create(
            tarif=self.tarif,
            libelle="Polo scolaire",
            prix=Decimal("25.00"),
            est_obligatoire=False,
        )

    # --- Helpers -------------------------------------------------------

    def donnees_eleve(self, **extra):
        donnees = {
            "nom": "Martin",
            "prenom": "Alice",
            "date_naissance": "2015-06-15",
            "lieu_naissance": "Douala",
            "sexe": "F",
            "nationalite": "Camerounaise",
        }
        donnees.update(extra)
        return donnees

    def creer_inscription(self, **extra):
        defaults = {
            "eleve": Eleve.objects.create(
                nom="Martin",
                prenom="Alice",
                date_naissance=date(2015, 6, 15),
                lieu_naissance="Douala",
                sexe="F",
                nationalite="Camerounaise",
            ),
            "tuteur": self.tuteur,
            "annee_scolaire": self.annee,
            "classe": self.classe,
            "type_inscription": TypeInscription.NOUVELLE,
        }
        defaults.update(extra)
        return Inscription.objects.create(**defaults)

    def creer_autre_eleve(self, nom="Autre", prenom="Élève"):
        return Eleve.objects.create(
            nom=nom,
            prenom=prenom,
            date_naissance=date(2014, 1, 10),
            lieu_naissance="Yaoundé",
            sexe="M",
            nationalite="Camerounaise",
        )


class InscriptionApiTests(BaseInscriptionApiTests):
    """Création, pièces, vérification, refus, quota et cloisonnement."""

    def test_creation_par_parent_avec_option(self):
        self.client.force_authenticate(self.parent)
        payload = {
            "eleve": self.donnees_eleve(),
            "classe": str(self.classe.id),
            "options": [
                {"option": str(self.option.id), "quantite": 2, "taille": "M"}
            ],
        }

        response = self.client.post("/api/inscriptions/", payload, format="json")

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["statut"], StatutInscription.EN_COURS_SAISIE)
        self.assertTrue(response.data["numero_dossier"].startswith("INS-"))
        self.assertEqual(response.data["eleve"]["nom"], "Martin")
        self.assertEqual(response.data["tuteur"]["email"], "parent@example.com")
        # 200 (frais) + 2 * 25 (option)
        self.assertEqual(response.data["montant_total_du"], "250.00")
        self.assertEqual(Inscription.objects.count(), 1)
        self.assertTrue(
            JournalActivite.objects.filter(action="INSCRIPTION_CREEE").exists()
        )

    def test_soumission_pieces_verification_du_dossier(self):
        self.client.force_authenticate(self.parent)
        creation = self.client.post(
            "/api/inscriptions/",
            {"eleve": self.donnees_eleve(), "classe": str(self.classe.id)},
            format="json",
        )
        inscription_id = creation.data["id"]

        # 1. Soumission
        soumission = self.client.post(
            f"/api/inscriptions/{inscription_id}/soumettre/"
        )
        self.assertEqual(soumission.status_code, 200, soumission.data)
        self.assertEqual(soumission.data["statut"], StatutInscription.EN_ATTENTE_PIECES)
        self.assertTrue(
            Notification.objects.filter(type_notification="DOSSIER_SOUMIS").exists()
        )

        # 2. Vérification sans pièces : refusée
        self.client.force_authenticate(self.secretariat)
        prematuree = self.client.post(
            f"/api/inscriptions/{inscription_id}/verifier/"
        )
        self.assertEqual(prematuree.status_code, 400)
        self.assertEqual(prematuree.data["code"], "PIECES_MANQUANTES")
        self.assertEqual(len(prematuree.data["pieces_manquantes"]), 4)

        # 3. Dépôt puis validation des 4 pièces obligatoires
        self.client.force_authenticate(self.parent)
        for type_document in (
            TypeDocument.ACTE_NAISSANCE,
            TypeDocument.CERTIFICAT_MEDICAL,
            TypeDocument.CARNET_VACCINATION,
            TypeDocument.PHOTO,
        ):
            fichier = SimpleUploadedFile(
                f"{type_document.lower()}.pdf",
                b"%PDF-1.4 contenu de test",
                content_type="application/pdf",
            )
            depot = self.client.post(
                f"/api/inscriptions/{inscription_id}/pieces/",
                {"type_document": type_document, "fichier": fichier},
                format="multipart",
            )
            self.assertEqual(depot.status_code, 201, depot.data)
            self.assertEqual(depot.data["statut"], StatutPiece.EN_ATTENTE)

            self.client.force_authenticate(self.secretariat)
            verification = self.client.post(
                f"/api/pieces/{depot.data['id']}/verifier/",
                {"statut": StatutPiece.VALIDEE},
                format="json",
            )
            self.assertEqual(verification.status_code, 200, verification.data)
            self.assertEqual(verification.data["statut"], StatutPiece.VALIDEE)
            self.client.force_authenticate(self.parent)

        self.assertEqual(
            PieceJustificative.objects.filter(
                inscription_id=inscription_id, statut=StatutPiece.VALIDEE
            ).count(),
            4,
        )

        # 4. Vérification finale du dossier
        self.client.force_authenticate(self.secretariat)
        verifie = self.client.post(f"/api/inscriptions/{inscription_id}/verifier/")
        self.assertEqual(verifie.status_code, 200, verifie.data)
        self.assertEqual(
            verifie.data["statut"], StatutInscription.EN_ATTENTE_PAIEMENT
        )
        self.assertEqual(verifie.data["montant_total_du"], "200.00")

    def test_piece_format_et_taille_invalides(self):
        inscription = self.creer_inscription(statut=StatutInscription.EN_ATTENTE_PIECES)
        self.client.force_authenticate(self.parent)

        mauvais_format = SimpleUploadedFile(
            "notes.txt", b"texte", content_type="text/plain"
        )
        response = self.client.post(
            f"/api/inscriptions/{inscription.id}/pieces/",
            {"type_document": TypeDocument.PHOTO, "fichier": mauvais_format},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "FORMAT_PIECE_INVALIDE")

        trop_gros = SimpleUploadedFile(
            "photo.pdf",
            b"x" * (5 * 1024 * 1024 + 1),
            content_type="application/pdf",
        )
        response = self.client.post(
            f"/api/inscriptions/{inscription.id}/pieces/",
            {"type_document": TypeDocument.PHOTO, "fichier": trop_gros},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "PIECE_TROP_VOLUMINEUSE")

    def test_rejet_piece_exige_un_motif(self):
        inscription = self.creer_inscription(statut=StatutInscription.EN_ATTENTE_PIECES)
        piece = PieceJustificative.objects.create(
            inscription=inscription,
            type_document=TypeDocument.PHOTO,
            fichier_cle="pieces/photo.jpg",
            type_mime="image/jpeg",
            taille_octets=1024,
        )
        self.client.force_authenticate(self.secretariat)

        sans_motif = self.client.post(
            f"/api/pieces/{piece.id}/verifier/",
            {"statut": StatutPiece.REJETEE},
            format="json",
        )
        self.assertEqual(sans_motif.status_code, 400)
        self.assertEqual(sans_motif.data["code"], "MOTIF_REQUIS")

        avec_motif = self.client.post(
            f"/api/pieces/{piece.id}/verifier/",
            {"statut": StatutPiece.REJETEE, "motif": "Image illisible"},
            format="json",
        )
        self.assertEqual(avec_motif.status_code, 200, avec_motif.data)
        self.assertEqual(avec_motif.data["statut"], StatutPiece.REJETEE)
        self.assertEqual(avec_motif.data["motif_rejet"], "Image illisible")

    def test_refus_exige_un_motif_et_notifie(self):
        inscription = self.creer_inscription(statut=StatutInscription.EN_ATTENTE_PIECES)
        self.client.force_authenticate(self.secretariat)

        sans_motif = self.client.post(
            f"/api/inscriptions/{inscription.id}/refuser/", {}, format="json"
        )
        self.assertEqual(sans_motif.status_code, 400)

        response = self.client.post(
            f"/api/inscriptions/{inscription.id}/refuser/",
            {"motif": "Pièces non conformes"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["statut"], StatutInscription.REFUSE)
        self.assertEqual(response.data["motif_refus"], "Pièces non conformes")
        self.assertTrue(
            Notification.objects.filter(type_notification="INSCRIPTION_REFUSEE").exists()
        )

    def test_classe_pleine_sans_liste_attente_puis_avec(self):
        classe_complete = Classe.objects.create(
            niveau=self.niveau,
            annee_scolaire=self.annee,
            nom_classe="CP B",
            capacite_max=1,
        )
        Inscription.objects.create(
            eleve=self.creer_autre_eleve(),
            tuteur=self.autre_tuteur,
            annee_scolaire=self.annee,
            classe=classe_complete,
            statut=StatutInscription.EN_ATTENTE_PAIEMENT,
        )
        self.client.force_authenticate(self.parent)

        refuse = self.client.post(
            "/api/inscriptions/",
            {
                "eleve": self.donnees_eleve(nom="Nouveau"),
                "classe": str(classe_complete.id),
            },
            format="json",
        )
        self.assertEqual(refuse.status_code, 409, refuse.data)
        self.assertEqual(refuse.data["code"], "CLASSE_PLEINE")
        self.assertFalse(Eleve.objects.filter(nom="Nouveau").exists())

        accepte = self.client.post(
            "/api/inscriptions/",
            {
                "eleve": self.donnees_eleve(nom="Nouveau"),
                "classe": str(classe_complete.id),
                "accepter_liste_attente": True,
            },
            format="json",
        )
        self.assertEqual(accepte.status_code, 201, accepte.data)
        self.assertEqual(accepte.data["statut"], StatutInscription.LISTE_ATTENTE)
        self.assertEqual(accepte.data["rang_liste_attente"], 1)

    def test_isolation_des_dossiers_entre_parents(self):
        eleve = self.creer_autre_eleve()
        inscription = Inscription.objects.create(
            eleve=eleve,
            tuteur=self.autre_tuteur,
            annee_scolaire=self.annee,
            classe=self.classe,
        )
        self.client.force_authenticate(self.parent)

        detail = self.client.get(f"/api/inscriptions/{inscription.id}/")
        self.assertEqual(detail.status_code, 404)

        liste = self.client.get("/api/inscriptions/")
        self.assertEqual(liste.status_code, 200)
        self.assertEqual(liste.data, [])

        self.client.force_authenticate(self.secretariat)
        detail = self.client.get(f"/api/inscriptions/{inscription.id}/")
        self.assertEqual(detail.status_code, 200)

    def test_modification_eleve_en_cours_de_saisie(self):
        inscription = self.creer_inscription()
        self.client.force_authenticate(self.parent)
        response = self.client.patch(
            f"/api/inscriptions/{inscription.id}/",
            {"eleve": {"nom": "NouveauNom"}},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["eleve"]["nom"], "NouveauNom")

    def test_liste_des_classes_avec_places_et_tarif(self):
        self.client.force_authenticate(self.parent)
        response = self.client.get("/api/classes/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["annee_scolaire"]["libelle"], "2025-2026")
        self.assertEqual(len(response.data["classes"]), 1)
        classe = response.data["classes"][0]
        self.assertEqual(classe["places_restantes"], 25)
        self.assertEqual(classe["tarif"]["frais_inscription"], "200.00")


class ReinscriptionApiTests(BaseInscriptionApiTests):
    """Recherche par matricule, préremplissage et création de réinscription."""

    def setUp(self):
        super().setUp()
        self.annee_precedente = AnneeScolaire.objects.create(
            libelle="2024-2025",
            date_debut=date(2024, 9, 1),
            date_fin=date(2025, 6, 30),
            est_courante=False,
        )
        self.classe_precedente = Classe.objects.create(
            niveau=self.niveau,
            annee_scolaire=self.annee_precedente,
            nom_classe="CP A",
            capacite_max=30,
        )
        self.tarif_precedent = Tarif.objects.create(
            niveau=self.niveau,
            annee_scolaire=self.annee_precedente,
            frais_inscription=Decimal("100.00"),
            frais_reinscription=Decimal("100.00"),
        )
        self.eleve = Eleve.objects.create(
            matricule="MAT-2024-ABC123",
            nom="Martin",
            prenom="Alice",
            date_naissance=date(2015, 6, 15),
            lieu_naissance="Douala",
            sexe="F",
            nationalite="Camerounaise",
        )
        TuteurEleve.objects.create(
            tuteur=self.tuteur,
            eleve=self.eleve,
            lien_parente="Père",
            est_principal=True,
            est_payeur=True,
        )
        self.inscription_precedente = Inscription.objects.create(
            eleve=self.eleve,
            tuteur=self.tuteur,
            annee_scolaire=self.annee_precedente,
            classe=self.classe_precedente,
            type_inscription=TypeInscription.NOUVELLE,
            statut=StatutInscription.VALIDE,
            decision_fin_annee=DecisionFinAnnee.ADMIS,
            date_soumission=timezone.now(),
        )

    def test_recherche_par_matricule_prefill_et_solde_anterieur(self):
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/reinscriptions/rechercher/",
            {"matricule": "mat-2024-abc123"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["eleve"]["matricule"], "MAT-2024-ABC123")
        self.assertEqual(response.data["eleve"]["nom"], "Martin")
        self.assertEqual(response.data["annee_scolaire"]["libelle"], "2025-2026")
        self.assertFalse(response.data["deja_inscrit"])
        self.assertEqual(response.data["solde_anterieur"], "100.00")
        self.assertEqual(len(response.data["classes"]), 1)
        self.assertEqual(
            response.data["inscription_precedente"]["numero_dossier"],
            self.inscription_precedente.numero_dossier,
        )

    def test_recherche_matricule_inconnu(self):
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/reinscriptions/rechercher/",
            {"matricule": "MAT-INCONNU"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data["code"], "ELEVE_INTROUVABLE")

    def test_recherche_parent_non_lie(self):
        self.client.force_authenticate(self.autre_parent)
        response = self.client.post(
            "/api/reinscriptions/rechercher/",
            {"matricule": self.eleve.matricule},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data["code"], "ELEVE_INTROUVABLE")

    def test_recherche_decision_fin_annee_refusee(self):
        self.inscription_precedente.decision_fin_annee = DecisionFinAnnee.REFUSE
        self.inscription_precedente.motif_decision = "Travail insuffisant"
        self.inscription_precedente.save(
            update_fields=["decision_fin_annee", "motif_decision", "updated_at"]
        )
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/reinscriptions/rechercher/",
            {"matricule": self.eleve.matricule},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "DECISION_REFUSEE")

    def test_recherche_deja_inscrit(self):
        Inscription.objects.create(
            eleve=self.eleve,
            tuteur=self.tuteur,
            annee_scolaire=self.annee,
            classe=self.classe,
            type_inscription=TypeInscription.REINSCRIPTION,
        )
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/reinscriptions/rechercher/",
            {"matricule": self.eleve.matricule},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["deja_inscrit"])
        self.assertIsNotNone(response.data["inscription_existante"])

    def test_creation_reinscription_avec_mise_a_jour_et_option(self):
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/reinscriptions/",
            {
                "matricule": self.eleve.matricule,
                "classe": str(self.classe.id),
                "eleve": {"nom": "Martin-Nouveau"},
                "options": [
                    {"option": str(self.option.id), "quantite": 1, "taille": "L"}
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            response.data["type_inscription"], TypeInscription.REINSCRIPTION
        )
        self.assertEqual(response.data["statut"], StatutInscription.EN_COURS_SAISIE)
        self.assertEqual(response.data["eleve"]["nom"], "Martin-Nouveau")
        # 100 (frais de réinscription) + 25 (polo)
        self.assertEqual(response.data["montant_total_du"], "125.00")

        inscription = Inscription.objects.get(pk=response.data["id"])
        self.assertEqual(inscription.annee_scolaire_id, self.annee.id)
        self.assertEqual(inscription.eleve_id, self.eleve.id)
        self.assertTrue(
            JournalActivite.objects.filter(action="REINSCRIPTION_CREEE").exists()
        )

    def test_creation_reinscription_deja_inscrit(self):
        Inscription.objects.create(
            eleve=self.eleve,
            tuteur=self.tuteur,
            annee_scolaire=self.annee,
            classe=self.classe,
            type_inscription=TypeInscription.REINSCRIPTION,
        )
        self.client.force_authenticate(self.parent)
        response = self.client.post(
            "/api/reinscriptions/",
            {"matricule": self.eleve.matricule, "classe": str(self.classe.id)},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "DEJA_INSCRIT")
