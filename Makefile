# Apuris developer commands. Everything runs inside docker compose, so Docker is the
# only requirement. See README.md for running the backend or apps directly.

COMPOSE ?= docker compose
BACKEND = $(COMPOSE) run --rm backend
WEB = $(COMPOSE) run --rm --no-deps console

.DEFAULT_GOAL := help
.PHONY: help dev up down logs ps migrate seed test test-backend test-web lint lint-backend \
        lint-web format openapi gen-client e2e clean

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

.env:
	cp .env.example .env

# --renew-anon-volumes: the web apps keep node_modules in anonymous volumes; renewing them
# picks up dependencies added since the last build instead of reusing stale ones.
dev: .env ## Start the whole stack in the foreground with hot reload
	$(COMPOSE) up --build --renew-anon-volumes

up: .env ## Start the stack in the background
	$(COMPOSE) up --build --renew-anon-volumes -d

down: ## Stop the stack (data volumes are kept)
	$(COMPOSE) down

logs: ## Follow logs from every service
	$(COMPOSE) logs -f

ps: ## Show service status
	$(COMPOSE) ps

migrate: .env ## Create the bucket and apply database migrations
	$(COMPOSE) run --rm migrate

seed: migrate ## Load the demo tenants
	$(BACKEND) python scripts/seed.py

test: test-backend test-web ## Run all tests

test-backend: .env ## Backend tests with coverage (needs Postgres, Redis and MinIO)
	$(BACKEND) pytest --cov

test-web: .env ## Frontend unit tests
	$(WEB) pnpm -r test

e2e: ## Playwright end-to-end tests (start the stack first with make up)
	pnpm --filter @apuris/e2e exec playwright install chromium
	pnpm --filter @apuris/e2e test:e2e

lint: lint-backend lint-web ## Lint and type-check everything

lint-backend: .env
	$(BACKEND) sh -c "ruff check . && black --check . && mypy app scripts"

lint-web: .env
	$(WEB) sh -c "pnpm lint && pnpm format:check && pnpm typecheck"

format: .env ## Auto-format backend and frontend code
	$(BACKEND) sh -c "ruff check --fix . && black ."
	$(WEB) pnpm format

openapi: .env ## Export the API schema to docs/openapi.json and regenerate the TS client
	$(BACKEND) python scripts/export_openapi.py /docs/openapi.json
	$(WEB) pnpm gen:api

gen-client: openapi ## Alias for openapi

clean: ## Stop the stack and delete its data volumes
	$(COMPOSE) down -v
