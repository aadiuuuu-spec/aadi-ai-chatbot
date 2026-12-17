# Sam — Architecture and Production Readiness

## Runtime overview

Sam is a Telegram bot served through FastAPI on Vercel. The runtime uses Python 3.12, python-telegram-bot 22.x, PostgreSQL, Groq, and Pillow. Local development may use SQLite; Vercel must use the shared PostgreSQL database.

## Current repository layout

```text
.env.example                 documented environment variables
.github/
  workflows/
    tests.yml                compile, unit tests, and visual preview CI
    number-game.yml          scheduled group number event
README.md                    setup and command documentation
.python-version              pinned Python runtime
api/
  index.py                   authenticated Telegram webhook
  cron.py                    lightweight scheduled number-game delivery
assets/
  emoji/                     rendered emoji image assets
  fonts/                     bundled Unicode fallback fonts and licenses
bot.py                       current command/application core
command_utils.py             shared parsing and Telegram error helpers
docs/
  ARCHITECTURE.md             current runtime and repository architecture
  UPGRADE_ROADMAP.md          staged modernization plan
requirements.txt              Python dependencies
scripts/
  render_nested_reply_previews.py  deterministic nested-reply PNG previews
sticker_studio.py             /q, /sticker, /own, /pack and related handlers
tests/
  conftest.py
  test_bot_regressions.py
  test_command_mentions.py
  test_command_utils.py
  test_couples.py
  test_cron_api.py
  test_database_init.py
  test_group_message_history.py
  test_group_utilities.py
  test_moderation_target_resolution.py
  test_render_regressions.py
  test_sticker_history_regressions.py
  test_sticker_studio.py
  test_visual_name_fallback.py
ui/
  render.py                   reusable sticker/quote rendering
  theme.py                    renderer theme constants
vercel.json                   serverless routing and cron schedule
```

## Current implementation

- The webhook validates Telegram's secret header and bounds the request body.
- The webhook initializes the Telegram application before accessing database tables.
- Telegram update IDs are claimed atomically in processed_telegram_updates before dispatch, preventing the same update from being processed twice across instances when the shared PostgreSQL database is configured.
- Webhook logs record update, chat, and message identifiers only; message text and private content are not logged.
- A bounded semaphore limits concurrent update dispatch within each function instance.
- The Sticker Studio is separated from the main command module and has dedicated rendering and command tests.
- Group quote history retains message text, Telegram formatting entities, and available forward/sender attribution in `group_messages` for seven days; both PostgreSQL and local SQLite schemas are migrated additively.
- The CI workflow compiles Python sources, runs Sticker Studio regression tests, runs the full pytest suite, and generates visual nested-reply previews from `scripts/render_nested_reply_previews.py`.
- Preview images are generated under `artifacts/` for CI upload; they are generated outputs, not source files, and are ignored by Git.
- The Telegram command menu is deduplicated and capped at Telegram's 100-command limit.
- The production runtime fails fast if DATABASE_URL is missing rather than silently using instance-local SQLite.

## Known technical debt

1. bot.py is still a large, tightly coupled module containing configuration, database access, conversation logic, games, moderation, group utilities, and image-card generation.
2. PostgreSQL access currently uses synchronous Psycopg connections from async handlers. This can block the event loop and creates connection churn under load.
3. Database schema creation and incremental column changes are embedded in init(); there is no versioned migration runner yet.
4. Some handlers still call Telegram reply methods directly. A timeout can have an ambiguous delivery outcome, so automatic second-message fallbacks must be avoided unless Telegram definitively rejected the original request.
5. The webhook idempotency ledger is a separate claim before handler execution. It prevents duplicate update dispatch, but it does not make arbitrary multi-step side effects transactional or exactly-once if a process crashes after claiming an update.
6. Automated tests use mocked Telegram and database objects. They do not replace live Telegram group/DM tests or production database verification.

## Stabilization rules

- Preserve existing command names, aliases, owner permissions, database records, and sticker-pack ownership.
- Do not delete or reset production tables during cleanup.
- Keep one authoritative handler registration for each command in each handler group.
- Do not retry a Telegram send after a timeout unless the send outcome is known; the original send may already have succeeded.
- Keep logs limited to operational identifiers and error stages. Never log bot tokens, API keys, webhook secrets, or private message contents.
- Require PostgreSQL in Vercel; use SQLite only for local development and tests.
- Keep music-bot repositories and deployments outside this project scope.

## Planned modularization

Refactor incrementally, not as a single rewrite:

1. Extract validated configuration into sam/config.py.
2. Extract the database adapter and schema migrations into sam/database.py, preserving existing SQL and table contents.
3. Move AI/conversation handling into sam/ai.py.
4. Move moderation and group tools into sam/group_tools.py.
5. Move games and economy into separate modules.
6. Keep bot.py as a compatibility entry point while each module is moved and covered by tests.
7. Add mocked webhook tests for duplicate update IDs, Telegram send timeouts, and command dispatch before changing production routing.

## Production verification checklist

- GitHub Actions compile and full pytest suite pass.
- Vercel deployment reaches READY on the intended production commit.
- Runtime logs show webhook update IDs and duplicate claims without message contents.
- One /q command produces one sticker; /q r produces one quote sticker.
- One ordinary group message mentioning Sam produces one AI response.
- /start, /menu, /help, moderation, games, and private-chat commands are tested in Telegram.
- PostgreSQL remains connected and existing user/group/economy data remains intact.
