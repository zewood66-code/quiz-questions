#!/usr/bin/env python3
"""Retire des questions du vivier : supprimées de leur lot, id ajouté à "removed" (les Fire TV les
effacent à leur prochaine synchronisation, et le générateur ne les reproposera jamais).

Arguments : des ids, ou le fichier des questions signalées récupéré sur une Fire TV
(Android/data/com.quizparty.tv/files/signalees.jsonl, une question JSON par ligne).

  python tools/remove_questions.py 3601d5bdc336 f5ad374dff2a
  python tools/remove_questions.py signalees.jsonl [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_questions import remove  # noqa: E402
from generate_questions import ROOT, load_all_questions, load_index, write_index  # noqa: E402


def read_ids(args: list[str]) -> list[str]:
    ids: list[str] = []
    for a in args:
        path = Path(a)
        if path.suffix in (".jsonl", ".json", ".txt") and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    ids.append(json.loads(line)["id"] if line.startswith("{") else line)
        else:
            ids.append(a)
    return list(dict.fromkeys(ids))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("items", nargs="+", help="ids ou fichier signalees.jsonl")
    p.add_argument("--dry-run", action="store_true", help="affiche sans rien modifier")
    args = p.parse_args()

    wanted = set(read_ids(args.items))
    index = load_index()
    already = wanted & set(index.get("removed", []))
    found: list[tuple[str, dict]] = []
    for batch in index["batches"]:
        data = json.loads((ROOT / batch["file"]).read_text(encoding="utf-8"))
        found += [(batch["file"], q) for q in data["questions"] if q["id"] in wanted]
    for f, q in found:
        print(f"  {'(essai) ' if args.dry_run else ''}retirée [{q['cat']}] {q['q']}  ->  {q['answers'][0]}  ({f})")
    missing = wanted - {q["id"] for _, q in found} - already
    if already:
        print(f"  déjà retirées : {', '.join(sorted(already))}")
    if missing:
        print(f"  introuvables : {', '.join(sorted(missing))}")
    if found and not args.dry_run:
        remove(index, found)
        write_index(index, load_all_questions(index))
        print(f"{len(found)} question(s) retirée(s), total {index['total']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
