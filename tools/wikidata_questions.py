#!/usr/bin/env python3
"""Fabrique des questions justes à 100 % à partir de Wikidata (aucune IA).

Chaque modèle de question lit des faits stables (capitales, préfectures, auteurs, réalisateurs…),
écarte les cas ambigus (plusieurs bonnes réponses, titres en double, libellés manquants)
et choisit les mauvaises réponses parmi des éléments du même genre (même continent, même siècle…).
La difficulté vient de la notoriété du sujet : nombre d'articles Wikipédia qui en parlent.

Les questions vont dans batches/wikidata.json ; relancer le script n'ajoute que les nouvelles.

  python tools/wikidata_questions.py [--only capitales,films] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import random
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_questions import (  # noqa: E402
    MAX_ANSWER_LEN, MAX_QUESTION_LEN, ROOT, clean_candidate, is_duplicate, load_all_questions, load_index,
    normalize, tokens, write_batch, write_index,
)

ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "quiz-questions-generator/1.0 (questions de quiz en francais)"
BATCH = "batches/wikidata.json"
QID = re.compile(r"^Q\d+$")


# ---------------------------------------------------------------------------------------------
# Accès à Wikidata
# ---------------------------------------------------------------------------------------------

def sparql(query: str) -> list[dict]:
    """Exécute une requête et renvoie les lignes sous forme {variable: valeur}."""
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": query, "format": "json"})
    headers = {"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.URLError as e:
            if isinstance(e.reason, ssl.SSLError):
                # Certains postes Windows ont un magasin de certificats que Python lit mal : curl (Windows) le lit bien.
                data = _sparql_with_curl(query)
                break
            if attempt == 3:
                raise
            time.sleep(10 * (attempt + 1))
    rows = []
    for b in data["results"]["bindings"]:
        rows.append({k: v["value"] for k, v in b.items()})
    time.sleep(1.5)  # politesse envers le service public
    return rows


def _sparql_with_curl(query: str) -> dict:
    for attempt in range(4):
        out = subprocess.run(
            ["curl", "-s", "-f", "-G", ENDPOINT, "--data-urlencode", "query@-", "-H",
             "Accept: application/sparql-results+json", "-A", USER_AGENT],
            input=query.encode("utf-8"), capture_output=True, timeout=240,
        )
        if out.returncode == 0:
            return json.loads(out.stdout.decode("utf-8"))
        time.sleep(15 * (attempt + 1))
    raise RuntimeError(f"curl a échoué (code {out.returncode})")


LABELS = 'SERVICE wikibase:label { bd:serviceParam wikibase:language "fr,mul". }'


def good_label(text: str | None) -> bool:
    return bool(text) and not QID.match(text) and len(text) <= MAX_ANSWER_LEN


def year(value: str | None) -> int | None:
    if not value:
        return None
    m = re.match(r"^(-?\d{1,4})-", value)
    return int(m.group(1)) if m else None


def cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def difficulty_by_fame(items: list[dict], keys: tuple[str, ...] = ("links",)) -> None:
    """Le tiers le plus connu en niveau 1, le suivant en 2, le reste en 3.

    Avec plusieurs critères (notoriété de l'œuvre ET de son auteur), on fait la moyenne des rangs :
    un film célèbre d'un réalisateur peu connu n'est pas une question facile.
    """
    n = len(items)
    if n == 0:
        return
    score = {id(it): 0.0 for it in items}
    for key in keys:
        for rank, it in enumerate(sorted(items, key=lambda it: -it.get(key, 0))):
            score[id(it)] += rank / n
    ordered = sorted(items, key=lambda it: score[id(it)])
    for i, it in enumerate(ordered):
        it["diff"] = 1 if i < n / 3 else 2 if i < 2 * n / 3 else 3


def pick_distractors(answer: str, same_group: list[str], pool: list[str], k: int = 3) -> list[str] | None:
    """Mauvaises réponses du même groupe d'abord (même continent, même région…), sinon du reste."""
    seen = {normalize(answer)}
    chosen: list[str] = []
    for source in (same_group, pool):
        candidates = [c for c in source if normalize(c) not in seen]
        random.shuffle(candidates)
        for c in candidates:
            if len(chosen) == k:
                break
            if normalize(c) in seen:
                continue
            seen.add(normalize(c))
            chosen.append(c)
    return chosen if len(chosen) == k else None


def make(cat: str, diff: int, q: str, answer: str, distractors: list[str], fact: str) -> dict | None:
    if len(q) > MAX_QUESTION_LEN:
        return None
    return clean_candidate({"q": q, "answers": [answer] + distractors, "difficulty": diff, "fact": fact}, cat)


# ---------------------------------------------------------------------------------------------
# Modèles de questions
# ---------------------------------------------------------------------------------------------

def capitales() -> list[dict]:
    rows = sparql(f"""
SELECT ?country ?countryLabel ?capital ?capitalLabel ?continentLabel ?links WHERE {{
  ?country wdt:P31 wd:Q3624078 ; wdt:P36 ?capital ; wikibase:sitelinks ?links .
  FILTER NOT EXISTS {{ ?country wdt:P31 wd:Q3024240 }}
  FILTER NOT EXISTS {{ ?country wdt:P576 ?end }}
  OPTIONAL {{ ?country wdt:P30 ?continent }}
  {LABELS}
}}""")
    countries: dict[str, dict] = {}
    for r in rows:
        c = countries.setdefault(r["country"], {"name": r.get("countryLabel"), "capitals": {}, "continents": set(),
                                                "links": int(r["links"])})
        c["capitals"][r["capital"]] = r.get("capitalLabel")
        if r.get("continentLabel"):
            c["continents"].add(r["continentLabel"])
    # Pays à une seule capitale officielle, libellés français présents.
    items = []
    for c in countries.values():
        if len(c["capitals"]) != 1:
            continue
        capital = next(iter(c["capitals"].values()))
        if not good_label(c["name"]) or not good_label(capital):
            continue
        items.append({"country": c["name"], "capital": capital, "continents": c["continents"], "links": c["links"]})
    # Deux pays avec la même capitale (libellé) : ambigu dans le sens « capitale -> pays ».
    capital_count = defaultdict(int)
    for it in items:
        capital_count[normalize(it["capital"])] += 1
    difficulty_by_fame(items)
    by_continent = defaultdict(list)
    for it in items:
        for cont in it["continents"]:
            by_continent[cont].append(it)
    all_caps = [it["capital"] for it in items]
    all_countries = [it["country"] for it in items]
    out = []
    for it in items:
        group = [o for cont in it["continents"] for o in by_continent[cont] if o is not it]
        continent = " / ".join(sorted(it["continents"])) or "le monde"
        d = pick_distractors(it["capital"], [o["capital"] for o in group], all_caps)
        if d:
            out.append(make("geo", it["diff"], f"Quelle est la capitale de ce pays : {it['country']} ?",
                            it["capital"], d, f"{it['country']} se trouve en {continent}." if it["continents"] else ""))
        if capital_count[normalize(it["capital"])] == 1:
            d = pick_distractors(it["country"], [o["country"] for o in group], all_countries)
            if d:
                out.append(make("geo", min(3, it["diff"] + 1), f"{it['capital']} est la capitale de quel pays ?",
                                it["country"], d, f"{it['country']} se trouve en {continent}." if it["continents"] else ""))
    return out


def departements() -> list[dict]:
    rows = sparql(f"""
SELECT ?dep ?depLabel ?code ?pref ?prefLabel ?regionLabel ?links WHERE {{
  ?dep wdt:P31 wd:Q6465 ; wdt:P2586 ?code ; wdt:P36 ?pref ; wikibase:sitelinks ?links .
  OPTIONAL {{ ?dep wdt:P131 ?region . ?region wdt:P31 wd:Q36784 . }}
  {LABELS}
}}""")
    deps: dict[str, dict] = {}
    for r in rows:
        d = deps.setdefault(r["dep"], {"name": r.get("depLabel"), "codes": set(), "prefs": set(), "region": None,
                                        "links": int(r["links"])})
        d["codes"].add(r["code"])
        d["prefs"].add(r.get("prefLabel"))
        d["region"] = d["region"] or r.get("regionLabel")
    items = [
        {"name": _short_dep_name(d["name"]), "code": next(iter(d["codes"])), "pref": next(iter(d["prefs"])),
         "region": d["region"], "links": d["links"]}
        for d in deps.values()
        if len(d["codes"]) == 1 and len(d["prefs"]) == 1 and good_label(d["name"]) and good_label(next(iter(d["prefs"])))
    ]
    difficulty_by_fame(items)
    by_region = defaultdict(list)
    for it in items:
        by_region[it["region"]].append(it)
    all_prefs = [it["pref"] for it in items]
    all_names = [it["name"] for it in items]
    all_codes = [it["code"] for it in items]
    out = []
    for it in items:
        group = [o for o in by_region[it["region"]] if o is not it]
        fact = f"Ce département fait partie de la région {it['region']}." if it["region"] else ""
        d = pick_distractors(it["pref"], [o["pref"] for o in group], all_prefs)
        if d and normalize(it["pref"]) != normalize(it["name"]):
            out.append(make("france", it["diff"], f"Quelle est la préfecture de ce département : {it['name']} ?",
                            it["pref"], d, fact))
        d = pick_distractors(it["name"], [o["name"] for o in group], all_names)
        if d:
            out.append(make("france", min(3, it["diff"] + 1), f"Quel département porte le numéro {it['code']} ?",
                            it["name"], d, f"Sa préfecture est {it['pref']}."))
        # Numéros voisins comme mauvaises réponses : plus dur qu'un numéro au hasard.
        near = sorted(all_codes, key=lambda c: abs(_code_value(c) - _code_value(it["code"])))[1:7]
        d = pick_distractors(it["code"], near, all_codes)
        if d:
            out.append(make("france", min(3, it["diff"] + 1), f"Quel est le numéro du département : {it['name']} ?",
                            it["code"], d, f"Sa préfecture est {it['pref']}."))
    return out


def _short_dep_name(name: str | None) -> str | None:
    """« département de Paris » -> « Paris »."""
    if not name:
        return name
    return re.sub(r"^département (de la |de l'|des |du |de |d')", "", name, flags=re.I)


def _code_value(code: str) -> float:
    code = code.upper().replace("2A", "20.1").replace("2B", "20.2")
    try:
        return float(code)
    except ValueError:
        return 0.0


def monnaies() -> list[dict]:
    rows = sparql(f"""
SELECT ?country ?countryLabel ?cur ?curLabel ?iso ?links ?continentLabel WHERE {{
  ?country wdt:P31 wd:Q3624078 ; wdt:P38 ?cur ; wikibase:sitelinks ?links .
  FILTER NOT EXISTS {{ ?country wdt:P31 wd:Q3024240 }}
  OPTIONAL {{ ?cur wdt:P498 ?iso }}
  OPTIONAL {{ ?country wdt:P30 ?continent }}
  {LABELS}
}}""")
    countries: dict[str, dict] = {}
    for r in rows:
        c = countries.setdefault(r["country"], {"name": r.get("countryLabel"), "curs": {}, "iso": None,
                                                "links": int(r["links"]), "continents": set()})
        c["curs"][r["cur"]] = r.get("curLabel")
        c["iso"] = c["iso"] or r.get("iso")
        if r.get("continentLabel"):
            c["continents"].add(r["continentLabel"])
    items = [
        {"name": c["name"], "cur": cap(next(iter(c["curs"].values()))), "iso": c["iso"], "links": c["links"],
         "continents": c["continents"]}
        for c in countries.values()
        if len(c["curs"]) == 1 and good_label(c["name"]) and good_label(next(iter(c["curs"].values())))
    ]
    difficulty_by_fame(items)
    pool = sorted({it["cur"] for it in items})
    by_continent = defaultdict(set)
    for it in items:
        for cont in it["continents"]:
            by_continent[cont].add(it["cur"])
    out = []
    for it in items:
        # Pièges : monnaies de pays du même continent (un dollar australien pour le Burkina, c'est trop facile).
        near = sorted({cur for cont in it["continents"] for cur in by_continent[cont]})
        d = pick_distractors(it["cur"], near, pool)
        if d:
            fact = f"Son code international est {it['iso']}." if it["iso"] else ""
            out.append(make("culture", it["diff"], f"Quelle est la monnaie officielle de ce pays : {it['name']} ?",
                            it["cur"], d, fact))
    return out


def _works(kind: str, prop: str, min_links: int, extra: str = "", notable: bool = False) -> list[dict]:
    """Œuvres (livres, tableaux, films) avec un seul auteur et un titre français non ambigu.

    notable : ne garder que les « œuvres notables » (P800) de leur auteur. Indispensable pour les
    tableaux : Wikidata en compte près d'un million et la requête complète dépasse le temps limite.
    """
    rows = sparql(f"""
SELECT ?work ?workLabel ?creator ?creatorLabel ?date ?links ?clinks ?born {extra.split('|')[0] if extra else ''} WHERE {{
  {'?creator wdt:P800 ?work .' if notable else ''}
  ?work wdt:P31 wd:{kind} ; wdt:{prop} ?creator ; wikibase:sitelinks ?links .
  FILTER(?links >= {min_links})
  ?creator wikibase:sitelinks ?clinks .
  OPTIONAL {{ ?work wdt:{'P571' if kind == 'Q3305213' else 'P577'} ?date }}
  OPTIONAL {{ ?creator wdt:P569 ?born }}
  {extra.split('|')[1] if extra else ''}
  {LABELS}
}}""")
    works: dict[str, dict] = {}
    for r in rows:
        w = works.setdefault(r["work"], {"title": r.get("workLabel"), "creators": {}, "years": set(),
                                          "links": int(r["links"]), "born": {}, "extra": None, "clinks": {}})
        w["creators"][r["creator"]] = r.get("creatorLabel")
        w["clinks"][r["creator"]] = int(r["clinks"])
        if year(r.get("born")) is not None:
            w["born"][r["creator"]] = year(r.get("born"))
        if year(r.get("date")) is not None:
            w["years"].add(year(r.get("date")))
        if r.get("collectionLabel"):
            w["extra"] = w["extra"] or r["collectionLabel"]
    items = []
    title_count = defaultdict(int)
    for w in works.values():
        title_count[normalize(w["title"] or "")] += 1
    for w in works.values():
        if len(w["creators"]) != 1 or not good_label(w["title"]):
            continue
        cid, creator = next(iter(w["creators"].items()))
        if not good_label(creator) or title_count[normalize(w["title"])] > 1:
            continue
        if normalize(creator) in normalize(w["title"]):
            continue
        items.append({"title": w["title"], "creator": cap(creator), "year": min(w["years"]) if w["years"] else None,
                      "born": w["born"].get(cid), "links": w["links"], "clinks": w["clinks"][cid], "extra": w["extra"]})
    difficulty_by_fame(items, ("links", "clinks"))
    return items


def _creator_question(items: list[dict], cat: str, template: str, fact_fn) -> list[dict]:
    creators = sorted({it["creator"] for it in items})
    born = {it["creator"]: it["born"] for it in items}
    out = []
    for it in items:
        # Mauvaises réponses : créateurs de la même époque (nés à moins de 40 ans d'écart).
        same_era = [c for c in creators if born.get(c) and it["born"] and abs(born[c] - it["born"]) <= 40]
        d = pick_distractors(it["creator"], same_era, creators)
        if d:
            q = template.format(title=it["title"], year=it["year"])
            out.append(make(cat, it["diff"], q, it["creator"], d, fact_fn(it)))
    return out


def livres() -> list[dict]:
    items = _works("Q7725634", "P50", 45)
    return _creator_question(items, "arts", "Qui a écrit « {title} » ?",
                             lambda it: f"L'œuvre a été publiée en {it['year']}." if it["year"] else "")


def tableaux() -> list[dict]:
    items = _works("Q3305213", "P170", 20, notable=True)
    return _creator_question(items, "arts", "Qui a peint « {title} » ?",
                             lambda it: f"Le tableau date d'environ {it['year']}." if it["year"] else "")


def films() -> list[dict]:
    # L'année dans la question lève l'ambiguïté des remakes (« Le Roi lion » de 1994 ou de 2019).
    items = [it for it in _works("Q11424", "P57", 55) if it["year"]]
    return _creator_question(items, "cinema", "Qui a réalisé le film « {title} » ({year}) ?", lambda it: "")


def elements() -> list[dict]:
    rows = sparql(f"""
SELECT ?el ?elLabel ?sym ?z ?links WHERE {{
  ?el wdt:P31 wd:Q11344 ; wdt:P246 ?sym ; wdt:P1086 ?z ; wikibase:sitelinks ?links .
  FILTER(?z >= 1 && ?z <= 118)  # les 118 éléments connus, pas les hypothétiques (« unbiquadium »)
  {LABELS}
}}""")
    items = []
    seen = set()
    for r in rows:
        if r["el"] in seen or not good_label(r.get("elLabel")):
            continue
        seen.add(r["el"])
        items.append({"name": cap(r["elLabel"]), "sym": r["sym"], "z": int(float(r["z"])), "links": int(r["links"])})
    difficulty_by_fame(items)
    names = [it["name"] for it in items]
    syms = [it["sym"] for it in items]
    out = []
    for it in items:
        near = [o["name"] for o in sorted(items, key=lambda o: abs(o["z"] - it["z"]))[1:10]]
        d = pick_distractors(it["name"], near, names)
        if d:
            out.append(make("sciences", it["diff"], f"Quel élément chimique a pour symbole « {it['sym']} » ?",
                            it["name"], d, f"Son numéro atomique est {it['z']}."))
        # Symboles qui commencent par la même lettre : le piège classique.
        similar = [s for s in syms if s[0] == it["sym"][0]]
        d = pick_distractors(it["sym"], similar, syms)
        if d:
            out.append(make("sciences", it["diff"], f"Quel est le symbole chimique de cet élément : {it['name']} ?",
                            it["sym"], d, f"Son numéro atomique est {it['z']}."))
    return out


TEMPLATES = {
    "capitales": capitales,
    "departements": departements,
    "monnaies": monnaies,
    "livres": livres,
    "tableaux": tableaux,
    "films": films,
    "elements": elements,
}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--only", default="", help="modèles séparés par des virgules : " + ", ".join(TEMPLATES))
    p.add_argument("--dry-run", action="store_true", help="affiche un échantillon sans rien écrire")
    args = p.parse_args()
    random.seed(20261205)  # mêmes mauvaises réponses d'une exécution à l'autre

    names = [n.strip() for n in args.only.split(",") if n.strip()] or list(TEMPLATES)
    index = load_index()
    existing = load_all_questions(index)
    for q in existing:
        q["_tokens"] = tokens(q["q"])
    known = {q["id"] for q in existing} | set(index.get("removed", []))
    # Les questions à modèle fixe se ressemblent toutes (« symbole « C » » / « symbole « H » ») :
    # on ne les compare qu'aux questions écrites à la main ou par l'IA, pas entre elles.
    path = ROOT / BATCH
    wikidata_ids = {q["id"] for q in json.loads(path.read_text(encoding="utf-8"))["questions"]} if path.exists() else set()
    by_cat = defaultdict(list)
    for q in existing:
        if q["id"] not in wikidata_ids:
            by_cat[q["cat"]].append(q)

    added = []
    for name in names:
        try:
            produced = [q for q in TEMPLATES[name]() if q]
        except Exception as e:  # un modèle en panne n'empêche pas les autres
            print(f"- {name} : échec ({e})")
            continue
        new = []
        for q in produced:
            if q["id"] in known:
                continue
            # Doublon d'une question écrite à la main ou par l'IA : on garde l'existante.
            if is_duplicate(q, by_cat[q["cat"]]):
                continue
            known.add(q["id"])
            new.append(q)
        levels = [sum(1 for q in new if q["diff"] == lvl) for lvl in (1, 2, 3)]
        print(f"- {name} : {len(produced)} fabriquées, {len(new)} nouvelles (niveaux 1/2/3 : {levels})")
        if args.dry_run:
            for q in random.sample(new, min(4, len(new))):
                print(f"    [{q['diff']}] {q['q']}  ->  {q['answers'][0]}   (pièges : {', '.join(q['answers'][1:])})")
                if q["fact"]:
                    print(f"        {q['fact']}")
        added.extend(new)

    if args.dry_run or not added:
        print(f"{len(added)} nouvelles questions" + (" (rien écrit)" if args.dry_run else ""))
        return 0
    current = json.loads(path.read_text(encoding="utf-8"))["questions"] if path.exists() else []
    write_batch(path, current + [{k: v for k, v in q.items() if not k.startswith("_")} for q in added])
    index["batches"] = [b for b in index.get("batches", []) if b["file"] != BATCH]
    index["batches"].insert(1, {"file": BATCH, "count": len(current) + len(added)})
    write_index(index, existing + added)
    print(f"{len(added)} questions ajoutées dans {BATCH} (total {index['total']}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
