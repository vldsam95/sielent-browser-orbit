"""Set SOCIAL_TEST_DOCKER_BACKUP=1 to run the isolated PostgreSQL 17 recovery drill."""

import base64
import hashlib
import os
import stat
import subprocess
import time
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet

from social.install import SCHEMAS

ROOT = Path(__file__).resolve().parents[1]


# Includes live data, immutable receipt history and data already in terminal states.
SEED = """
INSERT INTO users(workspace_id,username,password_hash,role) VALUES(1,'staging-user','unused','admin');
INSERT INTO sessions VALUES('qa-session',1,now()+interval '1 hour');
INSERT INTO agent_keys(workspace_id,persona_id,name,role,digest,issued_by) VALUES(1,1,'fixture','content','qa',1);
INSERT INTO oauth_requests(digest,workspace_id,profile_id,user_id,session_digest,provider,generation,expires_at)
 VALUES('oauth-test',1,1,1,'qa-session','tumblr',1,now()+interval '10 minutes');
INSERT INTO task_schedules(workspace_id,persona_id,kind,title,brief,frequency,timezone,anchor,next_run_at,fingerprint)
 VALUES(1,1,'content','Recovery','Review','daily','UTC',now(),now(),'qa-schedule');
INSERT INTO tasks(workspace_id,persona_id,kind,title,status,owner,lease_until)
 VALUES(1,1,'content','interrupted','claimed','agent:1',now()+interval '10 minutes');
INSERT INTO agent_checkpoints(workspace_id,persona_id,task_id,revision,summary,next_step,author)
 VALUES(1,1,1,1,'Draft reviewed','Check provider receipt','agent:1');
INSERT INTO drafts(workspace_id,persona_id,profile_id,title,body,status,requested_by)
 VALUES(1,1,1,'queued','a','scheduled','test'),(1,1,1,'dispatch','b','publishing','test'),
       (1,1,1,'hand-off','c','manual','test'),(1,1,1,'published','d','published','test');
INSERT INTO events(workspace_id,persona_id,kind,detail,entity_id,author) VALUES(1,1,'post.published','qa',4,'test');
INSERT INTO publication_signals(workspace_id,persona_id,draft_id,correlation_id,source_event_id,status)
 VALUES(1,1,4,gen_random_uuid(),1,'pending');
INSERT INTO browser_hosts(workspace_id,name,host_type,capacity,allowed_capabilities,reported_capabilities,credential_digest,
                          instance_id,epoch,last_heartbeat)
 VALUES(1,'host','windows',1,ARRAY['orbit_draft'],ARRAY['orbit_draft'],'qa-host',gen_random_uuid(),1,now());
INSERT INTO browser_identities(workspace_id,persona_id,host_id,name,local_ref,generation,auth_state,health,report_generation,reported_at)
 VALUES(1,1,1,'identity',gen_random_uuid(),1,'signed_in','ready',1,now());
INSERT INTO browser_profile_bindings VALUES(1,1,1,1);
INSERT INTO browser_leases(id,workspace_id,host_id,identity_id,generation,epoch,capability,request_key,state,expires_at)
 VALUES(gen_random_uuid(),1,1,1,1,1,'orbit_draft',gen_random_uuid(),'active',now()+interval '90 seconds');
INSERT INTO action_definitions(workspace_id,action_type,version,spec,lifecycle,provenance)
 VALUES(1,'content.draft.create',1,'{}','enabled','test'),(1,'post.publish',1,'{}','enabled','test');
INSERT INTO action_policies(workspace_id,persona_id,profile_id,action_type,version,enabled,allowed_roles,approved_by)
 VALUES(1,1,1,'content.draft.create',1,true,ARRAY['content'],'user:1');
INSERT INTO action_executions(workspace_id,persona_id,profile_id,action_type,version,strategy,parameters,
     status,requested_by,requested_role,request_key,digest,first_attempt_at,run_id,runtime_id,lease_id)
 SELECT 1,1,1,'content.draft.create',1,'internal_draft','{}',state,'agent:1','content','qa-'||state,state,
    CASE WHEN state IN ('attempted','observed','verified') THEN now() END,
    CASE WHEN state='attempted' THEN gen_random_uuid() END,1,1
 FROM unnest(ARRAY['requested','queued','leased','running','attempted','observed','verified']) AS state;
INSERT INTO action_executions(workspace_id,persona_id,profile_id,action_type,version,strategy,parameters,
     status,requested_by,requested_role,request_key,digest,draft_id)
 VALUES(1,1,1,'post.publish',1,'manual','{}','observed','test','monitor','historical','publication',4),
       (1,1,1,'content.draft.create',1,'internal_draft','{}','invalidated','test','monitor','corrected','receipt',NULL);
INSERT INTO action_publications(workspace_id,persona_id,profile_id,draft_id,action_id,source_event_id,source_kind,snapshot)
 SELECT 1,1,1,4,id,1,'manual_attestation','{"source":"qa-attestation"}' FROM action_executions WHERE request_key='historical';
INSERT INTO action_evidence(execution_id,kind,detail,reference,actor,digest)
 SELECT id,'observation','Historical correction source','qa-invalidation','fixture','qa-correction'
 FROM action_executions WHERE status='invalidated';
INSERT INTO action_corrections(execution_id,evidence_id,reason,actor,prior_status)
 SELECT execution_id,id,'Original receipt invalidated','fixture','verified' FROM action_evidence WHERE reference='qa-invalidation';
INSERT INTO agent_runs(id,workspace_id,persona_id,action_id,host_id,identity_id,generation,claim_key,harness,capability,status)
 SELECT run_id,1,1,id,1,1,1,gen_random_uuid(),'fixture','orbit_draft','active' FROM action_executions WHERE status='attempted';
INSERT INTO action_transitions(execution_id,status,actor,detail)
 SELECT id,'verified','fixture','Original history' FROM action_executions WHERE status='verified';
INSERT INTO action_evidence(execution_id,kind,detail,reference,actor,digest)
 SELECT id,'observation','private artifact reference','qa-sentinel','fixture','qa-hash' FROM action_executions WHERE status='verified';
INSERT INTO action_verifications(execution_id,outcome,verifier,expected,observed,detail)
 SELECT id,'verified','fixture','{"expected":"qa"}','{"receipt":"qa"}','preserve' FROM action_executions WHERE status='verified';
"""

