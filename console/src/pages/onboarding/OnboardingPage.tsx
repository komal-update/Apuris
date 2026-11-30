import { Button, Card, EmptyState, Stepper } from "@apuris/ui";

import { useCan } from "../../auth/useAuth";
import { errorMessage } from "../../lib/forms";
import pageStyles from "../Page.module.css";
import { STEPS, useOnboardingState, useStateChange, useUpload, type OnboardingState } from "./data";
import { DepartmentsStep } from "./DepartmentsStep";
import { MapStep } from "./MapStep";
import styles from "./Onboarding.module.css";
import { SlaStep } from "./SlaStep";
import { UploadStep } from "./UploadStep";
import { ValidateStep } from "./ValidateStep";

export function OnboardingPage() {
  const state = useOnboardingState();
  const canEdit = useCan("onboarding:write");
  return (
    <div className={pageStyles.page}>
      <header className={pageStyles.header}>
        <div>
          <h1>Set up your workspace</h1>
          <p>
            Bring in your ticket history, define departments and set SLA targets.
            {!canEdit && " You can view this setup; only owners and admins can change it."}
          </p>
        </div>
      </header>
      {state.isPending ? (
        <p role="status">Loading…</p>
      ) : state.isError ? (
        <p role="alert">{errorMessage(state.error)}</p>
      ) : (
        <Wizard state={state.data} canEdit={canEdit} />
      )}
    </div>
  );
}

function Wizard({ state, canEdit }: { state: OnboardingState; canEdit: boolean }) {
  const advance = useStateChange();
  const upload = useUpload(state.active_upload_id);
  if (state.current_step === "done") return <SetupComplete state={state} />;

  const current = STEPS.findIndex((s) => s.id === state.current_step);
  const skipped = state.used_starter_template
    ? new Set(["upload", "map", "validate"])
    : new Set<string>();
  const needsUpload = ["map", "validate"].includes(state.current_step);

  let body;
  if (needsUpload && (upload.isPending || !upload.data)) {
    body = <p role="status">Loading your upload…</p>;
  } else if (state.current_step === "upload") {
    body = <UploadStep state={state} canEdit={canEdit} />;
  } else if (state.current_step === "map" && upload.data) {
    body = <MapStep key={upload.data.id} upload={upload.data} canEdit={canEdit} />;
  } else if (state.current_step === "validate" && upload.data) {
    body = <ValidateStep upload={upload.data} canEdit={canEdit} />;
  } else if (state.current_step === "departments") {
    body = <DepartmentsStep state={state} canEdit={canEdit} />;
  } else {
    body = <SlaStep canEdit={canEdit} />;
  }

  return (
    <div className={styles.layout}>
      <Stepper
        label="Setup steps"
        steps={STEPS}
        current={current}
        completed={state.completed_steps}
        onSelect={(index) => {
          const step = STEPS[index]!.id;
          if (step !== state.current_step && !skipped.has(step))
            advance.mutate({ current_step: step });
        }}
      />
      {body}
    </div>
  );
}

function SetupComplete({ state }: { state: OnboardingState }) {
  const advance = useStateChange();
  const { summary } = state;
  return (
    <Card>
      <div className={styles.done}>
        <EmptyState
          icon="✓"
          title="Setup complete"
          description={
            state.used_starter_template
              ? `Your workspace is ready, based on the ${state.starter_template_key?.replace("_", " ")} template.`
              : "Your ticket history is in, and your departments and SLA targets are set."
          }
        />
        <div className={styles.stats}>
          <div className={styles.stat}>
            <span className={styles.statValue}>{summary.tickets_imported.toLocaleString()}</span>
            <span className={styles.small}>Tickets imported</span>
          </div>
          <div className={styles.stat}>
            <span className={styles.statValue}>{summary.departments}</span>
            <span className={styles.small}>Departments</span>
          </div>
          <div className={styles.stat}>
            <span className={styles.statValue}>{summary.sla_policies}</span>
            <span className={styles.small}>SLA policies</span>
          </div>
        </div>
        <div className={styles.chips}>
          <Button disabled aria-describedby="issue-tree-note">
            Build issue tree (coming in Stage B)
          </Button>
          <Button variant="ghost" onClick={() => advance.mutate({ current_step: "departments" })}>
            Review departments
          </Button>
        </div>
        <p id="issue-tree-note" className={styles.muted + " " + styles.small}>
          The issue tree for your help centre is built from this history in the next stage.
        </p>
      </div>
    </Card>
  );
}
