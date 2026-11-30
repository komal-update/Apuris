/** Which fix steps a visitor said didn't help, per issue (this browser session only). */

const TRIED_KEY = (issue: string) => `apuris.tried.${issue}`;

/** Steps this visitor said didn't fix the issue (pre-ticked on the ticket form). */
export function triedSteps(issueSlug: string): number[] {
  try {
    return JSON.parse(sessionStorage.getItem(TRIED_KEY(issueSlug)) ?? "[]") as number[];
  } catch {
    return [];
  }
}

export function rememberTried(issueSlug: string, steps: number[]) {
  try {
    sessionStorage.setItem(TRIED_KEY(issueSlug), JSON.stringify(steps));
  } catch {
    /* not essential */
  }
}

export function ticketLink(issueSlug: string, tried: number[]): string {
  const params = new URLSearchParams({ issue: issueSlug });
  if (tried.length) params.set("tried", tried.join(","));
  return `/tickets/new?${params.toString()}`;
}
