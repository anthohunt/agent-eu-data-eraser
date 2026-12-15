#!/bin/sh
# Lance une passe de l'agent de recherche (chaque semaine, par le calendrier).
# L'agent lit des pages web non fiables : il tourne dans un dossier temporaire qui ne contient QUE la liste publique
# (jamais donnees/), avec des outils limités (recherche et lecture web, lecture de ce dossier, écriture du seul
# fichier de propositions) et sans Bash. Le fichier rendu est vérifié avant d'être recopié dans le dépôt.
# Une machine peut régler l'environnement de Claude (compte, jeton) dans donnees/lancer-recherche.local, lu ici.
PATH="/usr/local/bin:$HOME/.local/bin:$PATH"; export PATH
ICI=$(cd "$(dirname "$0")/.." && pwd)
[ -f "$ICI/donnees/lancer-recherche.local" ] && . "$ICI/donnees/lancer-recherche.local"
[ -n "${MOTEUR_CMD:-}" ] && { CLAUDE_CMD="$MOTEUR_CMD"; RECHERCHE_CMD=""; }   # agents locaux (07/12) : Qwen 4 du laptop
[ "$1" = "--essai" ] && { echo "bac à sable prêt ; outil : ${RECHERCHE_CMD:-claude ($(command -v claude || echo absent))}"; exit 0; }
T=$(mktemp -d) || exit 1
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/docs" && cp "$ICI/recherche/consigne.md" "$T/consigne.md" || exit 1
# passe ciblée (facultatif) : FOCUS="Allemagne" sh recherche/lancer.sh
[ -n "$FOCUS" ] && printf '\nCette passe : concentre-toi sur les courtiers actifs en %s (sources de son autorité de protection des données, annuaires, politiques en langue locale).\n' "$FOCUS" >> "$T/consigne.md"
# les propositions sont propres à l'utilisateur : elles vivent dans donnees/, hors dépôt. L'agent les LIT (deja-proposes)
# et écrit ses seules trouvailles dans un fichier absent au départ (08/12 : le fichier déjà là passait pour écrit, Qwen
# a fini sans rien écrire et la liste d'avant ressortait telle quelle comme « rendu »)
P="$ICI/donnees/courtiers-proposes.json"
[ -f "$P" ] || printf '{"a_valider": [], "corrections": []}\n' > "$P"
# 15/12 : Qwen lisait en entier la liste, les ajouts et les propositions (12 000 caractères) puis 5 pages web : contexte
# dépassé. Il reçoit seulement ce qui lui sert : les courtiers connus (id et domaines, une ligne chacun) et les 5 à revérifier,
# choisis ici (date de vu_le ou de la dernière revérification, la plus ancienne d'abord : donnees/reverifies.json).
python3 - "$ICI" "$T/docs" <<'PY' || exit 1
import json, os, sys
ici, docs = sys.argv[1], sys.argv[2]
lire = lambda f, d: json.load(open(f, encoding="utf-8")) if os.path.exists(f) else d
liste = lire(ici + "/effacement/courtiers.json", []) + lire(ici + "/donnees/courtiers-ajoutes.json", [])
props = lire(ici + "/donnees/courtiers-proposes.json", {}).get("a_valider", [])
with open(docs + "/connus.txt", "w", encoding="utf-8") as h:
    for x in liste + props: h.write("%s %s\n" % (x.get("id"), " ".join(x.get("domaines") or [])))
rev = lire(ici + "/donnees/reverifies.json", {})
liste.sort(key=lambda x: max(x.get("vu_le") or "", rev.get(x.get("id"), "")))
json.dump([{k: x.get(k) for k in ("id", "nom", "adresse", "source")} for x in liste[:5]],
          open(docs + "/a-verifier.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PY
# L'outil d'IA est réglable : RECHERCHE_CMD = une commande qui lit la consigne sur son entrée, travaille dans le dossier
# courant et modifie docs/courtiers-proposes.json. Par défaut, Claude Code avec des outils limités (pas de shell).
# Avec un autre outil, lui donner les mêmes limites : recherche web, lecture du dossier, écriture de ce seul fichier.
if [ -n "$RECHERCHE_CMD" ]; then
  # le fichier de trouvailles est absent au départ : il faut aussi le droit de le créer (Write)
  case "$RECHERCHE_CMD" in *"Write(/docs/courtiers-proposes.json)"*) ;; *) RECHERCHE_CMD="$RECHERCHE_CMD --allowedTools \"Write(/docs/courtiers-proposes.json)\"";; esac
  ( cd "$T" && sh -c "$RECHERCHE_CMD" < consigne.md ) >> "$ICI/donnees/recherche.log" 2>&1
