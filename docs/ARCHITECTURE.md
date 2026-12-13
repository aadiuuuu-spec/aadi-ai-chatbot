# Disha — Architecture and Production Readiness

## Product scope

Disha is a Telegram companion for private and group chats. Its capabilities include conversational AI, image understanding, sticker creation and personal sticker packs, group utilities, moderation, virtual economy, games, progress tracking, and saved friend tags.

The Telegram Bot API is the product interface. Vercel hosts the FastAPI webhook and scheduled endpoint. Groq provides model inference. PostgreSQL is the required durable production store; SQLite is suitable only for local development.

## Current-state audit

The current implementation has a large, highly coupled `bot.py` module (about 158 KB) that mixes configuration, persistence, AI calls, Telegram handlers, moderation, games, economy, image rendering, and scheduling.

Critical risks found during source and production-log review:

- The database adapter opens a synchronous PostgreSQL connection for each operation. This blocks the async event loop and creates connection churn.
- The SQLite fallback writes to a deployment-local path. Vercel Functions have read-only deployment filesystems except for temporary scratch storage; that storage is not durable.
- The webhook processes updates directly without a durable update-idempotency ledger. Telegram may redeliver updates after unsuccessful webhook responses.
- The FastAPI webhook starts a PTB background application worker even though it directly calls `process_update`; this lifecycle is not a good fit for short-lived serverless requests.
- Webhook initialization and command-menu publication happen during cold starts.
- The number-game cron implementation is duplicated between `api/index.py` and `api/cron.py`.
- Owner identifiers and some bot identity defaults are embedded in source code.
- Group membership, scheduled-event delivery, and moderation outcomes need stronger lifecycle and audit handling.
- Sticker image processing needs strict download and decoded-image limits.
- Sticker command registration previously attempted to append eight commands to an already full command list, exceeding Telegram's 100-command limit.
- Sticker-pack creation previously treated every sticker-set lookup error as a missing pack.
- No automated regression suite or CI gate existed in the repository at the time of this audit.

## Target architecture

```text
Telegram
  |
  v
FastAPI webhook adapter
  - secret-token verification
  - bounded JSON payload validation
  - update-idempotency claim
  - bounded concurrency
  |
  v
python-telegram-bot application
  |
  +--> AI service --------> Groq API
  +--> Sticker service ---> Pillow + Telegram sticker-set API
  +--> Group service -----> moderation / filters / welcome
  +--> Economy service ---> transactions / XP / levels
  +--> Game service ------> games / scheduled events
  |
  v
PostgreSQL
  - users and profiles
  - chat history
  - groups and memberships
  - economy ledger
  - games and event announcements
  - sticker-pack metadata
  - processed Telegram updates
  - schema migration versions
```

## Recommended stack

- Python 3.12, FastAPI, and python-telegram-bot 22.x: retain the existing supported async stack.
- Managed PostgreSQL with Psycopg 3 async pooling: durable state and bounded database concurrency.
- Groq through a reusable async HTTP client: retain the current provider and centralize timeouts, retries, and rate-limit handling.
- Pillow: retain the existing static sticker renderer; enforce byte and pixel limits before decoding.
- Pytest and mocked Telegram/Groq clients: deterministic tests without external side effects.
- Vercel: retain the current deployment target. Use a separate cron function and never store production state on the function filesystem.

## Module boundaries

```text
api/
  index.py                 FastAPI webhook and health route
  cron.py                  scheduled number-game delivery

disha/
  config/                  validated environment configuration
  database/                pool, migrations, repositories
  telegram/                application factory and handlers
  services/
    ai/                    provider client and conversation service
    stickers/              renderers and pack operations
    moderation/            permission checks and audit records
    economy/               atomic balance and transaction operations
    games/                 game state and event scheduling
  observability/           structured logs and error reporting

tests/
  unit/
  integration/

docs/
  ARCHITECTURE.md
  OPERATIONS.md
```

During migration, `bot.py` and `sticker_studio.py` remain compatibility entry points. Existing commands and database records must remain compatible until each feature has moved and passed regression tests.

## Core data model

| Entity | Important fields | Purpose |
|---|---|---|
| users | id, name, coins, xp, level, streak | Telegram user profile |
| chat_history | chat_id, user_id, role, content, created_at | scoped AI context |
| groups | chat_id, title, status | group lifecycle |
| group_members | chat_id, user_id, display_name, username | group-level identity |
| group_settings | chat_id, setting_key, setting_value | group configuration |
| economy_transactions | id, user_id, delta, reason, actor_id, created_at | auditable coin ledger |
| number_games | chat_id, secret, range, guesses_left, message_id | active game state |
| sticker_packs | user_id, pack_name, status, updated_at | personal pack metadata |
| processed_updates | update_id, status, received_at, completed_at | webhook idempotency |
| schema_migrations | version, applied_at | ordered schema changes |

Coin transfers and game rewards must update balances and write their ledger record in the same database transaction. Update deduplication must be integrated with side-effecting transactions; a standalone "seen update" insert is not enough to guarantee exactly-once effects.

## API surface

- `GET /` — health check.
- `POST /` — Telegram webhook; requires the Telegram secret-token header.
- `POST /setup` — protected webhook registration endpoint.
- `GET /api/cron` — separately deployed scheduled number-game delivery; requires `CRON_SECRET`.

## Security requirements

- All credentials and owner identifiers come from environment configuration.
- Validate webhook secret tokens with constant-time comparison.
- Bound webhook request size and image download/decode dimensions.
- Use parameterized SQL and transactions; never concatenate user data into SQL.
- Restrict moderation actions by verified Telegram admin status and bot permissions.
- Keep destructive group-wide actions disabled by default and require explicit, scoped confirmation plus an audit record.
- Do not log bot tokens, API keys, webhook secrets, private message contents, or downloaded media.
- Keep user conversation history scoped by both chat and user; provide retention and deletion controls.

## Migration sequence

1. Stabilize production: fix command-menu overflow, sticker-pack error classification, duplicate cron routing, and image limits.
2. Add tests and CI before moving handlers.
3. Extract validated configuration and database interfaces while preserving existing SQL behavior.
4. Move schema changes into versioned migrations and require managed PostgreSQL in production.
5. Add update idempotency and transactional economy operations.
6. Extract AI, sticker, moderation, game, and economy services one at a time.
7. Add observability, operational runbooks, load tests, and staged deployment verification.

## Acceptance criteria

- CI passes on every push and pull request.
- No production SQLite fallback.
- Webhook requests are authenticated, bounded, and safely retryable.
- Database operations do not block the event loop.
- Rewards and transfers are atomic and auditable.
- Sticker rendering is tested and rejects oversized input safely.
- Sticker pack errors distinguish missing pack, private-chat onboarding, pack capacity, and transient API failures.
- Cron delivery handles inaccessible groups without retrying them indefinitely.
- Every production change is verified by deployment status, runtime logs, and Telegram end-to-end tests.
