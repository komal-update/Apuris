# Seed data

`make seed` writes `tunewave_tickets.csv` here: about 18,000 fictional Tunewave tickets
generated deterministically by `backend/app/seed/tunewave.py`. The file is git-ignored;
delete it and run `make seed` on a fresh database to regenerate it.

The Stage C seed also writes `tunewave_chat_routing_eval.csv` after creating the
fictional assistant journeys. It contains only chat-created tickets whose department
was confirmed in the seed workflow and can be passed to `ml/eval_routing.py` for the
guided-flow ablation. This export is git-ignored as generated demo data.
