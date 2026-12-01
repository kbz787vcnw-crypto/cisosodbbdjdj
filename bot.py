"""Continental: бот в чате. /start присылает картинку с аватаркой, именем и балансом пользователя.
Запуск: python bot.py   (рядом с server.py, база общая)
Переменные окружения: BOT_TOKEN, MINIAPP_URL (https-адрес мини-аппа), DB_PATH, HELP_URL.
"""
import asyncio
import html
import io
import logging
import os
import sqlite3
import time

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

from banner import make_banner

BOT_TOKEN = os.environ["BOT_TOKEN"]
MINIAPP_URL = os.environ["MINIAPP_URL"].rstrip("/")
DB = os.getenv("DB_PATH", "continental.db")
HELP_URL = os.getenv("HELP_URL", "https://t.me/+Hhq_WM6c5XExM2I6")

dp = Dispatcher()


def db():
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT, avail INTEGER DEFAULT 0,
      locked INTEGER DEFAULT 0, wd INTEGER DEFAULT 0, banned INTEGER DEFAULT 0, created INTEGER);
    CREATE TABLE IF NOT EXISTS deals(id TEXT PRIMARY KEY, uid INTEGER, counterparty TEXT, role TEXT, title TEXT,
      amount INTEGER, terms TEXT, due INTEGER, st TEXT, created INTEGER);
    """)
    return con


def touch_user(uid, name, username):
    """Записывает пользователя (после /start его можно найти в поиске) и возвращает его данные."""
    con = db()
    try:
        con.execute(
            "INSERT INTO users(id,name,username,created) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE "
            "SET name=excluded.name, username=excluded.username",
            (uid, name, username, int(time.time() * 1000)),
        )
        con.commit()
        u = con.execute("SELECT avail, banned FROM users WHERE id=?", (uid,)).fetchone()
        n = con.execute("SELECT COUNT(*) FROM deals WHERE uid=? AND st IN ('pending','active')", (uid,)).fetchone()[0]
        return {"avail": u["avail"] / 100, "banned": u["banned"], "deals": n}
    finally:
        con.close()


async def fetch_avatar(bot: Bot, uid: int) -> bytes | None:
    """Скачивает актуальную аватарку пользователя; при закрытом профиле или отсутствии фото вернёт None."""
    try:
        photos = await bot.get_user_profile_photos(uid, limit=1)
        if not photos.photos or not photos.photos[0]:
            return None
        biggest = photos.photos[0][-1]
        buf = io.BytesIO()
        await bot.download(biggest, destination=buf)
        return buf.getvalue()
    except Exception:
        return None


def caption(name, avail, deals):
    return (
        f"💎 <b>Главное меню</b>\n<i>Continental Service</i>\n\n"
        f"<b>{html.escape(name)}</b>\nДоступно <b>{avail:.6f} USDT</b> · активных сделок <b>{deals}</b>\n\n"
        "Создайте сделку или откройте текущую. Условия, оплата, переписка и результат — здесь, в боте.\n\n"
        "Кабинет откройте кнопкой «Миниапп» рядом с полем ввода."
    )


def app(tab):
    return WebAppInfo(url=f"{MINIAPP_URL}?tab={tab}")


def menu_kb():
    b = InlineKeyboardButton
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [b(text="📝 Создать сделку", web_app=app("deals"))],
            [b(text="📝 Мои сделки", web_app=app("deals")), b(text="💰 Кошелёк", web_app=app("wallet"))],
            [b(text="🏆 Мой профиль", web_app=app("profile")), b(text="🏆 Поиск", web_app=app("search"))],
            [b(text="🔔 Уведомления", callback_data="notif"), b(text="💡 Помощь", url=HELP_URL)],
            [b(text="Акция · 5 USDT", web_app=app("wallet"))],
        ]
    )


async def send_menu(m: Message):
    u = m.from_user
    name = " ".join(filter(None, [u.first_name, u.last_name])) or "Пользователь"
    info = await asyncio.to_thread(touch_user, u.id, name, u.username)
    if info["banned"]:
        return await m.answer("Аккаунт заблокирован.")
    handle = f"@{u.username}" if u.username else f"ID {u.id}"
    avatar_bytes = await fetch_avatar(m.bot, u.id)
    img = await asyncio.to_thread(make_banner, name, handle, info["avail"], 0, avatar_bytes)
    await m.answer_photo(
        BufferedInputFile(img, "continental.jpg"),
        caption=caption(name, info["avail"], info["deals"]),
        reply_markup=menu_kb(),
    )


@dp.message(CommandStart())
@dp.message(F.text == "Главная")
async def start(m: Message):
    await send_menu(m)


SECTIONS = {
    "new": ("deals", "Создание сделки"),
    "deals": ("deals", "Ваши сделки"),
    "wallet": ("wallet", "Кошелёк и платежи"),
    "profile": ("profile", "Ваш профиль"),
}


@dp.message(Command(*SECTIONS))
async def section(m: Message):
    tab, title = SECTIONS[m.text.lstrip("/").split("@")[0].split()[0]]
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Открыть", web_app=app(tab))]])
    await m.answer(f"<b>{title}</b>\nОткройте раздел в кабинете.", reply_markup=kb)


@dp.callback_query(F.data == "notif")
async def notif(c: CallbackQuery):
    await c.answer("Новых уведомлений нет", show_alert=True)


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await bot.set_my_commands([
        BotCommand(command="start", description="Главная"),
        BotCommand(command="new", description="Создать сделку"),
        BotCommand(command="deals", description="Мои сделки"),
        BotCommand(command="wallet", description="Кошелёк и платежи"),
        BotCommand(command="profile", description="Мой профиль"),
    ])
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Миниапп", web_app=WebAppInfo(url=MINIAPP_URL)))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
