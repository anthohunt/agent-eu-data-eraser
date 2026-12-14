"""Relecture du fil avant toute relance ou nouvel envoi (14/12/2026) : une question du courtier restée sans réponse
bloque la relance, la plainte et le renouvellement ; la question est mise de côté pour l'utilisateur.

Lancer : python3 -m unittest discover -s tests -v   (aucun envoi : mode essai, boîte IMAP simulée, modèle local simulé)
Données de test fictives : rien de personnel ici."""
import email.utils, importlib, json, os, sys, tempfile, unittest
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

ICI = Path(__file__).resolve().parent.parent
IDENT = {"nom": "Alex Exemple", "mails": ["alex@exemple.org"], "telephones": ["+33 6 00 00 00 00"],
         "adresses": ["1 rue Exemple, 00000 Ville"], "expediteur": "alex@exemple.org",
         "destinataire_point": "alex@exemple.org", "pays": "FR", "langue": "fr"}
COURTIER = {"id": "courtier-test", "nom": "Courtier Test", "canal": "mail", "domaines": ["courtier.test"],
            "adresse": "dpo@courtier.test", "pays": ["FR"]}
J40 = date.today() - timedelta(days=40)
QUESTION_SIREN = ("Bonjour, Afin de procéder à la suppression de vos données personnelles, pouvez-vous nous fournir le lien "
                  "URL de la page ou le Siren de la société concernée par votre demande ? Bien cordialement")
QUESTION_FLOUE = "Bonjour, merci d'indiquer quelle fiche de notre annuaire vous concerne, nous ne trouvons rien à votre nom."
ACCUSE = "Bonjour, nous avons bien reçu votre demande, elle sera traitée sous 30 jours."


def mail(corps, de, a, quand, mid, objet="Suite à votre demande"):
    m = EmailMessage()
    if "courtier.test" in de:
        m["Authentication-Results"] = "mta.exemple; dkim=pass header.i=@courtier.test; spf=pass"
    m["From"], m["To"], m["Subject"], m["Message-ID"] = de, a, objet, mid
    m["Date"] = email.utils.format_datetime(datetime.combine(quand, datetime.min.time()).replace(hour=10).astimezone())
    m.set_content(corps)
    return bytes(m)


class FausseBoite:
    """Boîte IMAP simulée à plusieurs dossiers : {dossier: [mails bruts]} ; Sent marqué \\Sent, Draft \\Drafts."""
    def __init__(self, dossiers):
        self.d, self.boite, self.lus = dossiers, None, []
    def login(self, *a): pass
    def logout(self): pass
    def list(self):
        drap = {"Sent": "\\Sent", "Draft": "\\Drafts"}
        return "OK", [f'({drap.get(n, "")} \\HasNoChildren) "/" "{n}"'.encode() for n in self.d]
    def select(self, b, readonly=True):
        self.boite = b.strip('"')
        self.lus.append(self.boite)
        return ("OK" if self.boite in self.d else "NO", [b""])
    def search(self, _, critere):
        ids = [str(i + 1).encode() for i, brut in enumerate(self.d.get(self.boite, []))
               if ("courtier.test" in critere)]
        return "OK", [b" ".join(ids)]
    def fetch(self, i, _):
        return "OK", [(b"1", self.d[self.boite][int(i) - 1])]


