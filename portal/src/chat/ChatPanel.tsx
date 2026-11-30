import type { components } from "@apuris/api-client";
import { Button, Checkbox, Input, Markdown, Stepper, Textarea } from "@apuris/ui";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";

import { usePortalAuth } from "../auth/usePortalAuth";
import { useTenant } from "../help/TenantContext";
import styles from "./ChatPanel.module.css";
import { chatHeaders, chatRequest, readChatEvents, type Chat, type Identity } from "./transport";

type Draft = components["schemas"]["ChatDraftOut"];
type Presign = components["schemas"]["AttachmentPresignOut"];
type CustomerAuth = components["schemas"]["CustomerAuthResponse"];
type Location = { id: string; resume?: string | null };

const PROGRESS = [
  { id: "match", label: "Find the issue" },
  { id: "steps", label: "Try a fix" },
  { id: "draft", label: "Send to support" },
];

function savedChat(key: string): Location | null {
  try {
    return JSON.parse(localStorage.getItem(key) ?? "null") as Location | null;
  } catch {
    return null;
  }
}

export function ChatPanel({
  issue,
  query,
  embed,
}: {
  issue?: string;
  query?: string;
  embed?: Identity;
}) {
  const { slug } = useTenant();
  const { state, signIn } = usePortalAuth();
  const navigate = useNavigate();
  const key = `apuris-chat:${slug}:${embed?.origin ?? "portal"}${embed?.identity ? ":signed" : ""}`;
  const base = `/api/v1/portal/tenants/${slug}/chat/sessions`;
  const entry = issue ?? query;
  const [chat, setChat] = useState<Chat>();
  const [resume, setResume] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [typing, setTyping] = useState(false);
  const [error, setError] = useState("");
  const [text, setText] = useState("");
  const [ready, setReady] = useState(false);
  const streamCursor = useRef(0);
  const latest = useRef<{ id: string; revision: number }>();
  const opened = useRef<string>();
  const transcript = useRef<HTMLDivElement>(null);

  function accept(data: Chat, secret: string | null = resume) {
    if (latest.current?.id === data.id && latest.current.revision > data.revision) return;
    latest.current = { id: data.id, revision: data.revision };
    streamCursor.current = data.revision;
    const credential = data.resume ?? secret;
    try {
      localStorage.setItem(key, JSON.stringify({ id: data.id, resume: credential, entry }));
    } catch {
      // The widget still works with storage disabled.
    }
    setResume(credential);
    setChat(data);
  }

  async function run(operation: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await operation();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function open(startFresh = false) {
    await run(async () => {
      const saved = savedChat(key) as (Location & { entry?: string }) | null;
      if (!startFresh && saved && (!entry || saved.entry === entry)) {
        try {
          const storedUrl = `${base}/${saved.id}`;
          const headers = chatHeaders(saved.resume, embed);
          const result = embed?.identity
            ? await chatRequest<Chat>(`${storedUrl}/identity`, headers, "POST", {
                identity: embed.identity,
              })
            : await chatRequest<Chat>(storedUrl, headers);
          accept(result, saved.resume ?? null);
          return;
        } catch {
          // A signed-out browser or expired anonymous capability can start again.
        }
      }
      const data = await chatRequest<Chat>(base, chatHeaders(null, embed), "POST", {
        channel: embed ? "widget" : "portal",
        ...(!startFresh && issue
          ? { issue_id: issue }
          : !startFresh && query
            ? { query: query.slice(0, 2000) }
            : {}),
        ...(embed?.identity ? { identity: embed.identity } : {}),
      });
      streamCursor.current = 0;
      accept(data, null);
    });
    setReady(true);
  }

  useEffect(() => {
    const target = JSON.stringify([base, entry, embed?.key, embed?.origin]);
    if ((state.status !== "loading" || embed) && opened.current !== target) {
      opened.current = target;
      void open();
    }
    // Open after portal auth restores, or immediately inside the iframe.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base, entry, embed, state.status === "loading"]);

  const id = chat?.id;
  const url = id ? `${base}/${id}` : "";
  const needsClaim =
    chat?.state === "DRAFT" && !chat.email && state.status === "signedIn" && !embed;

  useEffect(() => {
    if (needsClaim) {
      void run(async () => {
        const data = await chatRequest<Chat>(`${url}/claim`, chatHeaders(resume), "POST");
        accept(data, null);
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, needsClaim]);

  useEffect(() => {
    if (!url) return;
    const abort = new AbortController();
    let timer: number | undefined;
    let nextDelay = 500;
    async function connect() {
      try {
        const response = await fetch(`${url}/events?cursor=${streamCursor.current}`, {
          headers: chatHeaders(resume, embed),
          signal: abort.signal,
        });
        if (response.status === 401 && !embed) await sessionRefresh();
        await readChatEvents(response, (type, json) => {
          if (type === "typing") setTyping(json === "true");
          if (type === "chat") {
            const data = JSON.parse(json) as Chat;
            accept(data);
          }
        });
        nextDelay = 500;
      } catch {
        nextDelay = Math.min(5000, nextDelay * 2);
      }
      if (!abort.signal.aborted) {
        setTyping(false);
        timer = window.setTimeout(() => void connect(), nextDelay);
      }
    }
    void connect();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, resume, embed, state.status]);

  useEffect(() => {
    if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [chat?.messages.length, typing]);

  async function request<T>(path: string, method: string, body?: object) {
    return chatRequest<T>(url + path, chatHeaders(resume, embed), method, body);
  }

  const send = (action: string, value?: string | null) =>
    run(async () => {
      if (!chat) return;
      const result = await request<Chat>("/messages", "POST", {
        action,
        value,
        revision: chat.revision,
      });
      accept(result);
      if (action === "text") setText("");
    });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (text.trim()) void send("text", text.trim());
  }

  const upload = (file: File) =>
    run(async () => {
      const post = await request<Presign>("/draft/uploads/presign", "POST", {
        filename: file.name,
        size_bytes: file.size,
      });
      const form = new FormData();
      Object.entries(post.fields).forEach(([name, value]) => form.append(name, value));
      form.append("file", file);
      const response = await fetch(post.url, { method: "POST", body: form });
      if (!response.ok) throw new Error("We couldn't upload that screenshot.");
      accept(await request<Chat>("/draft/uploads", "POST", { file_key: post.file_key }));
    });

  const saveDraft = (summary: string, blocking: boolean, consent: boolean, confirm: boolean) =>
    run(async () => {
      if (!chat) return;
      accept(
        await request<Chat>("/draft", "PATCH", {
          summary,
          blocking,
          consent,
          revision: chat.revision,
        }),
      );
      if (confirm) accept(await request<Chat>("/draft/confirm", "POST"));
    });

  const verify = (email: string, code?: string) =>
    run(async () => {
      if (!code) {
        await request("/email/request", "POST", { email });
        return;
      }
      const result = await request<Chat | CustomerAuth>("/email/verify", "POST", { email, code });
      if ("access_token" in result) {
        signIn(result);
        accept(await chatRequest<Chat>(url, chatHeaders()), null);
      } else {
        accept(result);
      }
    });

  const progress =
    chat?.state === "SENT" || chat?.state === "DRAFT"
      ? 2
      : chat?.state === "STEPS" || chat?.state === "SOLVED"
        ? 1
        : 0;
  const canType = chat && !["SENT", "SOLVED", "ABANDONED", "DRAFT"].includes(chat.state);
  const loginLink = `/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;

  return (
    <section className={styles.layout} aria-label="Support assistant">
      <div className={styles.panel}>
        <header className={styles.header}>
          <span className={styles.avatar} aria-hidden="true">
            ✦
          </span>
          <h1>Support assistant</h1>
        </header>
        <div
          className={styles.messages}
          ref={transcript}
          role="log"
          aria-label="Chat messages"
          aria-live="polite"
        >
          {chat?.messages.map((line) => (
            <div
              key={line.sequence}
              className={line.sender === "customer" ? styles.customer : styles.message}
            >
              <span className="apuris-visually-hidden">
                {line.sender === "customer" ? "You" : "Assistant"}.{" "}
              </span>
              {line.step && <strong>Step {line.step}</strong>}
              {line.sender === "customer" ? (
                <div>{line.content}</div>
              ) : (
                <Markdown>{line.content}</Markdown>
              )}
              {line.sources.map((slug) => (
                <a
                  key={slug}
                  href={`/a/${slug}`}
                  target={embed ? "_blank" : undefined}
                  rel="noopener"
                >
                  Read {slug.replaceAll("-", " ")}
                </a>
              ))}
            </div>
          ))}
          {(typing || (busy && !chat)) && <p role="status">Assistant is typing…</p>}
        </div>
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        {chat?.buttons.length ? (
          <div className={styles.buttons} aria-label="Quick replies">
            {chat.buttons.map((button) => (
              <Button
                key={button.action + (button.value ?? "")}
                variant="secondary"
                disabled={busy}
                onClick={() => void send(button.action, button.value)}
              >
                {button.label}
              </Button>
            ))}
          </div>
        ) : null}
        {canType && (
          <form onSubmit={submit} className={styles.composer}>
            <Input
              label="Your message"
              value={text}
              maxLength={2000}
              onChange={(e) => setText(e.target.value)}
            />
            <Button type="submit" loading={busy} disabled={!text.trim()}>
              Send
            </Button>
          </form>
        )}
        {chat?.draft && (
          <DraftCard
            key={chat.id}
            draft={chat.draft}
            email={chat.email}
            busy={busy}
            save={saveDraft}
            upload={upload}
            verify={verify}
            login={embed ? undefined : () => navigate(loginLink)}
          />
        )}
        {chat?.ticket && (
          <div className={styles.card}>
            <h2>{chat.ticket.display_id}</h2>
            <p>
              {chat.ticket.team && `${chat.ticket.team} team`}
              {chat.ticket.first_reply_due && (
                <> · First reply by {new Date(chat.ticket.first_reply_due).toLocaleString()}</>
              )}
            </p>
            <a
              href={`/tickets/${chat.ticket.id}`}
              target={embed ? "_blank" : undefined}
              rel="noopener"
            >
              Track this ticket
            </a>
          </div>
        )}
        {((ready && !chat) || (chat && ["SENT", "SOLVED", "ABANDONED"].includes(chat.state))) && (
          <div className={styles.buttons}>
            <Button variant="secondary" disabled={busy} onClick={() => void open(true)}>
              {chat?.state === "SENT" ? "Something else" : "Start a new chat"}
            </Button>
          </div>
        )}
      </div>
      <aside className={styles.rail}>
        <h2>How this works</h2>
        <Stepper
          label="Assistant progress"
          steps={PROGRESS}
          current={progress}
          completed={PROGRESS.slice(0, progress).map((step) => step.id)}
        />
        {chat?.path.length ? <p>{chat.path.join(" › ")}</p> : null}
      </aside>
    </section>
  );
}

function DraftCard({
  draft,
  email,
  busy,
  save,
  upload,
  verify,
  login,
}: {
  draft: Draft;
  email?: string | null;
  busy: boolean;
  save: (
    summary: string,
    blocking: boolean,
    consent: boolean,
    confirm: boolean,
  ) => Promise<boolean>;
  upload: (file: File) => Promise<boolean>;
  verify: (email: string, code?: string) => Promise<boolean>;
  login?: () => void;
}) {
  const [summary, setSummary] = useState(draft.summary);
  const [blocking, setBlocking] = useState(draft.blocking);
  const [consent, setConsent] = useState(draft.consent);
  const persist = () => save(summary, blocking, consent, false);
  return (
    <section className={styles.card} aria-label="Ticket draft">
      <h2>Review your request</h2>
      <Textarea
        label="Summary"
        value={summary}
        rows={4}
        minLength={15}
        maxLength={5000}
        required
        onChange={(event) => setSummary(event.target.value)}
      />
      {!!draft.steps_tried.length && (
        <div>
          <strong>Steps already tried</strong>
          <ul>
            {draft.steps_tried.map((step, i) => (
              <li key={i}>
                <Markdown>{step}</Markdown>
              </li>
            ))}
          </ul>
        </div>
      )}
      <p>
        {draft.team ? `${draft.team} team` : "Support team"}
        {draft.confidence != null && ` · ${Math.round(draft.confidence * 100)}% match`} ·{" "}
        {draft.priority}
      </p>
      {(!!draft.terms.length || !!draft.similar_tickets?.length) && (
        <details>
          <summary>Why this team?</summary>
          <p>{draft.terms.join(", ")}</p>
          {!!draft.similar_tickets?.length && (
            <ul>
              {draft.similar_tickets.map((item, index) => (
                <li key={`${item.subject}-${index}`}>
                  Similar resolved request: {item.subject}
                  {item.department ? ` · ${item.department}` : ""}
                </li>
              ))}
            </ul>
          )}
        </details>
      )}
      {draft.reply_minutes != null && (
        <p>
          First reply within{" "}
          {draft.reply_minutes >= 60
            ? `${draft.reply_minutes / 60} hours`
            : `${draft.reply_minutes} minutes`}{" "}
          of sending.
        </p>
      )}
      <Checkbox
        label="It's blocking me"
        checked={blocking}
        disabled={busy}
        onChange={(event) => {
          setBlocking(event.target.checked);
          void save(summary, event.target.checked, consent, false);
        }}
      />
      <label className={styles.upload}>
        Attach a screenshot
        <input
          type="file"
          accept="image/png,image/jpeg,image/gif,image/webp"
          disabled={busy}
          onChange={(event) => {
            const f = event.target.files?.[0];
            if (f) void upload(f);
            event.target.value = "";
          }}
        />
      </label>
      {!!draft.attachments.length && (
        <ul>
          {draft.attachments.map((file, i) => (
            <li key={i}>{file}</li>
          ))}
        </ul>
      )}
      {email ? (
        <p>We’ll reply to {email}.</p>
      ) : (
        <VerifyEmail
          busy={busy}
          verify={async (address, code) => {
            if (
              summary !== draft.summary ||
              blocking !== draft.blocking ||
              consent !== draft.consent
            ) {
              if (!(await persist())) return false;
            }
            return verify(address, code);
          }}
          login={
            login &&
            (async () => {
              if (await persist()) login();
            })
          }
        />
      )}
      <Checkbox
        label="I agree to share this summary and attachments with support"
        checked={consent}
        onChange={(event) => setConsent(event.target.checked)}
      />
      <div className={styles.buttons}>
        <Button
          variant="secondary"
          disabled={busy}
          onClick={() => void save(summary, blocking, consent, false)}
        >
          Save draft
        </Button>
        <Button
          disabled={!email || !consent || summary.trim().length < 15}
          loading={busy}
          onClick={() => void save(summary, blocking, consent, true)}
        >
          Send request
        </Button>
      </div>
    </section>
  );
}

function VerifyEmail({
  busy,
  verify,
  login,
}: {
  busy: boolean;
  verify: (email: string, code?: string) => Promise<boolean>;
  login?: () => Promise<void>;
}) {
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [requested, setRequested] = useState(false);
  return (
    <form
      className={styles.verify}
      onSubmit={(event) => {
        event.preventDefault();
        void verify(email, requested ? code : undefined).then((ok) => {
          if (ok && !requested) setRequested(true);
        });
      }}
    >
      <Input
        label="Your email"
        type="email"
        required
        autoComplete="email"
        value={email}
        onChange={(event) => {
          setEmail(event.target.value);
          setRequested(false);
        }}
      />
      {requested && (
        <Input
          label="Email code"
          inputMode="numeric"
          pattern="[0-9]{6}"
          maxLength={6}
          autoComplete="one-time-code"
          required
          value={code}
          onChange={(event) => setCode(event.target.value)}
        />
      )}
      <Button type="submit" variant="secondary" disabled={busy}>
        {requested ? "Verify email" : "Email me a code"}
      </Button>
      {requested && (
        <Button variant="ghost" disabled={busy} onClick={() => void verify(email)}>
          Send code again
        </Button>
      )}
      {login && (
        <Button variant="ghost" disabled={busy} onClick={() => void login()}>
          Sign in instead
        </Button>
      )}
    </form>
  );
}

async function sessionRefresh() {
  const { session } = await import("../api");
  await session.refresh();
}
