import asyncio
import hmac
import os

from fastapi import FastAPI, Header, HTTPException
from telegram import Bot

from bot import TOKEN, init, send_auto_number_games

app = FastAPI()


@app.get("/")
@app.get("/api/cron")
async def cron_number_games(authorization: str = Header(default=""), force: bool = False):
    secret = os.getenv("CRON_SECRET", "")
    if not secret or not hmac.compare_digest(authorization, f"Bearer {secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")
    if not TOKEN:
        raise HTTPException(status_code=500, detail="BOT_TOKEN is not configured")

    # The cron only needs database schema initialization and a Telegram Bot
    # client. Building a full PTB Application also constructs every handler and
    # its post-init hooks for no benefit on this one-shot serverless endpoint.
    await asyncio.to_thread(init)
    telegram_bot = Bot(token=TOKEN)
    await telegram_bot.initialize()
    try:
        result = await send_auto_number_games(telegram_bot, force=force)
    finally:
        await telegram_bot.shutdown()
    return {"ok": True, **result}
