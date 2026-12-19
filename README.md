# Sam AI Chatbot

Sam is a Telegram companion bot with AI chat, image understanding, stickers, group tools, virtual economy, games, and user progression.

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

- Reply to a message with `/q` to create a 512×512 WebP quote sticker; forwarded messages use the original forward attribution when Telegram provides it.
- `/q r` or `/q reply` adds the parent-message preview. SAM uses Telegram's included reply object first, then its retained seven-day group history.
- Quote bubbles accept named colours, six-digit HEX colours, or `random`; for example `/q pink`, `/q r #cbafff`, and `/q white rp`.
- `p`/`png` sends a PNG photo, `i`/`img` sends a PNG document, `c`/`crop` crops replied media, and `s1.5` scales the visible quote.
- `anon`/`hidden` hides sender names in multi-message quote output; use it with the message-count option when a group transcript should not expose names.
- Telegram bold, italic metadata, underline, strike-through, spoiler, code, and link entities are preserved in the quote payload; visible supported styles are drawn in the sticker.
- Sender names use Telegram profile accent or unique-gift colour data when `getChat` exposes it. Otherwise the renderer uses a contrast-safe fallback. Telegram does not expose each viewer's exact app theme or all message-specific text colours to bots.
- `/q your text` creates a gradient text sticker. `/q red your text` and `/q blue your text` select text-sticker colours.
- Reply to a photo with `/sticker` or `/q` to create an image-only sticker.
- `/mmf TOP; BOTTOM` adds adaptive white meme captions with a dark outline to replied images, static stickers, and supported media thumbnails. Use one caption for top-only text; the text after `;` appears at the bottom. The command creates a sticker only and never saves it to a pack.
- Reply to any static sticker with `/own` to add it to your personal pack. `/pack` returns the personal pack link, and `/stickerhelp` explains the commands.

The first time a user saves to a personal pack, they must open Sam privately and send `/start`. Personal-pack operations currently support static stickers; animated and video stickers are not handled by this workflow.

## Chat games and group settings

- /scramble, /guess, and /wordchain start one active chat game per chat; /stopgame ends it and reveals the current answer.
- Group winners receive 30 virtual coins for Scramble and Guess; each accepted Word Chain entry earns 5 coins. Private chats are practice-only and do not award coins.
- Game state is stored in the shared database so active rounds survive Vercel instance restarts.
- Group admins can use /setrules text and /setwelcome text; /setrules with no text clears the saved rules. Use {name} in a welcome template to insert the joining member's display name.
- /lock links enables deletion of member-posted links while exempting admins; /unlock links disables the filter. Sam needs administrator permissions to delete messages.

## Tests

Install test dependencies and run:

```bash
pip install -r requirements.txt pytest
pytest -q
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the audit, target design, security requirements, and migration sequence.
