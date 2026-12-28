# FNI: Find New Ideas

Personal research workspace that ingests public research, extracts projects and problems, analyzes
relationships, and generates evidence-backed project opportunities for a Bittensor subnet.
See `docs/PLAN.md` for the architecture and milestones.

## Status
- Milestone 1 (backend foundation) and 2 (ingestion): done.
  - Subnet profile CRUD (all fields editable, subnet can be left undecided).
  - Ingestion: web pages (robots.txt, SSRF guard, size cap), GitHub repos (unauthenticated by default,
    `GITHUB_TOKEN` optional), arXiv abstracts, PDF/text uploads, pasted notes.
  - Deduplication by normalized URL and content hash. Re-ingesting a changed URL updates it in place.
  - Source-quality assessment: tier, 0-100 score, high/medium/low confidence label, itemized rationale.
    It rates the source, not the truth of claims inside it.
  - Per-host rate limiting, structured logging, uniform error envelope, Alembic migrations.
- Next: LLM layer (OpenAI-compatible + deterministic mock), extraction, problem discovery chain, relationships, fusion, scoring, reports, UI.

## LLM extraction (milestone 3)
- `FNI_LLM_PROVIDER=mock` (default) is a deterministic rule-based extractor: no key, offline, low recall, verbatim quotes only.
  `openai` targets any OpenAI-compatible endpoint (`FNI_LLM_BASE_URL`, `FNI_LLM_MODEL`, `FNI_LLM_API_KEY` or `OPENAI_API_KEY`).
- `POST /api/research/extract` turns sources into projects and claims. `GET /api/research/projects|claims`.
- Every claim has an epistemic label: `verified` (GitHub API fields), `claim` (a source states it and the quote was found in the source text),
  `inference` (model output with no verifiable quote). Quotes the model makes up are rejected and counted.
- Projects are deduplicated by normalized name, shared URL and near-identical names.
- Chat evidence stores message IDs and offsets, not text. When chat text expires, findings remain and their evidence shows `evidence_expired`.

## Telegram export import
- `POST /api/telegram/import` takes a Telegram Desktop HTML export (`messages.html`). The file is parsed in memory and never stored.
- Messages are stored with author, time, links, mentions, replies and attachment metadata (media is not downloaded).
  Wallet-address-shaped strings are redacted by default.
- Each reply thread becomes one `telegram_thread` source in the normal pipeline (dedup, chunking, quality label).
  Every message keeps its character range in the source, so `GET /api/telegram/provenance` maps a chunk or quote back to message IDs.
- Participant registry (`/api/telegram/participants`): Manish Kumar Barnwal, BMO Alpha and Knot are seeded.
  Consent is recorded as `assumed_by_operator`; supply `consent_text` to mark it `documented`. Identity is by display name unless a Telegram user ID is set.
  Revoking a participant deletes their messages and blocks them in later imports.
- Retention: all imported messages, and thread text derived from them, are deleted 7 days after import (`FNI_TELEGRAM_RETENTION_DAYS`).
  Re-importing does not extend the clock. A purge runs at startup and hourly.
- Scope is `research_analysis` only. There is no training-data export.
- Live MTProto collection is not implemented yet.

## Run the backend
```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload      # migrations run on startup; OpenAPI at /docs
.venv/bin/pytest
```
