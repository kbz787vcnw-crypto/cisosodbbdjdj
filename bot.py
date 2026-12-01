import asyncio
import html
import logging
import os
import sqlite3
import time
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import uvicorn

BOT_TOKEN = os.environ["BOT_TOKEN"]
MINIAPP_URL = os.environ["MINIAPP_URL"].rstrip("/")
DB = os.getenv("DB_PATH", "continental.db")
HELP_URL = os.getenv("HELP_URL", "https://t.me/+Hhq_WM6c5XExM2I6")

BASE_DIR = Path(__file__).resolve().parent
INDEX_FILE = BASE_DIR / "index.html"

app = FastAPI(title="Continental WebApp Server")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
@app.get("/index.html")
async def serve_index():
    if INDEX_FILE.exists():
        return FileResponse(INDEX_FILE, media_type="text/html; charset=utf-8")
    return JSONResponse({"error": "index.html not found"}, status_code=404)


@app.get("/health")
async def health():
    return {"status": "ok"}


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


def caption(name, avail, deals):
    return (
        f"💎 <b>Главное меню</b>\n<i>Continental Service</i>\n\n"
        f"<b>{html.escape(name)}</b>\nДоступно <b>{avail:.6f} USDT</b> · активных сделок <b>{deals}</b>\n\n"
        "Создайте сделку или откройте текущую. Условия, оплата, переписка и результат — здесь, в боте.\n\n"
        "Кабинет откройте кнопкой «Миниапп» рядом с полем ввода."
    )


def app_info(tab):
    return WebAppInfo(url=f"{MINIAPP_URL}?tab={tab}")


def menu_kb():
    b = InlineKeyboardButton
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [b(text="📝 Создать сделку", web_app=app_info("deals"))],
            [b(text="📝 Мои сделки", web_app=app_info("deals")), b(text="💰 Кошелёк", web_app=app_info("wallet"))],
            [b(text="🏆 Мой профиль", web_app=app_info("profile")), b(text="🏆 Поиск", web_app=app_info("search"))],
            [b(text="🔔 Уведомления", callback_data="notif"), b(text="💡 Помощь", url=HELP_URL)],
            [b(text="Акция · 5 USDT", web_app=app_info("wallet"))],
        ]
    )


async def send_menu(m: Message):
    u = m.from_user
    name = " ".join(filter(None, [u.first_name, u.last_name])) or "Пользователь"
    info = await asyncio.to_thread(touch_user, u.id, name, u.username)
    if info["banned"]:
        return await m.answer("Аккаунт заблокирован.")
    await m.answer(caption(name, info["avail"], info["deals"]), reply_markup=menu_kb())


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
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Открыть", web_app=app_info(tab))]])
    await m.answer(f"<b>{title}</b>\nОткройте раздел в кабинете.", reply_markup=kb)


@dp.callback_query(F.data == "notif")
async def notif(c: CallbackQuery):
    await c.answer("Новых уведомлений нет", show_alert=True)


async def start_web_server():
    port = int(os.getenv("PORT", "8000"))
    config = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning")
    server = uvicorn.Server(config)
    await server.serve()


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

    asyncio.create_task(start_web_server())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
