# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Public question pool for the Quiz Party Fire TV app (source: `D:\projet claude\jeu_interactif`). The app downloads `index.json` from this repo's raw URL and then the batches it has not imported yet, so new questions reach installed apps without a new APK. The user writes in French; questions, code comments and commit messages are in French.

## Files

- `index.json`: `categories` (id, name, icon, written from `tools/categories.py`), `batches` (`file`, `count`), `removed` (ids to delete from devices), `total`, `counts`, `updatedAt`. The app re-imports a batch whenever its `count` changes, so appending to an existing batch is fine.
- `batches/*.json`: `{"questions": [...]}`, one question per line. A question is `{"id", "cat", "diff" (1-3), "q", "answers" (4, the correct one FIRST; the app shuffles them), "fact"}`. The id is `sha1(normalize(q) + "|" + normalize(correct))[:12]`.
  - `manuel.json`: hand-written questions, added with `tools/add_manual.py`.
  - `AAAA-MM-JJ.json`: questions generated that day.
- `tools/categories.py`: categories and the sub-themes drawn at random to vary generation. A new category needs no APK. Icons must stay emojis from Unicode 9 or older (the old Fire TV runs Android 7.1).
- `tools/generate_questions.py`: generation with free LLM tiers (Gemini via `GEMINI_API_KEY`, Mistral via `MISTRAL_API_KEY`). It generates, filters (form, length, answer leaked in the question, duplicates), then asks the other provider (or the same one) to answer each question blind: only questions answered correctly, "sure" and not "ambiguous" are kept. `--fake` tests the pipeline without network.
- `.github/workflows/generate.yml`: nightly run (2 rounds × 12 categories × 12 questions asked), commits `index.json` and `batches/`. Without a key secret it only prints a warning.

## Removing a bad question

Delete its line from the batch, fix the batch `count` in `index.json`, and add its id to `removed` (devices that already imported it delete it on their next sync, and the generator will never re-add it).

## Commands

```bash
python tools/generate_questions.py --fake --per-category 6 --categories histoire   # run on a copy: it writes to the repo
GEMINI_API_KEY=… python tools/generate_questions.py --per-category 12 --rounds 1
python tools/add_manual.py questions.json   # list of {cat, diff, q, answers, fact}
```

On Windows set `PYTHONIOENCODING=utf-8`. Standard library only. This repo is public on purpose: never put an API key, the APK or its download link here.
