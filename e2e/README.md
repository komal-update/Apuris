# End-to-end tests

Playwright tests that drive the console against the full stack.

```sh
docker compose up -d --build       # from the repo root; wait until http://localhost:8000/readyz is ok
pnpm --filter @relay/e2e exec playwright install chromium
pnpm --filter @relay/e2e test:e2e  # E2E_BASE_URL defaults to http://localhost:5173
```

1. `onboarding-csv`: sign up, then upload `fixtures/sample_tickets.csv` (fictional),
   map, import, describe departments, set SLA targets and reach "Setup complete".
2. `onboarding-template`: the startup path with the e-commerce template.
3. `tenant-isolation`: tenant A opens tenant B's upload URL and gets "not found".
