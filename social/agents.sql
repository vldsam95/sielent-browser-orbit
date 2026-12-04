CREATE TABLE IF NOT EXISTS agent_keys (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL,
    persona_id bigint NOT NULL,
    name text NOT NULL,
    role text NOT NULL CHECK(role IN ('content', 'monitor', 'reply')),
    digest bytea NOT NULL UNIQUE,
    issued_by bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz,
    FOREIGN KEY(workspace_id, persona_id) REFERENCES personas(workspace_id, id)
);
CREATE INDEX IF NOT EXISTS agent_keys_workspace ON agent_keys(workspace_id,id DESC);
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS observation_url text;
CREATE UNIQUE INDEX IF NOT EXISTS tasks_observation ON tasks(workspace_id,persona_id,observation_url)
    WHERE observation_url IS NOT NULL;

-- Existing role grants keep their mandatory persona. Workspace operators are
-- a distinct grant and are re-authorized against their issuing administrator.
ALTER TABLE agent_keys ALTER COLUMN persona_id DROP NOT NULL;
ALTER TABLE agent_keys DROP CONSTRAINT IF EXISTS agent_keys_role_check;
DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='agent_keys'::regclass
                AND conname='agent_keys_grant_check') THEN
   ALTER TABLE agent_keys ADD CONSTRAINT agent_keys_grant_check CHECK (
     (role='workspace_admin' AND persona_id IS NULL) OR
     (role IN ('content','reply','monitor') AND persona_id IS NOT NULL));
   ALTER TABLE agent_keys ADD FOREIGN KEY (workspace_id) REFERENCES workspaces(id);
 END IF;
END $$;
ALTER TABLE events ALTER COLUMN persona_id DROP NOT NULL;