class Socle(unittest.TestCase):
    """Données de test, boîte et modèle simulés."""
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        d = Path(self.dossier.name)
        (d / "identite.json").write_text(json.dumps(IDENT))
        (d / "acces.json").write_text(json.dumps({"imap": "x", "smtp": "x", "utilisateur": "x", "mot_de_passe": "x"}))
        (d / "courtiers-ajoutes.json").write_text(json.dumps([COURTIER]))
        self.ecrire_journal([{"date": J40.isoformat(), "type": "demande", "canal": "mail", "message_id": "<demande-1@exemple.org>"}])
        os.environ["EFFACEMENT_DONNEES"] = str(d)
        sys.path.insert(0, str(ICI / "effacement"))
        import agent
        self.A = importlib.reload(agent)
        self.d = d
        self.demande = mail("Demande d'effacement", "alex@exemple.org", "dpo@courtier.test", J40, "<demande-1@exemple.org>",
                            "Demande d'effacement de données personnelles")

    def tearDown(self):
        self.dossier.cleanup()

    def ecrire_journal(self, envois, etat="envoyé"):
        (Path(self.dossier.name) / "journal.json").write_text(json.dumps({"courtier-test": {"etat": etat, "reponses": [], "envois": envois}}))

    def recu(self, corps, jours_apres=2, mid="<reponse-1@courtier.test>"):
        return mail(corps, "Courtier <contact@courtier.test>", "alex@exemple.org", J40 + timedelta(days=jours_apres), mid)

    def passer(self, commande, dossiers, modele=None):
        """Lance la commande en essai avec la boîte simulée ; modele = ce que dirait le modèle local (None : injoignable)."""
        boite = FausseBoite(dossiers)
        with mock.patch.object(self.A.imaplib, "IMAP4_SSL", lambda *_: boite), \
                mock.patch.object(self.A, "comprendre", lambda t: modele), \
                mock.patch.object(self.A, "rediger", getattr(self, "redacteur", lambda *a: None)):
            commande()
        apercus = sorted((self.d / "apercus").glob("*.eml")) if (self.d / "apercus").exists() else []
        trace = sorted((self.d / "fils").glob("*-courtier-test.json")) if (self.d / "fils").exists() else []
        return apercus, (json.loads(trace[-1].read_text()) if trace else None), boite

    def journal_en_memoire(self, commande, dossiers, modele=None):
        """Comme passer, mais rend aussi l'état en mémoire (l'essai n'écrit pas le journal)."""
        vu = {}
        orig = self.A.bloquer
        def espion(c, e, attente, pourquoi, essai):
            orig(c, e, attente, pourquoi, essai)
            vu.update(etat=e["etat"], question=e["question_en_attente"])
        with mock.patch.object(self.A, "bloquer", espion):
            apercus, trace, boite = self.passer(commande, dossiers, modele)
        return apercus, trace, vu


