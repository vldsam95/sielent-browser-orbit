# Test the project

Run the browser tests from `browser/` with `python -m unittest discover -s tests -v`. See the [browser build and desktop test instructions](../browser/README.md#build-from-source-on-windows-x64).

Install the ORBIT dependencies from `requirements.txt` and install `pytest`. Use a disposable PostgreSQL database with a name ending in `_qa` or `_test`. Set `DATABASE_URL`, `SOCIAL_TEST_DATABASE_URL`, `PUBLIC_ORIGIN`, and a disposable `VAULT_KEY`. Run `python -m pytest tests` from the repository root. The fixture creates a new schema for each test. Select the recovery drill with `SOCIAL_TEST_DOCKER_BACKUP=1` on a host with Docker.

Verify the manual flow with two synthetic personas. Launch each browser profile, open separate tabs, verify each restores after closing Workspaces, then bind one to a matching persona in ORBIT and redeem its one-time code. Use local or sandbox destinations for smoke tests. The repository contains no screenshots from real sessions.
