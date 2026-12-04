# Deploy ORBIT HQ

ORBIT is a FastAPI application with a PostgreSQL schema and a separate worker. The templates in `deploy/` target a Linux host behind an HTTPS reverse proxy. Start with a new database for the public snapshot.

## Configure a new installation

1. Install Python 3.12 and PostgreSQL 17. Create an empty database and an application role with permission to create objects in its database schema.
2. Create a virtual environment and install `requirements.txt`. Set `DATABASE_URL` to your PostgreSQL connection string, `PUBLIC_ORIGIN` to your canonical HTTPS origin, and `ORBIT_HQ_MODE=1` for the single-owner HQ. Set `SOCIAL_CODEX_OWNER` and `SOCIAL_CODEX_WORKSPACE` if you use IDs other than the initial defaults of 1.
3. Generate a unique vault key using `python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`. Set `VAULT_KEY` in the service environment. Keep it with your private recovery material.
4. Create the first admin. The installer accepts an Argon2id hash on standard input and only creates that user if the user table is empty.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -c 'from getpass import getpass; from social.auth import hasher; print(hasher.hash(getpass("Admin password: ")))' \
  | python -m social.install --admin operator
```

5. Run `uvicorn social.main:app --host 127.0.0.1 --port 8080` and `python -m social.worker` as separate services with the configured environment. Forward your canonical HTTPS domain to the loopback server. The application uses secure session cookies and validates the Origin on browser state changes. Verify `/healthz` and open `/hq`.

## Container templates

The Compose configuration uses a shared Unix socket for Nginx and PostgreSQL on an internal network. Before starting it, create the environment files at the paths listed in `compose.yaml` and give the web user write access to the socket directory. For the database container, set `POSTGRES_DB=socialos`, `POSTGRES_PASSWORD`, and `APP_DB_PASSWORD`. The application uses the password from `APP_DB_PASSWORD` in its own `DATABASE_URL`, which targets host `db` and role `socialos`. Supply the same required application configuration as above. Substitute your hostname, TLS certificates, and filesystem paths in the Nginx templates.

Apply the schema and create the admin using `docker compose run --rm --no-deps -T web python -m social.install --admin operator` with the initial hash on stdin. The optional Codex drafting and evidence configurations are separate Compose files. [Recovery procedure](recovery.md)

## Browser persona binding

Create separate personas in SIELENT and ORBIT. Paste the local SIELENT ID into the ORBIT persona's settings. ORBIT stores it as a UUID and the Windows launcher converts it back to the local 32-character identifier. A binding maps one ORBIT persona to one browser persona. The local CLI verifies the intended profile before opening it.

To work in the persona session, issue a short-lived enrollment code from the owner profile and enter it in the matching persona window. Revoke sessions from HQ when needed. For a database carried over from an older version, apply the schema and explicitly link each persona to its new SIELENT profile. Old browser bindings are not used by the new launcher. Review an existing publication queue before enabling the worker after any migration.
