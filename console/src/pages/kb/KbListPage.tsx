import { unwrap } from "@apuris/api-client";
import { Badge, Button, Card, EmptyState, Table } from "@apuris/ui";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";

import { api } from "../../api";
import { useCan } from "../../auth/useAuth";
import pageStyles from "../Page.module.css";
import { kbListKey } from "./keys";

export function KbListPage() {
  const canEdit = useCan("kb:write");
  const navigate = useNavigate();
  const articles = useQuery({
    queryKey: kbListKey,
    queryFn: async () => unwrap(await api.GET("/api/v1/kb-articles")).items,
  });
  return (
    <div className={pageStyles.page}>
      <header className={pageStyles.header}>
        <div>
          <h1>Knowledge base</h1>
          <p>Longer help articles customers can search and open from fix steps.</p>
        </div>
        {canEdit && <Button onClick={() => navigate("/kb/new")}>New article</Button>}
      </header>
      <Card>
        {articles.isPending ? (
          <p role="status">Loading…</p>
        ) : !articles.data?.length ? (
          <EmptyState title="No articles yet" description="Write your first help article." />
        ) : (
          <Table
            caption="Knowledge-base articles"
            hideCaption
            rows={articles.data}
            rowKey={(a) => a.id}
            columns={[
              {
                key: "title",
                header: "Title",
                render: (a) => <Link to={`/kb/${a.id}`}>{a.title}</Link>,
              },
              {
                key: "status",
                header: "Status",
                render: (a) => (
                  <Badge tone={a.status === "published" ? "good" : "warn"}>{a.status}</Badge>
                ),
              },
              {
                key: "updated",
                header: "Updated",
                render: (a) => new Date(a.updated_at).toLocaleString(),
              },
            ]}
          />
        )}
      </Card>
    </div>
  );
}
