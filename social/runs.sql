CREATE UNIQUE INDEX IF NOT EXISTS tasks_scoped_id ON tasks(workspace_id,persona_id,id);
CREATE TABLE IF NOT EXISTS agent_checkpoints (
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, task_id bigint NOT NULL,
 revision bigint NOT NULL CHECK(revision > 0), summary text NOT NULL, next_step text NOT NULL,
 author text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (workspace_id,persona_id,task_id,revision),
 FOREIGN KEY(workspace_id,persona_id,task_id) REFERENCES tasks(workspace_id,persona_id,id)
);
CREATE TABLE IF NOT EXISTS agent_runs (
 id uuid PRIMARY KEY, workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 action_id bigint NOT NULL, host_id bigint NOT NULL, identity_id bigint NOT NULL,
 generation bigint NOT NULL CHECK(generation > 0), claim_key uuid NOT NULL,
 harness text NOT NULL, capability text NOT NULL,
 status text NOT NULL CHECK(status IN ('active','completed','interrupted','cancelled')),
 created_at timestamptz NOT NULL DEFAULT now(), ended_at timestamptz,
 CHECK((status='active')=(ended_at IS NULL)),
 FOREIGN KEY(workspace_id,persona_id,action_id) REFERENCES action_executions(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,host_id) REFERENCES browser_hosts(workspace_id,id),
 UNIQUE(host_id,claim_key)
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_runs_action_active ON agent_runs(action_id) WHERE status='active';
CREATE UNIQUE INDEX IF NOT EXISTS agent_runs_identity_active ON agent_runs(identity_id) WHERE status='active';
CREATE INDEX IF NOT EXISTS agent_runs_recovery ON agent_runs(created_at,id) WHERE status='active';
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='agent_runs_browser_fence' AND conrelid='agent_runs'::regclass) THEN
   ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_browser_fence FOREIGN KEY(identity_id,generation)
     REFERENCES browser_leases(identity_id,generation);
   ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_browser_scope FOREIGN KEY(workspace_id,persona_id,identity_id)
     REFERENCES browser_identities(workspace_id,persona_id,id);
   ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_host_scope FOREIGN KEY(workspace_id,host_id,identity_id)
     REFERENCES browser_identities(workspace_id,host_id,id);
 END IF;
END $$;
CREATE TABLE IF NOT EXISTS action_artifacts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 action_id bigint NOT NULL, object_key uuid NOT NULL UNIQUE, sha256 text NOT NULL, byte_size integer NOT NULL CHECK(byte_size>0),
 media_type text NOT NULL CHECK(media_type='image/png'), created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL, purged_at timestamptz,
 FOREIGN KEY(workspace_id,persona_id,action_id) REFERENCES action_executions(workspace_id,persona_id,id)
);
CREATE INDEX IF NOT EXISTS action_artifacts_expiration ON action_artifacts(expires_at) WHERE purged_at IS NULL;

-- A signal has exactly one trusted producer (publication), and one possible consumer (a read).
CREATE TABLE IF NOT EXISTS publication_signals (
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, draft_id bigint NOT NULL,
 correlation_id uuid PRIMARY KEY, source_event_id bigint NOT NULL UNIQUE REFERENCES events(id),
 action_id bigint, status text NOT NULL CHECK(status IN ('pending','consumed','skipped')),
 created_at timestamptz NOT NULL DEFAULT now(), processed_at timestamptz,
 UNIQUE(workspace_id,draft_id),
 FOREIGN KEY(workspace_id,persona_id,draft_id) REFERENCES drafts(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,persona_id,action_id) REFERENCES action_executions(workspace_id,persona_id,id)
);
CREATE INDEX IF NOT EXISTS publication_signals_pending ON publication_signals(source_event_id) WHERE status='pending';
CREATE INDEX IF NOT EXISTS action_provider_work ON action_executions(id) WHERE action_type='post.verify' AND status='queued';
CREATE INDEX IF NOT EXISTS action_provider_recovery ON action_executions(updated_at) WHERE runtime_id=0 AND status IN ('observed','attempted');
CREATE TABLE IF NOT EXISTS action_review_tasks (
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, action_id bigint PRIMARY KEY, task_id bigint NOT NULL UNIQUE,
 FOREIGN KEY(workspace_id,persona_id,action_id) REFERENCES action_executions(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,persona_id,task_id) REFERENCES tasks(workspace_id,persona_id,id)
);

-- Append-only sourced history even if a future worker accidentally issues an UPDATE.
-- A PostgreSQL owner with DDL privileges remains part of the trusted operating boundary.
DO $$
DECLARE rel text;
BEGIN
 FOREACH rel IN ARRAY ARRAY['agent_checkpoints','browser_runtime_events'] LOOP
   IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=rel::regclass AND tgname='immutable_action_record') THEN
     EXECUTE format('CREATE TRIGGER immutable_action_record BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_action_record()',rel);
   END IF;
 END LOOP;
END $$;
