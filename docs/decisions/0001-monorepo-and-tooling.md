# 0001: Monorepo layout and tooling

**Status:** Accepted, 2026-11-28

## Context
Apuris has a Python API, two React apps that share components, and later an ML
package. Changes often cut across them, for example a new endpoint plus the screen
that uses it.

## Decision
- One repository. `uv` manages `backend/` and pnpm workspaces manage the frontends
  (`console`, `portal`, `packages/*`).
- Docker Compose runs the whole stack, and the Makefile wraps it so Docker is the only
  prerequisite for a newcomer.
- Lint and format: ruff (lint), black (format), and mypy `--strict` for Python;
  ESLint (typescript-eslint, react-hooks, jsx-a11y strict) and Prettier for TypeScript.
  pre-commit runs the project-pinned tools, so local results match CI.
- Shared components are consumed as TypeScript source (no build step for
  `packages/*`); Vite compiles them as part of each app.

## Consequences
- One PR can change the API, the generated client and the UI together, and CI
  checks them together.
- Two package managers. Contributors who skip Docker need both uv and pnpm.
- `packages/ui` has no published build, which is fine while only this repository
  uses it.
