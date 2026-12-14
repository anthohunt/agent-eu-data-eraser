"""Réponse automatique à un courtier qui demande un identifiant de plus (article 12.6).

Lancer : python3 -m unittest discover -s tests -v   (aucun envoi : mode essai, boîte IMAP simulée)
Données de test fictives : rien de personnel ici."""
import email, email.policy, importlib, json, os, sys, tempfile, unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

ICI = Path(__file__).resolve().parent.parent
IDENT = {"nom": "Alex Exemple", "mails": ["alex@exemple.org", "alex.perso@exemple.net"],
         "mails_pro": ["alex@travail.exemple"], "telephones": ["+33 6 00 00 00 00"],
         "linkedin": "https://www.linkedin.com/in/alex-exemple", "adresses": ["1 rue Exemple, 00000 Ville"],
         "expediteur": "alex@exemple.org", "destinataire_point": "alex@exemple.org", "pays": "FR", "langue": "fr"}
COURTIER = {"id": "courtier-test", "nom": "Courtier Test", "canal": "mail", "domaines": ["courtier.test"],
            "adresse": "privacy@courtier.test", "pays": ["GB"]}
CITATION = ("________________________________ From: Alex Exemple <alex@exemple.org> Sent: 09 November 2026 "
            "Subject: Demande d'effacement Madame, Monsieur, adresse électronique alex@exemple.org, numéro de "
            "téléphone +33 6 00 00 00 00, adresse postale 1 rue Exemple")
COGNISM = ("Cher Monsieur, Conformément à l'article 12, paragraphe 6, du RGPD britannique, veuillez fournir un "
           "identifiant supplémentaire qui, selon vous, pourrait être associé à votre dossier, tel que : "
           "· Votre numéro de téléphone professionnel · Un lien vers votre profil LinkedIn public. "
           "· Votre adresse e-mail professionnelle. Cordialement. " + CITATION)
SEUL_LINKEDIN = "Dear Alex, to locate your profile please provide us with your LinkedIn link. Best regards. " + CITATION


def mail(corps, de="Privacy <privacy@courtier.test>", dkim="dkim=pass header.i=@courtier.test", repondre_a=None):
    m = EmailMessage()
    m["Authentication-Results"] = f"mta.exemple; {dkim}; spf=pass"
    m["From"], m["To"] = de, "alex@exemple.org"
    m["Subject"] = "Re: Demande d'effacement"
    m["Message-ID"] = "<reponse-1@courtier.test>"
    m["References"] = "<demande-1@exemple.org>"
    if repondre_a:
        m["Reply-To"] = repondre_a
    m.set_content(corps)
    return bytes(m)


class FausseBoite:
    """Boîte IMAP simulée : un seul mail du courtier dans INBOX."""
    def __init__(self, brut):
        self.brut, self.boite = brut, None
    def login(self, *a): pass
    def logout(self): pass
    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"']
    def select(self, b, readonly=True):
        self.boite = b.strip('"')
        return ("OK" if self.boite == "INBOX" else "NO", [b""])
    def search(self, _, critere):
        return "OK", [b"1" if (self.boite == "INBOX" and "courtier.test" in critere) else b""]
    def fetch(self, i, _):
        return "OK", [(b"1", self.brut)]


