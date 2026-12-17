# Sam Bot — Upgrade and Modernization Roadmap

## Scope and compatibility contract

This roadmap applies only to `aadiuuuu-spec/aadi-ai-chatbot`. The Telegram music bot is a separate project and is out of scope.

The code-side display identity is **Sam**. The existing Telegram bot username remains unchanged; changing that username requires a separate BotFather action.

Compatibility requirements:
- Preserve existing database schemas, balances, group settings, and sticker-pack names during migration.
- Preserve existing command names until each has an audited replacement and deprecation path.
- Keep `/own` as an explicit user-triggered save. `/q` must not silently save stickers.
- Do not change economy/game semantics without regression tests and migration notes.
- Do not modify the separate music bot.
- New games will be skill-based and non-wagering; no balance-loss betting mechanics. This is a rule for future game additions, not authorization to silently change existing `/g`, economy, or game behavior.

## Repository findings

- `bot.py` mixes AI prompts, command handlers, group administration, social actions, economy, games, persistence helpers, command-menu generation, and application construction.
- `api/index.py` owns webhook validation, app initialization, and update processing.
- `api/cron.py` owns scheduled number-game delivery.
- `sticker_studio.py` is a separate sticker feature module.
- `command_utils.py` contains shared validation helpers.
- `ui/render.py` and `ui/theme.py` own quote-sticker rendering.
- The current test tree is flat under `tests/` and includes command mentions/utilities, couples, cron, database initialization, group message history/utilities, moderation target resolution, render regressions, Sticker Studio history, and Sticker Studio behavior. The `tests/unit/`, `tests/handlers/`, and `tests/integration/` folders in the target tree are planned structure only; they do not describe the current repository.

The command registry has direct command-to-handler registrations and a group-command dispatcher. Some aliases intentionally share implementations (`/xp` and `/level`, `/t` and `/tag`, `/admins` and `/admin`); they must not be deleted automatically. The repeated `filterlist` entry was redundant and is now normalized before handler registration.

## Research patterns reviewed

These public projects were reviewed for architectural patterns, not copied wholesale:
- BikaHelpBot: modular feature packages, per-chat settings, notes/filters, admin roles, and webhook/polling separation — https://github.com/OfficialBika/BikaHelpBot
- wladmin_bot: PostgreSQL-backed group settings, moderation utilities, anti-spam/captcha, and focused tests — https://github.com/vitabled/wladmin_bot
- SayaRobot: group moderation, filters, notes, and AI support in one product — https://github.com/SayaProject/sayarobot
- python-telegram-bot: supported async `Application` lifecycle and handler patterns — https://github.com/python-telegram-bot/python-telegram-bot
- PTB persistence guidance — https://github.com/python-telegram-bot/python-telegram-bot/wiki/Making-your-bot-persistent

Keep the current PTB/FastAPI/Vercel/PostgreSQL stack unless measurements show a concrete reason to change it. Do not port a Pyrogram/aiogram bot wholesale into this PTB project.

## Command audit policy

Every command must be documented with: handler, scope (private/group/admin/owner), argument grammar, permissions, database tables, side effects, failure messages, tests, and whether it is an alias or legacy entry point.

Target help sections:
1. Start and help — `/start`, `/help`, `/commands`, `/about`, `/info`.
2. AI and media — AI chat, `/waifu`, `/url`, `/google`.
3. Sticker Studio — `/q`, `/sticker`, `/own`, `/pack`, `/stickerhelp`, generated action-sticker commands.
4. Profiles and progression — `/profile`, `/level`, `/xp`, `/rank`, `/streak`, `/leaderboard`, `/top`.
5. Economy — `/bal`, `/daily`, `/work`, `/give`, and existing economy interactions.
6. Games and events — `/g`, `/puzzle`, `/tictactoe`, `/truth`, `/dare`, `/tr`, `/couple`, and existing in-game actions.
7. Moderation — `/kick`, `/ban`, `/unban`, `/mute`, `/unmute`, `/warn`, `/warnings`, `/resetwarns`, `/promote`, `/demote`.
8. Group configuration — rules, filters, blacklist, welcome, approvals, pinning, purge, and reports.
9. Owner and diagnostics — owner-only operations, `/ping`, developer/support information.

Hide a command from the default menu only after checking references from buttons/callbacks and documenting a replacement. Do not advertise placeholder handlers as working features.

## Target architecture

