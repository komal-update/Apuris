# Apuris

Multi-tenant customer-support platform. Companies (tenants) onboard their support
history, departments and SLA targets; their customers use a branded help portal.

This repository is a monorepo:

| Path            | What it is                                                         |
| --------------- | ------------------------------------------------------------------ |
| `backend/`      | FastAPI API, RQ worker, SQLAlchemy models, Alembic migrations      |
| `console/`      | Web app for company staff (React + Vite)                           |
| `portal/`       | Web app for end customers, served per tenant at `<slug>.localhost` |
| `packages/ui`   | Design tokens and shared React components                          |
| `packages/api-client` | TypeScript client generated from the OpenAPI schema          |
| `ml/`           | `apuris_ml`: text cleaning, embeddings, clustering, issue-tree generator |
| `e2e/`          | Playwright end-to-end tests                                        |
| `infra/`        | Compose file, Dockerfiles, Postgres init, seed data                |
| `docs/`         | Architecture, API notes, ADRs, `openapi.json`                      |

## Quick start (about 10 minutes)

You need **Docker** with Compose v2.24 or newer, and `make`. Nothing else.

```sh
git clone <this repo> apuris && cd apuris
make dev          # copies .env.example to .env, builds images, starts everything
```

The first build downloads images and dependencies and takes a few minutes. Once the
logs settle:

| URL                            | Service                                   |
| ------------------------------ | ----------------------------------------- |
| http://localhost:5173          | Console (company staff)                   |
| http://tunewave.localhost:5174 | Portal for the "tunewave" tenant          |
| http://localhost:8000/docs     | API reference (Swagger UI)                |
| http://localhost:8000/readyz   | Readiness: database, Redis, object storage |
| http://localhost:9001          | MinIO console (credentials from `.env`)            |

`*.localhost` resolves to your machine in every modern browser, so no `/etc/hosts`
changes are needed.

In a second terminal, load the demo data:

```sh
make seed
```

The seed imports Tunewave's ~18k fictional tickets, generates its issue tree with the
real pipeline (the first run downloads the ~470 MB embedding model into the `hfcache`
volume) and publishes it, plus Brightcart's starter tree. It also adds about 40 Tunewave
tickets (`TW-…`, under **Tickets** in the console and **Your tickets** in the portal) and
5 Brightcart tickets, plus 30 Tunewave assistant sessions across solved, ticket and
abandoned outcomes. The seed trains and activates Tunewave's routing classifier and
leaves Brightcart on zero-shot routing. Customer emails are written to the `worker` logs in development
(`docker compose logs worker | grep email_sent`). Demo logins (password
`Passw0rd!`): `owner@tunewave.test` and `owner@brightcart.test` in the console, and
`aarav@tunewave.test` in the Tunewave portal.

> **Upgrading from Stage A:** Postgres now runs on the pgvector image with a new data
> volume (`pgvector-data`), so run `make seed` again after `make up`. The old `pgdata`
> volume is left untouched. The existing `apuris_pgvector-data`, `apuris_miniodata`, and
> `apuris_hfcache` volume names are pinned so Compose does not create empty replacements.

### Upgrading an existing Relay installation

Stop the existing Compose services before starting Apuris, without removing their volumes:

```sh
docker compose down
make up
```

The one-shot migration renames the `relay` database and its roles in place, then Alembic
renames the PostgreSQL helper functions. It keeps the existing Postgres volume, MinIO
volume, upload bucket, and model cache. Keep the existing `POSTGRES_PASSWORD` and Relay
role passwords in `.env`; the new Apuris environment names accept those values during
the transition, and the migration aligns renamed role passwords with the configured
Apuris values. For direct host bootstrap with a custom Postgres admin password, set
`APURIS_POSTGRES_ADMIN_URL`. If old database connections remain, migration stops safely;
stop the old services and run `make up` again.

Evaluate the generated tree with
`docker compose run --rm backend python /ml/eval_tree.py --tenant tunewave`
(results for the seed are in [docs/eval/stage-b-tree.md](docs/eval/stage-b-tree.md)).

