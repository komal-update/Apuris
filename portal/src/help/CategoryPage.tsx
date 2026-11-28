import { Link, useParams } from "react-router-dom";

import { Breadcrumbs } from "./Breadcrumbs";
import { useCategory, useDocumentMeta } from "./data";
import styles from "./Help.module.css";
import { NotFound } from "./NotFound";

export function CategoryPage() {
  const { categorySlug = "" } = useParams();
  const category = useCategory(categorySlug);
  useDocumentMeta(category.data?.title, category.data?.description);
  if (category.isPending) return <p role="status">Loading…</p>;
  if (category.isError) return <NotFound />;
  const c = category.data;
  return (
    <div className={styles.stack}>
      <Breadcrumbs items={[{ label: c.title }]} />
      <header>
        <h1 className={styles.pageTitle}>{c.title}</h1>
        {c.description && <p className={styles.lead}>{c.description}</p>}
      </header>
      {c.groups.map((g) => (
        <section key={g.id} aria-labelledby={`g-${g.slug}`} className={styles.groupSection}>
          <h2 id={`g-${g.slug}`} className={styles.sectionTitle}>
            {g.title}
          </h2>
          <ul className={styles.rowList}>
            {g.issues.map((i) => (
              <li key={i.id}>
                <Link to={`/i/${i.slug}`} className={styles.row}>
                  <span>{i.title}</span>
                  <span aria-hidden="true" className={styles.chevron}>
                    ›
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
