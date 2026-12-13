# Disha AI Chatbot

Disha is a Telegram companion bot with AI chat, image understanding, stickers, group tools, virtual economy, games, and user progression.

## Runtime

- Python 3.12+
- FastAPI
- python-telegram-bot 22.x
- PostgreSQL for production
- Groq API for AI responses
- Pillow for image and sticker rendering

## Local setup

1. Create a Python virtual environment.
2. Install dependencies: `pip install -r requirements.txt`.
3. Copy `.env.example` to `.env` and set the required credentials.
4. For local-only development, set `DB_PATH=data/aadi.sqlite3`. For production-like testing, configure a managed PostgreSQL `DATABASE_URL`.
5. Run the polling entry point with `python bot.py`, or run the FastAPI app with an ASGI server using `api.index:app`.

Never commit `.env`, bot tokens, API keys, database credentials, or webhook secrets.

## Required environment variables

- `BOT_TOKEN`
- `GROQ_API_KEY`
- `TELEGRAM_WEBHOOK_SECRET`
- `SETUP_SECRET`
- `CRON_SECRET`
- `OWNER_IDS`

See `.env.example` for the full configuration template.

## Vercel deployment

1. Import `aadiuuuu-spec/aadi-ai-chatbot` into Vercel.
2. Configure the environment variables for Production and Preview separately.
3. Set `DATABASE_URL` to a managed PostgreSQL connection string. Do not use the SQLite fallback for production.
4. Deploy the project.
5. Call the protected setup endpoint with the setup-secret header to register the Telegram webhook.
6. Configure the Vercel Cron schedule to call `/api/cron` with the configured cron authorization header.
7. Verify the deployment, webhook health endpoint, Vercel runtime logs, and Telegram command tests.

The webhook URL defaults to `https://aadi-ai-chatbot.vercel.app/api`. Set `WEBHOOK_URL` if the production domain changes.

## Sticker Studio

- Reply to a user's message with `/q r` to create a quote sticker using that sender's avatar (or initials fallback), display name, and message.
- `/q your text` creates a gradient text sticker.
- `/q red your text`, `/q blue your text`, and other supported color names select a color gradient.
- Reply to a photo with `/sticker` or `/q` to convert it to a static sticker.
- Reply to any static sticker with `/own` to add it to your personal pack.
- `/pack` returns the personal pack link.
- `/stickerhelp` explains the commands in Telegram.

The first time a user saves to a personal pack, they must open Disha privately and send `/start`. Personal-pack operations currently support static stickers; animated and video stickers are not handled by this implementation.

## Tests

Install test dependencies and run:

```bash
pip install -r requirements.txt pytest
pytest -q
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the audit, target design, security requirements, and migration sequence.
