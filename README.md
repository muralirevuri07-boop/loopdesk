# LoopDesk

**A multi-tenant AI support platform.** Agents triage each ticket, retrieve answers from that customer's own
knowledge base, draft a reply, then either auto-resolve it or queue it for human approval. Built to be run
unattended: it recovers its own stuck work and reports when it cannot.

**Live API:** https://loopdesk-web-d7p733rhza-el.a.run.app (service info at `/`, health at `/health`; the API itself needs a key, and `/admin/` shows tickets, drafts and agent traces to staff users) (Cloud Run, scales to zero, so the first request can take a few seconds)

```mermaid
flowchart LR
  C["Client (API key)"] --> W["Django + DRF<br/>Cloud Run"]
  W -->|enqueue| R[("Redis")]
  W <--> P[("Cloud SQL Postgres<br/>+ pgvector")]
  R --> K["Celery worker + Beat<br/>Cloud Run (always on)"]
  K --> G["LangGraph agents<br/>triage > retrieve > draft > decide"]
  G <--> P
  K -. "sweeps stuck work every 5 min" .-> P
  GH["GitHub Actions<br/>CI, CD, health check + alerts"] --> W
```

## What it demonstrates
- **A complete operator dashboard** (`/app/`, server-rendered, no separate frontend build): sign-in by email, live metrics
  (auto-resolve rate, queue health, token use), an approval queue with edit-before-send, ticket pages that show the
  reply, its source documents and the agents' step-by-step trace, a knowledge base with a retrieval test box, and
  API-key management. Roles are enforced on the server and every page is scoped to the signed-in organisation.
- **Django / DRF multi-tenancy:** every query is scoped to the caller's organisation; roles (admin, reviewer,
  viewer) plus per-tenant API keys that are stored only as SHA-256 hashes.
- **Background processing that survives failure:** Celery + Beat on Redis. Processing is claim-based and idempotent,
  a sweeper recovers tickets and documents that fell through, and a broker outage returns 201 instead of 500.
  I reproduced that outage against a real stack and tested the recovery.
- **RAG inside Postgres:** pgvector with an HNSW cosine index, chunking and per-tenant retrieval.
- **Agents with guardrails:** a LangGraph pipeline. Legal tickets and tickets with no relevant knowledge always go
  to a human; only high-confidence, non-high-priority replies auto-resolve; everything else waits for approval.
  Each run stores a per-step trace (timings, token counts).
- **Evaluation as a CI gate:** 20 labelled tickets; the build fails if agent quality regresses.
- **Delivery:** GitHub Actions CI (lint, tests on Postgres, eval gate, Docker build), keyless CD to Cloud Run through
  Workload Identity Federation, Secret Manager, Cloud SQL, and an external health check that opens an issue when
  the system is unhealthy.

**Sample data:** `python manage.py seed_demo --org <slug>` fills an organisation with 7 documents and 20 tickets
that the real agents handle (a mix of resolved, awaiting approval and escalated), so every dashboard screen has
content. It is safe to re-run.

## Evaluation
Same 20 labelled tickets, two configurations. Embeddings are the offline hash embedder in both, so retrieval
numbers are identical; only the LLM changes.

| Metric | Offline baseline (fake LLM) | Live model (`openai/gpt-oss-120b` on Groq) |
|---|---|---|
| Triage accuracy | 90% (18/20) | 80% (16/20) |
| Retrieval hit@1 / hit@3 | 93% / 100% | 93% / 100% |
| Escalation recall / precision | 100% / 86% | 100% / 86% |
| Failed calls | n/a | 0 (rate limits retried with backoff) |
| Tokens for the whole run | 0 | 6,610 in / 3,849 out |

**Reading the result honestly.** The keyword baseline scored higher on triage, which is not a claim that it is
the better model. The four disagreements are borderline labels in the catch-all `general` category or between
`account` and `technical` (for example "Reset email never arrived" is labelled `account`; the model judged it
`technical`). The real model never missed a legal ticket or an unanswerable one. With 20 tickets a two-ticket
gap is within noise, so the next step is a larger dataset with a held-out test split and written category
definitions in the triage prompt, rather than tuning against these 20.

The first offline run exposed a retrieval bug (no plural stemming: "refund" did not match "Refunds"). Fixing it
moved hit@3 from 86% to 100% and escalation precision from 67% to 86%.

Run it yourself: `python manage.py run_evals` (offline), or `python manage.py run_evals --llm groq` with
`GROQ_API_KEY` and `LLM_MODEL` set.

