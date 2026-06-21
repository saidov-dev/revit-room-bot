import asyncio
import logging
import sys
from datetime import timedelta
from uuid import uuid4
import pandas as pd
import sqlite3
import time
import os

from aiogram import Bot, Dispatcher, Router, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from fastapi import FastAPI, Request
from yookassa import Configuration, Payment
from my_subscription_handler import my_subscription_handler

# --- Логирование ---
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("bot.log", encoding="utf-8")
    ]
)
logger = logging.getLogger(__name__)

# --- Настройки ---
API_TOKEN = os.getenv("BOT_TOKEN")
PRIVATE_CHANNEL_ID = int(os.getenv("PRIVATE_CHANNEL_ID", "-1000000000000"))

YOOKASSA_SHOP_ID = os.getenv("YOOKASSA_SHOP_ID")
YOOKASSA_SECRET_KEY = os.getenv("YOOKASSA_SECRET_KEY")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")

DOMAIN = "https://your-domain.com"

ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
CHAT_ID = int(os.getenv("CHAT_ID", "-1000000000000"))

PHOTO_PATH = "welcome.jpg"

PRICES = {
    "1": "2500",
    "3": "6000",
    "test": "1"
}
CHANNELS = ["@RevitRev", "@revitmodelss", "@revitfamil", "@mersaldesign"]


Configuration.account_id = YOOKASSA_SHOP_ID
Configuration.secret_key = YOOKASSA_SECRET_KEY

