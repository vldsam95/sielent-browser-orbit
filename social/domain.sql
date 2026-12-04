CREATE TABLE IF NOT EXISTS personas (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id bigint NOT NULL REFERENCES workspaces(id),
 name text NOT NULL, kind text NOT NULL CHECK(kind IN ('brand','ai','creator')),
 niche text NOT NULL DEFAULT '', brief text NOT NULL DEFAULT '',
 revision integer NOT NULL DEFAULT 1,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS personas_name ON personas(workspace_id,lower(name));
CREATE TABLE IF NOT EXISTS profiles (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 platform text NOT NULL, handle text NOT NULL, url text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id), UNIQUE(workspace_id,persona_id,id),
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS profiles_identity ON profiles(workspace_id,platform,lower(handle));
CREATE INDEX IF NOT EXISTS profiles_parent ON profiles(workspace_id,persona_id,id DESC);
CREATE TABLE IF NOT EXISTS drafts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, profile_id bigint NOT NULL,
 title text NOT NULL, body text NOT NULL, revision integer NOT NULL DEFAULT 1,
 status text NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','scheduled','publishing','manual','uncertain','published','failed','cancelled')),
 scheduled_at timestamptz, next_attempt timestamptz, started_at timestamptz, dispatch_id uuid,
 attempts integer NOT NULL DEFAULT 0, approved_by bigint, published_at timestamptz,
 url text NOT NULL DEFAULT '', detail text NOT NULL DEFAULT '', follow_up boolean NOT NULL DEFAULT false,
 request_key text, requested_by text NOT NULL, request_hash text,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY (workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id),
 UNIQUE(workspace_id,id), UNIQUE(workspace_id,persona_id,id),
 UNIQUE(workspace_id,requested_by,request_key)
);
CREATE INDEX IF NOT EXISTS drafts_due ON drafts(next_attempt,id) WHERE status='scheduled';
CREATE INDEX IF NOT EXISTS drafts_workspace_status ON drafts(workspace_id,status,id DESC);
CREATE INDEX IF NOT EXISTS drafts_by_persona ON drafts(workspace_id,persona_id,id DESC);
CREATE TABLE IF NOT EXISTS tasks (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 kind text NOT NULL CHECK(kind IN ('content','monitor','reply')), title text NOT NULL, brief text NOT NULL DEFAULT '',
 status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','claimed','done')),
 owner text, lease_until timestamptz, result text NOT NULL DEFAULT '', draft_id bigint,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id),
 FOREIGN KEY(workspace_id,persona_id,draft_id) REFERENCES drafts(workspace_id,persona_id,id),
 UNIQUE(workspace_id,draft_id,kind)
);
CREATE INDEX IF NOT EXISTS tasks_inbox ON tasks(workspace_id,persona_id,kind,id DESC);
CREATE TABLE IF NOT EXISTS wiki_revisions (
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, slug text NOT NULL,
 revision integer NOT NULL, title text NOT NULL, body text NOT NULL, source text NOT NULL,
 author text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id),
 PRIMARY KEY(workspace_id,persona_id,slug,revision)
);
CREATE TABLE IF NOT EXISTS events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 kind text NOT NULL, detail text NOT NULL, entity_id bigint NOT NULL, author text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id)
);
CREATE INDEX IF NOT EXISTS events_by_workspace ON events(workspace_id,id DESC);
CREATE INDEX IF NOT EXISTS events_by_persona ON events(workspace_id,persona_id,id DESC);
CREATE TABLE IF NOT EXISTS worker_health (
 name text PRIMARY KEY, last_tick timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS drafts_calendar ON drafts(workspace_id,scheduled_at,id)
 WHERE status IN ('scheduled','publishing','manual','uncertain');
CREATE INDEX IF NOT EXISTS drafts_stale_dispatch ON drafts(started_at) WHERE status='publishing';
CREATE INDEX IF NOT EXISTS events_metric_interval ON events(workspace_id,created_at);
CREATE TABLE IF NOT EXISTS profile_insights (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, profile_id bigint NOT NULL,
 period_start date NOT NULL, period_end date NOT NULL CHECK(period_end >= period_start),
 followers bigint CHECK(followers>=0), views bigint CHECK(views>=0), engagements bigint CHECK(engagements>=0),
 source_url text NOT NULL, revision integer NOT NULL CHECK(revision>0), author text NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT now(), CHECK(num_nonnulls(followers,views,engagements)>0),
 FOREIGN KEY(workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id),
 UNIQUE(workspace_id,profile_id,period_end,period_start,revision)
);
CREATE TABLE IF NOT EXISTS task_schedules (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
 kind text NOT NULL CHECK(kind IN ('content','monitor','reply')), title text NOT NULL, brief text NOT NULL,
 frequency text NOT NULL CHECK(frequency IN ('daily','weekly')), timezone text NOT NULL, anchor timestamptz NOT NULL,
 next_run_at timestamptz NOT NULL, active boolean NOT NULL DEFAULT true, fingerprint text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id),
 UNIQUE(workspace_id,persona_id,id), UNIQUE(workspace_id,fingerprint)
);
CREATE INDEX IF NOT EXISTS due_internal_tasks ON task_schedules(next_run_at,id) WHERE active;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS schedule_id bigint;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS scheduled_for timestamptz;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='tasks_schedule_origin' AND conrelid='tasks'::regclass) THEN
   ALTER TABLE tasks ADD CONSTRAINT tasks_schedule_origin FOREIGN KEY(workspace_id,persona_id,schedule_id)
     REFERENCES task_schedules(workspace_id,persona_id,id);
 END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS task_schedule_occurrences ON tasks(schedule_id,scheduled_for) WHERE schedule_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS profile_relationships (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,workspace_id bigint NOT NULL,
 source_profile_id bigint NOT NULL,target_profile_id bigint NOT NULL CHECK(target_profile_id>source_profile_id),
 kind text NOT NULL CHECK(kind IN ('shared_owner','editorial')),note text NOT NULL DEFAULT '',
 revision integer NOT NULL DEFAULT 1,updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,source_profile_id) REFERENCES profiles(workspace_id,id),
 FOREIGN KEY(workspace_id,target_profile_id) REFERENCES profiles(workspace_id,id),
 UNIQUE(workspace_id,source_profile_id,target_profile_id,kind)
);

-- Keep media out of persona lists and context exports. This flag gives clients a
-- cheap versioned URL while the encoded image remains in its own scoped table.
ALTER TABLE personas ADD COLUMN IF NOT EXISTS avatar_revision integer;
ALTER TABLE personas ADD COLUMN IF NOT EXISTS llm_provider text
    CHECK(llm_provider IN ('openrouter','gemini','codex'));
ALTER TABLE personas ADD COLUMN IF NOT EXISTS llm_model text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS persona_avatars (
 workspace_id bigint NOT NULL, persona_id bigint NOT NULL, image bytea NOT NULL,
 PRIMARY KEY(workspace_id,persona_id),
 FOREIGN KEY(workspace_id,persona_id) REFERENCES personas(workspace_id,id) ON DELETE CASCADE
);
