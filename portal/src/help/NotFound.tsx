import { Link } from "react-router-dom";

import { useDocumentMeta } from "./data";
import styles from "./Help.module.css";

export function NotFound() {
  useDocumentMeta("Page not found");
  return (
    <div className={styles.stack}>
      <h1 className={styles.pageTitle}>We couldn&apos;t find that page</h1>
      <p className={styles.lead}>It may have moved. Try searching, or start from the help home.</p>
      <p>
        <Link to="/">Go to help home</Link>
      </p>
    </div>
  );
}
