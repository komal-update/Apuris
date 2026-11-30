#!/usr/bin/env bash
# Creates Apuris's two database roles. Run by the postgres image on first start, and by CI.
#   apuris_owner: owns the database and tables; runs migrations and seeding.
#   apuris_app:   runtime role used by the API and worker. Not an owner, NOBYPASSRLS,
#                so PostgreSQL row-level security policies always apply to it.
# Also installs the pgvector extension (needs the pgvector/pgvector image).
set -euo pipefail

: "${APURIS_DB_NAME:=${RELAY_DB_NAME:-apuris}}"
: "${APURIS_OWNER_PASSWORD:=${RELAY_OWNER_PASSWORD:-}}"
: "${APURIS_APP_PASSWORD:=${RELAY_APP_PASSWORD:-}}"
: "${APURIS_OWNER_PASSWORD:?APURIS_OWNER_PASSWORD is required}"
: "${APURIS_APP_PASSWORD:?APURIS_APP_PASSWORD is required}"

psql -v ON_ERROR_STOP=1 \
  -v db="$APURIS_DB_NAME" \
  -v owner_pw="$APURIS_OWNER_PASSWORD" \
  -v app_pw="$APURIS_APP_PASSWORD" \
  --username "${POSTGRES_USER:-postgres}" --dbname postgres <<'SQL'
SELECT 'CREATE ROLE apuris_owner LOGIN CREATEDB NOSUPERUSER NOBYPASSRLS'
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'apuris_owner')\gexec
SELECT 'CREATE ROLE apuris_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE'
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'apuris_app')\gexec
ALTER ROLE apuris_owner PASSWORD :'owner_pw';
ALTER ROLE apuris_app PASSWORD :'app_pw';
SELECT format('CREATE DATABASE %I OWNER apuris_owner', :'db')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db')\gexec
-- pgvector is not a trusted extension, so only a superuser can create it. Create it in
-- template1 too, so databases made later by apuris_owner (tests) already have it.
\connect template1
CREATE EXTENSION IF NOT EXISTS vector;
\connect :db
CREATE EXTENSION IF NOT EXISTS vector;
SQL