class Fil(Socle):
    # --- la relance est bloquée ---

    def test_relance_bloquee_question_siren_sans_reponse_modele_injoignable(self):
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN)], "Archive": [], "Sent": [self.demande], "Draft": []}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=True), dossiers)
        self.assertEqual(apercus, [], "aucune relance ne doit être écrite")
        self.assertEqual(vu["etat"], self.A.QUESTION)
        self.assertEqual(sorted(trace["question_en_attente"]["motifs"]), ["question", "siren", "url"])
        self.assertEqual(trace["boites_lues"], ["Inbox", "Archive", "Sent"], "tous les dossiers sauf les brouillons")
        self.assertEqual(trace["envoyes"], ["Sent"])
        self.assertEqual([x["sens"] for x in trace["fil"]], ["envoyé", "reçu"])

    def test_relance_bloquee_par_le_modele_local_seul(self):
        dossiers = {"Inbox": [self.recu(QUESTION_FLOUE)], "Sent": [self.demande]}
        self.assertEqual(self.A.demandes_motifs(QUESTION_FLOUE), [], "les motifs fixes ne voient rien ici")
        modele = {"demande": True, "quoi": ["autre"], "question": "Quelle fiche vous concerne ?"}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=True), dossiers, modele)
        self.assertEqual(apercus, [])
        self.assertEqual(vu["question"]["question"], "Quelle fiche vous concerne ?")

    def test_question_dans_un_autre_dossier_que_la_boite_de_reception(self):
        dossiers = {"Inbox": [], "Perso": [self.recu(QUESTION_SIREN)], "Sent": [self.demande]}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=True), dossiers)
        self.assertEqual(apercus, [])
        self.assertEqual(trace["question_en_attente"]["boite"], "Perso")

    def test_plainte_bloquee_aussi(self):
        self.ecrire_journal([{"date": J40.isoformat(), "type": "demande", "canal": "mail", "message_id": "<demande-1@exemple.org>"},
                             {"date": (J40 + timedelta(days=5)).isoformat(), "type": "relance", "canal": "mail", "message_id": "<r@exemple.org>"}], "relancé")
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN, jours_apres=6)], "Sent": [self.demande]}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=False), dossiers)
        self.assertFalse((self.d / "cnil").exists(), "aucune plainte préparée")
        self.assertEqual(json.loads((self.d / "journal.json").read_text())["courtier-test"]["etat"], self.A.QUESTION)

    def test_renouvellement_bloque(self):
        self.ecrire_journal([{"date": (date.today() - timedelta(days=95)).isoformat(), "type": "demande", "canal": "mail",
                              "message_id": "<demande-1@exemple.org>"}])
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN)], "Sent": [self.demande]}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_envoyer(99, essai=True), dossiers)
        self.assertEqual([f for f in apercus if "courtier_test" in f.name], [], "pas de nouvelle demande tant que la question attend")
        self.assertEqual(vu["etat"], self.A.QUESTION)

    # --- la relance part quand rien n'attend ---

    def test_relance_part_si_reponse_ecrite_a_la_main_dans_envoyes(self):
        reponse = mail("Je suis un particulier, cherchez à mon nom.", "alex@exemple.org", "contact@courtier.test",
                       J40 + timedelta(days=3), "<a-la-main@exemple.org>", "Re: Suite à votre demande")
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN)], "Sent": [self.demande, reponse]}
        apercus, trace, _ = self.passer(lambda: self.A.cmd_relancer(essai=True), dossiers)
        self.assertEqual(len(apercus), 1, "la question a eu sa réponse : la relance part")
        self.assertIsNone(trace["question_en_attente"])

    def test_relance_part_apres_un_simple_accuse(self):
        dossiers = {"Inbox": [self.recu(ACCUSE)], "Sent": [self.demande]}
        apercus, trace, _ = self.passer(lambda: self.A.cmd_relancer(essai=True), dossiers,
                                        {"demande": False, "quoi": [], "question": ""})
        self.assertEqual(len(apercus), 1)

    def test_formulaire_deja_refuse_une_fois_la_relance_part(self):
        self.ecrire_journal([{"date": J40.isoformat(), "type": "demande", "canal": "mail", "message_id": "<demande-1@exemple.org>"},
                             {"date": (J40 + timedelta(days=1)).isoformat(), "type": "rappel-canal", "canal": "mail", "message_id": "<rc@exemple.org>"}])
        insiste = self.recu("Please submit your request through our web form.", jours_apres=4)
        dossiers = {"Inbox": [insiste], "Sent": [self.demande]}
        apercus, trace, _ = self.passer(lambda: self.A.cmd_relancer(essai=True), dossiers,
                                        {"demande": True, "quoi": ["formulaire"], "question": "Passer par le formulaire"})
        self.assertEqual(len(apercus), 1, "« le mail suffit » a déjà été dit : la relance suit")

    def test_modele_local_seulement_sur_la_machine_ou_le_reseau_prive(self):
        for url, ok in (("http://127.0.0.1:19931/v1", True), ("http://100.112.75.26:9931/v1", True),
                        ("http://192.168.1.5:11434/v1", True), ("https://api.openai.com/v1", False),
                        ("https://api.anthropic.com/v1", False)):
            with mock.patch.dict(os.environ, {"MODELE_LOCAL_URL": url}):
                self.assertEqual(bool(self.A.url_modele_local()), ok, url)


