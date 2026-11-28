import { useEffect, useId, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useSearch } from "./data";
import styles from "./Help.module.css";

/**
 * Search as you type. Results are plain links under the box, announced politely to
 * screen readers; Enter opens the full results page. The last row always offers support.
 */
export function SearchBox({
  initial = "",
  focusOnLoad = false,
}: {
  initial?: string;
  focusOnLoad?: boolean;
}) {
  const [query, setQuery] = useState(initial);
  const inputRef = useRef<HTMLInputElement>(null);
  // The home page's main action is searching, so it starts there on wide screens. On
  // phones a focused field would open the keyboard over the topics, so it doesn't.
  useEffect(() => {
    if (focusOnLoad && window.matchMedia?.("(min-width: 40rem)").matches) inputRef.current?.focus();
  }, [focusOnLoad]);
  const navigate = useNavigate();
  const search = useSearch(query);
  const id = useId();
  const showing = query.trim().length >= 2 && search.data;
  const results = search.data;
  const total = results ? results.issues.length + results.articles.length : 0;
  return (
    <div className={styles.searchWrap}>
      <form
        role="search"
        className={styles.searchForm}
        onSubmit={(e) => {
          e.preventDefault();
          if (query.trim()) navigate(`/search?q=${encodeURIComponent(query.trim())}`);
        }}
      >
        <label htmlFor={`${id}-q`} className={styles.visuallyHidden}>
          Search help articles
        </label>
        <span className={styles.searchIcon} aria-hidden="true">
          ⌕
        </span>
        <input
          id={`${id}-q`}
          type="search"
          className={styles.searchInput}
          placeholder="Describe your problem, e.g. “charged twice”"
          value={query}
          maxLength={200}
          autoComplete="off"
          ref={inputRef}
          aria-describedby={`${id}-status`}
          onChange={(e) => setQuery(e.target.value)}
        />
      </form>
      <p id={`${id}-status`} className={styles.visuallyHidden} aria-live="polite">
        {showing ? `${total} result${total === 1 ? "" : "s"}` : ""}
      </p>
      {showing && results && (
        <div className={styles.searchPanel} data-testid="search-results">
          {results.issues.length > 0 && (
            <section aria-label="Issues">
              <h2 className={styles.panelHeading}>Issues</h2>
              <ul className={styles.resultList}>
                {results.issues.map((r) => (
                  <li key={r.slug}>
                    <Link to={`/i/${r.slug}`} className={styles.resultLink}>
                      <span className={styles.resultTitle}>{r.title}</span>
                      <span className={styles.resultMeta}>{r.context}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {results.articles.length > 0 && (
            <section aria-label="Articles">
              <h2 className={styles.panelHeading}>Articles</h2>
              <ul className={styles.resultList}>
                {results.articles.map((r) => (
                  <li key={r.slug}>
                    <Link to={`/a/${r.slug}`} className={styles.resultLink}>
                      <span className={styles.resultTitle}>{r.title}</span>
                      <span className={styles.resultMeta}>{r.excerpt}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {total === 0 && <p className={styles.noResults}>No matches for “{query.trim()}”.</p>}
          <Link to="/tickets/new" className={styles.contactRow}>
            <span className={styles.resultTitle}>Can&apos;t find it? Contact support</span>
            <span aria-hidden="true">›</span>
          </Link>
        </div>
      )}
    </div>
  );
}
