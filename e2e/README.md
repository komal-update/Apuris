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

## Performance

`scripts/portal-perf.mjs` loads the portal home and an issue page on a throttled
"slow 4G" profile (150 ms RTT, 1.6 Mbps) and prints when the content is ready.
Run it against a production build of the portal (with the stack up and seeded):

```sh
docker compose run --rm -d --name portal-preview -p 4174:4174 portal \
  sh -c "pnpm --filter @relay/portal build && cd portal && npx vite preview --port 4174 --host"
docker run --rm --network host -v $PWD:/repo -w /repo/e2e \
  mcr.microsoft.com/playwright:v1.49.1-noble node scripts/portal-perf.mjs
docker rm -f portal-preview
```

Last result (Stage B, uncompressed assets): home 1.0–1.15 s, issue page 1.2–1.4 s.