class Protection(Socle):
    """L'état « question du courtier en attente » ne peut pas être effacé par un autre script (seconde passe, 01/12)."""

    def ouvrir(self):
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN)], "Sent": [self.demande]}
        self.passer(lambda: self.A.cmd_relancer(essai=False), dossiers)   # aucune relance : la question bloque
        j = json.loads((self.d / "journal.json").read_text())
        self.assertEqual(j["courtier-test"]["etat"], self.A.QUESTION)
        self.assertIn("courtier-test", json.loads((self.d / "questions-en-attente.json").read_text()))
        return dossiers

    def seconde_passe(self, etat="envoyé"):
        """Ce qu'a fait la seconde passe le 01/12 : un autre programme réécrit journal.json et change l'état."""
        import subprocess
        code = ("import json,sys; p=sys.argv[1]; j=json.load(open(p)); j['courtier-test']['etat']=sys.argv[2]; "
                "j['courtier-test'].pop('question_en_attente',None); json.dump(j,open(p,'w'))")
        subprocess.run([sys.executable, "-I", "-c", code, str(self.d / "journal.json"), etat], check=True)
        self.assertEqual(json.loads((self.d / "journal.json").read_text())["courtier-test"]["etat"], etat)

    def test_etat_remis_a_la_lecture_et_aucune_relance(self):
        dossiers = self.ouvrir()
        self.seconde_passe("envoyé")
        self.assertEqual(self.A.journal()["courtier-test"]["etat"], self.A.QUESTION, "remis dès la lecture du journal")
        with mock.patch.object(self.A, "envoyer_mail", side_effect=AssertionError("aucun mail ne doit partir")):
            self.passer(lambda: self.A.cmd_relancer(essai=False), dossiers)
        self.assertEqual(json.loads((self.d / "journal.json").read_text())["courtier-test"]["etat"], self.A.QUESTION)
        self.assertIn("remis à « question du courtier en attente »", (self.d / "journal.log").read_text())

    def test_etat_remis_a_l_ecriture_par_un_autre_appelant(self):
        self.ouvrir()
        j = json.loads((self.d / "journal.json").read_text())
        j["courtier-test"]["etat"] = "effacement confirmé"   # sans réponse du courtier qui le dise
        self.A.sauver_journal(j)
        self.assertEqual(json.loads((self.d / "journal.json").read_text())["courtier-test"]["etat"], self.A.QUESTION)

    def test_reponse_dans_envoyes_ferme_la_question(self):
        dossiers = self.ouvrir()
        reponse = mail("Je suis un particulier, cherchez à mon nom.", "alex@exemple.org", "contact@courtier.test",
                       J40 + timedelta(days=3), "<a-la-main@exemple.org>", "Re: Suite à votre demande")
        dossiers["Sent"].append(reponse)
        with mock.patch.object(self.A, "envoyer_mail", side_effect=AssertionError("aucun mail ne doit partir")):
            self.passer(lambda: self.A.cmd_relancer(essai=False), dossiers)
        self.assertEqual(json.loads((self.d / "questions-en-attente.json").read_text()), {})
        self.assertEqual(json.loads((self.d / "journal.json").read_text())["courtier-test"]["etat"], "envoyé")

    def test_confirmation_du_courtier_apres_la_question_ferme(self):
        self.ouvrir()
        j = json.loads((self.d / "journal.json").read_text())
        j["courtier-test"]["reponses"].append({"id": "<ok@courtier.test>", "classe": "effacement confirmé",
            "date": email.utils.format_datetime(datetime.combine(J40 + timedelta(days=9), datetime.min.time()).astimezone())})
        self.A.sauver_journal(j)
        self.assertEqual(json.loads((self.d / "journal.json").read_text())["courtier-test"]["etat"], "effacement confirmé")
        self.assertEqual(json.loads((self.d / "questions-en-attente.json").read_text()), {})



