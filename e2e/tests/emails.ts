import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, type APIRequestContext } from "@playwright/test";

export interface LoggedEmail {
  to: string;
  subject: string;
  body: string;
}

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

/**
 * Emails the dev stack has "sent": EMAIL_BACKEND=console logs each one as JSON in the
 * backend (sign-in codes) and worker (ticket emails) containers. Read with
 * `docker compose logs`, or from E2E_LOG_FILE when the tests run where docker isn't
 * available (e.g. `docker compose logs -f backend worker > e2e/test-results/stack.log`).
 */
function stackLogs(): string {
  const file = process.env.E2E_LOG_FILE;
  if (file) return readFileSync(file, "utf8");
  return execFileSync(
    "docker",
    ["compose", "logs", "--no-log-prefix", "--since", "30m", "backend", "worker"],
    { cwd: REPO_ROOT, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
  );
}

export function sentEmails(to: string): LoggedEmail[] {
  const out = stackLogs();
  const emails: LoggedEmail[] = [];
  for (const raw of out.split("\n")) {
    // Without --no-log-prefix (a followed log file) lines start with "service  | ".
    const line = raw.slice(raw.indexOf("{"));
    if (!line.includes('"email_sent"')) continue;
    try {
      const entry = JSON.parse(line) as LoggedEmail & { msg: string };
      if (entry.msg === "email_sent" && entry.to === to) emails.push(entry);
    } catch {
      /* not a JSON log line */
    }
  }
  return emails;
}

/** Wait for an email to `to` whose subject matches, and return it. */
export async function waitForEmail(to: string, subject: RegExp): Promise<LoggedEmail> {
  let found: LoggedEmail | undefined;
  await expect
    .poll(
      () => {
        found = sentEmails(to).find((e) => subject.test(e.subject));
        return Boolean(found);
      },
      { timeout: 30_000, intervals: [500, 1000, 2000] },
    )
    .toBe(true);
  return found!;
}

/** The latest 6-digit sign-in code emailed to `to`. */
export async function latestCode(to: string, after: number): Promise<string> {
  let code = "";
  await expect
    .poll(
      () => {
        const emails = sentEmails(to).filter((e) => /sign-in code/.test(e.subject));
        if (emails.length <= after) return false;
        code = /(\d{6})/.exec(emails[emails.length - 1]!.subject)?.[1] ?? "";
        return Boolean(code);
      },
      { timeout: 30_000, intervals: [500, 1000] },
    )
    .toBe(true);
  return code;
}

/** Sign a portal customer in through the API with an emailed code. */
export async function customerToken(
  request: APIRequestContext,
  workspace: string,
  email: string,
): Promise<string> {
  const before = sentEmails(email).filter((e) => /sign-in code/.test(e.subject)).length;
  const sent = await request.post("/api/v1/portal/auth/otp/request", {
    data: { workspace, email },
  });
  expect(sent.ok()).toBeTruthy();
  const code = await latestCode(email, before);
  const resp = await request.post("/api/v1/portal/auth/otp/verify", {
    data: { workspace, email, code },
  });
  expect(resp.ok()).toBeTruthy();
  return (await resp.json()).access_token as string;
}
