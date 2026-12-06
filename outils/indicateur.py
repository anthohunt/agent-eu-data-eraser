#!/usr/bin/env python3
"""Indicateur principal de l'agent (standard des agents permanents, choix d'Anthony du 06/12/2026) : part des courtiers
suivis où les données sont effacées ou absentes (« effacement confirmé » ou « aucune donnée détenue »), cumulée semaine
par semaine, calculée depuis le journal (jamais déclarée par l'agent). Objectif : ≥ 50 % d'ici fin janvier 2027.
  indicateur.py [journal.json]  ->  JSON {passages: [{semaine, effaces, total, part}], valeur, detail}"""
import json, os, sys
from datetime import date, timedelta
from email.utils import parsedate_to_datetime

FINS = ("effacement confirmé", "aucune donnée détenue")
J = json.load(open(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "donnees", "journal.json"), encoding="utf-8"))


def jour(s):
    try: return date.fromisoformat(s[:10])
    except (TypeError, ValueError):
        try: return parsedate_to_datetime(s).date()
        except Exception: return None


debut, fin_de = None, {}
for k, c in J.items():
    e = [jour(x.get("date")) for x in c.get("envois") or [] if not x.get("essai")]
    e = [x for x in e if x]
    if e: debut = min([debut] + e) if debut else min(e)
    if c.get("etat") in FINS:
        r = [(jour(x.get("date")), x.get("classe")) for x in c.get("reponses") or []]
        d = [x for x, cl in r if x and cl in FINS] or [x for x, cl in r if x] or e
        fin_de[k] = min(d) if [x for x, cl in r if x and cl in FINS] else max(d) if d else None
lundi = (debut or date.today()) - timedelta(days=(debut or date.today()).weekday())
P, n = [], len(J)
while lundi <= date.today():
    eff = sum(1 for d in fin_de.values() if d and d < lundi + timedelta(days=7))
    P.append({"semaine": lundi.isoformat(), "effaces": eff, "total": n, "part": round(100 * eff / n, 1) if n else None})
    lundi += timedelta(days=7)
print(json.dumps({"passages": P, "valeur": P[-1]["part"] if P else None,
                  "detail": "%d courtiers sur %d" % (P[-1]["effaces"], n) if P else ""}, ensure_ascii=False))
