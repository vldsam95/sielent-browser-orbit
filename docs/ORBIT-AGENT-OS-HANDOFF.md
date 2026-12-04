# ORBIT agent workspace handoff

PostgreSQL holds authoritative task, persona, lease, and grant state. The SIELENT binding links a stable ORBIT persona to a local isolated browser profile. Each deployment has its own database and agent credentials.

1. Read the persona, role, and current task using the scoped grant. Verify the assigned account before opening the browser.
2. Claim the assignment and read the latest Wiki revision or handoff. Resume from the last verified checkpoint.
3. Store drafts, observations, or outputs in ORBIT. Keep publication behind the approval path. Record the provider receipt or permalink when it exists.
4. Distinguish an approved plan, an attempt, a verified result, and an unknown outcome. Reconcile a timed-out action against the provider before retrying.
5. Preserve a concise handoff and release the claim at the end.

The generic distributed runtime remains in the application for development. HQ mode disables legacy remote runtime execution and provider callback routes. SIELENT can open a bound local profile without enabling those routes. [Setup](ADR-orbit-v2.md) · [Credential setup](agents.md)
