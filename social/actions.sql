-- Curated executable definitions and scoped, reviewable proposals. A proposal never supplies code.
CREATE TABLE IF NOT EXISTS action_definitions (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL REFERENCES workspaces(id),
 action_type text NOT NULL, version integer NOT NULL CHECK(version>0), spec jsonb NOT NULL,
 lifecycle text NOT NULL CHECK(lifecycle IN ('validated','tested','enabled','disabled')),
 provenance text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,action_type,version)
);
CREATE TABLE IF NOT EXISTS action_proposals (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL,persona_id bigint NOT NULL,
 spec jsonb NOT NULL, digest text NOT NULL,author text NOT NULL,
 lifecycle text NOT NULL DEFAULT 'proposed' CHECK(lifecycle IN ('proposed','validated','tested','enabled','rejected')),
 reviewer text, review_note text, created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id),
 UNIQUE(workspace_id,persona_id,author,digest)
);
CREATE TABLE IF NOT EXISTS action_policies (
 workspace_id bigint NOT NULL,persona_id bigint NOT NULL,profile_id bigint NOT NULL,action_type text NOT NULL,version int NOT NULL,
 enabled boolean NOT NULL,allowed_roles text[] NOT NULL, approved_by text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(workspace_id,profile_id,action_type,version),
 FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,action_type,version) REFERENCES action_definitions(workspace_id,action_type,version)
);
CREATE TABLE IF NOT EXISTS action_executions (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL,persona_id bigint NOT NULL,profile_id bigint NOT NULL,
 action_type text NOT NULL,version integer NOT NULL,strategy text NOT NULL,parameters jsonb NOT NULL,
 status text NOT NULL CHECK(status IN ('requested','queued','leased','running','attempted','observed','verified','failed','uncertain','cancelled','invalidated')),
 requested_by text NOT NULL, requested_role text NOT NULL, request_key text NOT NULL, digest text NOT NULL,
 runtime_id bigint,run_id uuid,lease_id bigint,draft_id bigint,first_attempt_at timestamptz,verified_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id), UNIQUE(workspace_id,persona_id,id), UNIQUE(workspace_id,persona_id,requested_by,request_key),
 FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,action_type,version) REFERENCES action_definitions(workspace_id,action_type,version),
 FOREIGN KEY(workspace_id,persona_id,draft_id) REFERENCES drafts(workspace_id,persona_id,id)
);
CREATE INDEX IF NOT EXISTS action_work_queue ON action_executions(workspace_id,persona_id,strategy,id) WHERE status='queued';
CREATE INDEX IF NOT EXISTS action_profile_history ON action_executions(workspace_id,profile_id,id DESC);
CREATE TABLE IF NOT EXISTS action_transitions (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, execution_id bigint NOT NULL REFERENCES action_executions(id),
 previous text, status text NOT NULL, actor text NOT NULL, detail text NOT NULL, runtime_id bigint,run_id uuid,lease_id bigint,
 at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS action_transitions_history ON action_transitions(execution_id,id);
CREATE TABLE IF NOT EXISTS action_evidence (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,execution_id bigint NOT NULL REFERENCES action_executions(id),
 kind text NOT NULL, detail text NOT NULL,source_url text,reference text, actor text NOT NULL,digest text NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT now(), UNIQUE(execution_id,actor,digest), UNIQUE(execution_id,id)
);
CREATE TABLE IF NOT EXISTS action_verifications (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,execution_id bigint NOT NULL REFERENCES action_executions(id),
 outcome text NOT NULL CHECK(outcome IN ('verified','failed','uncertain')),verifier text NOT NULL,expected jsonb NOT NULL,
 observed jsonb NOT NULL,detail text NOT NULL,at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS action_verify_history ON action_verifications(execution_id,id);
CREATE TABLE IF NOT EXISTS action_corrections (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,execution_id bigint NOT NULL REFERENCES action_executions(id),
 evidence_id bigint NOT NULL,reason text NOT NULL,actor text NOT NULL,prior_status text NOT NULL,
 at timestamptz NOT NULL DEFAULT now(), FOREIGN KEY(execution_id,evidence_id) REFERENCES action_evidence(execution_id,id),
 UNIQUE(execution_id,evidence_id)
);
CREATE OR REPLACE FUNCTION immutable_action_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Action journal entries are append-only';
END;
$$;
DO $$
DECLARE rel text;
BEGIN
 FOREACH rel IN ARRAY ARRAY['action_transitions','action_evidence','action_verifications','action_corrections'] LOOP
   IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=rel::regclass AND tgname='immutable_action_record') THEN
     EXECUTE format('CREATE TRIGGER immutable_action_record BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_action_record()',rel);
   END IF;
 END LOOP;
END $$;

ALTER TABLE action_executions ADD COLUMN IF NOT EXISTS task_id bigint;
CREATE UNIQUE INDEX IF NOT EXISTS tasks_scoped_id ON tasks(workspace_id,persona_id,id);
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='action_executions'::regclass AND conname='action_source_task') THEN
   ALTER TABLE action_executions ADD CONSTRAINT action_source_task FOREIGN KEY(workspace_id,persona_id,task_id)
   REFERENCES tasks(workspace_id,persona_id,id);
 END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS task_action_request_key ON action_executions(task_id,request_key) WHERE task_id IS NOT NULL;

