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
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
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


def parse_admin_ids() -> set[int]:
    raw = os.getenv("ADMIN_IDS", "")
    ids: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


ADMIN_IDS = parse_admin_ids()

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


class AdminStates(StatesGroup):
    waiting_set_balance = State()
    waiting_add_balance = State()
    waiting_user_info = State()
    waiting_toggle_ban = State()
    waiting_deal_status = State()
    waiting_broadcast = State()


def is_admin(user_id: int | None) -> bool:
    return bool(user_id and user_id in ADMIN_IDS)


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


def find_user_row(con: sqlite3.Connection, target: str):
    target = target.strip()
    if target.isdigit():
        return con.execute("SELECT * FROM users WHERE id=?", (int(target),)).fetchone()
    uname = target.lstrip("@").lower()
    if not uname:
        return None
    return con.execute("SELECT * FROM users WHERE LOWER(COALESCE(username, ''))=?", (uname,)).fetchone()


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


def admin_set_balance_sync(target: str, amount_usdt: float, add_mode: bool):
    con = db()
    try:
        row = find_user_row(con, target)
        if not row:
            return None
        delta_units = int(round(amount_usdt * 100))
        new_avail = (row["avail"] + delta_units) if add_mode else delta_units
        con.execute("UPDATE users SET avail=? WHERE id=?", (new_avail, row["id"]))
        con.commit()
        updated = con.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
        return dict(updated)
    finally:
        con.close()


def admin_toggle_ban_sync(target: str):
    con = db()
    try:
        row = find_user_row(con, target)
        if not row:
            return None
        new_ban = 0 if row["banned"] else 1
        con.execute("UPDATE users SET banned=? WHERE id=?", (new_ban, row["id"]))
        con.commit()
        return dict(con.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone())
    finally:
        con.close()


def admin_user_info_sync(target: str):
    con = db()
    try:
        row = find_user_row(con, target)
        if not row:
            return None
        deals_cnt = con.execute("SELECT COUNT(*) FROM deals WHERE uid=?", (row["id"],)).fetchone()[0]
        active_cnt = con.execute(
            "SELECT COUNT(*) FROM deals WHERE uid=? AND st IN ('pending','active')", (row["id"],)
        ).fetchone()[0]
        data = dict(row)
        data["deals_total"] = deals_cnt
        data["deals_active"] = active_cnt
        return data
    finally:
        con.close()


def admin_stats_sync():
    con = db()
    try:
        users_cnt = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        banned_cnt = con.execute("SELECT COUNT(*) FROM users WHERE banned=1").fetchone()[0]
        total_avail = con.execute("SELECT COALESCE(SUM(avail), 0) FROM users").fetchone()[0] / 100
        deals_cnt = con.execute("SELECT COUNT(*) FROM deals").fetchone()[0]
        active_deals = con.execute("SELECT COUNT(*) FROM deals WHERE st IN ('pending','active')").fetchone()[0]
        recent_deals = [
            dict(r)
            for r in con.execute(
                "SELECT id, uid, title, amount, st FROM deals ORDER BY created DESC LIMIT 10"
            ).fetchall()
        ]
        return {
            "users_cnt": users_cnt,
            "banned_cnt": banned_cnt,
            "total_avail": total_avail,
            "deals_cnt": deals_cnt,
            "active_deals": active_deals,
            "recent_deals": recent_deals,
        }
    finally:
        con.close()


def admin_set_deal_status_sync(deal_id: str, new_status: str):
    con = db()
    try:
        row = con.execute("SELECT * FROM deals WHERE id=?", (deal_id.strip(),)).fetchone()
        if not row:
            return None
        con.execute("UPDATE deals SET st=? WHERE id=?", (new_status.strip(), row["id"]))
        con.commit()
        return dict(con.execute("SELECT * FROM deals WHERE id=?", (row["id"],)).fetchone())
    finally:
        con.close()


def get_all_user_ids_sync() -> list[int]:
    con = db()
    try:
        rows = con.execute("SELECT id FROM users WHERE banned=0").fetchall()
        return [int(r["id"]) for r in rows]
    finally:
        con.close()


def admin_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardButton
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [b(text="💰 Задать баланс", callback_data="adm_set_bal"), b(text="➕/➖ Изменить баланс", callback_data="adm_add_bal")],
            [b(text="👤 Инфо о юзере", callback_data="adm_uinfo"), b(text="🚫 Бан / Разбан", callback_data="adm_ban")],
            [b(text="📊 Статистика и сделки", callback_data="adm_stats"), b(text="📄 Статус сделки", callback_data="adm_deal_st")],
            [b(text="📢 Рассылка", callback_data="adm_bcast"), b(text="❌ Закрыть", callback_data="adm_close")],
        ]
    )


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="↩️ Отмена", callback_data="adm_cancel")]]
    )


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
async def start(m: Message, state: FSMContext):
    await state.clear()
    await send_menu(m)


