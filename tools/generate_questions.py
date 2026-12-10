#!/usr/bin/env python3
"""Génère de nouvelles questions de quiz en français avec une IA gratuite et les ajoute au dépôt.

Fournisseurs (offres gratuites) :
  - Google Gemini   : variable GEMINI_API_KEY  (modèles : GEMINI_MODEL, défaut gemini-flash-latest,
                      et GEMINI_FALLBACK_MODEL, défaut gemini-flash-lite-latest)
  - Mistral         : variable MISTRAL_API_KEY (modèle : MISTRAL_MODEL, défaut mistral-small-latest),
                      utilisé seulement sans clé Gemini : son API n'est plus gratuite (HTTP 402).
Avec Gemini, le modèle principal génère et l'autre modèle vérifie (avis indépendant) ; chacun
sert de secours à l'autre quand il est saturé ou à court de quota.

Pipeline pour chaque catégorie :
  1. un sous-thème tiré au hasard + un échantillon de questions existantes à ne pas répéter ;
  2. l'IA propose des questions (QCM à 4 réponses, la bonne en premier, 3 niveaux) ;
  3. contrôle de forme et suppression des doublons (texte normalisé + ressemblance) ;
  4. vérification : l'IA répond aux questions sans connaître la réponse ; on ne garde que
     celles où elle retrouve la bonne réponse avec certitude et sans ambiguïté.
Les questions retenues vont dans batches/AAAA-MM-JJ.json et index.json est mis à jour.

Usage :
  python tools/generate_questions.py [--per-category 10] [--rounds 1] [--categories histoire,geo]
  python tools/generate_questions.py --fake      # sans IA, pour tester la mécanique
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from categories import BY_ID, CATEGORIES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "index.json"
# Questions générées dont la vérification par l'AUTRE modèle n'a pas pu se faire (saturé, quota) :
# on les garde de côté pour la prochaine tâche au lieu de les faire relire par le modèle qui les a écrites.
PENDING = ROOT / "tools" / "pending.json"
PENDING_MAX = 300
# Questions jugées en un seul appel : le quota gratuit compte les appels, pas les questions.
VERIFY_CHUNK = int(os.environ.get("VERIFY_CHUNK", "30"))
BATCHES = ROOT / "batches"

MAX_QUESTION_LEN = 180  # lisible sur une TV en 2-3 lignes
MAX_ANSWER_LEN = 60
MAX_FACT_LEN = 260
MIN_INTERVAL = float(os.environ.get("LLM_MIN_INTERVAL", "15"))  # secondes entre deux appels (quotas gratuits)

DIFFICULTY_TEXT = (
    "Niveaux : 1 = facile, connu de presque tout le monde ; "
    "2 = moyen, demande une bonne culture générale ; "
    "3 = difficile, pour les connaisseurs du sujet (mais la réponse doit rester vérifiable)."
)
KIDS_DIFFICULTY_TEXT = (
    "Public : des enfants de 6 à 12 ans. Niveaux : 1 = facile pour un enfant de 6 ans ; "
    "2 = pour un enfant de 9 ans ; 3 = pour un enfant de 12 ans. Vocabulaire simple."
)


# ---------------------------------------------------------------------------------------------
# Normalisation, identifiants, doublons
# ---------------------------------------------------------------------------------------------

STOP_WORDS = set(
    "le la les l un une des de du d a au aux et ou en dans sur pour par avec est sont qui que quel quelle "
    "quels quelles quoi comment combien ce cette ces son sa ses il elle on s se t y ne pas plus".split()
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return text.strip()


def tokens(text: str) -> set[str]:
    return {w for w in normalize(text).split() if w not in STOP_WORDS and len(w) > 1}


def question_id(q: dict) -> str:
    key = normalize(q["q"]) + "|" + normalize(q["answers"][0])
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def is_duplicate(candidate: dict, existing: list[dict]) -> bool:
    """Même bonne réponse et énoncé très proche, ou énoncé quasi identique."""
    ct = tokens(candidate["q"])
    ca = normalize(candidate["answers"][0])
    for other in existing:
        ot = other.get("_tokens") or tokens(other["q"])
        if not ct or not ot:
            continue
        sim = len(ct & ot) / len(ct | ot)
        if sim >= 0.8 or (sim >= 0.45 and normalize(other["answers"][0]) == ca):
            return True
    return False


# ---------------------------------------------------------------------------------------------
# Lecture / écriture du dépôt
# ---------------------------------------------------------------------------------------------

def load_index() -> dict:
    if INDEX.exists():
        return json.loads(INDEX.read_text(encoding="utf-8"))
    return {"version": 1, "updatedAt": "", "categories": [], "batches": [], "removed": [], "total": 0}


def load_all_questions(index: dict) -> list[dict]:
    removed = set(index.get("removed", []))
    out = []
    for batch in index.get("batches", []):
        path = ROOT / batch["file"]
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            out.extend(q for q in data["questions"] if q["id"] not in removed)
    return out


def write_batch(path: Path, questions: list[dict]) -> None:
    """Une question par ligne : diffs lisibles et suppression facile à la main."""
    lines = [json.dumps(q, ensure_ascii=False) for q in questions]
    body = '{"questions": [\n' + ",\n".join(lines) + "\n]}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def write_index(index: dict, all_questions: list[dict]) -> None:
    index["updatedAt"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Empreinte du contenu de chaque lot : l'appli retélécharge un lot dès qu'il change,
    # même si son nombre de questions reste le même (2 retirées, 2 ajoutées).
    for batch in index.get("batches", []):
        path = ROOT / batch["file"]
        if path.exists():
            batch["rev"] = zlib.crc32(path.read_bytes().replace(b"\r\n", b"\n"))
    index["categories"] = [{"id": c["id"], "name": c["name"], "icon": c["icon"]} for c in CATEGORIES]
    index["total"] = len(all_questions)
    counts: dict[str, int] = {}
    for q in all_questions:
        counts[q["cat"]] = counts.get(q["cat"], 0) + 1
    index["counts"] = dict(sorted(counts.items()))
    INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------------------------
# Fournisseurs d'IA
# ---------------------------------------------------------------------------------------------

class LlmError(Exception):
    pass


class Provider:
    name = "?"
    _last_call = 0.0

    # Modèle qui a donné la dernière réponse (pour faire vérifier par un autre modèle).
    last_model: str | None = None

    def ask_json(self, prompt: str, schema: dict, temperature: float, exclude: str | None = None) -> object:
        """exclude : modèle à ne pas utiliser (celui qui a écrit les questions à vérifier)."""
        raise NotImplementedError

    def _throttle(self) -> None:
        wait = MIN_INTERVAL - (time.monotonic() - Provider._last_call)
        if wait > 0:
            time.sleep(wait)
        Provider._last_call = time.monotonic()

    def _post(self, url: str, body: dict, headers: dict, attempts: int = 4) -> dict:
        data = json.dumps(body).encode("utf-8")
        delay = 30.0
        for attempt in range(attempts):
            self._throttle()
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req, timeout=180) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:1500]
                # Quota du jour épuisé : inutile d'insister, on s'arrête en gardant ce qui est fait.
                if e.code == 429 and re.search(r"per ?day|PerDay|daily", detail, flags=re.I):
                    raise QuotaExhausted(f"{self.name} : quota du jour atteint") from e
                if e.code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                    print(f"  [{self.name}] HTTP {e.code}, nouvel essai dans {delay:.0f} s", flush=True)
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise LlmError(f"{self.name} HTTP {e.code}: {detail[:300]}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < attempts - 1:
                    time.sleep(delay)
                    continue
                raise LlmError(f"{self.name}: {e}") from e
        raise LlmError(f"{self.name}: échec après plusieurs essais")


class QuotaExhausted(LlmError):
    pass


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text


class Gemini(Provider):
    name = "gemini"

    def __init__(self, key: str, swap: bool = False, single: bool = False):
        self.key = key
        # Modèle principal, puis l'autre quand le premier est saturé (HTTP 503/429 répétés).
        # swap : le vérificateur commence par le modèle léger, pour ne pas se relire lui-même.
        # single : le générateur n'utilise que le modèle principal. S'il se rabattait sur le modèle
        # léger, il userait le quota du vérificateur et écrirait des questions que seul le modèle
        # principal, déjà épuisé, pourrait vérifier : elles finiraient toutes de côté.
        self.models = [
            os.environ.get("GEMINI_MODEL", "gemini-flash-latest"),
            os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-flash-lite-latest"),
        ]
        if swap:
            self.models.reverse()
        if single:
            self.models = self.models[:1]
        self.name = f"gemini ({self.models[0]})"

    def ask_json(self, prompt, schema, temperature, exclude=None):
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        resp = None
        models = [m for m in self.models if m != exclude]
        if not models:
            raise LlmError(f"{self.name}: aucun modèle autre que {exclude}")
        for i, model in enumerate(models):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                resp = self._post(url, body, {"x-goog-api-key": self.key}, attempts=3)
                self.last_model = model
                break
            except QuotaExhausted as e:
                if i == len(models) - 1:
                    raise QuotaExhausted(f"gemini ({model}) : quota du jour atteint") from e
                print(f"  [{self.name}] quota du jour atteint pour {model}, essai avec {models[i + 1]}", flush=True)
            except LlmError as e:
                if i == len(models) - 1:
                    raise LlmError(f"gemini ({model}) : {e}") from e
                print(f"  [{self.name}] {model} indisponible, essai avec {models[i + 1]}", flush=True)
        try:
            parts = resp["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            return json.loads(_strip_fences(text))
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise LlmError(f"gemini: réponse illisible ({e}): {str(resp)[:300]}") from e


class Mistral(Provider):
    name = "mistral"

    def __init__(self, key: str):
        self.key = key
        self.model = os.environ.get("MISTRAL_MODEL", "mistral-small-latest")

    def ask_json(self, prompt, schema, temperature, exclude=None):
        body = {
            "model": self.model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "user",
                    "content": prompt + "\n\nRéponds uniquement par un objet JSON conforme à ce schéma :\n"
                    + json.dumps(schema, ensure_ascii=False),
                }
            ],
        }
        resp = self._post("https://api.mistral.ai/v1/chat/completions", body, {"Authorization": f"Bearer {self.key}"})
        try:
            return json.loads(_strip_fences(resp["choices"][0]["message"]["content"]))
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise LlmError(f"mistral: réponse illisible ({e}): {str(resp)[:300]}") from e


class Fake(Provider):
    """Fournisseur factice : teste la mécanique sans clé ni réseau."""

    name = "fake"
    counter = 0

    def ask_json(self, prompt, schema, temperature, exclude=None):
        if "verdicts" in json.dumps(schema):
            items = re.findall(r"^#(\d+) ", prompt, flags=re.M)
            # Répond « A » à tout : seules les questions dont la bonne réponse a été mélangée en A passent.
            return {"verdicts": [{"n": int(n), "choice": "A", "sure": True, "ambiguous": False, "fact_ok": True,
                                  "names_ok": True} for n in items]}
        n = int(re.search(r"exactement (\d+) questions", prompt).group(1))
        out = []
        for _ in range(n):
            Fake.counter += 1
            k = Fake.counter
            out.append({
                "q": f"Question factice numéro {k} sur le sujet {random.randint(0, 10**6)} ?",
                "answers": [f"Bonne {k}", f"Faux A{k}", f"Faux B{k}", f"Faux C{k}"],
                "difficulty": 1 + k % 3,
                "fact": f"Anecdote factice {k}.",
            })
        return {"questions": out}


def make_providers(fake: bool) -> tuple[Provider, Provider]:
    if fake:
        return Fake(), Fake()
    if os.environ.get("GEMINI_API_KEY"):
        key = os.environ["GEMINI_API_KEY"]
        return Gemini(key, single=True), Gemini(key, swap=True)
    if os.environ.get("MISTRAL_API_KEY"):
        mistral = Mistral(os.environ["MISTRAL_API_KEY"])
        return mistral, mistral
    raise SystemExit("Aucune clé : définir GEMINI_API_KEY (offre gratuite).")


# ---------------------------------------------------------------------------------------------
# Génération et vérification
# ---------------------------------------------------------------------------------------------

GEN_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "questions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "q": {"type": "STRING"},
                    "answers": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "difficulty": {"type": "INTEGER"},
                    "fact": {"type": "STRING"},
                },
                "required": ["q", "answers", "difficulty", "fact"],
            },
        }
    },
    "required": ["questions"],
}

VERIFY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "verdicts": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "n": {"type": "INTEGER"},
                    "choice": {"type": "STRING"},
                    "sure": {"type": "BOOLEAN"},
                    "ambiguous": {"type": "BOOLEAN"},
                    "fact_ok": {"type": "BOOLEAN"},
                    "names_ok": {"type": "BOOLEAN"},
                },
                "required": ["n", "choice", "sure", "ambiguous", "fact_ok", "names_ok"],
            },
        }
    },
    "required": ["verdicts"],
}


def generation_prompt(cat: dict, theme: str, count: int, avoid: list[str]) -> str:
    per_level = [count // 3 + (1 if i < count % 3 else 0) for i in range(3)]
    avoid_text = "\n".join(f"- {q}" for q in avoid) if avoid else "(aucune)"
    return f"""Tu écris des questions pour un jeu de quiz familial joué sur une télévision, en français.

