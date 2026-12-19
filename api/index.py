import asyncio
import hmac
import json
import logging
import os
import time

from fastapi import FastAPI, Header, HTTPException, Request
from telegram import Update

from bot import (
    build_application,
    claim_telegram_update,
    claim_telegram_message,
    remember_active_group,
    install_command_mention_middleware,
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
            # The webhook runtime does not execute Application.post_init; install
            # the command callback/mention middleware explicitly after all handlers
            # (including Sticker Studio) have been registered.
            install_command_mention_middleware(candidate)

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

    request_started = time.perf_counter()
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

        # Initialize the application first. build_application() runs init(),
        # which creates/migrates the shared database tables used by the dedupe claim.
        # Claiming before this step causes UndefinedTable on a fresh/migrated DB.
        tg_app = await get_telegram_app()

        # Log only Telegram identifiers (never message text or private content).
        message_payload = (
            payload.get("message")
            or payload.get("edited_message")
            or payload.get("channel_post")
            or payload.get("callback_query", {}).get("message")
            or {}
        )
        chat_id = (message_payload.get("chat") or {}).get("id")
        message_id = message_payload.get("message_id")
        update_id = payload["update_id"]
        log.info(
            "Telegram webhook received update_id=%s chat_id=%s message_id=%s",
            update_id, chat_id, message_id,
        )

        # Telegram may retry webhook deliveries; claim the update ID in the shared
        # database before dispatch so retries and parallel Vercel instances cannot
        # execute the same command twice.
        db_started = time.perf_counter()
        if not await asyncio.to_thread(claim_telegram_update, update_id, tg_app.bot.id):
            log.info(
                "Telegram duplicate update ignored update_id=%s chat_id=%s message_id=%s",
                update_id, chat_id, message_id,
            )
            return {"ok": True, "duplicate": True}

        # Multiple Telegram bot tokens can deliver the same group message to this
        # shared webhook with different update_id values. Deduplicate the original
        # message identity as well, so one command produces one SAM response.
        incoming_message = payload.get("message")
        if incoming_message and chat_id is not None and message_id is not None:
            if not await asyncio.to_thread(claim_telegram_message, chat_id, message_id, tg_app.bot.id):
                log.info(
                    "Telegram duplicate chat message ignored update_id=%s chat_id=%s message_id=%s",
                    update_id, chat_id, message_id,
                )
                return {"ok": True, "duplicate_message": True}

        update = Update.de_json(payload, tg_app.bot)
        message_text = (incoming_message or {}).get("text", "")
        is_ping = bool(message_text and message_text.split(maxsplit=1)[0].split("@", 1)[0].lower() == "/ping")
        # /ping does not need group-directory metadata; avoid a synchronous DB write
        # on the latency-sensitive command path. Other group updates keep tracking.
        if not is_ping:
            await asyncio.to_thread(remember_active_group, update.effective_chat)
        db_ms = (time.perf_counter() - db_started) * 1000
        process_started = time.perf_counter()
        async with update_semaphore:
            await tg_app.process_update(update)
        process_ms = (time.perf_counter() - process_started) * 1000
        total_ms = (time.perf_counter() - request_started) * 1000
        log.info(
            "Telegram webhook processed update_id=%s chat_id=%s message_id=%s ping=%s db_ms=%.1f process_ms=%.1f total_ms=%.1f",
            update_id, chat_id, message_id, is_ping, db_ms, process_ms, total_ms,
        )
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