class Identifiants(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        d = Path(self.dossier.name)
        (d / "identite.json").write_text(json.dumps(IDENT))
        (d / "acces.json").write_text(json.dumps({"imap": "x", "smtp": "x", "utilisateur": "x", "mot_de_passe": "x"}))
        (d / "courtiers-ajoutes.json").write_text(json.dumps([COURTIER]))
        (d / "journal.json").write_text(json.dumps({"courtier-test": {"etat": "envoyé", "reponses": [], "envois": [
            {"date": "2026-11-09", "type": "demande", "canal": "mail", "message_id": "<demande-1@exemple.org>"}]}}))
        os.environ["EFFACEMENT_DONNEES"] = str(d)
        sys.path.insert(0, str(ICI / "effacement"))
        import agent
        self.A = importlib.reload(agent)
        self.d = d

    def tearDown(self):
        self.dossier.cleanup()

    def relever(self, brut, ident=None):
        if ident is not None:
            (self.d / "identite.json").write_text(json.dumps(ident))
        with mock.patch.object(self.A.imaplib, "IMAP4_SSL", lambda *_: FausseBoite(brut)):
            self.A.cmd_relever(essai=True)
        apercus = sorted((self.d / "apercus").glob("*.eml")) if (self.d / "apercus").exists() else []
        return [email.message_from_bytes(f.read_bytes(), policy=email.policy.default) for f in apercus]

    def corps(self, m):
        return m.get_content()

    def test_reponse_seule_dans_le_fil(self):
        envoyes = self.relever(mail(COGNISM))
        self.assertEqual(len(envoyes), 1)
        m = envoyes[0]
        self.assertEqual(m["To"], "privacy@courtier.test")
        self.assertEqual(m["In-Reply-To"], "<reponse-1@courtier.test>")
        self.assertIn("<reponse-1@courtier.test>", m["References"])
        self.assertIn("<demande-1@exemple.org>", m["References"])
        c = self.corps(m)
        for v in ("alex@travail.exemple", "https://www.linkedin.com/in/alex-exemple"):
            self.assertIn(v, c)
        self.assertNotIn("+33 6 00 00 00 00", c)       # 14/12 : le téléphone est sensible, jamais donné
        self.assertNotIn("alex.perso@exemple.net", c)   # mails_pro renseigné : le mail perso ne part pas
        self.assertNotIn("1 rue Exemple", c)            # adresse postale jamais demandée ici

    def test_dkim_invalide_bloque(self):
        envoyes = self.relever(mail(COGNISM, dkim="dkim=fail header.i=@courtier.test"))
        self.assertFalse(any("linkedin.com" in self.corps(m) for m in envoyes))
        self.assertFalse(any("+33 6" in self.corps(m) for m in envoyes))

    def test_dkim_d_un_autre_domaine_bloque(self):
        envoyes = self.relever(mail(COGNISM, dkim="dkim=pass header.i=@pirate.test"))
        self.assertFalse(any("linkedin.com" in self.corps(m) for m in envoyes))

    def test_expediteur_hors_domaine_bloque(self):
        envoyes = self.relever(mail(COGNISM, de="Privacy <privacy@courtier-test.example>"))
        # la fausse boîte le livre quand même : l'expéditeur n'est pas du domaine signé du courtier, rien ne part
        self.assertFalse(any("linkedin.com" in self.corps(m) or "+33 6" in self.corps(m) for m in envoyes))

    def test_envoi_seulement_a_l_adresse_validee(self):
        envoyes = self.relever(mail(COGNISM, repondre_a="collecte@pirate.test"))
        self.assertEqual([m["To"] for m in envoyes], ["privacy@courtier.test"])

    def test_sans_adresse_validee_rien_ne_part(self):
        sans = dict(COURTIER); sans.pop("adresse")
        (self.d / "courtiers-ajoutes.json").write_text(json.dumps([sans]))
        importlib.reload(self.A)
        e = {"envois": [], "reponses": []}
        ok, note = self.A.repondre_identifiants(sans, e, email.message_from_bytes(mail(COGNISM)), IDENT, True)
        self.assertFalse(ok)
        self.assertEqual(e["envois"], [])

    def test_seul_l_identifiant_demande_part(self):
        envoyes = self.relever(mail(SEUL_LINKEDIN))
        self.assertEqual(len(envoyes), 1)
        c = self.corps(envoyes[0])
        self.assertIn("https://www.linkedin.com/in/alex-exemple", c)
        self.assertNotIn("+33 6 00 00 00 00", c)       # non demandé (la demande citée dessous ne compte pas)
        self.assertNotIn("alex@travail.exemple", c)

    def test_identifiant_absent_du_fichier_ne_part_pas(self):
        sans = dict(IDENT); sans.pop("linkedin")
        envoyes = self.relever(mail(SEUL_LINKEDIN), ident=sans)
        for m in envoyes:   # repli : refus et mise en demeure, sans aucun identifiant
            self.assertNotIn("linkedin.com/in", self.corps(m))
            self.assertNotIn("+33 6 00 00 00 00", self.corps(m))
            self.assertIn("Je refuse", self.corps(m))

    def test_une_seule_fois(self):
        A = self.A
        e = {"envois": [{"date": "2026-11-09", "type": "demande"}], "reponses": []}
        msg = email.message_from_bytes(mail(COGNISM))
        self.assertTrue(A.repondre_identifiants(COURTIER, e, msg, IDENT, True)[0])
        self.assertFalse(A.repondre_identifiants(COURTIER, e, msg, IDENT, True)[0])


if __name__ == "__main__":
    unittest.main()
