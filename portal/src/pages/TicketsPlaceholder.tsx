import { Link } from "react-router-dom";

import { useDocumentMeta } from "../help/data";

/** Replaced by the ticket pages in M6. */
export function TicketsPlaceholder() {
  useDocumentMeta("Contact support");
  return (
    <div>
      <h1>Contact support</h1>
      <p>Raising tickets online is coming soon.</p>
      <p>
        <Link to="/">Back to help home</Link>
      </p>
    </div>
  );
}
