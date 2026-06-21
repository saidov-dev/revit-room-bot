# access_server.py
from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
import sqlite3
from datetime import datetime
import time, os

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

# Читаем конфиг из переменных окружения (см. шаг 3)
API_TOKEN = os.getenv("BOT_TOKEN")
PRIVATE_CHANNEL_ID = int(os.getenv("PRIVATE_CHANNEL_ID", "-1002345595019"))

if not API_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

bot = Bot(token=API_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
app = FastAPI()

def get_db():
    return sqlite3.connect("subscriptions.db")

@app.get("/access/{link_id}")
async def access_protected_content(link_id: str):
    try:
        conn = get_db()
        cur = conn.cursor()

        cur.execute("SELECT user_id, is_active FROM access_links WHERE uuid = ?", (link_id,))
        row = cur.fetchone()
        if not row:
            conn.close()
            raise HTTPException(status_code=404, detail="Ссылка не найдена")

        user_id, is_active = row
        if not is_active:
            conn.close()
            raise HTTPException(status_code=403, detail="Ссылка отключена")

        cur.execute("SELECT end_date FROM subscriptions WHERE user_id = ?", (user_id,))
        sub_row = cur.fetchone()
        if not sub_row:
            conn.close()
            raise HTTPException(status_code=403, detail="Подписка не найдена")

        end_date_iso = sub_row[0]
        try:
            end_dt = datetime.fromisoformat(end_date_iso)
        except Exception:
            conn.close()
            raise HTTPException(status_code=500, detail="Некорректный формат даты подписки")

        if datetime.now() > end_dt:
            conn.close()
            raise HTTPException(status_code=403, detail="Подписка истекла")

        # Генерим одноразовую ссылку на канал (5 минут, 1 использование)
        invite = await bot.create_chat_invite_link(
            chat_id=PRIVATE_CHANNEL_ID,
            expire_date=int(time.time()) + 300,
            member_limit=1
        )
        conn.close()
        return RedirectResponse(invite.invite_link)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ошибка доступа: {e}")
