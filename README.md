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

No Telegram scraping or collection exists or will be added.

## Run the backend
```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload      # migrations run on startup; OpenAPI at /docs
.venv/bin/pytest
```