bot = Bot(token=API_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
router = Router()
dp.include_router(router)
dp.include_router(my_subscription_handler)

with sqlite3.connect("subscriptions.db") as conn:
    cursor = conn.cursor()


# --- База данных ---
with sqlite3.connect("subscriptions.db") as conn:
    cursor = conn.cursor()

    # Таблица подписок
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS subscriptions (
        user_id INTEGER PRIMARY KEY,
        subscription_type TEXT,
        end_date TEXT,
        bonus_given INTEGER DEFAULT 0
    )
    """)

    # Таблица одноразовых ссылок
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS access_links (
        uuid TEXT PRIMARY KEY,
        user_id INTEGER,
        created_at TEXT,
        expires_at TEXT,
        is_used INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1
    )
    """)

    # Таблица обработанных платежей
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS processed_payments (
        payment_id TEXT PRIMARY KEY
    )
    """)

    # Платежи, созданные ботом (ожидают вебхук)
    cursor.execute("""
      CREATE TABLE IF NOT EXISTS awaiting_payments (
          payment_id TEXT PRIMARY KEY,
          user_id INTEGER,
          months TEXT,
          created_at TEXT
      )
      """)

    # Платежи без user_id (ожидают привязки)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS pending_payments (
        payment_id TEXT PRIMARY KEY,
        amount TEXT,
        currency TEXT,
        description TEXT,
        created_at TEXT
    )
    """)


    # Индексы
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_processed_payments_pid ON processed_payments(payment_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_subscriptions_end_date ON subscriptions(end_date)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_access_links_user_id ON access_links(user_id)")

    conn.commit()

with sqlite3.connect("subscriptions.db") as conn:
    cursor = conn.cursor()
    try:
        cursor.execute("ALTER TABLE subscriptions ADD COLUMN created_at TEXT")
        conn.commit()
        logger.info("🆕 Добавлена колонка subscriptions.created_at")
    except sqlite3.OperationalError as e:
        # Колонка уже есть — игнорируем
        logger.debug(f"created_at уже существует: {e}")


# --- Webhook ---
app = FastAPI()

@app.get("/")
async def root():
    return {"message": "Revit Room работает!"}


def get_db_connection():
    return sqlite3.connect("subscriptions.db")


# --- Меню ---
async def send_main_menu(target, user_name: str):
    kb = InlineKeyboardBuilder()
    kb.button(text="📦 Тарифы", callback_data="tariffs")
    kb.button(text="📊 Моя подписка", callback_data="my_subscription")
    kb.button(text="🆘 Поддержка", url="https://t.me/solyrose")
    kb.button(
        text="📢 Подписаться на все каналы (скидка 20%)",
        url="https://t.me/addlist/oBvDXs5iw7sxMzFh"
    )

    if hasattr(target, "from_user"):
        user_id = target.from_user.id
    elif hasattr(target, "message") and hasattr(target.message, "from_user"):
        user_id = target.message.from_user.id
    else:
        user_id = None

    if user_id == ADMIN_ID:
        kb.button(text="📥 Экспорт подписок (Excel)", callback_data="export_subscriptions")
        #kb.button(text="➕ Импорт ID: +1 мес", callback_data="admin_import_ids")
    kb.adjust(1)

    welcome_text = (
        f"<b>Привет, {user_name}! 👋</b>\n\n"
        "Ты в <b>Revit Room</b> — месте, где ты не один 🦾\n\n"
        "🔐 Получи доступ к закрытым материалам\n"
        "👇 Выбери нужное ниже:\n\n"
        "<i>✨ Подпишись на все каналы — и получи 20% скидку</i>"
    )

    photo = FSInputFile(PHOTO_PATH)
    if isinstance(target, Message):
        await target.answer_photo(photo, caption=welcome_text, reply_markup=kb.as_markup())
    elif isinstance(target, CallbackQuery):
        await target.message.answer_photo(photo, caption=welcome_text, reply_markup=kb.as_markup())


@router.callback_query(F.data == "admin_import_ids")
async def admin_import_ids(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return await callback.answer("⛔ Нет доступа", show_alert=True)

    try:
        with open("ids.txt", "r", encoding="utf-8") as f:
            ids_block = f.read()
    except Exception as e:
        return await callback.message.answer(f"❌ Не могу прочитать ids.txt: {e}")

    # переиспользуем вашу логику bulk_extend:
    user_ids = []
    for line in ids_block.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            user_ids.append(int(line))
        except:
            pass

    if not user_ids:
        return await callback.message.answer("Не нашёл валидных user_id в ids.txt")

    conn = get_db_connection()
    cur = conn.cursor()
    now = datetime.utcnow()
    plus_30 = timedelta(days=30)
    ins = ext = 0

    for uid in user_ids:
        cur.execute("SELECT end_date FROM subscriptions WHERE user_id = ?", (uid,))
        row = cur.fetchone()
        if row and row[0]:
            try:
                current_end = datetime.fromisoformat(row[0])
            except Exception:
                current_end = now
            base = current_end if current_end > now else now
            new_end = (base + plus_30).isoformat()
            cur.execute("""
                UPDATE subscriptions
                SET end_date = ?, subscription_type = ?, created_at = COALESCE(created_at, ?)
                WHERE user_id = ?
            """, (new_end, "1", now.isoformat(), uid))
            ext += 1
        else:
            new_end = (now + plus_30).isoformat()
            cur.execute("""
                INSERT INTO subscriptions (user_id, subscription_type, end_date, created_at)
                VALUES (?, ?, ?, ?)
            """, (uid, "1", new_end, now.isoformat()))
            ins += 1

    conn.commit()
    conn.close()
    await callback.message.answer(f"✅ Импорт завершён. Новых: {ins}, продлено: {ext}, всего: {len(user_ids)}")

# --- Тарифы ---
@router.callback_query(lambda c: c.data == "tariffs")
async def show_tariffs(callback: CallbackQuery):
    await callback.message.delete()
    user_id = callback.from_user.id

    unsubscribed = []
    for ch in CHANNELS:
        try:
            member = await bot.get_chat_member(ch, user_id)
            if member.status not in ["member", "administrator", "creator"]:
                unsubscribed.append(ch)
        except:
            unsubscribed.append(ch)

    discount = len(unsubscribed) == 0
    base_1 = int(PRICES["1"])
    base_3 = int(PRICES["3"])

    label_1 = f"🗓 1 мес. — {base_1}₽"
    label_3 = f"📆 3 мес. — {base_3}₽"

    discount_line = ""
    if discount:
        label_1 += f" → {int(base_1 * 0.8)}₽ со скидкой"
        label_3 += f" → {int(base_3 * 0.8)}₽ со скидкой"
        discount_line = "🎉 Скидка 20% применена!\n\n"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label_1, callback_data="subscribe_1")],
        [InlineKeyboardButton(text=label_3, callback_data="subscribe_3")],
        #[InlineKeyboardButton(text="🧪 Тест за 1₽", callback_data="subscribe_test")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_start")]
    ])
    await callback.message.answer(discount_line + "Выберите срок подписки:", reply_markup=kb)

