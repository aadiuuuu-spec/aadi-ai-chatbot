import hmac
import os
from fastapi import FastAPI, Header, HTTPException
from bot import build_application, send_auto_number_games

app = FastAPI()

@app.get("/")
@app.get("/api/cron")
async def cron_number_games(authorization: str = Header(default=""), force: bool = False):
    secret = os.getenv("CRON_SECRET", "")
    if not secret or not hmac.compare_digest(authorization, f"Bearer {secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")
    tg_app = build_application()
    await tg_app.initialize()
    try:
        result = await send_auto_number_games(tg_app.bot, force=force)
    finally:
        await tg_app.shutdown()
    return {"ok": True, **result}
