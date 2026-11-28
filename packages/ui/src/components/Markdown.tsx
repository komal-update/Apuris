import ReactMarkdown from "react-markdown";

import { cx } from "./cx";
import styles from "./Markdown.module.css";

export interface MarkdownProps {
  children: string;
  className?: string;
  /** Render inline (no block margins), e.g. a one-line fix step. */
  compact?: boolean;
}

/**
 * Renders untrusted markdown safely: raw HTML is ignored (react-markdown's default) and
 * links open in a new tab without referrer. Headings start at h3 so content never
 * competes with the page's own heading levels.
 */
export function Markdown({ children, className, compact }: MarkdownProps) {
  return (
    <div className={cx(styles.markdown, compact && styles.compact, className)}>
      <ReactMarkdown
        skipHtml
        components={{
          h1: ({ children: c }) => <h3>{c}</h3>,
          h2: ({ children: c }) => <h3>{c}</h3>,
          a: ({ children: c, href }) => (
            <a href={href} target="_blank" rel="noreferrer noopener">
              {c}
            </a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