# Each aggregate must hold both immediately after quiescing and after a second invocation.
AUDIT = """
SELECT
  (SELECT count(*)=0 FROM sessions) AND (SELECT count(*)=0 FROM oauth_requests)
  AND (SELECT bool_and(revoked_at IS NOT NULL) FROM agent_keys)
  AND (SELECT bool_and(NOT healthy) FROM connections)
  AND (SELECT bool_and(NOT active) FROM task_schedules)
  AND (SELECT bool_and(NOT enabled) FROM action_policies)
  AND (SELECT bool_and(paused AND revoked_at IS NOT NULL AND instance_id IS NULL AND last_heartbeat IS NULL
            AND cardinality(reported_capabilities)=0 AND credential_version=2 AND epoch=2) FROM browser_hosts)
  AND (SELECT bool_and(state='quarantined' AND stopped_at IS NULL) FROM browser_leases)
  AND (SELECT bool_and(health='unknown' AND auth_state='unknown') FROM browser_identities)
  AND (SELECT count(*)=1 FROM browser_profile_bindings)
  AND (SELECT bool_and(status='interrupted' AND ended_at IS NOT NULL) FROM agent_runs)
  AND (SELECT bool_and(status='skipped' AND processed_at IS NOT NULL) FROM publication_signals)
  AND (SELECT count(*) FILTER(WHERE status='cancelled')=2 AND count(*) FILTER(WHERE status='uncertain')=4
       AND count(*) FILTER(WHERE status='verified')=1 FROM action_executions)
  AND (SELECT count(*)=1 FROM action_publications p JOIN action_executions x ON x.id=p.action_id
       WHERE x.status='observed' AND p.snapshot='{"source":"qa-attestation"}')
  AND (SELECT count(*)=1 FROM action_corrections c JOIN action_executions x ON x.id=c.execution_id
       WHERE x.status='invalidated' AND c.reason='Original receipt invalidated')
  AND (SELECT count(*)=0 FROM eligible_action_queue)
  AND (SELECT count(*) FILTER(WHERE status='uncertain')=3 AND count(*) FILTER(WHERE status='published')=1 FROM drafts)
  AND (SELECT bool_and(status='open' AND lease_until IS NULL AND owner IS NULL) FROM tasks)
  AND (SELECT bool_and(summary='Draft reviewed') FROM agent_checkpoints)
  AND (SELECT count(*)=1 FROM action_verifications WHERE observed='{"receipt":"qa"}')
  AND (SELECT count(*)=1 FROM action_evidence WHERE reference='qa-sentinel')
  AND (SELECT count(*) FILTER(WHERE actor='fixture')=1 AND count(*) FILTER(WHERE actor='restore')=6 FROM action_transitions)
  AND (SELECT count(*)=2 FROM browser_runtime_events WHERE actor='restore');
"""


