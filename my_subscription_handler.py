from aiogram import Router, types, Bot
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
import sqlite3
from datetime import datetime, date
import asyncio

my_subscription_handler = Router()

# 🔗 Список каналов
CHANNELS = [
    "@RevitRev",
    "@revitmodelss",
    "@revitfamil",
    "@mersaldesign"
]

# ✅ Проверка подписки на канал
async def is_user_subscribed(bot: Bot, user_id: int, channel: str) -> bool:
    try:
        member = await bot.get_chat_member(channel, user_id)
        return member.status in ["member", "administrator", "creator"]
    except Exception:
        return False

# ✅ Проверка, подписан ли на все каналы
async def has_discount(bot: Bot, user_id: int) -> bool:
    results = await asyncio.gather(*(is_user_subscribed(bot, user_id, ch) for ch in CHANNELS))
    return all(results)

# 🔧 Клавиатура с кнопкой "Назад" (и "Тарифы", если нужно)
def build_back_keyboard(include_tariffs=False) -> InlineKeyboardMarkup:
    buttons = [[InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_start")]]
    if include_tariffs:
        buttons.insert(0, [InlineKeyboardButton(text="📦 Перейти к тарифам", callback_data="tariffs")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# 🔧 Ответ с клавиатурой
async def reply_with_back(callback: CallbackQuery, text: str, include_tariffs=False):
    try:
        await callback.message.delete()
    except Exception:
        pass

    await callback.message.answer(
        text,
        reply_markup=build_back_keyboard(include_tariffs),
        parse_mode="HTML"
    )

# 📊 Основной хендлер подписки
@my_subscription_handler.callback_query(lambda c: c.data == "my_subscription")
async def check_subscription(callback: CallbackQuery):
    user_id = callback.from_user.id
    bot: Bot = callback.bot

    # Проверка скидки
    discount = await has_discount(bot, user_id)
    discount_text = (
        "\n\n✅ <b>У вас активна скидка 20%</b> — вы подписаны на все каналы!"
        if discount else
        "\n\n💡 <i>Подпишитесь на все 4 канала и получите скидку 20%</i>"
    )

    # Получение подписки из базы
    conn = sqlite3.connect("subscriptions.db")
    cursor = conn.cursor()
    cursor.execute("SELECT subscription_type, end_date FROM subscriptions WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()

    # Если подписка есть
    if row:
        sub_type, end_date = row
        try:
            dt = datetime.fromisoformat(end_date)
            now = datetime.now()

            if dt > now:
                days_left = (dt - now).days
                text = (
                    f"📊 <b>Ваша подписка активна</b>\n\n"
                    f"🧾 Тип: <b>{sub_type}</b>\n"
                    f"📅 До: <b>{dt.strftime('%d.%m.%Y')}</b>\n"
                    f"⏳ Осталось: <b>{days_left} дн.</b>"
                    f"{discount_text}"
                )
            else:
                text = (
                    "⛔ <b>Ваша подписка истекла.</b>\n\n"
                    "Чтобы получить доступ к материалам — выберите новый тариф из меню.\n\n"
                    "💳 <i>Меню → Тарифы</i>"
                    f"{discount_text}"
                )
        except Exception:
            text = "⚠️ <b>Ошибка чтения даты подписки.</b>\nОбратитесь в поддержку."
    else:
        text = (
            "🔒 <b>У вас нет активной подписки.</b>\n\n"
            "Чтобы получить доступ к материалам — выберите тариф в меню.\n\n"
            "💳 <i>Меню → Тарифы</i>"
            f"{discount_text}"
        )

    await reply_with_back(callback, text, include_tariffs=True)
