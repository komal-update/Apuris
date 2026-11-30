import { unwrap } from "@apuris/api-client";
import { Badge, Button, Card, Input, Markdown, Textarea, useToast } from "@apuris/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../../api";
import { useCan } from "../../auth/useAuth";
import { errorMessage } from "../../lib/forms";
import pageStyles from "../Page.module.css";
import styles from "./Kb.module.css";
import { kbListKey } from "./keys";

export function KbEditorPage() {
  const { articleId } = useParams();
  const isNew = !articleId || articleId === "new";
  const canEdit = useCan("kb:write");
  const toast = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const article = useQuery({
    queryKey: ["kb", "article", articleId],
    enabled: !isNew,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/kb-articles/{article_id}", {
          params: { path: { article_id: articleId ?? "" } },
        }),
      ),
  });
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  useEffect(() => {
    if (article.data) {
      setTitle(article.data.title);
      setBody(article.data.body_md);
    }
  }, [article.data]);
  const done = async () => {
    await queryClient.invalidateQueries({ queryKey: ["kb"] });
  };
  const fail = (what: string) => (error: unknown) =>
    toast.push({ title: what, description: errorMessage(error), tone: "crit" });

  const save = useMutation({
    mutationFn: async () =>
      isNew
        ? unwrap(await api.POST("/api/v1/kb-articles", { body: { title, body_md: body } }))
        : unwrap(
            await api.PATCH("/api/v1/kb-articles/{article_id}", {
              params: { path: { article_id: articleId ?? "" } },
              body: { title, body_md: body },
            }),
          ),
    onSuccess: async (saved) => {
      await done();
      toast.push({ title: "Saved", tone: "good" });
      if (isNew) navigate(`/kb/${saved.id}`, { replace: true });
    },
    onError: fail("Couldn't save"),
  });
  const setStatus = useMutation({
    mutationFn: async (publish: boolean) =>
      unwrap(
        await api.POST(
          publish
            ? "/api/v1/kb-articles/{article_id}/publish"
            : "/api/v1/kb-articles/{article_id}/unpublish",
          {
            params: { path: { article_id: articleId ?? "" } },
          },
        ),
      ),
    onSuccess: async (saved) => {
      await done();
      toast.push({
        title: saved.status === "published" ? "Published" : "Moved back to draft",
        tone: "good",
      });
    },
    onError: fail("Couldn't change status"),
  });
  const remove = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.DELETE("/api/v1/kb-articles/{article_id}", {
          params: { path: { article_id: articleId ?? "" } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: kbListKey });
      navigate("/kb");
    },
    onError: fail("Couldn't delete"),
  });

  if (!isNew && article.isPending) return <p role="status">Loading…</p>;
  if (!isNew && article.isError) return <p role="alert">This article doesn't exist.</p>;
  const status = article.data?.status ?? "draft";
  const dirty = isNew || title !== article.data?.title || body !== article.data?.body_md;
  return (
    <div className={pageStyles.page}>
      <header className={pageStyles.header}>
        <div>
          <p>
            <Link to="/kb">Knowledge base</Link>
          </p>
          <h1>{isNew ? "New article" : title || "Untitled"}</h1>
        </div>
        {!isNew && <Badge tone={status === "published" ? "good" : "warn"}>{status}</Badge>}
      </header>
      <form
        className={styles.editor}
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <Card>
          <div className={pageStyles.form}>
            <Input
              label="Title"
              value={title}
              required
              maxLength={160}
              disabled={!canEdit}
              onChange={(e) => setTitle(e.target.value)}
            />
            <Textarea
              label="Article (Markdown)"
              value={body}
              rows={18}
              maxLength={50000}
              disabled={!canEdit}
              onChange={(e) => setBody(e.target.value)}
              hint="Headings, lists, **bold** and [links](https://example.com) work. HTML is not rendered."
            />
          </div>
        </Card>
        <Card title="Preview" headingLevel={2}>
          <div className={styles.preview}>
            <Markdown>{body || "_Nothing to preview yet._"}</Markdown>
          </div>
        </Card>
        {canEdit && (
          <div className={pageStyles.row}>
            <Button type="submit" loading={save.isPending} disabled={!title.trim() || !dirty}>
              Save
            </Button>
            {!isNew && (
              <Button
                type="button"
                variant="secondary"
                loading={setStatus.isPending}
                disabled={dirty}
                onClick={() => setStatus.mutate(status !== "published")}
              >
                {status === "published" ? "Unpublish" : "Publish"}
              </Button>
            )}
            {!isNew && (
              <Button
                type="button"
                variant="danger"
                loading={remove.isPending}
                onClick={() => window.confirm("Delete this article?") && remove.mutate()}
              >
                Delete
              </Button>
            )}
          </div>
        )}
      </form>
    </div>
  );
}
