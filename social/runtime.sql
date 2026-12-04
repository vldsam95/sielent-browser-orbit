CREATE TABLE IF NOT EXISTS browser_hosts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL REFERENCES workspaces,
    name text NOT NULL,
    host_type text NOT NULL CHECK (host_type IN ('windows','linux','macos','container')),
    capacity smallint NOT NULL CHECK (capacity BETWEEN 1 AND 16),
    allowed_capabilities text[] NOT NULL,
    reported_capabilities text[] NOT NULL DEFAULT '{}',
    credential_digest bytea NOT NULL UNIQUE,
    credential_version bigint NOT NULL DEFAULT 1,
    revoked_at timestamptz,
    paused boolean NOT NULL DEFAULT false,
    epoch bigint NOT NULL DEFAULT 0,
    instance_id uuid,
    heartbeat_sequence bigint NOT NULL DEFAULT 0,
    last_heartbeat timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS browser_hosts_named ON browser_hosts(workspace_id, lower(name));

CREATE TABLE IF NOT EXISTS browser_identities (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL,
    persona_id bigint NOT NULL,
    host_id bigint NOT NULL,
    name text NOT NULL,
    local_ref uuid NOT NULL UNIQUE,
    generation bigint NOT NULL DEFAULT 0,
    engine text NOT NULL DEFAULT 'unknown', engine_version text NOT NULL DEFAULT '',
    auth_state text NOT NULL DEFAULT 'unknown', health text NOT NULL DEFAULT 'unknown',
    report_generation bigint, reported_at timestamptz, last_activity_at timestamptz,
    UNIQUE (workspace_id,persona_id,id),
    UNIQUE (workspace_id,host_id,id),
    FOREIGN KEY (workspace_id,persona_id) REFERENCES personas(workspace_id,id),
    FOREIGN KEY (workspace_id,host_id) REFERENCES browser_hosts(workspace_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS browser_identity_name ON browser_identities(workspace_id,persona_id,lower(name));
CREATE INDEX IF NOT EXISTS browser_identity_host ON browser_identities(workspace_id,host_id,id);

CREATE TABLE IF NOT EXISTS browser_profile_bindings (
    workspace_id bigint NOT NULL, persona_id bigint NOT NULL,
    identity_id bigint NOT NULL, profile_id bigint NOT NULL,
    PRIMARY KEY (workspace_id,profile_id),
    FOREIGN KEY (workspace_id,persona_id,identity_id) REFERENCES browser_identities(workspace_id,persona_id,id),
    FOREIGN KEY (workspace_id,persona_id,profile_id) REFERENCES profiles(workspace_id,persona_id,id)
);
CREATE INDEX IF NOT EXISTS browser_bindings_identity ON browser_profile_bindings(identity_id,profile_id);

CREATE TABLE IF NOT EXISTS browser_leases (
    id uuid PRIMARY KEY, workspace_id bigint NOT NULL, host_id bigint NOT NULL, identity_id bigint NOT NULL,
    generation bigint NOT NULL, epoch bigint NOT NULL, capability text NOT NULL, request_key uuid NOT NULL,
    state text NOT NULL CHECK (state IN ('active','stopping','quarantined','released')),
    acquired_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
    stopped_at timestamptz,
    UNIQUE (host_id, request_key), UNIQUE (identity_id,generation),
    FOREIGN KEY (workspace_id,host_id,identity_id) REFERENCES browser_identities(workspace_id,host_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS browser_leases_exclusive ON browser_leases(identity_id) WHERE state <> 'released';
CREATE INDEX IF NOT EXISTS browser_leases_occupied ON browser_leases(host_id,identity_id) WHERE state <> 'released';
CREATE INDEX IF NOT EXISTS browser_lease_expiry ON browser_leases(expires_at) WHERE state IN ('active','stopping');

CREATE TABLE IF NOT EXISTS browser_runtime_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL, host_id bigint NOT NULL, identity_id bigint,
    kind text NOT NULL, generation bigint, actor text NOT NULL, occurred_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (workspace_id,host_id) REFERENCES browser_hosts(workspace_id,id),
    FOREIGN KEY (workspace_id,host_id,identity_id) REFERENCES browser_identities(workspace_id,host_id,id)
);
CREATE INDEX IF NOT EXISTS browser_runtime_timeline ON browser_runtime_events(workspace_id,id DESC);

CREATE INDEX IF NOT EXISTS browser_hosts_expiry ON browser_hosts(last_heartbeat) WHERE instance_id IS NOT NULL;
