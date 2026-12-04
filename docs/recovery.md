# Backup and recovery

## SIELENT Browser

Close the workspace and all its persona windows. Back up the configured SIELENT data directory privately. Use the same operating-system user when restoring a profile, since the browser protects stored credentials using platform services. See [data and backups](../browser/README.md#data-and-backups).

## ORBIT

Back up PostgreSQL and store the vault key from the same installation separately. Back up deployment configuration and any evidence or provider state you intentionally use. Recovery requires the matching key to decrypt stored connection state.

Restore into an isolated database first. Keep the worker off and outbound provider activity disabled until you review pending tasks and publications. The SQL template `deploy/quiesce-restored.sql` can pause restored automation. Verify schema, owner login, persona scope, and queued work before resuming. If an external action previously had an unknown outcome, reconcile it against the provider.