class Reponse(Socle):
    """L'agent répond seul aux questions des courtiers (14/12) : SIREN donné, données sensibles refusées poliment,
    rédaction par le modèle local seul (simulé ici), contrôle fixe du brouillon, rien qui ne soit connu de la fiche."""
    SIREN = "123456789"

    def setUp(self):
        super().setUp()
        (self.d / "fiche-reponses.json").write_text(json.dumps({"siren": [self.SIREN], "denomination": "Alex Exemple EI"}))
        self.vus = []

    def modele_ecrit(self, texte):
        def r(ident, depuis, t, donner, refuser):
            self.vus.append((donner, refuser))
            return texte
        self.redacteur = r

    def test_siren_donne_dans_le_fil_et_question_fermee(self):
        self.modele_ecrit(f"Madame, Monsieur,\n\nLe SIREN de mon entreprise individuelle est {self.SIREN}. Merci de "
                          "confirmer l'effacement sous un mois.\n\nAlex Exemple")
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN)], "Sent": [self.demande]}
        apercus, trace, _ = self.passer(lambda: self.A.cmd_relancer(essai=True), dossiers)
        self.assertEqual(len(apercus), 1, "une seule réponse, pas de relance en plus")
        m = email.message_from_bytes(apercus[0].read_bytes())
        self.assertEqual(m["To"], "dpo@courtier.test")
        self.assertEqual(m["In-Reply-To"], "<reponse-1@courtier.test>")
        self.assertIn(self.SIREN, m.get_payload(decode=True).decode())
        donner, refuser = self.vus[0]
        self.assertEqual(list(donner.values()), [[self.SIREN]])
        self.assertEqual(refuser, [])

    def test_donnees_sensibles_refusees_poliment(self):
        self.modele_ecrit("Bonjour,\n\nJe ne communique ni ma date de naissance ni mon téléphone : ma demande suffit à "
                          "m'identifier (RGPD art. 5.1.c, 12.6). Merci d'effacer mes données.\n\nAlex Exemple")
        q = "Bonjour, merci de nous indiquer votre date de naissance et votre numéro de téléphone pour retrouver votre dossier."
        dossiers = {"Inbox": [self.recu(q)], "Sent": [self.demande]}
        with mock.patch.object(self.A, "envoyer_mail", return_value="<rep@exemple.org>") as env:
            self.passer(lambda: self.A.cmd_relancer(essai=False), dossiers)
        self.assertEqual(env.call_count, 1)
        _, refuser = self.vus[0]
        self.assertEqual(sorted(refuser), ["date de naissance", "téléphone"])
        e = json.loads((self.d / "journal.json").read_text())["courtier-test"]
        self.assertEqual(e["refus_sensible"]["refuses"], ["date de naissance", "téléphone"], "signalé au point du lundi")
        self.assertEqual(e["envois"][-1]["type"], "reponse")
        self.assertEqual(self.A.registre(), {})

    def test_brouillon_avec_telephone_bloque(self):
        self.modele_ecrit("Bonjour, mon numéro est +33 6 00 00 00 00. Alex Exemple")
        q = "Bonjour, merci de nous indiquer votre numéro de téléphone."
        dossiers = {"Inbox": [self.recu(q)], "Sent": [self.demande]}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=True), dossiers)
        self.assertEqual(apercus, [], "le contrôle fixe arrête un brouillon qui donne une donnée sensible")
        self.assertEqual(vu["etat"], self.A.QUESTION)

    def test_question_inconnue_reste_pour_l_utilisateur(self):
        self.modele_ecrit("ne doit pas servir")
        dossiers = {"Inbox": [self.recu(QUESTION_FLOUE)], "Sent": [self.demande]}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=True), dossiers,
                                                     {"demande": True, "quoi": ["autre"], "question": "Quelle fiche ?"})
        self.assertEqual(apercus, [])
        self.assertEqual(self.vus, [], "rien de connu : le modèle n'est même pas appelé")
        self.assertEqual(vu["etat"], self.A.QUESTION)

    def test_modele_local_absent_rien_ne_part(self):
        self.redacteur = lambda *a: None
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN)], "Sent": [self.demande]}
        apercus, trace, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=True), dossiers)
        self.assertEqual(apercus, [], "pas de rédaction de secours : on attend le modèle local")
        self.assertEqual(vu["etat"], self.A.QUESTION)

    def test_mail_non_authentifie_rien_ne_part(self):
        self.modele_ecrit(f"SIREN {self.SIREN}. Alex Exemple")
        faux = mail(QUESTION_SIREN, "Courtier <contact@courtier.test>", "alex@exemple.org", J40 + timedelta(days=2), "<f@x>")
        faux = faux.replace(b"dkim=pass", b"dkim=fail")
        apercus, _, vu = self.journal_en_memoire(lambda: self.A.cmd_relancer(essai=True), {"Inbox": [faux], "Sent": [self.demande]})
        self.assertEqual(apercus, [])

    def test_une_seule_reponse_par_question(self):
        self.modele_ecrit(f"SIREN : {self.SIREN}.\n\nAlex Exemple")
        dossiers = {"Inbox": [self.recu(QUESTION_SIREN)], "Sent": [self.demande]}
        with mock.patch.object(self.A, "envoyer_mail", return_value="<rep@exemple.org>") as env:
            self.passer(lambda: self.A.cmd_relancer(essai=False), dossiers)
            self.passer(lambda: self.A.cmd_relancer(essai=False), dossiers)   # Envoyés simulés sans la réponse
        self.assertEqual(env.call_count, 1)

if __name__ == "__main__":
    unittest.main()
