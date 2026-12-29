# FinPilot AI — Backup, Restore & Disaster Recovery Runbook

> **Safety Rule**: Never run destructive restore or migration-rollback drills against the production or protected `finpilot` demonstration database (`127.0.0.1:5439`, volume `finpilot_pgdata`).

## 1. Consistent Logical Backup (`pg_dump`)

```powershell
# Custom-format compressed archive (store outside Git!)
docker compose -f docker-compose.prod.yml exec -T postgres `
  pg_dump -U finpilot_admin -d finpilot -Fc --no-owner > backups\finpilot_backup.dump
```

## 2. Isolated Restore & Integrity Verification

1. Create a **new unique** database (never overwrite a live DB in place):
   ```powershell
   docker compose -f docker-compose.prod.yml exec -T postgres `
     psql -U finpilot_admin -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE finpilot_restore_check OWNER finpilot_admin;"
   ```
2. Restore with `--exit-on-error`:
   ```powershell
   Get-Content -Encoding Byte -Raw backups\finpilot_backup.dump | docker compose -f docker-compose.prod.yml exec -T postgres `
     pg_restore -U finpilot_admin -d finpilot_restore_check --no-owner --exit-on-error
   ```
3. Verify table counts, exact integer-paise sums (`SUM(amount_paise)`, `SUM(limit_paise)`), Alembic revision (`20261225_0005`), row sample SHA-256 digest, and RLS visibility via `finpilot_tx_server` (`user_a`, `user_b`, and unset identity returning `0`).
4. Automated isolated verification script:
   ```powershell
   .\.venv\Scripts\python.exe scripts\backup_and_restore_drill.py
   ```
   The script enforces identifier validation, Compose project label checks, unique random-suffix temp DB creation (refuses to drop pre-existing DBs), cleans up only DBs it created, tests persistence across `docker compose up -d --force-recreate postgres`, tests transactional DDL rollback on failure, and checks that the protected demo DB snapshot is unchanged.

## 3. Migration Rollback

- Always take a verified `pg_dump -Fc` before running schema migrations.
- Step back safely when supported:
  ```powershell
  .\.venv\Scripts\python.exe -m alembic downgrade 20261225_0004
  .\.venv\Scripts\python.exe -m alembic upgrade head
  ```
- PostgreSQL executes Alembic DDL inside transactions so failing statements roll back atomically without leaving partial tables.

## 4. Incident Triage

| Symptom | First Check | Recovery Action |
| :--- | :--- | :--- |
| `/api/health/ready` returns `503` | PostgreSQL container & logs | Restore/restart Postgres; verify Alembic head |
| `/api/health/ready` returns `degraded` | Redis, Ollama, or one MCP server | Core non-AI finance continues if Postgres + relevant MCP server are healthy; restart degraded service |
| `ollama.status = "model_missing"` | `ollama list` | Run `ollama pull llama3.2:3b` |
| `ollama.status = "inference_timeout"` | GPU VRAM (`nvidia-smi`) & concurrency | Wait for active inference; note per-worker semaphore (`2 * BACKEND_WORKERS`) |
| Edge returns `403` on `/api/ops/` | Expected Nginx block | Access `/api/ops/*` only from loopback/private operator network with `X-Ops-Token` |
