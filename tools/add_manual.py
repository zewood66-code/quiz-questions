#!/usr/bin/env python3
"""Ajoute des questions écrites à la main (fichier JSON : liste de {cat, diff, q, answers, fact}).

La bonne réponse est la première de "answers". Les questions passent les mêmes contrôles de forme
et de doublons que la génération, puis vont dans batches/manuel.json.

  python tools/add_manual.py mes_questions.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from categories import BY_ID  # noqa: E402
from generate_questions import (  # noqa: E402
    ROOT, clean_candidate, is_duplicate, load_all_questions, load_index, tokens, write_batch, write_index,
)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    raw = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    index = load_index()
    existing = load_all_questions(index)
    for q in existing:
        q["_tokens"] = tokens(q["q"])
    known = {q["id"] for q in existing} | set(index.get("removed", []))

    added, errors = [], 0
    for r in raw:
        cat = r.get("cat")
        if cat not in BY_ID:
            print(f"Catégorie inconnue « {cat} » : {r.get('q')}")
            errors += 1
            continue
        c = clean_candidate({"q": r.get("q"), "answers": r.get("answers"), "difficulty": r.get("diff"),
                             "fact": r.get("fact", "")}, cat)
        if c is None:
            print(f"Question refusée (forme) : {r.get('q')}")
            errors += 1
            continue
        same_cat = [q for q in existing + added if q["cat"] == cat]
        if c["id"] in known or is_duplicate(c, same_cat):
            print(f"Doublon ignoré : {c['q']}")
            continue
        c["_tokens"] = tokens(c["q"])
        added.append(c)
        known.add(c["id"])

    if added:
        rel = "batches/manuel.json"
        path = ROOT / rel
        current = json.loads(path.read_text(encoding="utf-8"))["questions"] if path.exists() else []
        write_batch(path, current + [{k: v for k, v in q.items() if not k.startswith("_")} for q in added])
        index["batches"] = [b for b in index.get("batches", []) if b["file"] != rel]
        index["batches"].insert(0, {"file": rel, "count": len(current) + len(added)})
        write_index(index, existing + added)
    print(f"{len(added)} questions ajoutées, {errors} refusées.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
