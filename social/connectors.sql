CREATE TABLE IF NOT EXISTS provider_apps (
 workspace_id bigint REFERENCES workspaces, provider text NOT NULL, client_id text NOT NULL,
 secret bytea NOT NULL, generation int NOT NULL DEFAULT 1, resume_at timestamptz,
 PRIMARY KEY(workspace_id,provider));
CREATE TABLE IF NOT EXISTS oauth_requests (
 digest text PRIMARY KEY, workspace_id bigint NOT NULL, profile_id bigint NOT NULL,
 user_id bigint NOT NULL REFERENCES users, session_digest text NOT NULL,
 provider text NOT NULL, generation int NOT NULL, verifier text, expires_at timestamptz NOT NULL,
 FOREIGN KEY(workspace_id,profile_id) REFERENCES profiles(workspace_id,id));
CREATE INDEX IF NOT EXISTS oauth_expiry ON oauth_requests(expires_at);
CREATE TABLE IF NOT EXISTS connections (
 workspace_id bigint NOT NULL, profile_id bigint NOT NULL, provider text NOT NULL,
 identity text NOT NULL, remote_id text NOT NULL, tokens bytea NOT NULL, expires_at timestamptz,
 healthy boolean NOT NULL DEFAULT true, generation int NOT NULL,
 PRIMARY KEY(workspace_id,profile_id), UNIQUE(workspace_id,provider,remote_id),
 FOREIGN KEY(workspace_id,profile_id) REFERENCES profiles(workspace_id,id));

ALTER TABLE connections ALTER COLUMN expires_at DROP NOT NULL;
ALTER TABLE oauth_requests ADD COLUMN IF NOT EXISTS redeeming boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS llm_keys (
 workspace_id bigint NOT NULL REFERENCES workspaces,
 provider text NOT NULL CHECK(provider='gemini'),
 secret bytea NOT NULL, PRIMARY KEY(workspace_id,provider)
);
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='llm_keys'::regclass AND conname='llm_keys_provider_allowed') THEN
   ALTER TABLE llm_keys DROP CONSTRAINT IF EXISTS llm_keys_provider_check;
   ALTER TABLE llm_keys ADD CONSTRAINT llm_keys_provider_allowed CHECK(provider IN ('gemini','openrouter'));
 END IF;
END $$;
