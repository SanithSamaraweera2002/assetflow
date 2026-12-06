# Backup and recovery runbook

Targets from `00-requirements.md`: **RPO ≤ 5 minutes, RTO ≤ 30 minutes.**

**Honest status.** What is implemented and drilled is a logical backup (`pg_dump`) and a restore. A logical dump is only as fresh as its last run, so with it alone the RPO equals the backup interval. Meeting the 5-minute RPO needs continuous WAL archiving, which is described in section 5 but **not set up or tested** here. The RTO was drilled on a small laptop database and is not a promise for a production-size one.

## 1. What holds state

| Component | Contains | Recover by |
|---|---|---|
| PostgreSQL (`pgdata` volume) | everything that matters: tenants, users, tickets, assets, audit log, outbox | this runbook |
| Redis | report cache and rate-limit counters | nothing: start an empty Redis. Cached reports refill and rate-limit counters reset |
| `.env` / secrets | DB passwords, JWT private key, cursor HMAC key | the operator's secret store, not this repository. Losing the JWT key signs everyone out; losing the HMAC key invalidates cursors; neither loses data |
| Audit anchors | newest hash of each tenant's audit chain | wherever the operator stored the `audit-anchor` output (kept off the database on purpose) |

## 2. Back up

Run as the database owner role (the app role cannot dump other tables' definitions or bypass row-level security). Custom format, compressed, restorable in parallel:

```powershell
docker exec assetflow-postgres-1 pg_dump -U assetflow_owner -d assetflow -Fc -f /tmp/assetflow.dump
docker cp assetflow-postgres-1:/tmp/assetflow.dump ./assetflow-$(Get-Date -Format yyyyMMddTHHmmss).dump
```

Then, in the same job, save the audit anchors somewhere the database owner cannot rewrite:

```powershell
docker compose exec worker python -m assetflow.cli audit-anchor --out /tmp/anchors.jsonl
```

Copy the dump and the anchors off the host (another machine or an object-lock bucket) and encrypt them: the dump contains password hashes, ticket text and personal data. Schedule it at least every 5 minutes only if you accept that cost; otherwise use section 5.

## 3. Restore

1. Stop writers: `docker compose stop api worker`.
2. Make an empty database next to the damaged one (never restore over the only copy):
   ```powershell
   docker exec assetflow-postgres-1 createdb -U assetflow_owner assetflow_restore
   docker cp ./assetflow.dump assetflow-postgres-1:/tmp/assetflow.dump
   docker exec assetflow-postgres-1 pg_restore -U assetflow_owner -d assetflow_restore -j 4 --exit-on-error /tmp/assetflow.dump
   docker exec assetflow-postgres-1 psql -U assetflow_owner -d assetflow_restore -c "ANALYZE"
   ```
3. Verify before switching (section 4).
4. Switch: rename the databases (`ALTER DATABASE assetflow RENAME TO assetflow_damaged; ALTER DATABASE assetflow_restore RENAME TO assetflow;`, connected to the `postgres` database with no sessions on either), or point `AF_DATABASE_URL` at the restored name.
5. `docker compose start api worker`. Start Redis empty if it was lost.
6. On a **new cluster** the `assetflow_app` role must exist before the restore so grants apply: run `python -m assetflow.cli db-prepare` first (it creates the role and migrates), then restore into a fresh database. This path has not been drilled.

## 4. Verify a restore

- Row counts of the main tables equal the source (or are explained by the restore point).
- Row-level security is still on: `SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'tickets'` returns `t|t`.
- The audit triggers exist (three on `audit_log`) and the app role cannot `UPDATE` the audit log: `has_table_privilege('assetflow_app','audit_log','UPDATE')` is `f`.
- Audit chain against the saved anchors: `python -m assetflow.cli audit-check anchors.jsonl` with the app pointed at the restored database. It exits 0 only if every anchored entry is present with the same hash and the chain is intact up to it. A mismatch means the restore point is older than the anchor (data newer than the dump is missing) or the backup was tampered with.
- Log in to the API with the restored database and open a ticket list.

## 5. Meeting the 5-minute RPO (documented, not implemented)

Use PostgreSQL continuous archiving: a base backup (`pg_basebackup`) plus WAL shipped continuously (`archive_mode = on`, `archive_command` to object storage, or a tool such as pgBackRest or WAL-G), with `archive_timeout = 60` so quiet periods still ship a segment. Recovery then replays WAL to a chosen time (`recovery_target_time`), which also allows restoring to just before a bad change. This needs storage, a retention policy and its own restore drill; none of it exists in this repository.

## 6. Known gaps in recovery

- Refresh-token families and their revocations live in PostgreSQL, so a restore from an older dump brings back sessions that were revoked after the dump. After a restore caused by a compromise, rotate the JWT key and force a password reset where needed.
- Outbox events and the consumers' `processed_events` rows are in the same database, so they roll back together: events after the restore point are lost with the data that produced them, and no event is applied twice. Notifications sent to users (email or push, if added later) cannot be recalled.
- Attachments are metadata only, so there are no files to back up.

## 7. Drill record (2026-12-06)

Performed on the development machine with PostgreSQL 18 in Docker, dump and restore inside the same container (so it proves the procedure and the dump's completeness, not an off-host recovery).

| Database | Size | Dump (`-Fc`) | Dump time | Restore time (`-j 4`) |
|---|---|---|---|---|
| demo (`assetflow`, 8 tickets, 39 audit entries) | tiny | 184 KB | under 1 s | under 1 s |
| load-test (`af_perf`, 101,474 tickets and as many audit entries, 264 MB) | 264 MB | 18.4 MB | 1.0 s | 2.0 s |

Checks after restoring into a new database: ticket and audit row counts equal the source (101,474 / 101,474; demo 8 / 39); newest audit sequence per tenant identical; `tickets` has row-level security enabled and forced; `audit_log` has its 3 triggers; the app role has `INSERT` but not `UPDATE` on `audit_log`; `audit-check` against anchors taken from the source database passed on the restored copy (seq 101,474 ok). The restored copies were dropped afterwards.

What the drill does **not** show: a restore on another machine or a fresh cluster, WAL-based point-in-time recovery, restore under production data volumes, or the time to detect a failure and decide to restore (the RTO of 30 minutes includes that). Elapsed time at this size is seconds, so the RTO is dominated by people and copying the dump, not by `pg_restore`.