else
  ( cd "$T" && AGENT_NOM="Effacement › recherche" "${CLAUDE_CMD:-claude}" -p --allowedTools "WebSearch" "WebFetch" "Read(/**)" "Write(/docs/courtiers-proposes.json)" "Edit(/docs/courtiers-proposes.json)" --disallowedTools "Bash" \
      < consigne.md ) >> "$ICI/donnees/recherche.log" 2>&1
fi
# pas de fichier écrit = rien rendu (la sortie d'avant n'est pas recopiée : le contrôle du cycle voit le passage vide)
[ -s "$T/docs/courtiers-proposes.json" ] || { echo "$(date '+%F %T') rien rendu : l'agent n'a pas écrit docs/courtiers-proposes.json" >> "$ICI/donnees/recherche.log"; exit 1; }
cp "$T/docs/courtiers-proposes.json" "$ICI/donnees/recherche-derniere-sortie.json"
python3 - "$T/docs/courtiers-proposes.json" "$P" "$ICI/effacement/courtiers.json" "$ICI/donnees/courtiers-ajoutes.json" <<'PY' >> "$ICI/donnees/recherche.log" 2>&1 || exit 1
import json, os, re, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
avant = json.load(open(sys.argv[2], encoding="utf-8"))
connus = {x["id"] for f in sys.argv[3:] if os.path.exists(f) for x in json.load(open(f, encoding="utf-8"))}
connus |= {x["id"] for x in avant.get("a_valider", [])}
garde = {"a_valider": [], "corrections": []}
def domaine_ok(adresse, domaines):
    dom = adresse.rsplit("@", 1)[-1].lower()
    return any(dom == k.lower() or dom.endswith("." + k.lower()) for k in domaines)
for x in d.get("a_valider", []):  # chaque proposition est contrôlée seule : une mauvaise ne fait pas tomber les autres
    a = str(x.get("adresse", "")).strip()
    raison = ("adresse invalide" if not re.fullmatch(r"[^@\s,;]+@[a-z0-9.-]+\.[a-z]{2,}", a.lower()) else
              "source non https" if not str(x.get("source", "")).startswith("https://") else
              "adresse hors des domaines du courtier" if not domaine_ok(a, x.get("domaines", [])) else None)
    raison = raison or ("déjà connu ou proposé" if x.get("id") in connus else None)
    if raison:
        print(f"écartée : {x.get('id')} ({raison})")
    else:
        garde["a_valider"].append({**x, "adresse": a})
for x in d.get("corrections", []):
    if re.fullmatch(r"[^@\s,;]+@[a-z0-9.-]+\.[a-z]{2,}", str(x.get("nouvelle", "")).lower()) and str(x.get("source", "")).startswith("https://"):
        garde["corrections"].append(x)
    else:
        print(f"correction écartée : {x.get('id')}")
verifies = [x for x in d.get("verifies", []) if str(x.get("source", "")).startswith("https://")]
# date de revérification gardée : la passe suivante prend les 5 suivants au lieu des mêmes 5 (tous vu_le 2026-11-09)
f_rev = os.path.join(os.path.dirname(sys.argv[2]), "reverifies.json")
rev = json.load(open(f_rev, encoding="utf-8")) if os.path.exists(f_rev) else {}
rev.update({str(x.get("id")): __import__("datetime").date.today().isoformat() for x in verifies})
json.dump(rev, open(f_rev, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
# ajout aux propositions existantes : leurs marques (a_ecarter, doute_leve) sont gardées telles quelles
deja = {x.get("id") for x in avant.get("corrections", [])}
avant["a_valider"] = avant.get("a_valider", []) + garde["a_valider"]
avant["corrections"] = avant.get("corrections", []) + [x for x in garde["corrections"] if x.get("id") not in deja]
json.dump(avant, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"{__import__('datetime').datetime.now():%F %T} nouvelles propositions : {len(garde['a_valider'])}, corrections : {len(garde['corrections'])}, "
      f"courtiers revérifiés : {len(verifies)} ({', '.join(str(x.get('id')) for x in verifies) or 'aucun'}) ; en attente au total : {len(avant['a_valider'])}")
PY
# Si l'utilisateur a choisi la validation automatique (donnees/reglages.json), les propositions dont l'adresse est
# vérifiée entrent seules dans sa liste ; les autres attendent son « OUI » au point.
"$ICI/lancer.sh" admettre
