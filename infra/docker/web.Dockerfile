# Development image for the console and portal (Vite). Build context: repo root.
FROM node:22-alpine

RUN corepack enable && corepack prepare pnpm@9.15.0 --activate
WORKDIR /repo

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
COPY console/package.json console/
COPY portal/package.json portal/
COPY packages/ui/package.json packages/ui/
COPY packages/api-client/package.json packages/api-client/
COPY e2e/package.json e2e/
RUN pnpm install --frozen-lockfile

COPY . .