from aiogram.filters import CommandStart

@router.callback_query(F.data == "back_to_start")
async def back_to_start(callback: CallbackQuery):
    await callback.message.delete()
    await send_main_menu(callback, callback.from_user.first_name)


@router.message(CommandStart())
async def cmd_start(message: Message):
    await send_main_menu(message, message.from_user.first_name)


async def give_bonus_months_to_existing_users():
    conn = sqlite3.connect("subscriptions.db")
    cursor = conn.cursor()

    # Дата отсечения — только те, кто был до 1 августа 2025
    cutoff_date = datetime(2025, 8, 1).isoformat()

    cursor.execute("""
        SELECT user_id, end_date FROM subscriptions
        WHERE bonus_given = 0 AND created_at < ?
    """, (cutoff_date,))
    users = cursor.fetchall()

    updated = 0
    for user_id, end_date_str in users:
        try:
            end_date = datetime.fromisoformat(end_date_str)
            new_end_date = end_date + timedelta(days=60)
            cursor.execute("""
                UPDATE subscriptions
                SET end_date = ?, bonus_given = 1
                WHERE user_id = ?
            """, (new_end_date.isoformat(), user_id))
            logger.info(f"🎁 Выдано +2 мес. пользователю {user_id}")
            updated += 1
        except Exception as e:
            logger.warning(f"Ошибка при обновлении подписки {user_id}: {e}")

    conn.commit()
    conn.close()
    logger.info(f"🎁 Бонус выдан {updated} пользователям")



