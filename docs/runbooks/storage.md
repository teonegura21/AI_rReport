# Runbook: storage — Postgres, the vault, and their backups

What A2 set up, and how to run it on the box. Every command is run from the
checkout, `/opt/alfred`, as the `alfred` user unless it says `sudo`.

## What runs where

| Part | Where | Notes |
|---|---|---|
| Postgres 18 + pgvector 1.0 | `deploy/compose/postgres.yml`, a Docker volume | Listens on `127.0.0.1:5432` only. Alfred signs in as `alfred`, owner of the `alfred` database; the superuser `postgres` is for first boot, the restore drill and upgrades. |
| The vault (T0) | `/var/lib/alfred/vault` | Content-addressed files, `0400` in `0700` directories, owned by `alfred`. |
| Settings | `/etc/alfred/alfred.toml` | A copy of `config/alfred.toml`, changed where the box differs. |
| Secrets | `/run/alfred/` (tmpfs) | Decrypted at boot by sops + age (A0's runbook); never on disk in the clear. |
| Backups | restic repository (`backup.repository`) | Off the box: a NAS over Tailscale (`sftp:`) or an S3-compatible bucket. |

## The secrets

`/run/alfred` is `0750 root:alfred`. In it:

| File | Mode | Holds |
|---|---|---|
| `secrets.toml` | `0400 alfred` | `[database] password = "..."`: the `alfred` role's password. The loader refuses the file if anyone else may read it. |
| `drill.toml` | `0400 alfred` | `[database] user = "postgres"`, `password = "..."` (the superuser's) and `name = "postgres"`: for the restore drill only. |
| `restic-password` | `0400 alfred` | The restic repository's password. **Keep a copy off the box too**: without it the backups cannot be read. |
| `postgres/` | `0700 root` | The container's secrets: `postgres_password` and `alfred_password`, `0444`. Compose bind-mounts them with their own modes, and the image reads them as its `postgres` user, not as root; the directory is what keeps the box's other users out. |

## The first time

1. **The user and the vault.**
   ```sh
   sudo useradd --system --create-home --shell /usr/sbin/nologin alfred
   sudo install -d -o alfred -g alfred -m 700 /var/lib/alfred /var/lib/alfred/vault
   sudo install -D -m 644 config/alfred.toml /etc/alfred/alfred.toml   # then edit [backup] repository
   ```
2. **The secrets**, as in the table above (A0's sops setup writes them at boot).
3. **Postgres.** The first boot makes the cluster (UTF-8, the builtin C.UTF-8
   collation, data checksums) and runs `deploy/compose/postgres/initdb/10-alfred.sh`:
   the `alfred` role, its database, and the `vector` extension in it.
   ```sh
   docker compose -f deploy/compose/postgres.yml up --detach --wait
   ```
4. **The schema.**
   ```sh
   .venv/bin/python -m alfred.store.migrate upgrade --config /etc/alfred/alfred.toml --secrets /run/alfred/secrets.toml
   ```
   It prints the revision the database is at, and the newest.
5. **The backups.** Make the repository, take the first run by hand, then the
   first drill, and note how long the restore took (A20 holds it under an hour):
   ```sh
   .venv/bin/python -m alfred.store.backup init  --config /etc/alfred/alfred.toml --secrets /run/alfred/secrets.toml
   .venv/bin/python -m alfred.store.backup run   --config /etc/alfred/alfred.toml --secrets /run/alfred/secrets.toml
   .venv/bin/python -m alfred.store.backup drill --config /etc/alfred/alfred.toml --secrets /run/alfred/drill.toml
   ```
   The host needs Postgres 18's client tools (`postgresql-client-18`, from
   apt.postgresql.org: pg_dump refuses a server of a newer major version) and
   restic.
6. **The timers**: the backup nightly at 00:40, the drill on the first Sunday
   of each month.
   ```sh
   sudo cp deploy/systemd/alfred-* /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now alfred-backup.timer alfred-restore-drill.timer
   systemctl list-timers 'alfred-*'
   ```

## Day to day

- **Did last night's backup run?** `journalctl -u alfred-backup.service -n 20`.
  A run that failed kept no snapshot, and says why.
- **Did the drill pass?** `journalctl -u alfred-restore-drill.service -n 20`:
  one line, with the restore's duration, the rows, the vault's files, and any
  problem. It exits 1 when it finds one.
- **Is the vault whole?** The drill checks the restored copy. To check the
  live one, re-reading every file (`--quick`: names and places only):
  `.venv/bin/python -m alfred.store.vault check --config /etc/alfred/alfred.toml`.
  It lists each problem (damaged, misplaced, stray, leftover) and exits 1 if
  there is one.
- **The snapshots**: `RESTIC_REPOSITORY=... RESTIC_PASSWORD_FILE=/run/alfred/restic-password restic snapshots --tag alfred`.
  A run is two snapshots tagged `run:<id>`: `database`, then `vault`.

## Restoring for real

The drill rehearses exactly this, into scratch names; here into the real ones,
on a box with Postgres up and an empty `alfred` database (steps 1 to 3 above).

```sh
export RESTIC_REPOSITORY=... RESTIC_PASSWORD_FILE=/run/alfred/restic-password
restic snapshots --tag alfred                    # pick the newest run with both its snapshots
restic dump <database-snapshot> alfred.pgdump \
  | pg_restore --host=127.0.0.1 --username=alfred --dbname=alfred --no-owner --exit-on-error
restic restore <vault-snapshot>:/var/lib/alfred/vault --target /var/lib/alfred/vault
.venv/bin/python -m alfred.store.migrate current --config /etc/alfred/alfred.toml --secrets /run/alfred/secrets.toml
```

Then check the vault as above. Captures made after the run are lost:
point-in-time recovery comes with A20.

## Not yet

- **Point-in-time recovery** (a base backup and the WAL, to any second) is
  A20's. Until then a restore is as of the last nightly run.
- **Retention.** Every run is kept; `restic forget` with a policy (dailies,
  weeklies, monthlies) comes with A20, once a month of runs shows their size.
- **Alerts.** A failed backup or drill is in the journal; Web Push (A4) will
  carry it to the phone.
- **Postgres 19** was released in the autumn of 2026. Alfred starts on 18,
  with a year of fixes behind it; the schema uses nothing that ties it to 18,
  so moving to 19 is a `pg_upgrade` in a maintenance window, once 19 has had
  its own year.