### Demo accounts

All demo data is fictional. Every password is `Passw0rd!`.

| Where | Workspace | Email |
| --- | --- | --- |
| Console, http://localhost:5173 | `tunewave` | `owner@tunewave.test` |
| Console | `brightcart` | `owner@brightcart.test` |
| Portal, http://tunewave.localhost:5174 | | `customer@tunewave.test` |
| Portal, http://brightcart.localhost:5174 | | `customer@brightcart.test` |

`make seed` also generates about 18,000 fictional Tunewave tickets
(`infra/seed/tunewave_tickets.csv`), uploads them to MinIO and imports them through the
same jobs the onboarding wizard uses. Brightcart is onboarded with the e-commerce
starter template. Sign up a new workspace in the console to go through the wizard
yourself; `e2e/fixtures/sample_tickets.csv` is a small file to try it with.

Stage D M10 adds a live department queue and split ticket workspace. The seed creates six
agents, two leads, online presence, reusable macros and round-robin settings. Queue rows are
ordered by first-reply deadline until the M11 risk scorer lands; M11 SLA prediction and M12
analytics are not yet enabled.

In development, emails (invitations, password resets, portal sign-in codes) are not
sent; they are written to the backend log. Find them with
`docker compose logs backend | grep email_sent`.

## Demo the guided assistant (M7)

Open **Chat** in the Tunewave or Brightcart help centre and describe a problem.
You can also open **Chat about this** from a published issue. Try the fixes in
order, then either mark the chat helpful or review and send the ticket draft.
First-time customers can verify their email in the draft. Development email codes
appear in the backend log.

To try embedding the same assistant, open **Settings → Chat and widget** in the
console, save the exact origin of your test page, and copy the embed code.
See [the widget API notes](docs/api.md#guided-assistant-m7) for signed identity.

## Track tickets and review routing (M8–M9)

Sign in to the Tunewave portal to view open tickets first, reply, reopen a recently
resolved ticket, and rate support. Resolved seeded tickets include CSAT responses;
newly resolved tickets offer a portal rating and a signed email link. In the console,
open **Routing** to see the live model metrics and confidence threshold. Brightcart
demonstrates startup routing without labelled ticket history.

The reproducible routing experiments are in
[docs/eval/stage-c-routing.md](docs/eval/stage-c-routing.md). Run them with
`docker compose run --rm backend python /ml/eval_routing.py --chat-csv /seed/tunewave_chat_routing_eval.csv`; retrain a tenant with
`docker compose run --rm backend python -m apuris_ml.routing.train --tenant tunewave`.

## Everyday commands

```sh
make help          # list every target
make up / down     # start in the background / stop (data is kept)
make logs          # follow all logs
make migrate       # apply database migrations
make seed          # load the demo tenants
make test          # backend (pytest, with coverage) and frontend (Vitest) tests
make e2e           # Playwright end-to-end tests against the running stack
make lint          # ruff, black, mypy, eslint, prettier, tsc
make openapi       # re-export docs/openapi.json and regenerate the TS client
make clean         # stop and delete the database and object-storage volumes
```

Install the git hooks once with `uvx pre-commit install`.

## Running without Docker

Useful for faster test loops. You still need Postgres 16, Redis 7 and an
S3-compatible store reachable at the addresses in `.env`, with roles created by
`infra/postgres/init/01-roles.sh`.

```sh
# Backend (Python 3.12 via uv)
cd backend
uv sync
uv run python scripts/bootstrap.py     # bucket + migrations
uv run uvicorn app.main:app --reload
uv run pytest --cov                    # add -m "not services" if Redis/MinIO aren't running

# Frontend (Node 22, pnpm 9)
corepack enable
pnpm install
pnpm --filter @apuris/console dev
pnpm test
```

## Configuration

All settings are environment variables, documented in [`.env.example`](.env.example).
Never commit `.env`.

## Further reading

- [docs/architecture.md](docs/architecture.md): components, data model, tenancy
- [docs/api.md](docs/api.md): API conventions and endpoints
- [docs/decisions/](docs/decisions/): architecture decision records
