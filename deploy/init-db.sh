#!/bin/sh
set -eu
psql -v ON_ERROR_STOP=1 --username postgres --dbname socialos <<'SQL'
\getenv app_password APP_DB_PASSWORD
CREATE ROLE socialos LOGIN PASSWORD :'app_password';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO socialos;
SQL
