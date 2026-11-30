import { Markdown } from "@apuris/ui";
import { Link, useParams } from "react-router-dom";

import { Breadcrumbs } from "./Breadcrumbs";
import { useArticle, useDocumentMeta } from "./data";
import styles from "./Help.module.css";
import { NotFound } from "./NotFound";

function summary(markdown: string): string {
  return markdown
    .replace(/[#*_`>[\]()]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 155);
}

export function ArticlePage() {
  const { articleSlug = "" } = useParams();
  const article = useArticle(articleSlug);
  useDocumentMeta(article.data?.title, article.data ? summary(article.data.body_md) : undefined);
  if (article.isPending) return <p role="status">Loading…</p>;
  if (article.isError) return <NotFound />;
  const a = article.data;
  return (
    <article className={styles.stack}>
      <Breadcrumbs items={[{ label: "Articles" }, { label: a.title }]} />
      <header>
        <h1 className={styles.pageTitle}>{a.title}</h1>
        <p className={styles.muted}>Updated {new Date(a.updated_at).toLocaleDateString()}</p>
      </header>
      <div className={styles.articleBody}>
        <Markdown>{a.body_md}</Markdown>
      </div>
      {a.related_issues.length > 0 && (
        <section aria-labelledby="related-issues">
          <h2 id="related-issues" className={styles.sectionTitle}>
            Related issues
          </h2>
          <ul className={styles.rowList}>
            {a.related_issues.map((i) => (
              <li key={i.slug}>
                <Link to={`/i/${i.slug}`} className={styles.row}>
                  <span>
                    {i.title}
                    <span className={styles.resultMeta}>{i.context}</span>
                  </span>
                  <span aria-hidden="true" className={styles.chevron}>
                    ›
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}