-- Queue discovery skips disabled grants; dispatch rechecks under row locks.
CREATE OR REPLACE VIEW eligible_action_queue AS
 SELECT x.* FROM action_executions x JOIN action_policies p USING(workspace_id,persona_id,profile_id,action_type,version)
 JOIN action_definitions d USING(workspace_id,action_type,version)
 WHERE x.status='queued' AND p.enabled AND d.lifecycle='enabled' AND (
   (x.requested_role IN ('admin','editor') AND EXISTS(SELECT 1 FROM users u WHERE u.workspace_id=x.workspace_id
    AND 'user:'||u.id::text=x.requested_by AND u.active AND u.role=x.requested_role)) OR
   ((x.requested_role=ANY(p.allowed_roles) OR x.requested_role='admin') AND (
    (x.requested_by='scheduler' AND x.requested_role='monitor' AND x.action_type='post.verify') OR
    EXISTS(SELECT 1 FROM agent_keys k JOIN users u ON u.workspace_id=k.workspace_id AND u.id=k.issued_by
       WHERE k.workspace_id=x.workspace_id AND 'agent:'||k.id::text=x.requested_by
         AND ((k.persona_id=x.persona_id AND k.role=x.requested_role) OR (k.role='workspace_admin' AND u.role='admin')) AND k.revoked_at IS NULL AND u.active))));

-- Policy lifecycle may change; a definition version's executable contract remains immutable.
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='action_definitions'::regclass AND tgname='immutable_action_contract') THEN
   CREATE TRIGGER immutable_action_contract BEFORE UPDATE OF workspace_id,action_type,version,spec,provenance ON action_definitions
     FOR EACH ROW EXECUTE FUNCTION immutable_action_record();
 END IF;
END $$;

-- This observer references a recorded publication; it is never an execution queue.
CREATE TABLE IF NOT EXISTS action_publications (
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL,profile_id bigint NOT NULL,draft_id bigint NOT NULL,
 action_id bigint NOT NULL UNIQUE,source_event_id bigint NOT NULL UNIQUE REFERENCES events(id),
 source_kind text NOT NULL CHECK(source_kind IN ('provider_receipt','manual_attestation')),
 snapshot jsonb NOT NULL,recorded_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(workspace_id,draft_id),
 FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,persona_id,draft_id) REFERENCES drafts(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,persona_id,action_id) REFERENCES action_executions(workspace_id,persona_id,id)
);
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='action_publications'::regclass AND tgname='immutable_action_record') THEN
   CREATE TRIGGER immutable_action_record BEFORE UPDATE OR DELETE ON action_publications
     FOR EACH ROW EXECUTE FUNCTION immutable_action_record();
 END IF;
END $$;
CREATE INDEX IF NOT EXISTS action_metrics_type ON action_executions(workspace_id,action_type,profile_id);
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='action_executions'::regclass AND tgname='immutable_action_input') THEN
   CREATE TRIGGER immutable_action_input BEFORE UPDATE OF workspace_id,persona_id,profile_id,action_type,version,
     strategy,parameters,requested_by,requested_role,request_key,digest,task_id ON action_executions
     FOR EACH ROW EXECUTE FUNCTION immutable_action_record();
 END IF;
END $$;
