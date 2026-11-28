# ml/

Placeholder for Relay's machine-learning work (Stage C onward): the department
classifier, SLA-breach prediction and issue-tree clustering.

Nothing in Stage A depends on this folder. Training data will come from the
`historical_ticket` table populated by the onboarding import pipeline; department
descriptions (`department.description`) are required precisely so a zero-shot
classifier can use them.