Catégorie : {cat["name"]}
Sous-thème imposé : {theme}
{KIDS_DIFFICULTY_TEXT if cat.get("kids") else DIFFICULTY_TEXT}

Écris exactement {count} questions : {per_level[0]} de niveau 1, {per_level[1]} de niveau 2, {per_level[2]} de niveau 3.

Règles :
- QCM à 4 réponses ; "answers" contient la BONNE réponse en PREMIER, puis 3 mauvaises réponses plausibles du même type
  (mêmes unités, même ordre de grandeur, même genre de nom), toutes différentes.
- Une seule réponse correcte, sans ambiguïté, vérifiable dans une encyclopédie. Pas d'opinion ni de « meilleur ».
- Faits intemporels : rien qui dépende de l'actualité ou puisse changer (records en cours, tenants du titre actuels,
  populations exactes, dirigeants actuels). Les dates et palmarès passés sont acceptés.
- Ne jamais révéler la réponse dans l'énoncé. Pas de « Laquelle de ces propositions… » ni de « Toutes ces réponses ».
- Énoncé de {MAX_QUESTION_LEN} caractères maximum ; chaque réponse de {MAX_ANSWER_LEN} caractères maximum.
- La question doit se comprendre seule, sans la catégorie : nomme le domaine (« au golf », « dans la série… »).
- Noms propres exacts, dans leur forme française usuelle (« Sukarno », pas une variante déformée).
- "fact" : une anecdote courte et exacte (1 à 2 phrases, {MAX_FACT_LEN} caractères maximum) qui complète la réponse.
  N'invente AUCUN détail : si tu n'es pas certain d'un nom, d'une date ou d'un chiffre, ne le cite pas.
