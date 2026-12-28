# FNI (Find New Ideas): Implementation Plan and Architecture

## 1. Workspace inspection
The workspace `/projects/sandbox` is empty (no repo, no steering files). This is a greenfield build.
Available: Python 3.11, Node 24, npm 11. Single-user, local-first.

## 2. Architecture

```
fni/
  backend/            FastAPI, SQLAlchemy 2, Alembic, SQLite
    app/
      api/            routers + Pydantic schemas (typed contracts, OpenAPI)
      core/           config (env), logging, errors, rate limiter
      db/             models, session, migrations (alembic/)
      llm/            provider interface + adapters (OpenAI-compatible, Anthropic, fake for tests)
      ingest/         connectors: web, github, pdf/text upload, paper (arXiv), manual note
      pipeline/       chunking, extraction, dedup, relationships, fusion, opportunities, scoring
      reports/        Markdown / JSON export
    tests/            unit + integration (fake LLM, recorded HTTP fixtures)
  frontend/           Next.js (App Router), strict TS, Tailwind
    types generated from backend OpenAPI (openapi-typescript)
  docs/
```

### Data model (SQLite)
- `subnet` (id, netuid, name, description, focus_notes): the target subnet context.
- `source` (id, kind, uri, title, content_hash, fetched_at, status, raw_text): every ingested item. Unique on `content_hash` and normalized URI.
- `chunk` (id, source_id, idx, text): evidence spans.
- `project` (id, name, canonical_key, summary, urls, status): deduplicated by normalized name/repo URL, then embedding/LLM-assisted merge candidates.
- `claim` (id, project_id | opportunity_id, text, `epistemic` = verified | inferred | hypothesis, confidence): every statement carries its class.
- `claim_source` (claim_id, source_id, chunk_id, quote): traceability. A claim marked `verified` must have at least one quote that exists verbatim in the source text (checked in code, not trusted from the LLM).
- `problem` / `gap` (text, project_id, evidence links).
- `relationship` (project_a, project_b, type = competes | complements | overlaps | depends_on, rationale, evidence links, epistemic).
- `opportunity` (title, thesis, fused_project_ids, subnet_id, status).
- `score` (opportunity_id, dimension, value 1-10, explanation, epistemic, evidence_gaps). Dimensions: novelty, feasibility, subnet_relevance, impact, differentiation, implementation_complexity.
- `evidence_gap` (opportunity_id, text, suggested_validation).
- `job` (id, kind, status, error, progress): background pipeline runs.
- `report` (id, subnet_id, format, content, created_at).

### Pipeline (workflow steps 1-9)
1. Ingest: connector fetches, normalizes to text, hashes, dedups, stores source + chunks.
2. Dataset: the stored sources/chunks form the research dataset, browsable and filterable per subnet.
3. Extract: LLM with JSON-schema output returns projects, problems, features, each with quotes. Code validates quotes against chunk text. Unverifiable quotes downgrade the claim to `inferred`.
4. Discover: GitHub search/topic queries and web search (pluggable) propose candidate projects. Candidates are stored as `candidate`, not facts, until a source is ingested.
5. Relationships: pairwise analysis on candidate pairs (pre-filtered by shared terms/embedding) classified into relationship types.
6. Fusion: select complementary pairs/triples, propose combinations. All output is `hypothesis`.
7. Opportunities: generate proposals tied to the subnet's mechanism (incentive, miners/validators, evaluation).
8. Scoring: six dimensions, each with explanation, cited evidence, and an evidence gap list.
9. Report: Markdown and JSON export with a facts / inferences / hypotheses split and a source appendix.

### Guardrails against fabrication
- Prompts forbid inventing features, repos or metrics. Numbers (stars, commits) come only from the GitHub API response, stored with fetch timestamp.
- Structured-output validation with Pydantic. Retry once, then fail the job visibly.
- Verified = deterministic quote check or API-sourced field. Everything else is labeled by the UI and the report.

### LLM abstraction
`LLMProvider.complete_json(system, prompt, schema) -> dict`. Adapters: OpenAI-compatible (covers OpenAI, OpenRouter, local servers via `base_url`), Anthropic. Selected by `FNI_LLM_PROVIDER`. A deterministic fake provider is used in tests.

### Cross-cutting
- Config via env (`.env`, pydantic-settings). Secrets never logged.
- Per-host token-bucket rate limiter plus `Retry-After` handling for GitHub and web fetches. Respect `robots.txt` for web crawling. SSRF guard (block private IP ranges) on user-supplied URLs.
- Upload limits (size, type) and validation. PDF text via `pypdf`.
- Structured JSON logging with request IDs. Uniform error envelope.
- Alembic migrations. No auth beyond binding to localhost (optional single `FNI_API_TOKEN`).
- Telegram: no connector. A user may paste or upload text they choose to share; it is treated as a plain manual note.

## 3. Dependencies and external APIs
| Need | Choice | Required? |
|---|---|---|
| GitHub REST API | `GITHUB_TOKEN` (public read; 60 req/h unauthenticated vs 5000 authenticated) | Recommended |
| LLM | API key for one provider (OpenAI-compatible or Anthropic) | Required for steps 3-8 |
| Web search for discovery | Pluggable. Options: Brave Search API, Tavily, or GitHub search only | Optional |
| arXiv API | Public, no key | Optional |
| Python | fastapi, uvicorn, sqlalchemy, alembic, pydantic-settings, httpx, pypdf, beautifulsoup4, trafilatura, pytest, respx | |
| Node | next, react, typescript, tailwindcss, openapi-typescript, vitest, playwright (optional) | |

## 4. Milestones (each verified with tests and a manual run before the next)
1. Backend skeleton: config, logging, errors, DB, migrations, health, subnet CRUD.
2. Ingestion: text/PDF upload, URL, GitHub repo, arXiv. Dedup, rate limit, SSRF guard.
3. LLM layer and extraction with quote verification.
4. Project dedup and discovery.
5. Relationships and fusion.
6. Opportunities and scoring.
7. Report export (Markdown, JSON).
8. Frontend dashboard: subnets, sources, projects, relationship view, opportunities, reports.
9. Integration tests end to end with fake LLM, README, run scripts.

## 5. Out of scope
Telegram collection, auth/multi-user, billing, model training, autonomous deployment.