@pytest.mark.skipif(
    os.environ.get("SOCIAL_TEST_DOCKER_BACKUP") != "1",
    reason="requires root, Docker and postgres:17-alpine",
)
def test_recovery(tmp_path):
    env = {
        **os.environ,
        "COMPOSE_PROJECT_NAME": "socialos-backupqa-" + uuid4().hex[:12],
        "SOCIAL_BACKUP_DIR": str(tmp_path / "backups"),
    }
    (tmp_path / "compose.yaml").write_text("""
services:
  db:
    image: postgres:17-alpine
    network_mode: none
    volumes: [qa-db:/var/lib/postgresql/data]
    mem_limit: 180m
    cpus: 0.5
    environment:
      POSTGRES_HOST_AUTH_METHOD: trust
      POSTGRES_DB: socialos
volumes:
  qa-db:
""")

    def run(cmd, *, data=None, check=True):
        result = subprocess.run(
            cmd,
            input=data,
            capture_output=True,
            check=False,
            text=True,
            cwd=tmp_path,
            env=env,
            timeout=120,
        )
        if check and result.returncode:
            pytest.fail(result.stderr)
        return result

    compose = ["docker", "compose"]
    psql = compose + [
        "exec",
        "-T",
        "db",
        "psql",
        "-X",
        "-tAq",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        "-d",
    ]
    script = str(ROOT / "deploy" / "social-agent-db")
    try:
        run(compose + ["up", "-d", "--pull", "never", "db"])
        for _ in range(40):
            if (
                run(
                    compose
                    + ["exec", "-T", "db", "pg_isready", "-h", "127.0.0.1", "-U", "postgres"],
                    check=False,
                ).returncode
                == 0
            ):
                break
            time.sleep(1)
        run(psql + ["socialos"], data="CREATE ROLE socialos LOGIN;")
        for part in SCHEMAS:
            run(psql + ["socialos"], data=(ROOT / "social" / f"{part}.sql").read_text())
        cipher = Fernet(Fernet.generate_key())
        ciphertext = cipher.encrypt(b"synthetic restore proof").hex()
        run(
            psql + ["socialos"],
            data=f"""
          INSERT INTO workspaces(name) VALUES('recovery check');
          INSERT INTO personas(workspace_id,name,kind) VALUES(1,'recovery-check','ai');
          INSERT INTO profiles(workspace_id,persona_id,platform,handle) VALUES(1,1,'tumblr','recovery-check');
          INSERT INTO wiki_revisions(workspace_id,persona_id,slug,revision,title,body,source,author)
            VALUES(1,1,'origin',1,'Sentinel','initial','QA data','user:1'),(1,1,'origin',2,'Sentinel','corrected','QA data v2','user:1');
          INSERT INTO connections VALUES(1,1,'tumblr','qa','qa',decode('{ciphertext}','hex'),now(),true,1);
        """,
        )
        run(psql + ["socialos"], data=SEED)
        private_object = uuid4()
        # The object bytes have their own storage lifecycle outside pg_dump.
        artifact_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGOQntALAAICATlfL38yAAAAAElFTkSuQmCC"
        )
        evidence_snapshot = tmp_path / "separate-evidence-snapshot"
        evidence_snapshot.mkdir(mode=0o700)
        private_file = evidence_snapshot / str(private_object)
        private_file.write_bytes(artifact_bytes)
        private_file.chmod(0o600)
        checksum = hashlib.sha256(artifact_bytes).hexdigest()
        run(
            psql + ["socialos"],
            data=f"""
            INSERT INTO action_artifacts(workspace_id,persona_id,action_id,object_key,sha256,byte_size,media_type,expires_at)
            SELECT 1,1,id,'{private_object}','{checksum}',{len(artifact_bytes)},'image/png',now()+interval '1 day'
            FROM action_executions WHERE status='verified';
        """,
        )
        backup = Path(run([script, "backup"]).stdout.strip())
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
        assert stat.S_IMODE(backup.parent.stat().st_mode) == 0o700
        target = "socialos_restore_drill"
        run([script, "restore", str(backup), target])
        assert run([script, "restore", str(backup), target], check=False).returncode != 0
        assert run([script, "restore", str(backup), "socialos"], check=False).returncode != 0
        quiesce = (ROOT / "deploy" / "quiesce-restored.sql").read_text()
        refused = run(psql + ["socialos"], data=quiesce, check=False)
        assert refused.returncode != 0 and "staging database is required" in refused.stderr
        assert run(psql + ["socialos", "-c", "SELECT count(*) FROM sessions"]).stdout.strip() == "1"

        for _ in range(2):
            run(psql + [target], data=quiesce)
            assert run(psql + [target], data=AUDIT).stdout.strip() == "t"
        pointer = run(
            psql + [target, "-c", "SELECT object_key::text || ' ' || sha256 FROM action_artifacts"]
        ).stdout.split()
        assert UUID(pointer[0]) == private_object
        assert (
            pointer[1] == hashlib.sha256((evidence_snapshot / pointer[0]).read_bytes()).hexdigest()
        )
        recovered = run(
            psql + [target, "-c", "SELECT encode(tokens,'hex') FROM connections"]
        ).stdout.strip()
        assert cipher.decrypt(bytes.fromhex(recovered)) == b"synthetic restore proof"
        assert (
            run(
                psql + [target, "-c", "SELECT body FROM wiki_revisions WHERE revision=2"]
            ).stdout.strip()
            == "corrected"
        )
        os.utime(backup, (time.time() - 9 * 86400,) * 2)
        time.sleep(1)
        run([script, "backup"])
        assert not backup.exists()
    finally:
        run(compose + ["down", "--volumes"])
