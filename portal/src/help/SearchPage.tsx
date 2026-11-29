import { Link, useSearchParams } from "react-router-dom";

import { Breadcrumbs } from "./Breadcrumbs";
import { useDocumentMeta, useSearch } from "./data";
import styles from "./Help.module.css";
import { SearchBox } from "./SearchBox";

export function SearchPage() {
  const [params] = useSearchParams();
  const q = params.get("q") ?? "";
  const results = useSearch(q, 10);
  useDocumentMeta(q ? `Search: ${q}` : "Search");
  const data = results.data;
  return (
    <div className={styles.stack}>
      <Breadcrumbs items={[{ label: "Search" }]} />
      <h1 className={styles.pageTitle}>Search results</h1>
      <SearchBox key={q} initial={q} />
      <Link to={`/chat?q=${encodeURIComponent(q)}`}>Chat about this search</Link>
      {results.isFetching && !data && <p role="status">Searching…</p>}
      {data && (
        <>
          <section aria-labelledby="r-issues">
            <h2 id="r-issues" className={styles.sectionTitle}>
              Issues
            </h2>
            {data.issues.length === 0 ? (
              <p className={styles.muted}>No matching issues.</p>
            ) : (
              <ul className={styles.rowList}>
                {data.issues.map((r) => (
                  <li key={r.slug}>
                    <Link to={`/i/${r.slug}`} className={styles.row}>
                      <span>
                        {r.title}
                        <span className={styles.resultMeta}>{r.context}</span>
                      </span>
                      <span aria-hidden="true" className={styles.chevron}>
                        ›
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section aria-labelledby="r-articles">
            <h2 id="r-articles" className={styles.sectionTitle}>
              Articles
            </h2>
            {data.articles.length === 0 ? (
              <p className={styles.muted}>No matching articles.</p>
            ) : (
              <ul className={styles.rowList}>
                {data.articles.map((r) => (
                  <li key={r.slug}>
                    <Link to={`/a/${r.slug}`} className={styles.row}>
                      <span>
                        {r.title}
                        <span className={styles.resultMeta}>{r.excerpt}</span>
                      </span>
                      <span aria-hidden="true" className={styles.chevron}>
                        ›
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
      <Link to="/tickets/new" className={styles.contactRow}>
        <span className={styles.resultTitle}>Can&apos;t find it? Contact support</span>
        <span aria-hidden="true">›</span>
      </Link>
    </div>
  );
}