## Status and honest limits
- 147 automated tests, 98% coverage, linted in CI.
- The deployed instance uses the offline providers. The Groq client is verified against the live API (the run
  above, including 429 handling). The Anthropic and OpenAI-embedding clients are tested only against mocked HTTP.
- The external schedule is a watchdog: GitHub's scheduler is best-effort, so the in-cluster Celery Beat sweeper
  (every 5 minutes) does the actual recovery.
- The dashboard has no login throttling or two-factor sign-in yet, and it is a read-and-review tool: customers still
  reach the platform through the API.
- Demo data only; no real customers.

## Run locally
```bash
cp .env.example .env
docker compose up --build
docker compose exec web python manage.py bootstrap_org --name Acme --slug acme --admin-email you@acme.com --password change-me-123
curl -X POST localhost:8000/api/tickets/ -H "Authorization: Api-Key <key>" -H "Content-Type: application/json" \
  -d '{"subject":"Login broken","body":"Cannot sign in","requester_email":"a@b.com"}'
```

## Use the agents (works with no API keys: fake LLM + hash embeddings)
```bash
# 1. teach it something
curl -X POST localhost:8000/api/knowledge/ -H "Authorization: Api-Key <key>" -H "Content-Type: application/json" \
  -d '{"title":"Password reset","content":"To reset your password open Settings, choose Security and click Forgot password."}'
# 2. send a ticket -> triage -> retrieve -> draft -> decide
curl -X POST localhost:8000/api/tickets/ ... 
# 3. inspect:  GET /api/tickets/<id>/drafts/   GET /api/tickets/<id>/runs/   POST /api/knowledge/search/
# 4. humans:   POST /api/tickets/<id>/approve/ (optional {"reply": "edited text"})   /reject/
```
Real models: set `LLM_PROVIDER=groq|anthropic` (+ key) and `EMBEDDING_PROVIDER=openai` in `.env`.

Decision rules: legal tickets and tickets with no relevant knowledge are escalated; confidence >= 0.85 on a
non-high-priority ticket auto-resolves; everything else waits in the approval queue.

## Test (needs Postgres with pgvector; compose provides it)
```bash
docker compose exec web sh -c "pip install -q -r requirements-dev.txt && python -m pytest"
```

## Evals
```bash
docker compose exec web python manage.py run_evals                                  # offline baseline
docker compose exec web python manage.py run_evals --llm groq --embeddings openai   # real providers
```
Reports triage accuracy, retrieval hit@1/@3, escalation precision/recall and token cost over
`evals/dataset.json`, and lists every miss. CI fails if the offline baseline regresses.

## Deploy to Google Cloud (Cloud Run + Cloud SQL + Secret Manager)
Needs the gcloud CLI, `gcloud auth login`, billing on a project, and a free Redis (Redis Cloud's free plan works).
```powershell
.\deploy\gcp-setup.ps1 -Project <project-id> -RedisUrl "redis://default:<pw>@<host>:<port>" `
    -GitHubRepo "<owner>/<repo>" -Bootstrap
```
Creates: Cloud SQL Postgres 16 (pgvector), secrets, a migrate job, the web service, an always-on worker
(Celery worker + embedded Beat, one instance), and keyless GitHub -> GCP deploys. Re-runnable; resume with
`-FromStep N`. Remove everything with `.\deploy\gcp-teardown.ps1 -Project <project-id>`.

**Unattended loop:** `.github/workflows/loop.yml` calls `POST /internal/loop` every 15 minutes (sweeps stuck
tickets, checks broker, queue age and failed runs). A failure opens one `loop-alert` issue (and pings Slack if
`SLACK_WEBHOOK_URL` is set) and closes it on recovery. Needs repo secrets `LOOP_URL` and `LOOP_TOKEN`.

## Auth
- Service ingestion: `Authorization: Api-Key ld_<prefix>_<secret>` (scoped to one org)
- Dashboard users: Token/Session auth + `X-Org-Slug` header; roles admin / reviewer / viewer

## Roadmap
1. Foundation: tenancy, RBAC, API keys, Celery sweeper loop, CI  (done)
2. pgvector RAG + LangGraph triage/resolve agents, run traces, approval API  (done)
3. Eval suite with CI gate  (done)
4. GCP deploy + CD, GitHub Action unattended loop with alerts  (done, see above)
5. Fine-tuned ticket classifier, approval dashboard (React + TS)
