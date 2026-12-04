-- pg_read_all_data / application backup operator. No record bodies or keys leave the DB.
SELECT 'personas' AS entity,count(*) AS records,md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) AS id_digest FROM personas
UNION ALL SELECT 'profiles',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM profiles
UNION ALL SELECT 'tasks',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM tasks
UNION ALL SELECT 'task_schedules',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM task_schedules
UNION ALL SELECT 'drafts',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM drafts
UNION ALL SELECT 'wiki_revisions',count(*),md5(COALESCE(string_agg(concat_ws('/',workspace_id,persona_id,slug,revision),',' ORDER BY workspace_id,persona_id,slug,revision),'')) FROM wiki_revisions
UNION ALL SELECT 'action_executions',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM action_executions
UNION ALL SELECT 'events',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM events
UNION ALL SELECT 'users',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM users
UNION ALL SELECT 'agent_keys',count(*),md5(COALESCE(string_agg(id::text,',' ORDER BY id),'')) FROM agent_keys
ORDER BY entity;
