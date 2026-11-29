# 0011 — Deterministic chat with an optional LLM

**Status:** Accepted for M7

One tenant-scoped conversation service owns the state machine. A customer action and
its bot reply commit in one transaction under a session row lock. Quick replies carry
the displayed revision, so a duplicate action cannot advance a second step. The
session, messages and draft survive reloads. Confirmation calls the ticket service
while holding the same lock and returns the existing ticket on retry.

The help-centre index suggests published issues. Only reviewed steps from the selected
issue are offered, up to three. The optional LLM receives redacted, quoted data and can
summarize customer messages or select an exact passage from a retrieved article. The
backend verifies the passage against that article, adds its citation, filters attempts
to override instructions, and falls back after two seconds. The deterministic
conversation owns every button and the draft.

Anonymous chat uses a high-entropy resume credential stored as a digest on the server.
The portal claims a draft after customer authentication or scoped email verification.
The widget has a tenant-specific frame-ancestors policy. Tenant-signed identity
assertions are separate from portal authentication. Verified widget chats issue a new
resume credential bound to the embedding origin.

The M7 draft runs the shared ZeroShot classifier in the API process using the existing
multilingual embedder. It can use department descriptions and published issue titles
as soon as a tenant onboards. Training, calibration against tenant history, the model
registry and the standalone inference service belong to M9.
