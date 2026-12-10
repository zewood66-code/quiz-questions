# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Public question pool for the Quiz Party Fire TV app (source: `D:\projet claude\jeu_interactif`). The app downloads `index.json` from this repo's raw URL and then the batches it has not imported yet, so new questions reach installed apps without a new APK. The user writes in French; questions, code comments and commit messages are in French.

## Files

- `index.json`: `categories` (id, name, icon, written from `tools/categories.py`), `batches` (`file`, `count`), `removed` (ids to delete from devices), `total`, `counts`, `updatedAt`. The app re-imports a batch whenever its `count` changes, so appending to an existing batch is fine.
- `batches/*.json`: `{"questions": [...]}`, one question per line. A question is `{"id", "cat", "diff" (1-3), "q", "answers" (4, the correct one FIRST; the app shuffles them), "fact"}`. The id is `sha1(normalize(q) + "|" + normalize(correct))[:12]`.
  - `manuel.json`: hand-written questions, added with `tools/add_manual.py`.
  - `AAAA-MM-JJ.json`: questions generated that day.
- `tools/categories.py`: categories and the sub-themes drawn at random to vary generation. A new category needs no APK. Icons must stay emojis from Unicode 9 or older (the old Fire TV runs Android 7.1).
- `tools/generate_questions.py`: generation with the free Gemini tier (`GEMINI_API_KEY`). `gemini-flash-latest` generates and `gemini-flash-lite-latest` verifies (falling back to flash for questions flash-lite wrote). It generates, filters (form, length, answer leaked in the question, duplicates), then asks the verifier to answer each question blind: only questions answered correctly, "sure" and not "ambiguous" are kept. `--fake` tests the pipeline without network.
  - A question is never verified by the model that wrote it (`exclude=` in `ask_json`, `last_model`).
  - The free tier counts calls, not questions, so every generated question goes to the queue `tools/pending.json` (`{"gen", "q"}`) and is verified in chunks of `VERIFY_CHUNK` (30) per call. Whatever is left unverified (quota, saturation) waits for the next run and goes first. Generation stops when 300 questions are waiting.
  - The generator uses `gemini-flash-latest` only (`single=True`) and stops at its daily quota. Falling back to flash-lite used to burn the verifier's quota and write questions only the exhausted flash model could verify (on 2026-12-10 the 306 waiting questions all came from flash-lite).
  - Mistral is used only when there is no Gemini key: on 2026-12-05 its API answered HTTP 402 (`billing_no_api_budget_configured`) to a free account, so it is no longer free. The workflow no longer passes `MISTRAL_API_KEY`.
- `tools/wikidata_questions.py`: 100%-reliable templated questions from Wikidata (no LLM), written to `batches/wikidata.json`.
  - Templates: capitals both ways, French department prefectures and numbers, currencies, book authors, painters, film directors (the year is in the question to rule out remakes), chemical symbols both ways.
  - Ambiguous cases are dropped: several answers, duplicate titles, missing French labels. Labels are read as `fr,mul`, because many items only have a `mul` label.
  - Difficulty is the fame tercile (sitelinks), averaged with the creator's fame for works.
  - Distractors come from the same continent, region, era or atomic-number neighbourhood.
  - Templated questions are dedup-checked only against hand-written and LLM questions, never against each other.
  - Paintings go through P800 (notable work): the full painting class times out on WDQS.
  - On Windows, Python's SSL store rejects WDQS here, so it falls back to `curl`.
  - `.github/workflows/wikidata.yml` reruns it monthly.
- `.github/workflows/generate.yml`: 2 × 12 steps, asking 20 questions per step, scheduled 3 times a day (03:17, 08:23 and 10:41 UTC) because GitHub delays schedules by up to 10 h. Gemini quotas reset at 08:00 UTC and Gemini is overloaded (503) in the US afternoon. Runs never overlap (concurrency group), and one that starts with the quota exhausted stops at once. Without a key secret it only prints a warning.
  - `--order balance` (the default) picks the category with the fewest questions at each step, waiting ones included.
  - `--publish` saves and commits/pushes after every category, so a cancelled or timed-out run loses nothing.
  - Calls are spaced 15 s apart. Gemini falls back to `gemini-flash-lite-latest` when the main model keeps answering 503/429.
  - When the daily quota is exhausted, the run stops cleanly and resumes the next night.

- `tools/audit_questions.py`: re-checks LLM questions from dated batches with the full verification and removes failures (deleted from the batch, id added to `removed`).
  - The full verification checks the right answer found blind, no ambiguity, a correct anecdote (`fact_ok`) and correctly spelled names (`names_ok`).
  - Checked ids go to `tools/audited.txt`. The generator also writes there, so fresh questions are never re-checked.
  - It runs at the start of the nightly workflow (`--max 200`).
- Every batch in `index.json` has a `rev` (crc32 of its LF-normalized content). The app (≥ 0.2.0) re-downloads a batch when its `rev` changes; older APKs compare `count`.

## Removing a bad question

`python tools/remove_questions.py <id>… | signalees.jsonl [--dry-run]` deletes the lines from their batches, fixes `count`/`rev`/`total`, and adds the ids to `removed`. Devices that already imported the questions delete them on their next sync, and the generator will never re-add them.

The app's 🚩 Signaler button hides a question on that device only, and appends it to `/sdcard/Android/data/com.quizparty.tv/files/signalees.jsonl`. Pull that file with adb (no root needed), check the questions, remove them with the tool, then delete the file on the device.

## Commands

```bash
python tools/generate_questions.py --fake --per-category 6 --categories histoire   # run on a copy: it writes to the repo
GEMINI_API_KEY=… python tools/generate_questions.py --per-category 12 --rounds 1
python tools/add_manual.py questions.json   # list of {cat, diff, q, answers, fact}
```

On Windows set `PYTHONIOENCODING=utf-8`. Standard library only. This repo is public on purpose: never put an API key, the APK or its download link here.
