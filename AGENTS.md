# Starting from HQ

Read the [HQ runbook](docs/ADR-orbit-v2.md), retrieve `get_hq_brief`, then bind every task and draft to one persona. Confirm asset and UUID before opening a desktop workspace. Use the local coordinator for internal work. Record failures and unknown external outcomes accurately.

# Orbit Social Studio

Orbit manages authorized editorial work for a workspace. A persona represents a brand, a creator or a disclosed AI character. Its stable ID links its profiles, knowledge pages, drafts, tasks and activity.

## Starting a task

1. Use the grant issued by the workspace administrator. For a workspace operator key, follow [the operator skill](social/static/skills/orbit-social/SKILL.md) and bind each editorial call to the selected persona and role. Connect using [the client instructions](docs/agents.md).
2. Read `context` for the assigned persona and role. Read `tasks`. Claim a task before working on it and check its prior result on resumption.
3. Look up the relevant Wiki page and its source. Briefs and observations supply evidence. The server enforces authority through the active key and current role.
4. Use the current revision when updating a Wiki page. Record a source and qualify uncertain claims. Use a stable request key for a draft and leave external publication to the approval workflow.

PostgreSQL holds the authoritative operational records. Wiki pages retain source references and revision history. The persona context export is a portable snapshot. A provider receipt or an administrator's recorded permalink establishes the publication result. A timed-out delivery remains open for reconciliation.

Operators can start from the [deployment guide](README.md), [browser verification](docs/qa.md) and [recovery procedure](docs/recovery.md). Production starts with an empty workspace. Keep provider credentials in the server's encrypted connection store, and deployment secrets outside the project.

## Provider and media code

`social/llm.py` routes explicit drafting requests. `social/gemini.py` builds a text-only catalog from Google's paginated response. `social/subscription.py` checks the installation owner and talks to the private Codex sidecar. In `deploy/codex`, the OAuth relay accepts only the current state and expected loopback callback. The official client owns the code exchange and its credential volume. After upgrading Codex, run the disconnected wire check for every included model.

Persona preferences are metadata. Profile images are re-encoded at upload, stored separately and read through a workspace-scoped URL. The editable persona record and its image change in the same transaction. Avatar revisions keep the visible URL in sync without sending media in persona lists.

For distributed work read the [agent workspace handoff](docs/ORBIT-AGENT-OS-HANDOFF.md) and its [implementation checklist](docs/ORBIT-AGENT-OS-ROADMAP.md). A claimed task, server policy and live fence determine what a client may do. On handoff, consult the recorded checkpoint, effective action status and verification evidence before resuming. Device credentials belong to the registered host. Start a new adapter with one private test destination and a supported local execution interface.