```text
api/
  index.py                 webhook adapter, validation, health
  cron.py                  scheduled event delivery
sam/
  config.py                validated environment configuration
  application.py           PTB application factory and handler wiring
  commands/                registry, help pages, command metadata
  database/                async pool, migrations, repositories
  services/
    ai/                    provider client and conversation service
    stickers/              quote rendering and pack operations
    moderation/            permissions, warnings, anti-spam, audit events
    economy/               atomic ledger and balance operations
    games/                 game state and scheduled events
    groups/                welcome, rules, filters, notes, settings
  handlers/                thin Telegram adapters
  observability/           structured logs and safe error reporting
tests/
  unit/
  handlers/
  integration/
```

Migration is incremental. `bot.py` remains a compatibility facade until each handler has moved and equivalent behavior is covered by regression tests.

## Feature upgrades

### Reliability and security — first priority
- Replace synchronous per-operation PostgreSQL connections inside async handlers with a bounded async pool.
- Require managed PostgreSQL in production; never treat Vercel's local filesystem as durable storage.
- Add webhook update-idempotency with transactionally safe side effects.
- Keep request-size limits, secret validation, and bounded concurrency.
- Centralize Telegram API error handling, retry-after backoff, and safe user-facing messages.
- Move hardcoded owner IDs and defaults into validated environment configuration.
- Add structured moderation audit events without logging private message bodies or secrets.

### Moderation and group management
- Add configurable anti-flood and repeated-message detection with per-group thresholds.
- Add link, forward, and media locks with explicit on/off controls.
- Add warning thresholds with configurable action and clear admin confirmation.
- Consider optional join verification only after permission and accessibility tests.
- Add per-group moderation log destinations.
- Add notes/snippets with media-safe storage references.
- Add welcome/goodbye templates with safe placeholders and preview.
- Add per-command enable/disable controls and export/import of group settings.
- Every moderation action must verify caller admin status, bot permissions, target status, and group scope.

### AI and media
- Centralize provider timeouts, retryable errors, rate-limit handling, and model configuration.
- Scope conversation context by chat and user, bound history, and provide reset/delete controls.
- Add graceful fallback for provider outages and malformed responses.
- Bound media downloads by bytes and decoded pixels.
- Preserve `/q` renderer behavior and `/own` save separation.

### Economy and games
- Use a transaction ledger for all coin changes.
- Make transfers and rewards atomic and idempotent.
- Test insufficient balances, concurrent transfers, duplicate update delivery, and rollback.
- Add safe skill-based games such as word scramble, trivia, and quiz rounds.
- Do not add wagering or mechanics that risk users' saved balances.

### UX and design
- Replace scattered help output with a paginated, categorized command guide.
- Show commands relevant to chat type and user permissions.
- Give concise examples, required permissions, and argument formats.
- Standardize HTML escaping, message-length limits, button labels, and callback expiry.
- Keep each Telegram command menu within the 100-command-per-scope limit.

## Delivery phases and acceptance criteria

### Phase 1 — audit and safe cleanup (current branch)
- Rebrand code-side identity to Sam without changing the Telegram username.
- Normalize command registration and remove duplicate handler registration.
- Publish the command inventory, migration plan, and feature acceptance criteria.
- Add unit tests for command normalization.
- Compile and run the existing suite.

### Phase 2 — core reliability
- Async PostgreSQL pool behind a repository interface.
- Versioned migrations and production database preflight.
- Webhook idempotency and concurrency tests.
- Cron de-duplication and delivery retry policy.
- No schema/data loss in a staging migration test.

### Phase 3 — feature extraction
- Move one domain at a time: stickers, AI, moderation, groups, economy, games.
- Preserve command names and database compatibility.
- Add unit and handler tests before switching each command to its new service.
- Keep a rollback path for each feature migration.

### Phase 4 — new functions and UX
- Add approved group tools and safe games.
- Generate help and Telegram command descriptions from one command catalogue.
- Verify every advertised command against a working handler.
- Add permission-aware menus and actionable error messages.

### Phase 5 — release
- Python compilation, full unit suite, integration suite, and dependency checks.
- GitHub Actions green on the exact merge commit.
- Vercel production deployment reaches READY.
- Verify webhook health, runtime logs, and representative Telegram commands.
- Do not deploy a partially tested refactor.

## Current release status

This branch contains the first cleanup/rebrand slice only. It is not production-ready and must not be merged until CI passes and the next implementation phase is reviewed.