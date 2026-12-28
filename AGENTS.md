# Codex Server

The repo behind the assistant: its API, worker, web panel and Telegram bot.
The assistant's own rules (language, tools, files, images, notes) are in
`docker/codex/AGENTS-admin.md`, which Codex reads in every project.

## Runtime

- Python **3.15 free-threaded** (no-GIL); deps must be nogil-compatible.
- Migrations: `alembic upgrade head`.
- Service layout: `app/services/<resource>/{service.py, default.py, __init__.py}`.

## Code style

### Structure
- Package-per-feature: schemas (DTO) + service (logic/DB) + handler
  (`ops.py` WS, `router.py` REST). Flat file only for stateless trivial endpoints.
- `__init__.py` re-exports via `__all__`. Shared types — separate `shared.py` per group.

### Pydantic / typing
- `ConfigDict(extra="forbid")` on DTOs that accept **external input** (RPC/HTTP/webhook).
  Internal snapshots / serialization-only models — only where it actually helps.
- `Field(description=...)` where the field is non-obvious or exported outside (OpenAPI/proto).
- **StrEnum** for domain values, NOT `Literal`. Pydantic `BaseModel` for
  cross-layer contracts; `@dataclass` only for internal state.
- Native generics (PEP 695), no `from __future__ import annotations`.

### Async-safe
- CPU-bound → `asyncio.to_thread`. Use `asyncio.timeout`, NOT `wait_for`.
- **Narrow except** (`RedisError`, `HTTPError`, `SQLAlchemyError`), never bare
  `Exception`. Legit broad-catch (event-bus, DLQ) → per-file ignore + why-comment.
- No sync calls in async paths (`requests`, `time.sleep`, blocking I/O).

### Auth / security
- Modern libs only (no CVE-flagged legacy).
- `argon2id` for passwords. JWT in httpOnly cookies (`samesite=lax`).
- Per-audience secrets. Rate-limit login + webhooks.

### Validation
- Validated types from ecosystem (phone/email/URL) — no homegrown regex.

### Edge cases
- `isinstance(x, int)` matches `bool` — guard only when input may realistically be bool.
- **No inline `# noqa` / `# type: ignore`.** Fix the root cause. Legit patterns → config-level ignore + why-comment.

### Misc
- `orjson` for serialization; don't re-wrap Pydantic `.model_dump_json()`.
- Constants module-level after imports (not buried between functions).
- Runtime tunables in `Settings` (pydantic-settings).
- Constructor injection: long-lived deps in `__init__`, transient state in methods.

### Comments
- Default: no comments. Add only when WHY is non-obvious (constraint, workaround).
- Don't explain WHAT (names do that). No references to task/issue/PR.

### Frontend
- Runes/signals API. Strict TS: `noUncheckedIndexedAccess`, `noUnusedLocals`, `noUnusedParameters`.

## Workflow

- Local stack = one compose: `docker/docker-compose.yml`. Up/down:
  `docker compose --env-file .env -f docker/docker-compose.yml up -d --build` / `... down`.
- **Restart from inside codex-cli:** target named services only —
  `... up -d --build codex-server`. Never `up -d` without service name
  (recreates everything including yourself). Never `--remove-orphans`.
  Ask user before restart unless they explicitly said "restart X".
- Watchdog auto-restarts containers labeled `codex.watchdog=true`. Add label for new sidecars.

## Never

- No dev/staging/prod terminology — single-environment.
