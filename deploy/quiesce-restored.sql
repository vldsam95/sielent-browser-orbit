-- Supply this file to psql -X on an isolated restored database, before starting web or workers.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '10s';
DO $guard$
BEGIN
  IF current_database() !~ '^socialos_restore_[a-z0-9_]{1,40}$' THEN
    RAISE EXCEPTION 'A new socialos_restore_NAME staging database is required';
  END IF;
END
$guard$;
SELECT pg_advisory_xact_lock(871066567);

DELETE FROM sessions;
DELETE FROM oauth_requests;
DELETE FROM worker_health;
UPDATE agent_keys SET revoked_at=now() WHERE revoked_at IS NULL;
UPDATE connections SET healthy=false WHERE healthy;
UPDATE task_schedules SET active=false WHERE active;
UPDATE action_policies SET enabled=false,updated_at=now() WHERE enabled;

WITH stopped AS (
    UPDATE browser_hosts SET revoked_at=coalesce(revoked_at,now()),paused=true,
        credential_version=credential_version+1, epoch=epoch+1, heartbeat_sequence=0,
        instance_id=NULL,last_heartbeat=NULL,reported_capabilities='{}'
    WHERE revoked_at IS NULL OR NOT paused OR instance_id IS NOT NULL OR last_heartbeat IS NOT NULL
       OR cardinality(reported_capabilities)>0
    RETURNING id,workspace_id
)
INSERT INTO browser_runtime_events(workspace_id,host_id,kind,actor)
SELECT workspace_id,id,'host.restore_hold','restore' FROM stopped;

WITH fenced AS (
    UPDATE browser_leases SET state='quarantined' WHERE state IN ('active','stopping')
    RETURNING workspace_id,host_id,identity_id,generation
)
INSERT INTO browser_runtime_events(workspace_id,host_id,identity_id,generation,kind,actor)
SELECT workspace_id,host_id,identity_id,generation,'lease.quarantined','restore' FROM fenced;

UPDATE browser_identities SET auth_state='unknown',health='unknown',report_generation=NULL,reported_at=NULL
WHERE auth_state<>'unknown' OR health<>'unknown' OR report_generation IS NOT NULL OR reported_at IS NOT NULL;

WITH held AS (
    UPDATE drafts SET status='uncertain',updated_at=now(),next_attempt=NULL,
        detail='Reconcile provider history after the restored snapshot before dispatch'
    WHERE status IN ('scheduled','publishing','manual')
    RETURNING id,workspace_id,persona_id
)
INSERT INTO events(workspace_id,persona_id,kind,entity_id,detail,author)
SELECT workspace_id,persona_id,'draft.restore_hold',id,'External publication requires reconciliation','restore'
FROM held;

-- A snapshot may predate a completed dispatch. Re-enabling policies must never replay its queue.
-- An observed post.publish source record is a historical receipt with no executable adapter.
WITH previous AS MATERIALIZED (
    SELECT id,status FROM action_executions
    WHERE status IN ('requested','queued','leased','running','attempted','observed')
      AND NOT (status='observed' AND action_type='post.publish')
), changed AS (
    UPDATE action_executions x SET status=CASE
        WHEN p.status IN ('requested','queued') AND x.first_attempt_at IS NULL THEN 'cancelled'
        ELSE 'uncertain' END, updated_at=now()
    FROM previous p WHERE x.id=p.id
    RETURNING x.*,p.status AS old_status
), journal AS (
    INSERT INTO action_transitions(execution_id,previous,status,actor,detail,runtime_id,run_id,lease_id)
    SELECT id,old_status,status,'restore','Staged restore; compare external history before any new request',
           runtime_id,run_id,lease_id FROM changed
)
INSERT INTO events(workspace_id,persona_id,kind,entity_id,detail,author)
SELECT workspace_id,persona_id,'action.restore_hold',id,old_status || ' to ' || status,'restore' FROM changed;

WITH closed AS (
    UPDATE agent_runs SET status='interrupted',ended_at=now() WHERE status='active'
    RETURNING id,workspace_id,persona_id,action_id
)
INSERT INTO events(workspace_id,persona_id,kind,entity_id,detail,author)
SELECT workspace_id,persona_id,'run.interrupted',action_id,id::text,'restore' FROM closed;

UPDATE publication_signals SET status='skipped',processed_at=now() WHERE status='pending';
UPDATE tasks SET status='open',owner=NULL,lease_until=NULL,updated_at=now() WHERE status='claimed';
COMMIT;
