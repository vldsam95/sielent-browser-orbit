-- Additive schema. A grant belongs to one persona and the enrolling human.
CREATE TABLE IF NOT EXISTS hub_grants (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, issued_by bigint NOT NULL REFERENCES users,
 code_hash text UNIQUE, redeem_until timestamptz NOT NULL, session_hash text UNIQUE,
 expires_at timestamptz, revoked_at timestamptz,
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id)
);
CREATE INDEX IF NOT EXISTS hub_grant_scope ON hub_grants(workspace_id,persona_id);
CREATE TABLE IF NOT EXISTS global_wiki_revisions (
 workspace_id bigint NOT NULL REFERENCES workspaces, slug text NOT NULL, revision integer NOT NULL,
 title text NOT NULL, body text NOT NULL, source text NOT NULL, author text NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(workspace_id,slug,revision)
);
CREATE TABLE IF NOT EXISTS inbox_scan_runs (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 profile_id bigint NOT NULL, coverage text NOT NULL CHECK(coverage IN ('complete','partial','blocked')),
 author text NOT NULL, checked_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id)
);
CREATE INDEX IF NOT EXISTS inbox_latest_scan ON inbox_scan_runs(workspace_id,persona_id,profile_id,id DESC);
CREATE TABLE IF NOT EXISTS audience_items (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 profile_id bigint NOT NULL, source_ref text NOT NULL, url text NOT NULL, excerpt text NOT NULL,
 author text NOT NULL, observed_at timestamptz NOT NULL DEFAULT now(), resolved_at timestamptz,
 UNIQUE(workspace_id,profile_id,source_ref),
 FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id)
);
CREATE INDEX IF NOT EXISTS audience_pending ON audience_items(workspace_id,persona_id,id) WHERE resolved_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS hub_sielent_primary ON browser_identities(workspace_id,persona_id) WHERE engine='sielent';
CREATE TABLE IF NOT EXISTS hub_local_hosts (
 workspace_id bigint PRIMARY KEY REFERENCES workspaces, host_id bigint NOT NULL,
 FOREIGN KEY(workspace_id,host_id) REFERENCES browser_hosts(workspace_id,id)
);

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS profile_id bigint;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS due_at timestamptz;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS priority smallint NOT NULL DEFAULT 1 CHECK(priority BETWEEN 0 AND 3);
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS blocked_reason text NOT NULL DEFAULT '';
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='hub_task_asset' AND conrelid='tasks'::regclass) THEN
  ALTER TABLE tasks ADD CONSTRAINT hub_task_asset FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id);
 END IF;
END $$;
CREATE INDEX IF NOT EXISTS hub_due_tasks ON tasks(workspace_id,persona_id,priority DESC,due_at,id) WHERE status<>'done';
CREATE TABLE IF NOT EXISTS hub_draft_reviews (
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, draft_id bigint NOT NULL, revision integer NOT NULL,
 profile_id bigint NOT NULL, content_hash text NOT NULL, reviewed_by bigint NOT NULL REFERENCES users,
 reviewed_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL DEFAULT now()+interval '7 days',
 PRIMARY KEY(workspace_id,draft_id,revision),
 FOREIGN KEY(workspace_id,persona_id,draft_id) REFERENCES drafts(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id)
);

ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS hub_paused boolean NOT NULL DEFAULT false;
ALTER TABLE personas ADD COLUMN IF NOT EXISTS hub_paused boolean NOT NULL DEFAULT false;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS hub_paused boolean NOT NULL DEFAULT false;

DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='agent_keys'::regclass AND conname='hub_agent_role') THEN
  ALTER TABLE agent_keys DROP CONSTRAINT agent_keys_grant_check;
  ALTER TABLE agent_keys ADD CONSTRAINT agent_keys_grant_check CHECK (
   (role IN ('workspace_admin','hq_coordinator') AND persona_id IS NULL) OR
   (role IN ('content','reply','monitor') AND persona_id IS NOT NULL));
  ALTER TABLE agent_keys ADD CONSTRAINT hub_agent_role CHECK(role<>'hq_coordinator' OR persona_id IS NULL);
 END IF;
END $$;
