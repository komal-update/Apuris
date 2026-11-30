import { Button, Textarea } from "@apuris/ui";
import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";

import help from "../help/Help.module.css";
import { useSubmitCsat } from "./data";
import styles from "./Tickets.module.css";

export function CsatPage() {
  const [params] = useSearchParams();
  const token = params.get("csat") ?? "";
  const submit = useSubmitCsat("", token);
  const [score, setScore] = useState<number | null>(null);
  const [comment, setComment] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!token || score === null) return setError("Choose a rating from 1 to 5.");
    try {
      await submit.mutateAsync({ score, comment: comment.trim() || undefined });
      setDone(true);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "We couldn't save your rating.");
    }
  };

  if (done) return <p role="status">Thanks for rating your support experience.</p>;
  return (
    <form className={styles.form} onSubmit={onSubmit}>
      <p className={help.eyebrow}>Your feedback</p>
      <h1 className={help.pageTitle}>How did we do?</h1>
      <fieldset className={styles.rating}>
        <legend>Rate your support experience</legend>
        {[1, 2, 3, 4, 5].map((value) => (
          <label key={value}>
            <input
              type="radio"
              name="rating"
              value={value}
              checked={score === value}
              onChange={() => setScore(value)}
            />
            {value}
          </label>
        ))}
      </fieldset>
      <Textarea
        label="Comment (optional)"
        rows={3}
        value={comment}
        onChange={(e) => setComment(e.target.value)}
      />
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      <Button type="submit" variant="brand" loading={submit.isPending}>
        Send rating
      </Button>
    </form>
  );
}