- Orthographe et accents français corrects. Questions variées : pas deux fois le même fait.

Questions déjà dans le jeu, à NE PAS reproduire ni reformuler :
{avoid_text}
"""


def verification_prompt(items: list[tuple[int, dict, list[str]]]) -> str:
    blocks = []
    for n, q, shuffled in items:
        choices = "  ".join(f"{letter}) {a}" for letter, a in zip("ABCD", shuffled))
        fact = f"\n   Anecdote : {q['fact']}" if q.get("fact") else "\n   Anecdote : (aucune)"
        blocks.append(f"#{n} {q['q']}\n   {choices}{fact}")
    return (
        "Tu es l'arbitre exigeant d'un jeu de quiz. Pour chaque question, donne la lettre de la seule bonne réponse.\n"
        "- \"sure\" : true seulement si tu es certain que c'est exact (fait vérifiable).\n"
        "- \"ambiguous\" : true si plusieurs réponses peuvent être défendues, si la question est mal posée "
        "ou incompréhensible sans contexte, si elle dépend de l'actualité, ou si aucune réponse n'est juste.\n"
        "- \"fact_ok\" : false si l'anecdote contient la moindre erreur ou invention (nom, date, lieu, chiffre) "
        "ou un fait douteux ; true si elle est exacte ou absente.\n"
        "- \"names_ok\" : false si un nom propre (personne, œuvre, lieu) est mal orthographié ou déformé "
        "dans la question, les réponses ou l'anecdote.\n\n"
        + "\n\n".join(blocks)
    )


def clean_candidate(raw: dict, cat_id: str) -> dict | None:
    try:
        q = " ".join(str(raw["q"]).split())
        answers = [" ".join(str(a).split()) for a in raw["answers"]]
        diff = int(raw["difficulty"])
        fact = " ".join(str(raw.get("fact", "")).split())
    except (KeyError, TypeError, ValueError):
        return None
    if len(answers) != 4 or diff not in (1, 2, 3):
        return None
    if not q or len(q) > MAX_QUESTION_LEN or any(not a or len(a) > MAX_ANSWER_LEN for a in answers):
        return None
    if len({normalize(a) for a in answers}) != 4:
        return None
    if normalize(answers[0]) and re.search(r"\b" + re.escape(normalize(answers[0])) + r"\b", normalize(q)) \
            and len(normalize(answers[0])) > 3:
        return None  # la réponse apparaît dans l'énoncé
    if len(fact) > MAX_FACT_LEN:
        fact = fact[: MAX_FACT_LEN - 1].rsplit(" ", 1)[0] + "…"
    item = {"id": "", "cat": cat_id, "diff": diff, "q": q, "answers": answers, "fact": fact}
    item["id"] = question_id(item)
    return item


def verify(verifier: Provider, candidates: list[dict], exclude: str | None = None) -> list[dict]:
    if not candidates:
        return []
    items = []
    for n, q in enumerate(candidates, start=1):
        shuffled = q["answers"][:]
        random.shuffle(shuffled)
        items.append((n, q, shuffled))
    result = verifier.ask_json(verification_prompt(items), VERIFY_SCHEMA, temperature=0.0, exclude=exclude)
    verdicts = {int(v.get("n", -1)): v for v in result.get("verdicts", []) if isinstance(v, dict)}
    kept = []
    for n, q, shuffled in items:
        v = verdicts.get(n)
        if not v:
            continue
        letter = str(v.get("choice", "")).strip().upper()[:1]
        if letter not in "ABCD" or not letter:
            continue
        right = shuffled["ABCD".index(letter)] == q["answers"][0]
        if right and v.get("sure") and not v.get("ambiguous") and v.get("fact_ok", True) and v.get("names_ok", True):
            kept.append(q)
    return kept


def load_pending() -> list[dict]:
    """[{"gen": modèle qui a écrit la question, "q": question}, ...]"""
    if not PENDING.exists():
        return []
    try:
        return json.loads(PENDING.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def write_pending(pending: list[dict]) -> None:
    lines = [json.dumps(p, ensure_ascii=False) for p in pending]
    PENDING.write_text("[\n" + ",\n".join(lines) + ("\n" if lines else "") + "]\n", encoding="utf-8")


def set_aside(pending: list[dict], gen: str | None, candidates: list[dict]) -> None:
    pending.extend({"gen": gen, "q": {k: v for k, v in q.items() if not k.startswith("_")}} for q in candidates)
    write_pending(pending)


def run(args) -> int:
    random.seed()
    generator, verifier = make_providers(args.fake)
    print(f"Génération : {generator.name} · vérification : {verifier.name} "
          f"(par paquets de {VERIFY_CHUNK})", flush=True)

    index = load_index()
    existing = load_all_questions(index)
    for q in existing:
        q["_tokens"] = tokens(q["q"])
    known_ids = {q["id"] for q in existing} | set(index.get("removed", []))
    by_cat: dict[str, list[dict]] = {}
    for q in existing:
        by_cat.setdefault(q["cat"], []).append(q)

    cat_ids = [c.strip() for c in args.categories.split(",") if c.strip()] if args.categories else list(BY_ID)
    unknown = [c for c in cat_ids if c not in BY_ID]
    if unknown:
        raise SystemExit(f"Catégories inconnues : {unknown}")

    added: list[dict] = []
    stats = {"proposées": 0, "invalides": 0, "doublons": 0, "rejetées": 0, "gardées": 0, "en attente": 0}

    # File d'attente : toute question générée y passe, puis l'autre modèle que son auteur la juge
    # par paquets de VERIFY_CHUNK. Ce qui n'a pas pu être jugé (quota, saturation) y reste pour la
    # prochaine tâche, et passe en premier.
    pending = load_pending()
    if not PENDING.exists():
        write_pending([])  # le fichier doit exister : il est publié avec les lots
    if pending:
        print(f"{len(pending)} question(s) en attente de vérification", flush=True)
    blocked: set[str] = set()  # auteurs dont le vérificateur est à court de quota pour la journée

    def drain(force: bool) -> None:
        """Vérifie les paquets complets (tous les paquets si force)."""
        for gen in sorted({p.get("gen") or "" for p in pending}):
            while gen not in blocked:
                group = [p for p in pending if (p.get("gen") or "") == gen]
                if not group or (len(group) < VERIFY_CHUNK and not force):
                    break
                chunk = group[:VERIFY_CHUNK]
                todo = [p["q"] for p in chunk if p["q"]["id"] not in known_ids]
                try:
                    kept = verify(verifier, todo, exclude=gen or None) if todo else []
                except QuotaExhausted as e:
                    print(f"  vérification remise à plus tard : {e}", flush=True)
                    blocked.add(gen)
                    break
                except LlmError as e:  # saturation passagère : on réessaiera après la prochaine génération
                    print(f"  vérification impossible pour l'instant : {e}", flush=True)
                    break
                done = {id(p) for p in chunk}
                pending[:] = [p for p in pending if id(p) not in done]
                write_pending(pending)
                stats["rejetées"] += len(todo) - len(kept)
                stats["gardées"] += len(kept)
                print(f"  {len(todo)} vérifiées, {len(kept)} gardées", flush=True)
                for q in kept:
                    q["_tokens"] = tokens(q["q"])
                    known_ids.add(q["id"])
                    by_cat.setdefault(q["cat"], []).append(q)
                    added.append(q)
                if kept:
                    save(index, existing, added, kept)
                if args.publish:
                    cats = sorted({BY_ID[q["cat"]]["name"] for q in kept if q["cat"] in BY_ID})
                    publish(f"Questions : +{len(kept)} ({', '.join(cats)})" if kept else "Questions en attente vérifiées",
                            paths=("index.json", "batches", "tools/audited.txt", "tools/pending.json"))

    drain(force=False)

    def waiting(cat_id: str) -> list[dict]:
        return [p["q"] for p in pending if p["q"]["cat"] == cat_id]

    steps = args.rounds * len(cat_ids)
    fixed_order = [c for _ in range(args.rounds) for c in cat_ids]
    quota_stop = False
    for step in range(steps):
        if len(pending) >= PENDING_MAX:
            print(f"  {len(pending)} questions déjà en attente : arrêt, la suite au prochain passage.", flush=True)
            break
        if args.order == "balance":
            # La catégorie la moins fournie d'abord, questions en attente comprises (sinon la même
            # catégorie est tirée en boucle tant que ses questions attendent) ; à égalité, au hasard.
            cat_id = min(cat_ids, key=lambda c: (len(by_cat.get(c, [])) + len(waiting(c)), random.random()))
        else:
            cat_id = fixed_order[step]
        cat = BY_ID[cat_id]
        theme = random.choice(cat["themes"])
        pool = by_cat.get(cat_id, [])
        avoid = [q["q"] for q in random.sample(pool, min(len(pool), args.avoid))]
        print(f"- [{step + 1}/{steps}] {cat['name']} ({len(pool)} questions) / {theme}", flush=True)
        try:
            raw = generator.ask_json(generation_prompt(cat, theme, args.per_category, avoid), GEN_SCHEMA, 0.9)
            gen_model = generator.last_model
        except QuotaExhausted as e:
            print(f"  {e} : fin de la génération pour aujourd'hui.", flush=True)
            quota_stop = True
            break
        except LlmError as e:
            print(f"  génération impossible : {e}", flush=True)
            continue
        raw_list = raw.get("questions", []) if isinstance(raw, dict) else []
        stats["proposées"] += len(raw_list)
        candidates = []
        for r in raw_list:
            c = clean_candidate(r, cat_id) if isinstance(r, dict) else None
            if c is None:
                stats["invalides"] += 1
                continue
            if c["id"] in known_ids or is_duplicate(c, pool + candidates + waiting(cat_id)):
                stats["doublons"] += 1
                continue
            c["_tokens"] = tokens(c["q"])
            candidates.append(c)
        print(f"  {len(raw_list)} proposées, {len(candidates)} nouvelles", flush=True)
        set_aside(pending, gen_model, candidates)
        drain(force=False)

    drain(force=True)  # le reste, même en paquet incomplet
    stats["en attente"] = len(pending)
    if args.publish:
        publish("Questions en attente de vérification", paths=("tools/pending.json",))

    print("Bilan : " + ", ".join(f"{k} {v}" for k, v in stats.items()), flush=True)
    if not added:
        print("Aucune nouvelle question.")
        # Échec seulement si rien n'a marché sans raison connue (quota, file pleine).
        idle = stats["proposées"] or quota_stop or blocked or len(pending) >= PENDING_MAX or args.fake
        return 0 if idle else 1
    print(f"{len(added)} questions ajoutées (total {index['total']}).")
    return 0


def save(index: dict, existing: list[dict], added: list[dict], new: list[dict]) -> None:
    """Ajoute les nouvelles questions au lot du jour et met index.json à jour."""
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    rel = f"batches/{today}.json"
    path = ROOT / rel
    current = json.loads(path.read_text(encoding="utf-8"))["questions"] if path.exists() else []
    write_batch(path, current + [{k: v for k, v in q.items() if not k.startswith("_")} for q in new])
    batches = [b for b in index.get("batches", []) if b["file"] != rel]
    batches.append({"file": rel, "count": len(current) + len(new)})
    index["batches"] = batches
    write_index(index, existing + added)
    # Vérifiées avec le contrôle complet : la relecture (audit_questions.py) n'a pas à les repayer.
    audited_path = ROOT / "tools" / "audited.txt"
    audited = set(audited_path.read_text(encoding="utf-8").split()) if audited_path.exists() else set()
    audited_path.write_text("\n".join(sorted(audited | {q["id"] for q in new})) + "\n", encoding="utf-8")


def publish(message: str, paths: tuple[str, ...] = ("index.json", "batches")) -> None:
    """Commit + push immédiat (dans la GitHub Action). Un échec n'arrête pas la génération."""
    def git(*a: str) -> int:
        return subprocess.run(["git", *a], cwd=ROOT).returncode

    git("add", *paths)
    if git("commit", "-q", "-m", message) != 0:
        return
    for _ in range(3):
        if git("pull", "-q", "--rebase") == 0 and git("push", "-q") == 0:
            return
        time.sleep(5)
    print("  publication impossible pour l'instant, nouvel essai à la prochaine catégorie", flush=True)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--per-category", type=int, default=20, help="questions demandées par catégorie et par tour")
    p.add_argument("--rounds", type=int, default=1, help="nombre de tours sur toutes les catégories")
    p.add_argument("--categories", default="", help="ids séparés par des virgules (défaut : toutes)")
    p.add_argument("--avoid", type=int, default=60, help="questions existantes montrées à l'IA pour éviter les redites")
    p.add_argument("--fake", action="store_true", help="fournisseur factice, sans réseau")
    p.add_argument("--order", choices=["balance", "fixed"], default="balance",
                   help="balance : la catégorie la moins fournie d'abord ; fixed : toutes à tour de rôle")
    p.add_argument("--publish", action="store_true", help="commit + push après chaque catégorie (GitHub Action)")
    return run(p.parse_args())


if __name__ == "__main__":
    sys.exit(main())