@dp.message(Command("admin"))
async def cmd_admin(m: Message, state: FSMContext):
    await state.clear()
    if not is_admin(m.from_user.id if m.from_user else None):
        return await m.answer("Доступ запрещён.")
    await m.answer(
        "🛠 <b>Админ-панель Continental</b>\nВыберите действие:\n\n"
        "<i>Подсказка: свой ID можно указать в поле пользователя, чтобы выдать баланс себе.</i>",
        reply_markup=admin_kb(),
    )


@dp.callback_query(F.data == "adm_cancel")
async def adm_cancel(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.clear()
    await c.message.edit_text("Действие отменено.", reply_markup=admin_kb())
    await c.answer()


@dp.callback_data == "adm_close"
@dp.callback_query(F.data == "adm_close")
async def adm_close(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.clear()
    await c.message.delete()
    await c.answer()


@dp.callback_query(F.data == "adm_set_bal")
async def adm_set_bal(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.set_state(AdminStates.waiting_set_balance)
    await c.message.answer(
        "Введите <code>ID_или_@username сумма_USDT</code>\n"
        "Например: <code>123456789 50</code> или <code>@user 12.5</code>\n"
        "Баланс будет установлен <b>ровно</b> в это значение.",
        reply_markup=cancel_kb(),
    )
    await c.answer()


@dp.message(AdminStates.waiting_set_balance)
async def process_set_balance(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id if m.from_user else None):
        return
    parts = (m.text or "").strip().split()
    if len(parts) != 2:
        return await m.answer("Формат: <code>ID_или_@username сумма_USDT</code>", reply_markup=cancel_kb())
    target, raw_amt = parts[0], parts[1].replace(",", ".")
    try:
        amt = float(raw_amt)
    except ValueError:
        return await m.answer("Сумма должна быть числом.", reply_markup=cancel_kb())

    res = await asyncio.to_thread(admin_set_balance_sync, target, amt, False)
    await state.clear()
    if not res:
        return await m.answer("Пользователь не найден (он должен хотя бы раз нажать /start).", reply_markup=admin_kb())
    await m.answer(
        f"✅ Баланс обновлён для <b>{html.escape(res['name'] or str(res['id']))}</b> (<code>{res['id']}</code>)\n"
        f"Новый доступный баланс: <b>{res['avail'] / 100:.6f} USDT</b>",
        reply_markup=admin_kb(),
    )


@dp.callback_query(F.data == "adm_add_bal")
async def adm_add_bal(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.set_state(AdminStates.waiting_add_balance)
    await c.message.answer(
        "Введите <code>ID_или_@username дельта_USDT</code>\n"
        "Прибавить: <code>123456789 +25</code> или <code>@user 10</code>\n"
        "Списать: <code>123456789 -5</code>",
        reply_markup=cancel_kb(),
    )
    await c.answer()


@dp.message(AdminStates.waiting_add_balance)
async def process_add_balance(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id if m.from_user else None):
        return
    parts = (m.text or "").strip().split()
    if len(parts) != 2:
        return await m.answer("Формат: <code>ID_или_@username дельта_USDT</code>", reply_markup=cancel_kb())
    target, raw_amt = parts[0], parts[1].replace(",", ".")
    try:
        delta = float(raw_amt)
    except ValueError:
        return await m.answer("Дельта должна быть числом.", reply_markup=cancel_kb())

    res = await asyncio.to_thread(admin_set_balance_sync, target, delta, True)
    await state.clear()
    if not res:
        return await m.answer("Пользователь не найден.", reply_markup=admin_kb())
    await m.answer(
        f"✅ Баланс изменён для <b>{html.escape(res['name'] or str(res['id']))}</b> (<code>{res['id']}</code>)\n"
        f"Текущий доступный баланс: <b>{res['avail'] / 100:.6f} USDT</b>",
        reply_markup=admin_kb(),
    )


@dp.callback_query(F.data == "adm_uinfo")
async def adm_uinfo(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.set_state(AdminStates.waiting_user_info)
    await c.message.answer("Введите <code>ID</code> или <code>@username</code> пользователя:", reply_markup=cancel_kb())
    await c.answer()


@dp.message(AdminStates.waiting_user_info)
async def process_uinfo(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id if m.from_user else None):
        return
    u = await asyncio.to_thread(admin_user_info_sync, m.text or "")
    await state.clear()
    if not u:
        return await m.answer("Пользователь не найден.", reply_markup=admin_kb())
    uname = f"@{html.escape(u['username'])}" if u.get("username") else "—"
    await m.answer(
        f"👤 <b>Пользователь</b>\n"
        f"ID: <code>{u['id']}</code>\n"
        f"Имя: <b>{html.escape(u['name'] or '—')}</b>\n"
        f"Username: {uname}\n"
        f"Доступно: <b>{u['avail'] / 100:.6f} USDT</b>\n"
        f"Заблокирован: <b>{'Да' if u['banned'] else 'Нет'}</b>\n"
        f"Сделок: <b>{u['deals_active']}</b> активных / <b>{u['deals_total']}</b> всего",
        reply_markup=admin_kb(),
    )


@dp.callback_query(F.data == "adm_ban")
async def adm_ban(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.set_state(AdminStates.waiting_toggle_ban)
    await c.message.answer("Введите <code>ID</code> или <code>@username</code> для переключения бана:", reply_markup=cancel_kb())
    await c.answer()


@dp.message(AdminStates.waiting_toggle_ban)
async def process_ban(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id if m.from_user else None):
        return
    u = await asyncio.to_thread(admin_toggle_ban_sync, m.text or "")
    await state.clear()
    if not u:
        return await m.answer("Пользователь не найден.", reply_markup=admin_kb())
    status_txt = "ЗАБЛОКИРОВАН 🚫" if u["banned"] else "РАЗБЛОКИРОВАН ✅"
    await m.answer(
        f"Пользователь <code>{u['id']}</code> (<b>{html.escape(u['name'] or '—')}</b>): <b>{status_txt}</b>",
        reply_markup=admin_kb(),
    )


@dp.callback_query(F.data == "adm_stats")
async def adm_stats(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    st = await asyncio.to_thread(admin_stats_sync)
    lines = [
        "📊 <b>Статистика системы</b>",
        f"Пользователей: <b>{st['users_cnt']}</b> (забанено: <b>{st['banned_cnt']}</b>)",
        f"Суммарный доступный баланс: <b>{st['total_avail']:.2f} USDT</b>",
        f"Сделок: <b>{st['active_deals']}</b> активных / <b>{st['deals_cnt']}</b> всего",
    ]
    if st["recent_deals"]:
        lines.append("\n<b>Последние сделки:</b>")
        for d in st["recent_deals"]:
            lines.append(
                f"• <code>{html.escape(str(d['id']))}</code> · uid <code>{d['uid']}</code> · "
                f"<b>{html.escape(str(d['title'] or '—'))}</b> · <b>{d['st']}</b>"
            )
    await c.message.answer("\n".join(lines), reply_markup=admin_kb())
    await c.answer()


@dp.callback_query(F.data == "adm_deal_st")
async def adm_deal_st(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.set_state(AdminStates.waiting_deal_status)
    await c.message.answer(
        "Введите <code>ID_сделки статус</code>\n"
        "Например: <code>DL-101 completed</code> или <code>DL-101 cancelled</code>",
        reply_markup=cancel_kb(),
    )
    await c.answer()


@dp.message(AdminStates.waiting_deal_status)
async def process_deal_status(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id if m.from_user else None):
        return
    parts = (m.text or "").strip().split()
    if len(parts) != 2:
        return await m.answer("Формат: <code>ID_сделки статус</code>", reply_markup=cancel_kb())
    updated = await asyncio.to_thread(admin_set_deal_status_sync, parts[0], parts[1])
    await state.clear()
    if not updated:
        return await m.answer("Сделка с таким ID не найдена.", reply_markup=admin_kb())
    await m.answer(
        f"✅ Сделка <code>{html.escape(updated['id'])}</code> теперь имеет статус: <b>{html.escape(updated['st'])}</b>",
        reply_markup=admin_kb(),
    )


@dp.callback_query(F.data == "adm_bcast")
async def adm_bcast(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    await state.set_state(AdminStates.waiting_broadcast)
    await c.message.answer(
        "Отправьте текст рассылки (поддерживается HTML). Он уйдёт всем незаблокированным пользователям из базы.",
        reply_markup=cancel_kb(),
    )
    await c.answer()


@dp.message(AdminStates.waiting_broadcast)
async def process_broadcast(m: Message, state: FSMContext, bot: Bot):
    if not is_admin(m.from_user.id if m.from_user else None):
        return
    text = m.html_text or ""
    await state.clear()
    if not text.strip():
        return await m.answer("Пустое сообщение, рассылка отменена.", reply_markup=admin_kb())
    user_ids = await asyncio.to_thread(get_all_user_ids_sync)
    sent, failed = 0, 0
    for uid in user_ids:
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)
    await m.answer(
        f"📢 Рассылка завершена.\nДоставлено: <b>{sent}</b>\nОшибок: <b>{failed}</b>",
        reply_markup=admin_kb(),
    )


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
