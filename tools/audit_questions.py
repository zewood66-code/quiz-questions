#!/usr/bin/env python3
"""Relit les questions générées par l'IA avec la vérification complète et retire celles qui échouent.

Contrôle : bonne réponse retrouvée à l'aveugle, sans ambiguïté, anecdote exacte, noms propres bien écrits.
Les questions retirées disparaissent de leur lot et leur id va dans "removed" (les Fire TV les
effacent à la prochaine synchronisation, et le générateur ne les reproposera jamais).
Les questions déjà relues sont notées dans tools/audited.txt pour ne pas les repayer.
Seuls les lots datés (AAAA-MM-JJ.json) sont relus : manuel.json et wikidata.json sont sûrs.

  python tools/audit_questions.py [--publish] [--max 300]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_questions import (  # noqa: E402
    ROOT, VERIFY_CHUNK, LlmError, QuotaExhausted, load_all_questions, load_index, make_providers, publish, verify, write_batch,
    write_index,
)

AUDITED = ROOT / "tools" / "audited.txt"
DATED = re.compile(r"^batches/\d{4}-\d{2}-\d{2}\.json$")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--publish", action="store_true", help="commit + push après chaque lot relu")
    p.add_argument("--max", type=int, default=300, help="nombre maximum de questions relues")
    p.add_argument("--fake", action="store_true")
    args = p.parse_args()

    _, verifier = make_providers(args.fake)
    audited = set(AUDITED.read_text(encoding="utf-8").split()) if AUDITED.exists() else set()
    index = load_index()
    todo = []
    for batch in index["batches"]:
        if not DATED.match(batch["file"]):
            continue
        data = json.loads((ROOT / batch["file"]).read_text(encoding="utf-8"))
        todo += [(batch["file"], q) for q in data["questions"] if q["id"] not in audited]
    todo = todo[: args.max]
    print(f"{len(todo)} questions à relire (vérification : {verifier.name})", flush=True)

    removed_total = 0
    for start in range(0, len(todo), VERIFY_CHUNK):
        chunk = todo[start:start + VERIFY_CHUNK]
        try:
            kept = verify(verifier, [q for _, q in chunk])
        except QuotaExhausted as e:
            print(f"{e} : arrêt, la suite au prochain passage.")
            break
        except LlmError as e:
            print(f"  relecture impossible pour ce paquet : {e}")
            continue
        kept_ids = {q["id"] for q in kept}
        bad = [(f, q) for f, q in chunk if q["id"] not in kept_ids]
        for f, q in bad:
            print(f"  retirée [{q['cat']}] {q['q']}  ->  {q['answers'][0]}")
        if bad:
            remove(index, bad)
            removed_total += len(bad)
        audited |= {q["id"] for _, q in chunk}
        AUDITED.write_text("\n".join(sorted(audited)) + "\n", encoding="utf-8")
        if args.publish:
            publish(f"Relecture : {len(bad)} question(s) retirée(s)" if bad else "Relecture : questions validées",
                    paths=("index.json", "batches", "tools/audited.txt"))
    print(f"Relecture terminée : {removed_total} question(s) retirée(s).")
    return 0


def remove(index: dict, bad: list[tuple[str, dict]]) -> None:
    by_file: dict[str, set[str]] = {}
    for f, q in bad:
        by_file.setdefault(f, set()).add(q["id"])
    for f, ids in by_file.items():
        path = ROOT / f
        questions = [q for q in json.loads(path.read_text(encoding="utf-8"))["questions"] if q["id"] not in ids]
        write_batch(path, questions)
        for b in index["batches"]:
            if b["file"] == f:
                b["count"] = len(questions)
    index["removed"] = sorted(set(index.get("removed", [])) | {q["id"] for _, q in bad})
    write_index(index, load_all_questions(index))


if __name__ == "__main__":
    sys.exit(main())
