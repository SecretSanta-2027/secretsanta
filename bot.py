import asyncio
import os
import random
import sqlite3
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", "santa.db")

if not TOKEN:
    raise RuntimeError("Укажите BOT_TOKEN в файле .env")

bot = Bot(TOKEN)
dp = Dispatcher()


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            tg_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT NOT NULL,
            wishlist TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            owner_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS players (
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(tg_id),
            PRIMARY KEY(game_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS exclusions (
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            giver_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            PRIMARY KEY(game_id, giver_id, receiver_id)
        );
        CREATE TABLE IF NOT EXISTS assignments (
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            giver_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            PRIMARY KEY(game_id, giver_id),
            UNIQUE(game_id, receiver_id)
        );
        """)


def save_user(user):
    with db() as c:
        c.execute("""
        INSERT INTO users(tg_id, username, first_name) VALUES(?,?,?)
        ON CONFLICT(tg_id) DO UPDATE SET username=excluded.username,
        first_name=excluded.first_name
        """, (user.id, user.username, user.first_name or "Участник"))


def get_game(code):
    with db() as c:
        return c.execute("SELECT * FROM games WHERE code=?", (code.upper(),)).fetchone()


def game_keyboard(code):
    kb = InlineKeyboardBuilder()
    kb.button(text="🎁 Вступить в игру", callback_data=f"join:{code}")
    kb.adjust(1)
    return kb.as_markup()


def main_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎄 Создать игру", callback_data="new_game")
    kb.button(text="🎁 Мои игры", callback_data="my_games")
    kb.button(text="💝 Мой виш-лист", callback_data="edit_wishlist")
    kb.adjust(1)
    return kb.as_markup()


@dp.message(CommandStart())
async def start(message: Message):
    save_user(message.from_user)
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].startswith("join_"):
        code = parts[1][5:].upper()
        await join_game(message, code)
        return
    await message.answer(
        "🎄 <b>Добро пожаловать в Тайного Санту!</b>\n\n"
        "Создайте новогоднюю игру, пригласите друзей и проведите тайную жеребьёвку.\n"
        "Каждый узнает только своего получателя. 🤫",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "new_game")
async def new_game_prompt(call: CallbackQuery):
    await call.message.answer("Чтобы создать игру, отправьте команду:\n<code>/new Новый год 2027</code>", parse_mode="HTML")
    await call.answer()
    # Next plain text message is handled by create_game_text using a simple user state table.


@dp.message(F.text)
async def text_router(message: Message):
    save_user(message.from_user)
    text = (message.text or "").strip()
    if text.startswith("/"):
        return
    # Wishlist editor mode is explicitly started with /wishlist; otherwise create a game only via command.
    if text.lower().startswith("вишлист:"):
        value = text.split(":", 1)[1].strip()[:1000]
        with db() as c:
            c.execute("UPDATE users SET wishlist=? WHERE tg_id=?", (value, message.from_user.id))
        await message.answer("💝 Виш-лист обновлён!")
        return
    await message.answer("Выберите действие в меню или используйте /help.", reply_markup=main_keyboard())


@dp.message(Command("new"))
async def create_game(message: Message):
    save_user(message.from_user)
    title = (message.text or "").partition(" ")[2].strip()[:80]
    if not title:
        await message.answer("Использование: <code>/new Название игры</code>", parse_mode="HTML")
        return
    code = ''.join(random.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=7))
    with db() as c:
        c.execute("INSERT INTO games(code,title,owner_id,created_at) VALUES(?,?,?,?)",
                  (code, title, message.from_user.id, datetime.now(timezone.utc).isoformat()))
        gid = c.execute("SELECT id FROM games WHERE code=?", (code,)).fetchone()["id"]
        c.execute("INSERT INTO players(game_id,user_id) VALUES(?,?)", (gid, message.from_user.id))
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=join_{code}"
    await message.answer(
        f"🎉 <b>Игра создана: {title}</b>\n\n"
        f"Код: <code>{code}</code>\n"
        f"Пригласительная ссылка:\n{link}\n\n"
        "Вы уже участник. Отправьте ссылку друзьям. Когда все вступят, используйте /draw "
        f"<code>{code}</code> для жеребьёвки.",
        parse_mode="HTML"
    )


async def join_game(message: Message, code: str):
    game = get_game(code)
    if not game:
        await message.answer("Такой игры не нашёл. Проверьте ссылку у организатора.")
        return
    if game["status"] != "open":
        await message.answer("Эта игра уже завершена жеребьёвкой. Новые участники не принимаются.")
        return
    with db() as c:
        c.execute("INSERT OR IGNORE INTO players(game_id,user_id) VALUES(?,?)", (game["id"], message.from_user.id))
    await message.answer(f"🎁 Вы вступили в игру «{game['title']}»!\nКогда организатор проведёт жеребьёвку, я пришлю вам результат.")


@dp.callback_query(F.data.startswith("join:"))
async def join_button(call: CallbackQuery):
    save_user(call.from_user)
    code = call.data.split(":", 1)[1]
    await join_game(call.message, code)
    await call.answer()


@dp.callback_query(F.data == "my_games")
async def my_games(call: CallbackQuery):
    with db() as c:
        rows = c.execute("""
        SELECT g.* FROM games g JOIN players p ON p.game_id=g.id
        WHERE p.user_id=? ORDER BY g.id DESC LIMIT 20
        """, (call.from_user.id,)).fetchall()
    if not rows:
        await call.message.answer("Пока вы не участвуете ни в одной игре. Нажмите «Создать игру» или откройте приглашение.")
    else:
        lines = ["🎄 <b>Ваши игры:</b>"]
        for g in rows:
            lines.append(f"• <b>{g['title']}</b> — код <code>{g['code']}</code> — {'жеребьёвка проведена' if g['status']=='drawn' else 'набор участников'}")
        await call.message.answer("\n".join(lines), parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data == "edit_wishlist")
async def wishlist_prompt(call: CallbackQuery):
    with db() as c:
        row = c.execute("SELECT wishlist FROM users WHERE tg_id=?", (call.from_user.id,)).fetchone()
    current = row["wishlist"] if row else ""
    await call.message.answer(
        "💝 Отправьте виш-лист в формате:\n<code>вишлист: книги, чай, тёплые носки</code>\n\n"
        + (f"Сейчас: {current}" if current else "Пока виш-лист пуст."),
        parse_mode="HTML"
    )
    await call.answer()


@dp.message(Command("wishlist"))
async def wishlist_command(message: Message):
    save_user(message.from_user)
    value = (message.text or "").partition(" ")[2].strip()[:1000]
    if not value:
        await message.answer("Напишите: <code>/wishlist Книги, чай, настольная игра</code>", parse_mode="HTML")
        return
    with db() as c:
        c.execute("UPDATE users SET wishlist=? WHERE tg_id=?", (value, message.from_user.id))
    await message.answer("💝 Ваш виш-лист сохранён!")


@dp.message(Command("participants"))
async def participants(message: Message):
    code = (message.text or "").partition(" ")[2].strip().upper()
    game = get_game(code) if code else None
    if not game:
        await message.answer("Использование: /participants КОД")
        return
    if game["owner_id"] != message.from_user.id:
        await message.answer("Список участников доступен только организатору.")
        return
    with db() as c:
        rows = c.execute("""
        SELECT u.first_name,u.username FROM players p JOIN users u ON u.tg_id=p.user_id
        WHERE p.game_id=? ORDER BY u.first_name
        """, (game["id"],)).fetchall()
    names = [f"• {r['first_name']}" + (f" (@{r['username']})" if r['username'] else "") for r in rows]
    await message.answer(f"👥 Участники «{game['title']}» ({len(names)}):\n" + "\n".join(names))


@dp.message(Command("exclude"))
async def exclude(message: Message):
    # /exclude CODE @username @username
    parts = (message.text or "").split()
    if len(parts) != 4:
        await message.answer("Формат: <code>/exclude КОД @username_1 @username_2</code>\nПервый участник не может вытянуть второго.", parse_mode="HTML")
        return
    code, a_name, b_name = parts[1].upper(), parts[2].lstrip("@").lower(), parts[3].lstrip("@").lower()
    game = get_game(code)
    if not game or game["owner_id"] != message.from_user.id or game["status"] != "open":
        await message.answer("Игра не найдена, вы не организатор или жеребьёвка уже проведена.")
        return
    with db() as c:
        a = c.execute("SELECT tg_id FROM users WHERE lower(username)=?", (a_name,)).fetchone()
        b = c.execute("SELECT tg_id FROM users WHERE lower(username)=?", (b_name,)).fetchone()
        if not a or not b:
            await message.answer("Оба участника должны сначала запустить бота и вступить в игру. Проверьте username.")
            return
        members = {r["user_id"] for r in c.execute("SELECT user_id FROM players WHERE game_id=?", (game["id"],))}
        if a["tg_id"] not in members or b["tg_id"] not in members:
            await message.answer("Оба пользователя должны быть участниками этой игры.")
            return
        if a["tg_id"] == b["tg_id"]:
            await message.answer("Нельзя исключить участника самого от себя.")
            return
        c.execute("INSERT OR IGNORE INTO exclusions(game_id,giver_id,receiver_id) VALUES(?,?,?)",
                  (game["id"], a["tg_id"], b["tg_id"]))
    await message.answer("🚫 Ограничение добавлено.")


def find_matching(players, forbidden):
    # Backtracking search for a derangement satisfying all directed exclusions.
    n = len(players)
    order = players[:]
    random.shuffle(order)
    assigned = {}
    used = set()

    def backtrack(i):
        if i == n:
            return True
        giver = order[i]
        options = [p for p in players if p != giver and p not in forbidden.get(giver, set()) and p not in used]
        random.shuffle(options)
        for receiver in options:
            assigned[giver] = receiver
            used.add(receiver)
            if backtrack(i + 1):
                return True
            used.remove(receiver)
            del assigned[giver]
        return False

    return assigned if backtrack(0) else None


@dp.message(Command("draw"))
async def draw(message: Message):
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer("Использование: /draw КОД")
        return
    code = parts[1].upper()
    game = get_game(code)
    if not game or game["owner_id"] != message.from_user.id:
        await message.answer("Игра не найдена или вы не её организатор.")
        return
    if game["status"] != "open":
        await message.answer("Жеребьёвка для этой игры уже проведена.")
        return
    with db() as c:
        players = [r["user_id"] for r in c.execute("SELECT user_id FROM players WHERE game_id=?", (game["id"],)).fetchall()]
        if len(players) < 2:
            await message.answer("Нужно хотя бы два участника.")
            return
        forbidden = {}
        for r in c.execute("SELECT giver_id,receiver_id FROM exclusions WHERE game_id=?", (game["id"],)):
            forbidden.setdefault(r["giver_id"], set()).add(r["receiver_id"])
        assignments = find_matching(players, forbidden)
        if not assignments:
            await message.answer("Не удалось провести жеребьёвку с такими ограничениями. Удалите часть исключений и попробуйте снова.")
            return
        c.execute("DELETE FROM assignments WHERE game_id=?", (game["id"],))
        c.executemany("INSERT INTO assignments(game_id,giver_id,receiver_id) VALUES(?,?,?)",
                      [(game["id"], giver, receiver) for giver, receiver in assignments.items()])
        c.execute("UPDATE games SET status='drawn' WHERE id=?", (game["id"],))
        user_rows = {r["tg_id"]: r for r in c.execute(
            "SELECT tg_id,first_name,wishlist FROM users WHERE tg_id IN (%s)" % ",".join("?"*len(players)), players
        ).fetchall()}
    sent = 0
    failed = []
    for giver, receiver in assignments.items():
        recipient = user_rows[receiver]
        text = (
            f"🎉 <b>Жеребьёвка состоялась!</b>\n\n"
            f"Вы — Тайный Санта для: <b>{recipient['first_name']}</b> 🎁\n"
        )
        if recipient["wishlist"]:
            text += f"\n💝 <b>Виш-лист:</b>\n{recipient['wishlist']}"
        text += "\n\nСохраните секрет и порадуйте своего получателя!"
        try:
            await bot.send_message(giver, text, parse_mode="HTML")
            sent += 1
        except (TelegramForbiddenError, TelegramBadRequest):
            failed.append(giver)
    await message.answer(
        f"🎄 Жеребьёвка завершена для «{game['title']}»!\n"
        f"Личные сообщения отправлены: {sent} из {len(players)}.\n"
        + ("Некоторым участникам не удалось отправить сообщение. Пусть они откроют бота и нажмут /start." if failed else "")
        + "\n\nЯ не показываю организатору таблицу соответствий."
    )


@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer(
        "🎅 <b>Команды Тайного Санты</b>\n\n"
        "/new Название — создать игру\n"
        "/participants КОД — список участников (организатор)\n"
        "/exclude КОД @user1 @user2 — запретить пару\n"
        "/draw КОД — провести жеребьёвку\n"
        "/wishlist текст — сохранить виш-лист\n"
        "/help — помощь\n\n"
        "Чтобы вступить, откройте ссылку-приглашение от организатора.",
        parse_mode="HTML"
    )


async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
