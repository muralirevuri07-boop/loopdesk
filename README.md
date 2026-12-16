# LoopDesk

Multi-tenant AI ticket-resolution platform (Django + DRF + Celery + Postgres/pgvector + GCP).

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
