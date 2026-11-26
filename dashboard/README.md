# JobPilot dashboard

A local web UI over your JobPilot data: a Django JSON API (`server/`) and a React +
TypeScript + Vite frontend (`web/`). It runs on **127.0.0.1 only**, opens the product DB
(`$JOBPILOT_HOME/jobpilot.db`) and the eval DB (`$JOBPILOT_HOME/evals/evals.db`)
**read-only**, and never calls Gmail, Calendar or the Anthropic API.

## Run

```bash
uv sync --group dashboard          # Django (optional dependency group)
uv run jobpilot dashboard          # http://127.0.0.1:8765/  (read-only)
uv run jobpilot dashboard --allow-actions   # also accept/reject suggestions, confirm apps
uv run jobpilot dashboard --home ~/.jobpilot-demo   # a demo home (jobpilot demo build)
```

`--home` (or `JOBPILOT_HOME`) picks the home to serve. A home with a `DEMO` marker
(built by `jobpilot demo build`) shows a "DEMO DATA" badge in the header, and the
dashboard's clock is frozen at the marker's `as_of` time.

The server serves the prebuilt frontend from `web/dist/` (committed); it builds nothing at
runtime. Write actions are off unless `--allow-actions` is given; when on, they are
CSRF-protected and call the same functions as `jobpilot suggestions --accept/--reject`
and `jobpilot apps --confirm`.

## Build the frontend

```bash
cd dashboard/web
npm ci
npm run build       # tsc --noEmit, then vite build -> dist/ (commit dist/)
npm test            # vitest
npm run typecheck   # tsc --noEmit
```

For frontend work, `npm run dev` serves on http://127.0.0.1:5173 and proxies `/api` to a
running `jobpilot dashboard`; start that with `JOBPILOT_DASHBOARD_DEV=1` so CSRF accepts
the dev origin.

## Pages and API

| Page | API |
| --- | --- |
| Today: the digest (needs your eyes, suggestions, upcoming, went quiet, bounced) + health; "Questions for you" (open `ask_user` questions with their options; answer or skip with `--allow-actions`) and "Drafts ready in Gmail" (authuser-pinned links) | `GET /api/today?hours=24` |
| Pipeline: kanban by status; application detail with the why of every tracker change | `GET /api/pipeline`, `GET /api/applications/<id>` |
| Evals: runs, run detail (P/R/F1, confusion matrix, failures, taxonomy), compare | `GET /api/evals/runs`, `GET /api/evals/runs/<id>`, `GET /api/evals/compare?a=&b=` |
| Monitor: open findings, trends, discovered clusters (empty state without monitor tables) | `GET /api/monitor?days=14` |
| Traces: run -> message / agent task -> steps | `GET /api/traces/runs`, `GET /api/traces/runs/<run>`, `.../messages/<id>`, `.../tasks/<key>` |
| "show email" toggle (cached body, only on request) | `GET /api/messages/<id>/body` |
| Actions (`--allow-actions` only) | `POST /api/actions/suggestions/<id>/accept` (JSON `confirm_domain` / `no_domain` / `company` / `role`), `.../reject`, `POST /api/actions/applications/<id>/confirm`, `POST /api/actions/applications/<id>/accept-all` (JSON `confirm_domain`; "Accept all pending" on the application page, same as `--accept-company`), `POST /api/actions/questions/<id>/answer` (JSON `answer`, or `cancel: true`; same as `jobpilot answer`) |

`GET /api/meta` reports which DBs exist and whether actions are enabled (and sets the
CSRF cookie).

## Tests

`uv run --group dashboard pytest dashboard/server/dashboard_tests` (also part of the
repo-wide `pytest`; skipped when Django is not installed). Fixture DBs are written with
the real tracker/eval code into a tmp `JOBPILOT_HOME`.
