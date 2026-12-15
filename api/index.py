import asyncio
import hmac
import json
import logging
import os

from fastapi import FastAPI, Header, HTTPException, Request
from telegram import Update

from bot import (
    build_application,
    remember_active_group,
    send_auto_number_games,
    set_sam_commands,
)
from sticker_studio import install_sticker_studio

# Avoid logging Telegram API request URLs, which contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

log = logging.getLogger("sam.webhook")
app = FastAPI(title="Sam Telegram Bot")
telegram_app = None
init_lock = asyncio.Lock()
update_semaphore = asyncio.Semaphore(10)
MAX_WEBHOOK_BYTES = 1024 * 1024


async def get_telegram_app():
    global telegram_app
    if telegram_app is not None:
        return telegram_app

    async with init_lock:
        if telegram_app is not None:
            return telegram_app

        # Keep the candidate private until initialization and handler setup finish.
        # This prevents concurrent webhook requests from processing updates on an
        # Application that has been constructed but is not initialized yet.
        candidate = build_application()
        try:
            await candidate.initialize()
            await install_sticker_studio(candidate)

            # Command-menu synchronization is non-critical. A temporary Telegram
            # API failure here must not prevent an initialized bot from handling updates.
            try:
                await set_sam_commands(candidate)
            except Exception:
                log.warning("Could not sync Sam command menu during startup", exc_info=True)
        except Exception:
            try:
                await candidate.shutdown()
            except Exception:
                log.debug("Cleanup after failed Telegram initialization failed", exc_info=True)
            raise

        telegram_app = candidate
        return telegram_app


@app.get("/")
@app.get("/api")
async def health():
    return {"ok": True, "service": "Sam Telegram webhook"}


@app.get("/cron")
@app.get("/api/cron")
async def cron_number_games(
    authorization: str = Header(default=""),
    force: bool = False,
):
    expected = os.getenv("CRON_SECRET", "")
    if not expected or not hmac.compare_digest(
        authorization, f"Bearer {expected}"
    ):
        raise HTTPException(status_code=401, detail="Unauthorized")

    tg_app = build_application()
    await tg_app.initialize()
    try:
        result = await send_auto_number_games(tg_app.bot, force=force)
    finally:
        await tg_app.shutdown()

    return {"ok": True, **result}


@app.post("/")
@app.post("/api")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str = Header(default=""),
):
    expected = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    if not expected or not hmac.compare_digest(
        x_telegram_bot_api_secret_token, expected
    ):
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    try:
        declared_length = request.headers.get("content-length")
        if declared_length and int(declared_length) > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="Webhook payload too large")

        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_WEBHOOK_BYTES:
                raise HTTPException(status_code=413, detail="Webhook payload too large")

        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("update_id"), int):
            raise HTTPException(status_code=400, detail="Invalid Telegram update payload")

        tg_app = await get_telegram_app()
        update = Update.de_json(payload, tg_app.bot)
        remember_active_group(update.effective_chat)
        async with update_semaphore:
            await tg_app.process_update(update)
    except HTTPException:
        raise
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    except Exception:
        log.exception("Telegram update processing failed")
        raise HTTPException(status_code=500, detail="Update processing failed")

    return {"ok": True}


@app.post("/setup")
@app.post("/api/setup")
async def setup_webhook(
    x_setup_secret: str = Header(default=""),
):
    setup_secret = os.getenv("SETUP_SECRET", "")
    webhook_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    if not setup_secret or not hmac.compare_digest(x_setup_secret, setup_secret):
        raise HTTPException(status_code=403, detail="Invalid setup secret")
    if not webhook_secret:
        raise HTTPException(status_code=500, detail="TELEGRAM_WEBHOOK_SECRET is missing")

    tg_app = await get_telegram_app()
    webhook_url = os.getenv("WEBHOOK_URL", "https://aadi-ai-chatbot.vercel.app/api").strip()
    if not webhook_url.startswith("https://"):
        raise HTTPException(status_code=500, detail="WEBHOOK_URL must use HTTPS")
    await tg_app.bot.set_webhook(
        url=webhook_url,
        secret_token=webhook_secret,
        allowed_updates=Update.ALL_TYPES,
    )
    return {"ok": True, "webhook": webhook_url}
