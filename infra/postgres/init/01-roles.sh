#!/usr/bin/env bash
# Creates Relay's two database roles. Run by the postgres image on first start, and by CI.
#   relay_owner: owns the database and tables; runs migrations and seeding.
#   relay_app:   runtime role used by the API and worker. Not an owner, NOBYPASSRLS,
#                so PostgreSQL row-level security policies always apply to it.
# Also installs the pgvector extension (needs the pgvector/pgvector image).
set -euo pipefail

: "${RELAY_DB_NAME:=relay}"
: "${RELAY_OWNER_PASSWORD:?RELAY_OWNER_PASSWORD is required}"
: "${RELAY_APP_PASSWORD:?RELAY_APP_PASSWORD is required}"

psql -v ON_ERROR_STOP=1 \
  -v db="$RELAY_DB_NAME" \
  -v owner_pw="$RELAY_OWNER_PASSWORD" \
  -v app_pw="$RELAY_APP_PASSWORD" \
  --username "${POSTGRES_USER:-postgres}" --dbname postgres <<'SQL'
SELECT 'CREATE ROLE relay_owner LOGIN CREATEDB NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'relay_owner')\gexec
SELECT 'CREATE ROLE relay_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE'
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'relay_app')\gexec
ALTER ROLE relay_owner PASSWORD :'owner_pw';
ALTER ROLE relay_app PASSWORD :'app_pw';
SELECT format('CREATE DATABASE %I OWNER relay_owner', :'db')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db')\gexec
-- pgvector is not a trusted extension, so only a superuser can create it. Create it in
-- template1 too, so databases made later by relay_owner (tests) already have it.
\connect template1
CREATE EXTENSION IF NOT EXISTS vector;
\connect :db
CREATE EXTENSION IF NOT EXISTS vector;
SQL
