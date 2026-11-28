# Seed data

`make seed` writes `tunewave_tickets.csv` here: about 18,000 fictional Tunewave tickets
generated deterministically by `backend/app/seed/tunewave.py`. The file is git-ignored;
delete it and run `make seed` on a fresh database to regenerate it.
