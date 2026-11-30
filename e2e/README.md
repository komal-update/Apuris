# End-to-end tests

Playwright tests that drive the console against the full stack.

```sh
docker compose up -d --build       # from the repo root; wait until http://localhost:8000/readyz is ok
pnpm --filter @apuris/e2e exec playwright install chromium
pnpm --filter @apuris/e2e test:e2e  # E2E_BASE_URL defaults to http://localhost:5173
```

1. `onboarding-csv`: sign up, then upload `fixtures/sample_tickets.csv` (fictional),
   map, import, describe departments, set SLA targets and reach "Setup complete".
2. `onboarding-template`: the startup path with the e-commerce template.
3. `tenant-isolation`: tenant A opens tenant B's upload URL and gets "not found".
4. `tickets`: a customer goes from an issue page to "Still need help", signs in with an
   emailed code, raises a ticket with an attachment and finds it in My tickets; the
   owner replies and resolves it in the console, and the customer gets the emails. Also,
   tenant A's customer gets "not found" for tenant B's ticket and attachment.

The ticket tests read sign-in codes and emails from the dev email log
(`EMAIL_BACKEND=console`), using `docker compose logs backend worker`. Where docker isn't
available to the tests (for example inside the Playwright image), follow the logs into a
file and point `E2E_LOG_FILE` at it:

```sh
docker compose logs -f --no-log-prefix backend worker > e2e/.logs/stack.log &
docker run --rm --network host --user $(id -u) -e HOME=/tmp \
  -e E2E_LOG_FILE=/repo/e2e/.logs/stack.log -v $PWD:/repo -w /repo/e2e \
  mcr.microsoft.com/playwright:v1.49.1-noble npx playwright test
```

## Performance

`scripts/portal-perf.mjs` loads the portal home and an issue page on a throttled
"slow 4G" profile (150 ms RTT, 1.6 Mbps) and prints when the content is ready.
Run it against a production build of the portal (with the stack up and seeded):

```sh
docker compose run --rm -d --name portal-preview -p 4174:4174 portal \
  sh -c "pnpm --filter @apuris/portal build && cd portal && npx vite preview --port 4174 --host"
docker run --rm --network host -v $PWD:/repo -w /repo/e2e \
  mcr.microsoft.com/playwright:v1.49.1-noble node scripts/portal-perf.mjs
docker rm -f portal-preview
```

Last result (Stage B, uncompressed assets): home 1.0–1.15 s, issue page 1.2–1.4 s.