async def create_payment(user_id: int, months: str, amount: str, payment_message_id: int = None):
    metadata = {
        "user_id": user_id,
        "months": months,
        "secret": WEBHOOK_SECRET
    }
    if payment_message_id:
        metadata["payment_message_id"] = str(payment_message_id)

    # 1️⃣ Создаём платёж
    payment = Payment.create({
        "amount": {"value": amount, "currency": "RUB"},
        "confirmation": {
            "type": "redirect",
            "return_url": "https://t.me/revitroom_bot"
        },
        "capture": True,
        "description": f"Подписка на {months} мес.",
        "receipt": {
            "customer": {
                "email": f"{user_id}@botmail.fake"
            },
            "items": [{
                "description": f"Подписка на {months} мес.",
                "quantity": 1,
                "amount": {"value": amount, "currency": "RUB"},
                "vat_code": 1
            }]
        },
        "metadata": metadata
    }, uuid4())

    # 2️⃣ Сохраняем в awaiting_payments
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            INSERT OR REPLACE INTO awaiting_payments (payment_id, user_id, months, created_at)
            VALUES (?, ?, ?, ?)
        """, (payment.id, user_id, months, datetime.now().isoformat()))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning(f"Не удалось сохранить awaiting_payments: {e}")

    return payment.id, payment.confirmation.confirmation_url


@router.callback_query(lambda c: c.data.startswith("subscribe_"))
async def process_subscription(callback: CallbackQuery):
    months = callback.data.split("_")[1]
    price = PRICES.get(months)
    if not price:
        await callback.message.answer("❌ Ошибка. Тариф не найден.")
        return

    # Применение скидки
    discount = await asyncio.gather(*(bot.get_chat_member(ch, callback.from_user.id) for ch in CHANNELS))
    if all(m.status in ["member", "administrator", "creator"] for m in discount if hasattr(m, "status")):
        price_float = float(price) * 0.8
        if price_float < 1:
            price_float = 1.00
        price = str(round(price_float, 2))

    # Отправляем сообщение со ссылкой
    msg = await callback.message.answer("💳 Генерируем ссылку на оплату...")

    # Генерируем оплату с ID сообщения
    payment_id, url = await create_payment(
        user_id=callback.from_user.id,
        months=months,
        amount=price,
        payment_message_id=msg.message_id
    )

    # Редактируем сообщение, вставляя URL
    await msg.edit_text(f"💳 Оплата через YooKassa:\n{url}")

    # Удаляем сообщение через 5 минут
    asyncio.create_task(delete_message_after_delay(chat_id=callback.from_user.id, message_id=msg.message_id, delay=300))


from datetime import datetime


async def subscription_checker():
    while True:
        now = datetime.now().isoformat()

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT user_id FROM subscriptions WHERE end_date < ?", (now,))
        rows = cursor.fetchall()

        for row in rows:
            user_id = row[0]
            try:
                member = await bot.get_chat_member(PRIVATE_CHANNEL_ID, user_id)
                if member.status not in ["administrator", "creator"]:
                    # 🔒 Удаляем из канала
                    try:
                        await bot.ban_chat_member(PRIVATE_CHANNEL_ID, user_id)
                        await bot.unban_chat_member(PRIVATE_CHANNEL_ID, user_id)
                        logger.info(f"🚫 Удалён из канала: {user_id}")
                    except Exception as e:
                        logger.warning(f"❌ Не удалось удалить из канала {user_id}: {e}")

                    # 💬 Удаляем из чата
                    try:
                        await bot.ban_chat_member(CHAT_ID, user_id)
                        await bot.unban_chat_member(CHAT_ID, user_id)
                        logger.info(f"🚫 Удалён из чата: {user_id}")
                    except Exception as e:
                        logger.warning(f"❌ Не удалось удалить из чата {user_id}: {e}")

                    # Уведомление пользователю
                    kb = InlineKeyboardMarkup(inline_keyboard=[
                        [InlineKeyboardButton(text="🔁 Продлить", callback_data="tariffs")]
                    ])
                    try:
                        msg = await bot.send_message(
                            chat_id=user_id,
                            text="⛔ Ваша подписка завершена. Доступ к материалам закрыт.\n\nЧтобы вернуться — оформите новую подписку 👇",
                            reply_markup=kb
                        )
                        asyncio.create_task(delete_message_after_delay(user_id, msg.message_id, 86400))
                    except Exception as e:
                        logger.warning(f"❌ Не удалось отправить уведомление {user_id}: {e}")

                    # Удаление из БД
                    cursor.execute("DELETE FROM subscriptions WHERE user_id = ?", (user_id,))
                    conn.commit()
                else:
                    logger.info(f"⏭ Пропущен {user_id} — администратор канала")
            except Exception as e:
                logger.warning(f"❌ Не удалось обработать пользователя {user_id}: {e}")

        conn.close()
        await asyncio.sleep(1800)  # каждые 30 минут

from aiogram import types
from aiogram.filters import Command
from datetime import datetime

@router.message(Command("bulk_extend"))
async def bulk_extend(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return await message.reply("⛔ Нет доступа")

    # формат: /bulk_extend \n <id1> \n <id2> ...
    parts = message.text.split('\n', 1)
    if len(parts) < 2:
        return await message.reply("Формат:\n/bulk_extend\n<user_id>\n<user_id>\n...")

    ids_block = parts[1]
    user_ids = []
    for line in ids_block.splitlines():
        line = line.strip()
        if not line: continue
        try:
            user_ids.append(int(line))
        except:
            pass

    if not user_ids:
        return await message.reply("Не нашёл валидных user_id.")

    conn = get_db_connection()
    cur = conn.cursor()
    now = datetime.utcnow()
    plus_30 = timedelta(days=30)
    ins, ext = 0, 0

    for uid in user_ids:
        cur.execute("SELECT end_date FROM subscriptions WHERE user_id = ?", (uid,))
        row = cur.fetchone()
        if row and row[0]:
            try:
                current_end = datetime.fromisoformat(row[0])
            except Exception:
                current_end = now
            base = current_end if current_end > now else now
            new_end = (base + plus_30).isoformat()
            cur.execute("""
                UPDATE subscriptions
                SET end_date = ?, subscription_type = ?, created_at = COALESCE(created_at, ?)
                WHERE user_id = ?
            """, (new_end, "1", now.isoformat(), uid))
            ext += 1
        else:
            new_end = (now + plus_30).isoformat()
            cur.execute("""
                INSERT INTO subscriptions (user_id, subscription_type, end_date, created_at)
                VALUES (?, ?, ?, ?)
            """, (uid, "1", new_end, now.isoformat()))
            ins += 1

    conn.commit()
    conn.close()
    await message.reply(f"✅ Готово. Новых: {ins}, продлено: {ext}, всего: {len(user_ids)}")

@router.message(Command("getchatid"))
async def get_chat_id(message: Message):
    await message.answer(f"Chat ID: <code>{message.chat.id}</code>", parse_mode="HTML")

@router.message(Command("myid"))
async def get_my_id(message: Message):
    await message.answer(f"Твой Telegram ID: <code>{message.from_user.id}</code>", parse_mode="HTML")


async def reminder_notifier():
    while True:
        now = datetime.now()
        target_date = (now + timedelta(days=3)).date().isoformat()

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT user_id, end_date FROM subscriptions")
        rows = cursor.fetchall()
        conn.close()

        for user_id, end_date_str in rows:
            try:
                end_date = datetime.fromisoformat(end_date_str)
                if end_date.date().isoformat() == target_date:
                    kb = InlineKeyboardMarkup(inline_keyboard=[
                        [InlineKeyboardButton(text="🔁 Продлить", callback_data="tariffs")]
                    ])
                    msg = await bot.send_message(
                        chat_id=user_id,
                        text="⏰ Ваша подписка истекает через 3 дня!\nПродлите доступ, чтобы не потерять материалы 💡",
                        reply_markup=kb
                    )
                    asyncio.create_task(delete_message_after_delay(user_id, msg.message_id, 86400))  # Удалить через 24 ч
            except Exception as e:
                logger.warning(f"❌ Не удалось отправить напоминание {user_id}: {e}")

        await asyncio.sleep(86400)  # 24 часа


@dp.callback_query(F.data == "export_subscriptions")
async def export_subscriptions_excel(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ У вас нет доступа", show_alert=True)
        return

    conn = sqlite3.connect("subscriptions.db")
    cursor = conn.cursor()
    cursor.execute("SELECT user_id, subscription_type, end_date FROM subscriptions")
    results = cursor.fetchall()
    conn.close()

    if not results:
        await callback.message.answer("📭 Нет активных подписок.")
        await callback.answer()
        return

    data = []
    now = datetime.utcnow()

    for user_id, tariff, end_date in results:
        try:
            user = await bot.get_chat(user_id)
            username = f"@{user.username}" if user.username else user.full_name
        except:
            username = f"ID {user_id}"

        try:
            dt = datetime.fromisoformat(end_date)
            days_left = (dt - now).days
            days_left_str = f"{days_left} дней" if days_left >= 0 else "⛔️ Истекла"
        except:
            dt = None
            days_left_str = "?"

        data.append({
            "Username": username,
            "User ID": user_id,
            "Тариф": tariff,
            "Дата окончания": end_date,
            "Осталось": days_left_str
        })

    # Сортировка по дате окончания подписки
    data.sort(key=lambda x: x["Дата окончания"])

    df = pd.DataFrame(data)
    file_path = "subscriptions_report.xlsx"
    df.to_excel(file_path, index=False)

    await callback.message.answer_document(
        document=FSInputFile(file_path),
        caption="📦 Отчёт по подпискам"
    )
    await callback.answer()






async def delete_message_after_delay(chat_id, message_id, delay):
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id, message_id)
        logger.info(f"💬 Сообщение {message_id} удалено у {chat_id} спустя {delay} сек")
    except Exception as e:
        logger.warning(f"Не удалось удалить сообщение {message_id} у {chat_id}: {e}")



## --- Доступ ---
@app.post("/yookassa/webhook")
async def yookassa_webhook(request: Request):
    payload = await request.json()
    logger.warning(f"Webhook payload: {payload}")

    # 🔐 Логируем IP-адрес отправителя
    client_ip = request.client.host
    logger.info(f"📡 Webhook получен с IP: {client_ip}")

    # 1) Фильтруем нерелевантные события
    if payload.get("event") != "payment.succeeded":
        logger.info("🔕 Пропущен webhook — это не payment.succeeded")
        return {"status": "ignored"}

    payment_obj = payload.get("object", {}) or {}
    payment_id = payment_obj.get("id")
    if not payment_id:
        logger.error("❌ payment_id не найден в webhook")
        return {"error": "payment_id not found"}

    if not payment_obj.get("paid", False):
        logger.warning(f"❌ Платёж {payment_id} не завершён (paid == false) — пропускаем")
        return {"status": "not paid"}

    # 2) Работа с БД (один коннект на всё)
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        # 2.1) Дедуп
        cursor.execute("SELECT 1 FROM processed_payments WHERE payment_id = ?", (payment_id,))
        if cursor.fetchone():
            logger.info(f"⚠️ Платёж {payment_id} уже был обработан — пропускаем")
            return {"status": "already processed"}

        # 2.2) Отмечаем как обработанный (до дальнейших шагов, чтобы не обработать дважды при повторном вебхуке)
        cursor.execute("INSERT INTO processed_payments (payment_id) VALUES (?)", (payment_id,))
        conn.commit()

        # 2.3) Валюта (принимаем RUB и RUR)
        amount = payment_obj.get("amount", {}) or {}
        currency = amount.get("currency")
        if currency not in ("RUB", "RUR"):
            logger.error(f"❌ Неподдерживаемая валюта: {currency}")
            return {"error": f"unsupported currency {currency}"}

        # 3) Достаём metadata
        metadata = payment_obj.get("metadata", {}) or {}
        user_id = metadata.get("user_id")
        payment_message_id = metadata.get("payment_message_id")
        months = metadata.get("months", "1")

        # 3.1) Если metadata пустая — пытаемся восстановить по awaiting_payments
        if not user_id:
            cursor.execute("SELECT user_id, months FROM awaiting_payments WHERE payment_id = ?", (payment_id,))
            row = cursor.fetchone()
            if row:
                user_id, months = row[0], row[1]
                logger.info(f"🔄 Восстановлен user_id={user_id} из awaiting_payments для payment_id={payment_id}")

        # 3.2) Если всё ещё нет user_id — уходим в pending и алертим админа
        if not user_id:
            cursor.execute("""
                INSERT OR IGNORE INTO pending_payments (payment_id, amount, currency, description, created_at)
                VALUES (?, ?, ?, ?, ?)
            """, (
                payment_id,
                amount.get("value"),
                currency,
                payment_obj.get("description", ""),
                datetime.now().isoformat()
            ))
            conn.commit()
            try:
                await bot.send_message(
                    chat_id=ADMIN_ID,
                    text=(
                        "⚠️ Пришёл платёж без user_id и он не найден в awaiting_payments\n"
                        f"ID: <code>{payment_id}</code>\n"
                        f"Сумма: {amount.get('value')} {currency}\n"
                        f"Описание: {payment_obj.get('description','')}\n\n"
                        f"Чтобы активировать: /activate <user_id> 1 {payment_id}"
                    )
                )
            except Exception as e:
                logger.warning(f"Не удалось уведомить админа: {e}")
            return {"status": "pending_user"}

        # 4) Нормализуем значения
        try:
            user_id = int(user_id)
        except Exception:
            logger.error(f"❌ Невалидный user_id: {user_id}")
            return {"error": "invalid user_id"}

        # months может прийти строкой ('1','3','test')
        months_str = str(months)
        months_int = 1 if months_str == "test" else int(months_str)

        # 5) Если уже активная подписка — не выдаём повторно
        cursor.execute("SELECT end_date FROM subscriptions WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        if row:
            try:
                existing_end = datetime.fromisoformat(row[0])
                if existing_end > datetime.now():
                    logger.warning(f"⚠️ У пользователя {user_id} уже есть подписка до {existing_end}. Повторная ссылка не выдана.")
                    try:
                        msg = await bot.send_message(
                            chat_id=user_id,
                            text="ℹ️ У вас уже есть активная подписка.\nЕсли возникли вопросы — @solyrose"
                        )
                        asyncio.create_task(delete_message_after_delay(user_id, msg.message_id, 60))
                    except Exception as e:
                        logger.warning(f"❌ Не удалось отправить уведомление: {e}")
                    return {"status": "already_subscribed"}
            except Exception as e:
                logger.warning(f"⚠️ Ошибка обработки даты подписки: {e}")

        # 6) Сохраняем / продлеваем подписку
        new_end = (datetime.now() + timedelta(days=30 * months_int)).isoformat()
        cursor.execute("""
            INSERT INTO subscriptions (user_id, subscription_type, end_date, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                subscription_type=excluded.subscription_type,
                end_date=excluded.end_date
        """, (user_id, months_str, new_end, datetime.now().isoformat()))

        # 6.1) Чистим очередь ожидания — платёж успешно обработан
        try:
            cursor.execute("DELETE FROM awaiting_payments WHERE payment_id = ?", (payment_id,))
        except Exception as e:
            logger.warning(f"Не удалось удалить из awaiting_payments: {e}")

        conn.commit()

    finally:
        conn.close()

    # 7) Выдаём одноразовую ссылку в канал (без ограничения по времени, но 1 использование)
    try:
        invite_link_obj = await bot.create_chat_invite_link(
            chat_id=PRIVATE_CHANNEL_ID,
            expire_date=int(time.time()) + 86400,  # 24 часа
            member_limit=1  # одно использование
        )
        invite_link = invite_link_obj.invite_link

        # Сообщение пользователю
        text = (
            "✅ Оплата получена! Вот ваша одноразовая ссылка для доступа:\n"
            f"<a href=\"{invite_link}\">{invite_link}</a>\n"
            "<i>(Ссылка действует без ограничения по времени и срабатывает один раз)</i>"
        )
        sent_msg = await bot.send_message(chat_id=user_id, text=text, parse_mode="HTML")

        # 🔔 Сообщение админу
        try:
            user = await bot.get_chat(user_id)
            uname = ("@" + user.username) if getattr(user, "username", None) else (user.full_name or str(user_id))
        except Exception:
            uname = f"ID {user_id}"

        admin_text = (
            "💸 <b>Оплата подтверждена</b>\n"
            f"Пользователь: <b>{uname}</b> (<code>{user_id}</code>)\n"
            f"Тариф: <b>{months_str}</b> мес.\n"
            f"Сумма: {amount.get('value')} {currency}\n"
            f"Payment ID: <code>{payment_id}</code>"
        )
        await bot.send_message(ADMIN_ID, admin_text)

        # чистим сообщения (но ссылку НЕ ревокаем)
        if payment_message_id:
            try:
                asyncio.create_task(delete_message_after_delay(user_id, int(payment_message_id), 300))
            except Exception:
                pass
        asyncio.create_task(delete_message_after_delay(user_id, sent_msg.message_id, 86400))  # 24 часа

        logger.info(f"✅ Ссылка успешно отправлена пользователю {user_id}")
        return {"status": "ok"}


    except Exception as e:
        logger.error(f"❌ Не удалось отправить сообщение пользователю {user_id}: {e}")
        try:
            await bot.send_message(
                chat_id=ADMIN_ID,
                text=f"❌ Ошибка при отправке ссылки user_id={user_id}\nПричина: {e}"
            )
        except Exception as admin_err:
            logger.warning(f"⚠️ Не удалось отправить сообщение админу: {admin_err}")
        return {"error": "message_send_failed"}


async def cleanup_payments():
    while True:
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            # awaiting_payments старше 1 дня — удаляем
            cur.execute("""
                DELETE FROM awaiting_payments
                WHERE datetime(created_at) < datetime('now', '-1 day')
            """)
            # pending_payments старше 30 дней — удаляем
            cur.execute("""
                DELETE FROM pending_payments
                WHERE datetime(created_at) < datetime('now', '-30 day')
            """)
            conn.commit()
            conn.close()
            logger.info("🧹 cleanup_payments: старые записи удалены")
        except Exception as e:
            logger.warning(f"cleanup_payments: {e}")
        await asyncio.sleep(86400)  # раз в сутки


async def deactivate_link_delayed(link_id: str):
    await asyncio.sleep(300)

    import os
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    DB_PATH = os.path.join(BASE_DIR, "subscriptions.db")

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE access_links SET is_used = 1, is_active = 0 WHERE uuid = ?", (link_id,))
    conn.commit()
    conn.close()

import uvicorn


# --- Запуск ---
async def main():
    logger.info("Бот и API запускаются...")
    await bot.delete_webhook(drop_pending_updates=True)
    asyncio.create_task(subscription_checker())
    asyncio.create_task(reminder_notifier())
    asyncio.create_task(cleanup_payments())

    loop = asyncio.get_event_loop()

    # aiogram запуск
    bot_task = loop.create_task(dp.start_polling(bot))

    # FastAPI запуск через uvicorn
    config = uvicorn.Config(app, host="0.0.0.0", port=8000, loop="asyncio", log_level="info")
    server = uvicorn.Server(config)
    api_task = loop.create_task(server.serve())

    await asyncio.gather(bot_task, api_task)

async def startup():
    await give_bonus_months_to_existing_users()
    await main()

if __name__ == "__main__":
    asyncio.run(startup())
