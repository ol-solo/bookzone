# -*- coding: utf-8 -*-
"""
Telegram-бот книжного клуба (aiogram 3.x) — основной бот.

Для всех участников группы:
  - «Библиотека» — inline-меню: «Предложить книгу» (автор + название,
    дубликаты проверяются), «Список для чтения» (прошли ревью и не прочитаны)
    и «Прочитанные книги» (read=True). В обоих списках книга открывается
    карточкой (автор, страна, жанр, страницы, описание, ссылка).

Для администраторов группы:
  - «Ревью книг» — только книги с reviewed=False. GigaChat определяет страну
    (отечественная/зарубежная), жанр, страницы и описание, затем book_links ищет
    ссылку на Яндекс Книгах (books.yandex.ru), если там нет — на Флибусте
    (flibusta.club). При отказе GigaChat — ручной ввод. Затем подтверждение;
  - «Голосование» — inline-меню из шести действий:
      • «Голосование по жанру» — нативный открытый опрос в группе по жанрам книг
        из «Списка для чтения»; победивший жанр сохраняется в voting.json;
      • «Голосование по книге месяца» — опрос по непрочитанным книгам (по выбранному
        жанру или без жанра — среди всех книг). Если голосования по жанру ещё не было,
        бот спрашивает подтверждение «продолжить без жанра?»; победитель становится
        книгой месяца;
      • «Завершить голосование» — останавливает опрос, шлёт итоги в группу,
        сохраняет результат и победителя;
      • «Просмотр результатов» — активный опрос (голоса и имена) и последние итоги;
      • «Объявление книги месяца» — анонс книги месяца в группу с карточкой из таблицы;
      • «Топики» — куда слать голосования и объявления (топики форума, можно разные,
        или общий чат), ручной ввод ID, проверка отправки. Хранится в settings.json.
  Состояние голосований хранится в voting.json.

Запуск (окружение book-zone):
    python bot2.py

Нужно в .env:
    BOT_TOKEN        — токен от @BotFather
    GROUP_CHAT_ID    — ID группы клуба (с минусом), бот должен быть её админом
    GIGACHAT_*       — настройки GigaChat (см. .env.example)
"""
import asyncio
import logging
import os
import random
import time
from datetime import date

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramUnauthorizedError
from aiogram.filters import Command, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    PollAnswer,
    ReplyKeyboardMarkup,
)
from aiogram.utils.token import TokenValidationError
from dotenv import load_dotenv

import book_links
import gigachat_meta
import settings
import storage
import voting

load_dotenv()

TOKEN = (os.getenv("BOT_TOKEN") or "").strip()


def _parse_group_id(raw):
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return 0


GROUP_CHAT_ID = _parse_group_id(os.getenv("GROUP_CHAT_ID", ""))
# Необязательный топик форума (message_thread_id) для голосований и объявлений.
# Его можно поменять на лету командой /topic в нужном топике группы.
GROUP_THREAD_ID = _parse_group_id(os.getenv("GROUP_THREAD_ID", "")) or None

try:
    bot = Bot(token=TOKEN)
except TokenValidationError:
    raise SystemExit(
        "Не удалось запустить бота: BOT_TOKEN в .env не похож на токен Telegram "
        "(нужен формат «123456789:AA…» от @BotFather)."
    ) from None


def _enable_env_proxy(http_session) -> bool:
    """Разрешает aiohttp-сессии aiogram брать прокси из HTTPS_PROXY/HTTP_PROXY.

    По умолчанию aiogram создаёт ClientSession с trust_env=False, поэтому переменные
    окружения (на случай, если из корпоративной сети api.telegram.org доступен только
    через прокси) не учитывались. Если переменные не заданы — поведение не меняется.
    """
    if os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or os.getenv("HTTP_PROXY") or os.getenv("http_proxy"):
        http_session._trust_env = True
        return True
    return False


if _enable_env_proxy(bot.session):
    logging.info("Бот использует прокси из переменных окружения (HTTPS_PROXY/HTTP_PROXY)")

storage_ = MemoryStorage()
dp = Dispatcher(storage=storage_)

# --- Хранение ---
bot_admins = set()
_member_cache = {}  # {user_id: (is_member, monotonic_time)}
MEMBER_CACHE_TTL = 300


# --- FSM ---
class AddBook(StatesGroup):
    waiting_for_author = State()
    waiting_for_title = State()


class ReviewBook(StatesGroup):
    searching = State()           # ждём ответ GigaChat и поиск ссылки
    waiting_country = State()     # ручной выбор страны (если GigaChat не узнал книгу)
    waiting_genre = State()
    waiting_pages = State()
    waiting_description = State()
    waiting_link_or_file = State()
    confirm = State()


class TopicSetup(StatesGroup):
    waiting = State()             # ручной ввод message_thread_id топика в личке


# --- Проверки ---
async def is_user_in_group(user_id: int) -> bool:
    now = time.monotonic()
    cached = _member_cache.get(user_id)
    if cached and now - cached[1] < MEMBER_CACHE_TTL:
        return cached[0]
    try:
        member = await bot.get_chat_member(GROUP_CHAT_ID, user_id)
    except Exception as e:
        logging.warning("Не удалось проверить участника %s: %s", user_id, e)
        return False
    ok = member.status not in ("left", "kicked")
    _member_cache[user_id] = (ok, now)
    return ok


class IsMember(Filter):
    """Пускает в приватный чат только участников группы клуба."""

    async def __call__(self, event) -> bool:
        user = getattr(event, "from_user", None)
        if user is None:
            return False
        if await is_user_in_group(user.id):
            return True
        text = "🤖 Я Вас не знаю.\n\nПрисоединитесь к группе книжного клуба."
        if isinstance(event, CallbackQuery):
            await event.answer(text, show_alert=True)
        else:
            await event.answer(text)
        return False


# --- Роутер для личных сообщений ---
private_router = Router(name="private")
private_router.message.filter(F.chat.type == "private", IsMember())
private_router.callback_query.filter(F.message.chat.type == "private", IsMember())
dp.include_router(private_router)


async def refresh_bot_admins():
    global bot_admins
    try:
        admins = await bot.get_chat_administrators(GROUP_CHAT_ID)
        bot_admins = {
            admin.user.id
            for admin in admins
            if admin.status in ("creator", "administrator")
        }
        logging.info("Админы бота обновлены: %s", bot_admins)
    except Exception as e:
        logging.warning("Не удалось получить админов группы: %s", e)


def is_bot_admin(user_id: int) -> bool:
    return user_id in bot_admins


# --- Топики форума ---
def target_thread_id(kind: str = "voting"):
    """Топик (message_thread_id) для «voting» или «announce»; None — общий чат (General).

    Хранится в settings.json (раздел topics). Если там ничего нет — берётся
    GROUP_THREAD_ID из .env как значение по умолчанию.
    """
    return settings.get_topic(kind, GROUP_THREAD_ID)


_UNSET = object()


def _thread_kwargs(thread_id=_UNSET):
    """kwargs для Bot API: message_thread_id только если топик задан.

    Без аргумента берётся топик голосований; thread_id=None — явно общий чат.
    """
    tid = target_thread_id("voting") if thread_id is _UNSET else thread_id
    return {"message_thread_id": tid} if tid else {}


def _topic_label(tid):
    return f"топик {tid}" if tid else "общий чат (General)"


def _is_topic_error(error) -> bool:
    """Ошибка Telegram из-за топика: TOPIC_CLOSED / TOPIC_DELETED / неверный thread id."""
    text = str(error)
    return any(marker in text for marker in (
        "TOPIC_CLOSED", "TOPIC_DELETED", "THREAD_NOT_FOUND", "topic", "topic_id_invalid",
    ))


async def _send_to_group(text, thread_id=_UNSET):
    """Отправляет текст в группу (в выбранный топик форума или в общий чат)."""
    tid = target_thread_id("announce") if thread_id is _UNSET else thread_id
    return await bot.send_message(chat_id=GROUP_CHAT_ID, text=text, **_thread_kwargs(tid))


@dp.message(Command("topic"), F.chat.id == GROUP_CHAT_ID)
async def set_topic(message: Message):
    """Админ в нужном топике группы: /topic — слать сюда; /topic off — в общий чат;
    /topic <id> — задать топик вручную; /topic status — показать текущий.
    В группе с включённым privacy mode команда должна быть с упоминанием бота:
    /topic@book_bizone_bot (или бота сделать админом / выключить privacy в BotFather)."""
    if not is_bot_admin(message.from_user.id):
        return
    args = (message.text or "").split(maxsplit=1)
    arg = args[1].strip().lower() if len(args) > 1 else ""
    usage = ("Использование: /topic — этот топик, /topic off — общий чат, "
             "/topic <id> — вручную, /topic status — показать текущий.")

    async def try_here(text):
        """Пытается ответить в том же топике. False — топик закрыт / бот не может писать."""
        try:
            await message.reply(text)
            return True
        except TelegramBadRequest as e:
            logging.warning("Не удалось ответить в топике (%s): %s", message.message_thread_id, e)
            return False

    async def notify_admin(text):
        """Пишет админу в личку (если он когда-либо начинал диалог с ботом)."""
        try:
            await bot.send_message(chat_id=message.from_user.id, text=text)
            return True
        except Exception as e:
            logging.warning("Не удалось написать админу в личку: %s", e)
            return False

    async def reply(text):
        """Ответ в топике; если туда нельзя — админу в личку, в группу — лишь если личка недоступна."""
        if await try_here(text):
            return True
        prefix = (f"⚠️ Ответить в топике {message.message_thread_id} не получилось "
                  f"(топик закрыт или бот не может в нём писать).\n\n")
        if not await notify_admin(prefix + text):
            try:
                await bot.send_message(chat_id=GROUP_CHAT_ID, text=prefix + text)
            except Exception as e:
                logging.warning("Не удалось ответить в группе: %s", e)
        return False

    if arg == "status":
        await reply(
            f"📌 Сейчас голосования идут в {_topic_label(target_thread_id('voting'))}, "
            f"объявления — в {_topic_label(target_thread_id('announce'))}.\n"
            f"Настроить можно и в личке с ботом: «Голосование» → «⚙️ Топики»."
        )
        return
    if arg == "off":
        settings.set_thread_id(None)
        await reply(
            "✅ Готово: голосования и объявления теперь идут в общий чат (General).\n"
            "Настроить можно и в личке с ботом: «Голосование» → «⚙️ Топики»."
        )
        return
    if arg:
        if not arg.lstrip("-").isdigit():
            await reply(usage)
            return
        new_tid = int(arg)
    else:
        new_tid = message.message_thread_id if message.is_topic_message else None
    where = _topic_label(new_tid)
    text = (
        f"✅ Готово: голосования и объявления теперь идут в {where}.\n"
        f"Без упоминания бота в группе команда работает, только если бот — админ "
        f"(иначе пишите /topic@{(await bot.me()).username or 'бота'})."
    )
    if new_tid and not await try_here(text):
        # В этот топик писать нельзя — настройку не меняем и сообщаем админу в личку.
        err = (
            f"❌ Команда /topic в топике {new_tid} не выполнена: топик закрыт или бот не может в нём писать.\n"
            f"Настройки не изменились: голосования — {_topic_label(target_thread_id('voting'))}, "
            f"объявления — {_topic_label(target_thread_id('announce'))}.\n"
            f"Откройте топик и повторите команду или выберите открытый топик в личке: "
            f"«Голосование» → «⚙️ Топики»."
        )
        if not await notify_admin(err):
            try:  # личка недоступна — пишем в общий чат группы
                await bot.send_message(chat_id=GROUP_CHAT_ID, text=err)
            except Exception as e:
                logging.warning("Не удалось сообщить об ошибке /topic в группе: %s", e)
        return
    settings.set_thread_id(new_tid)
    if not new_tid:
        if not await try_here(text):
            await notify_admin(text)


@dp.message(F.chat.id == GROUP_CHAT_ID, F.message_thread_id, F.is_topic_message)
async def remember_topic_from_group(message: Message):
    """Запоминает топики, где бот видит сообщения группы (для подсказок в меню топиков)."""
    try:
        settings.remember_topic(message.message_thread_id)
    except Exception as e:
        logging.debug("Не удалось запомнить топик: %s", e)


# --- Клавиатуры ---
USER_BUTTONS = [
    "Библиотека",
]
ADMIN_BUTTONS = [
    "Ревью книг",
    "Голосование",
]
KEYBOARD_COLUMNS = 2  # кнопки по две в ряд, чтобы панель не занимала пол-экрана


def _kb_rows(buttons):
    return [
        [KeyboardButton(text=t) for t in buttons[i:i + KEYBOARD_COLUMNS]]
        for i in range(0, len(buttons), KEYBOARD_COLUMNS)
    ]


def get_user_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=_kb_rows(USER_BUTTONS), resize_keyboard=True)


def get_admin_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=_kb_rows(USER_BUTTONS + ADMIN_BUTTONS), resize_keyboard=True)


# --- Команда /start ---
@private_router.message(Command("start"))
async def cmd_start(message: Message):
    kb = get_admin_kb() if is_bot_admin(message.from_user.id) else get_user_kb()
    await message.answer("📚 Добро пожаловать в книжный клуб!", reply_markup=kb)


# --- Пользователь: библиотека ---
LIBRARY_MENU_TEXT = "📚 Библиотека — выберите раздел:"


def _library_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✍️ Предложить книгу", callback_data="library_offer")],
        [InlineKeyboardButton(text="📖 Список для чтения", callback_data="library_reading")],
        [InlineKeyboardButton(text="✅ Прочитанные книги", callback_data="library_read")],
    ])


@private_router.message(F.text == "Библиотека")
async def library_menu(message: Message):
    await message.answer(LIBRARY_MENU_TEXT, reply_markup=_library_menu_kb())


async def _start_suggest(message: Message, state: FSMContext):
    await message.answer("✍️ Введите автора:")
    await state.set_state(AddBook.waiting_for_author)


@private_router.callback_query(F.data.in_(["library_offer", "library_reading", "library_read"]))
async def library_action(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if callback.data == "library_offer":
        await _start_suggest(callback.message, state)
    elif callback.data == "library_reading":
        await _show_reading_list(callback.message)
    else:
        await _show_read_list(callback.message)


def _book_button_text(row):
    author = str(row.get("author", "") or "").strip()
    title = str(row.get("title", "") or "").strip()
    text = f"{author} — {title}" if author else title
    return text if len(text) <= 60 else text[:59].rstrip() + "…"


def _format_book_card(row):
    """Карточка книги для показа из списков библиотеки."""
    author = str(row.get("author", "") or "").strip()
    title = str(row.get("title", "") or "").strip()
    country = str(row.get("country", "") or "").strip()
    genre = str(row.get("genre", "") or "").strip()
    pages = row.get("pages", 0) or 0
    description = str(row.get("description", "") or "").strip()
    link = str(row.get("link", "") or "").strip()
    suggested_by = str(row.get("suggested_by", "") or "").strip()
    lines = [
        f"📘 {title or '—'}",
        f"✍️ {author or '—'}",
        f"🌍 {country or '—'}",
        f"🎭 {genre or '—'}",
        f"🔢 {pages or '—'}" + (" стр." if pages else ""),
        f"📝 {description or '—'}",
        f"🔗 {link or '—'}",
    ]
    if suggested_by:
        lines.append(f"💡 Предложил(а): {suggested_by}")
    return "\n".join(lines)


def _list_payload(books, title):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=_book_button_text(row), callback_data=f"bookcard_{idx}")]
        for idx, row in books.iterrows()
    ])
    return f"{title} ({len(books)}):\nВыберите книгу, чтобы открыть карточку:", kb


async def _show_reading_list(message: Message):
    df = storage.load_books()
    books = df[(~df["read"]) & df["reviewed"]]
    if books.empty:
        await message.answer("📭 Пусто.")
        return
    text, kb = _list_payload(books, "📚 Для чтения")
    await message.answer(text, reply_markup=kb)


async def _show_read_list(message: Message):
    df = storage.load_books()
    books = df[df["read"]]
    if books.empty:
        await message.answer("📭 Пусто.")
        return
    text, kb = _list_payload(books, "📖 Прочитаны")
    await message.answer(text, reply_markup=kb)


@private_router.callback_query(F.data.startswith("bookcard_"))
async def show_book_card(callback: CallbackQuery):
    try:
        idx = int(callback.data.split("_", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    df = storage.load_books()
    if not 0 <= idx < len(df):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    row = df.iloc[idx]
    if not (row["reviewed"] or row["read"]):
        await callback.answer("Книга ещё не прошла ревью.", show_alert=True)
        return
    await callback.answer()
    back_data = "back_read" if row["read"] else "back_reading"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Назад к списку", callback_data=back_data)]
    ])
    await callback.message.edit_text(_format_book_card(row), reply_markup=kb)


@private_router.callback_query(F.data.in_(["back_reading", "back_read"]))
async def book_list_back(callback: CallbackQuery):
    await callback.answer()
    df = storage.load_books()
    if callback.data == "back_read":
        books, title = df[df["read"]], "📖 Прочитаны"
    else:
        books, title = df[(~df["read"]) & df["reviewed"]], "📚 Для чтения"
    if books.empty:
        await callback.message.edit_text("📭 Пусто.")
        return
    text, kb = _list_payload(books, title)
    await callback.message.edit_text(text, reply_markup=kb)


# --- Пользователь: предложить книгу ---
@private_router.message(F.text == "Предложить книгу")
async def suggest_book(message: Message, state: FSMContext):
    await _start_suggest(message, state)


@private_router.message(AddBook.waiting_for_author)
async def process_author(message: Message, state: FSMContext):
    await state.update_data(author=message.text)
    await message.answer("📘 Введите название:")
    await state.set_state(AddBook.waiting_for_title)


@private_router.message(AddBook.waiting_for_title)
async def process_title(message: Message, state: FSMContext):
    data = await state.get_data()
    author, title = data["author"], message.text

    df = storage.load_books()
    if storage.find_book(df, author, title) is not None:
        await message.answer("❗ Такая книга уже есть.")
    else:
        storage.add_suggestion(df, author, title)
        storage.save_books(df)
        await message.answer("✅ Книга добавлена. Админу — уведомление.")
        for admin_id in bot_admins:
            try:
                await bot.send_message(admin_id, f"🔔 Новая книга: {author} — {title}")
            except Exception:
                pass
    await state.clear()


# --- Пользователь: списки (текстовые кнопки старой клавиатуры) ---
@private_router.message(F.text == "Список для чтения")
async def list_to_read(message: Message):
    await _show_reading_list(message)


@private_router.message(F.text == "Прочитанные книги")
async def list_read(message: Message):
    await _show_read_list(message)


# --- Админ: ревью книг ---
@private_router.message(F.text == "Ревью книг")
async def start_review(message: Message):
    """В список попадают только книги, ещё не прошедшие ревью (reviewed=False)."""
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только администраторы группы могут использовать эту команду.")
        return
    df = storage.load_books()
    pending = df[~df["reviewed"]]
    if pending.empty:
        await message.answer("📭 Нет книг для ревью.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"{row['author'] or '—'} — {row['title']}",
            callback_data=f"review_{idx}",
        )]
        for idx, row in pending.iterrows()
    ])
    await message.answer(
        f"🔧 Выберите книгу для ревью (не прошли ревью: {len(pending)}):",
        reply_markup=kb,
    )


@private_router.callback_query(F.data.startswith("review_"))
async def start_book_review(callback: CallbackQuery, state: FSMContext):
    """Админ выбрал книгу — сразу спрашиваем GigaChat (страна, жанр, страницы,
    описание) и ищем ссылку на Яндекс Книгах / Флибусте."""
    if not is_bot_admin(callback.from_user.id):
        await callback.answer("❌ Только администраторы группы могут делать ревью.", show_alert=True)
        return
    await callback.answer()
    idx = int(callback.data.split("_", 1)[1])
    df = storage.load_books()
    if not 0 <= idx < len(df):
        await callback.message.answer("❌ Книга не найдена — начните ревью заново.")
        return
    book = df.iloc[idx]
    author, title = book["author"], book["title"]
    await state.set_data({
        "book_index": idx,
        "author": author,
        "title": title,
        "link": book.get("link", ""),
    })
    await state.set_state(ReviewBook.searching)
    await callback.message.answer("🔍 Спрашиваю GigaChat и ищу ссылку...")
    await _run_gigachat_search(callback.message, state)


async def _run_gigachat_search(message: Message, state: FSMContext):
    data = await state.get_data()
    author, title = data["author"], data["title"]

    try:
        result = await asyncio.to_thread(gigachat_meta.lookup_book, author, title)
    except gigachat_meta.GigaChatError as e:
        await _ask_country_manually(message, state, f"❌ GigaChat недоступен: {e}.")
        return

    if not (result["found"] and (result["genre"] or result["description"])):
        await _ask_country_manually(message, state, "❌ GigaChat не узнал книгу.")
        return

    # канонические имя автора и название от GigaChat: по ним ищем ссылку
    # и именно их сохраняем в таблицу вместо исходных (как их записали в группе)
    canon_author = result.get("author_full") or author
    canon_title = result.get("title_full") or title
    link, source = await asyncio.to_thread(book_links.find_link, canon_author, canon_title)
    if link and not data.get("link"):
        link_source = source
    elif data.get("link"):
        link, link_source = data["link"], "из таблицы"
    else:
        link_source = None

    await state.update_data(
        author=canon_author,
        title=canon_title,
        country=result.get("country") or "",
        genre=result.get("genre", ""),
        pages=result.get("pages", 0),
        description=result.get("description", ""),
        link=link or "",
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Использовать", callback_data="use_giga_data")],
        [InlineKeyboardButton(text="✏️ Редактировать", callback_data="edit_manually")],
    ])
    link_line = f"🔗 {link} ({link_source})" if link else "🔗 не найдена"
    renamed_line = (
        f"✏️ Написание обновится (было: {author} — {title})\n"
        if canon_author != author or canon_title != title else ""
    )
    await message.answer(
        f"✅ Найдено:\n"
        f"📘 {canon_title}\n"
        f"✍️ {canon_author}\n"
        f"{renamed_line}"
        f"🌍 {result.get('country') or '—'}\n"
        f"🎭 {result['genre'] or '—'}\n"
        f"🔢 {result['pages'] or '—'}\n"
        f"📝 {(result['description'] or '—')[:500]}\n"
        f"{link_line}",
        reply_markup=kb,
    )


async def _ask_country_manually(message: Message, state: FSMContext, reason: str):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇷🇺 Отечественная", callback_data="country_russia")],
        [InlineKeyboardButton(text="🌍 Зарубежная", callback_data="country_foreign")],
    ])
    await message.answer(f"{reason}\nВыберите страну вручную:", reply_markup=kb)
    await state.set_state(ReviewBook.waiting_country)


# --- Ручной ввод (если GigaChat книгу не узнал) ---
@private_router.callback_query(ReviewBook.waiting_country, F.data.startswith("country_"))
async def process_country(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(country="отечественная" if "russia" in callback.data else "зарубежная")
    await callback.message.answer("🎭 Жанр:")
    await state.set_state(ReviewBook.waiting_genre)


@private_router.callback_query(F.data == "use_giga_data")
async def use_giga_data(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()
    if "genre" not in data:
        await callback.message.answer("Данные устарели — начните ревью заново.")
        return
    await callback.message.answer("✅ Данные приняты.")
    await ask_link_or_file(callback.message, state)


@private_router.callback_query(F.data == "edit_manually")
async def edit_manually(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("✏️ Редактирование.\n🎭 Жанр:")
    await state.set_state(ReviewBook.waiting_genre)


# --- FSM: ручной ввод ---
@private_router.message(ReviewBook.waiting_genre)
async def process_genre(message: Message, state: FSMContext):
    await state.update_data(genre=message.text)
    await message.answer("🔢 Страницы:")
    await state.set_state(ReviewBook.waiting_pages)


@private_router.message(ReviewBook.waiting_pages)
async def process_pages(message: Message, state: FSMContext):
    try:
        pages = int(message.text)
    except (TypeError, ValueError):
        await message.answer("Введите число.")
        return
    await state.update_data(pages=pages)
    await message.answer("📝 Описание:")
    await state.set_state(ReviewBook.waiting_description)


@private_router.message(ReviewBook.waiting_description)
async def process_desc(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    await ask_link_or_file(message, state)


async def ask_link_or_file(message: Message, state: FSMContext):
    data = await state.get_data()
    current = (data.get("link") or "").strip()
    if current:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Оставить найденную ссылку", callback_data="link_keep")],
            [InlineKeyboardButton(text="✏️ Ввести другую", callback_data="link_yes")],
            [InlineKeyboardButton(text="⏭ Без ссылки", callback_data="link_none")],
        ])
        text = f"Ссылка: {current}\nОставить её или ввести другую?"
    else:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔗 Есть ссылка", callback_data="link_yes")],
            [InlineKeyboardButton(text="⏭ Нет ссылки и файла", callback_data="link_none")],
        ])
        text = "Есть ссылка?"
    await message.answer(text, reply_markup=kb)
    await state.set_state(ReviewBook.waiting_link_or_file)


@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_keep")
async def keep_link(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await show_confirmation(callback.message, state)


@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_yes")
async def ask_link(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("📎 Введите ссылку:")
    await state.set_state(ReviewBook.confirm)


@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_none")
async def skip_link(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(link="")
    await show_confirmation(callback.message, state)


@private_router.message(ReviewBook.confirm, F.text)
async def save_link(message: Message, state: FSMContext):
    await state.update_data(link=message.text.strip())
    await show_confirmation(message, state)


async def show_confirmation(message: Message, state: FSMContext):
    data = await state.get_data()
    description = str(data.get("description", "") or "")
    link = data.get("link", "")
    text = (
        f"📋 Подтвердите:\n"
        f"📘 {data.get('title', '')}\n"
        f"✍️ {data.get('author', '')}\n"
        f"🌍 {data.get('country', '')}\n"
        f"🎭 {data.get('genre', '') or '—'}\n"
        f"🔢 {data.get('pages', 0) or '—'}\n"
        f"📝 {description[:100]}{'...' if len(description) > 100 else ''}\n"
        f"🔗 {link if link else '—'}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Сохранить", callback_data="save_book")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_book")],
    ])
    await message.answer(text, reply_markup=kb)


@private_router.callback_query(F.data == "save_book")
async def save_book(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()
    if "book_index" not in data:
        await callback.message.answer("❌ Данные ревью потеряны — начните заново.")
        await state.clear()
        return
    df = storage.load_books()
    idx = data["book_index"]
    if not 0 <= idx < len(df):
        await callback.message.answer("❌ Книга не найдена — начните ревью заново.")
        await state.clear()
        return
    df.at[idx, "author"] = data.get("author", "")
    df.at[idx, "title"] = data.get("title", "")
    df.at[idx, "country"] = data.get("country", "")
    df.at[idx, "genre"] = data.get("genre", "")
    df.at[idx, "pages"] = data.get("pages", 0)
    df.at[idx, "description"] = data.get("description", "")
    df.at[idx, "link"] = data.get("link", "")
    df.at[idx, "reviewed"] = True
    storage.save_books(df)
    await callback.message.answer("✅ Книга добавлена в список!")
    await state.clear()


@private_router.callback_query(F.data == "cancel_book")
async def cancel_book(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("❌ Отменено.")
    await state.clear()


# --- Голосования (нативные опросы в группе, только админы) ---
_MONTHS_PREPOSITIONAL = [
    "январе", "феврале", "марте", "апреле", "мае", "июне",
    "июле", "августе", "сентябре", "октябре", "ноябре", "декабре",
]


def _next_month_name():
    today = date.today()
    month = today.month + 1 if today.month < 12 else 1
    return _MONTHS_PREPOSITIONAL[month - 1]


def _norm_genre(value):
    return " ".join(str(value or "").lower().replace("ё", "е").split())


def _plural_votes(n):
    if n % 10 == 1 and n % 100 != 11:
        return "голос"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "голоса"
    return "голосов"


def _genre_options(df):
    """Жанры книг из «Списка для чтения» (прошли ревью и не прочитаны)."""
    books = df[df["reviewed"] & ~df["read"]]
    counts = {}
    display = {}
    for genre in books["genre"]:
        key = _norm_genre(genre)
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        display.setdefault(key, str(genre).strip())
    ordered = sorted(counts, key=lambda k: (-counts[k], display[k].lower()))
    return [{"text": display[k], "genre": display[k]} for k in ordered[:10]]


def _book_candidates(df, genre=""):
    """Индексы книг для голосования: прошли ревью и ещё не прочитаны.

    Если жанр не задан (жанр не выбирали) — все такие книги.
    """
    key = _norm_genre(genre)
    books = df[df["reviewed"] & ~df["read"]]
    if not key:
        return [int(idx) for idx in books.index]
    return [int(idx) for idx, row in books.iterrows() if _norm_genre(row["genre"]) == key]


def _book_option_text(author, title):
    text = f"{author} — {title}" if author else str(title)
    return text if len(text) <= 100 else text[:99].rstrip() + "…"


async def _start_poll(reply, kind: str, question: str, options: list, scope: str = ""):
    """reply — Message из чата (команда или callback), куда ответить об ошибке/успехе.

    scope — пояснение к вариантам (например, «без жанра» или «в жанре «Фантастика»»).
    """
    async def say(text):
        await reply.answer(text)

    if not GROUP_CHAT_ID:
        await say("❌ GROUP_CHAT_ID не настроен — некуда отправлять голосование.")
        return
    active = voting.get_active()
    if active:
        await say(
            "⚠️ Уже идёт голосование: «%s».\nСначала завершите его кнопкой «⏹ Завершить голосование»."
            % active.get("question", "")
        )
        return
    thread_id = target_thread_id("voting")
    try:
        poll_msg = await bot.send_poll(
            chat_id=GROUP_CHAT_ID,
            question=question,
            options=[o["text"] for o in options],
            is_anonymous=False,
            **_thread_kwargs(thread_id),
        )
    except TelegramBadRequest as e:
        logging.warning("Не удалось отправить опрос: %s", e)
        if thread_id and _is_topic_error(e):
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💬 Слать в общий чат (General)",
                                      callback_data="topics_pick_voting_0")],
                [InlineKeyboardButton(text="⚙️ Настроить топики", callback_data="topics_menu")],
            ])
            await reply.answer(
                f"❌ Не удалось отправить голосование в топик {thread_id}: {e}\n"
                f"Похоже, топик закрыт или удалён. Выберите другой топик или отправляйте в общий чат.",
                reply_markup=kb,
            )
            return
        await say(f"❌ Не удалось отправить голосование в группу: {e}")
        return
    except Exception as e:
        logging.warning("Не удалось отправить опрос: %s", e)
        await say(f"❌ Не удалось отправить голосование в группу: {e}")
        return
    if getattr(poll_msg, "poll", None) is None:
        await say("❌ Telegram не вернул данные опроса — попробуйте ещё раз.")
        return
    voting.start_poll(kind, GROUP_CHAT_ID, poll_msg.message_id, poll_msg.poll.id, question, options,
                      thread_id=thread_id)
    scope_line = f"\n📏 Книги: {scope}." if scope else ""
    where = f"в топик {thread_id}" if thread_id else "в группу"
    await say(
        f"🗳 Голосование отправлено {where}: {question}\n"
        f"Вариантов: {len(options)}.{scope_line}\n"
        f"Итоги — кнопкой «⏹ Завершить голосование»."
    )


VOTING_MENU_TEXT = "🗳 Что делаем с голосованием?"


def _voting_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗳 Голосование по жанру", callback_data="vote_genre")],
        [InlineKeyboardButton(text="📚 Голосование по книге месяца", callback_data="vote_book")],
        [InlineKeyboardButton(text="⏹ Завершить голосование", callback_data="vote_finish")],
        [InlineKeyboardButton(text="📊 Просмотр результатов", callback_data="vote_results")],
        [InlineKeyboardButton(text="📣 Объявление книги месяца", callback_data="vote_announce")],
        [InlineKeyboardButton(text="⚙️ Топики", callback_data="topics_menu")],
    ])


@private_router.message(F.text == "Голосование")
async def voting_menu(message: Message):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только администраторы группы могут использовать эту команду.")
        return
    await message.answer(VOTING_MENU_TEXT, reply_markup=_voting_menu_kb())


# --- Настройка топиков прямо в боте (только админы, личка) ---
_TOPIC_KIND_TITLES = {"voting": "голосований", "announce": "объявлений"}


def _topics_text():
    seen = sorted(settings.seen_topics())
    lines = [
        "⚙️ Куда бот отправляет сообщения в группе:",
        f"🗳 Голосования и итоги — {_topic_label(target_thread_id('voting'))}",
        f"📣 Объявления книги месяца — {_topic_label(target_thread_id('announce'))}",
        "",
        "Выберите пункт ниже, чтобы поменять топик, или проверьте отправку.",
    ]
    if seen:
        lines.append("👀 Топики, где бот видел сообщения: " + ", ".join(str(t) for t in seen))
    return "\n".join(lines)


def _topics_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗳 Топик для голосований", callback_data="topics_kind_voting")],
        [InlineKeyboardButton(text="📣 Топик для объявлений", callback_data="topics_kind_announce")],
        [InlineKeyboardButton(text="🧪 Проверить голосования", callback_data="topics_test_voting")],
        [InlineKeyboardButton(text="🧪 Проверить объявления", callback_data="topics_test_announce")],
        [InlineKeyboardButton(text="← Назад", callback_data="vote_menu")],
    ])


def _topics_picker_text(kind):
    current = target_thread_id(kind)
    what = "голосования" if kind == "voting" else "объявления книги месяца"
    return (
        f"Выберите топик для {_TOPIC_KIND_TITLES[kind]} (сейчас: {_topic_label(current)}).\n\n"
        f"Как узнать ID топика:\n"
        f"• в Telegram нажмите на топик правой кнопкой → «Скопировать ссылку» — "
        f"последнее число в ссылке (t.me/c/…/<ID>) и есть ID топика;\n"
        f"• или напишите в нужном топике группы /topic@<имя бота>.\n\n"
        f"💬 Общий чат (General) — {what} будут приходить в группу без топика."
    )


def _topics_picker_kb(kind):
    rows = [
        [InlineKeyboardButton(text=f"Топик {tid}", callback_data=f"topics_pick_{kind}_{tid}")]
        for tid in sorted(settings.seen_topics())
    ]
    rows.append([InlineKeyboardButton(text="💬 Общий чат (General)", callback_data=f"topics_pick_{kind}_0")])
    rows.append([InlineKeyboardButton(text="✏️ Ввести ID вручную", callback_data=f"topics_manual_{kind}")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="topics_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit_or_answer(message: Message, text, kb=None):
    try:
        await message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            await message.answer(text, reply_markup=kb)
    except Exception:
        await message.answer(text, reply_markup=kb)


async def _test_topic(reply: Message, kind: str):
    """Шлёт в выбранный топик короткое тестовое сообщение и проверяет, что оно ушло."""
    tid = target_thread_id(kind)
    text = f"🧪 Проверка связи: сюда бот будет отправлять {_TOPIC_KIND_TITLES[kind]}."
    try:
        sent = await bot.send_message(chat_id=GROUP_CHAT_ID, text=text, **_thread_kwargs(tid))
    except TelegramBadRequest as e:
        logging.warning("Проверка топика %s не удалась: %s", tid, e)
        if tid and _is_topic_error(e):
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💬 Слать в общий чат (General)",
                                      callback_data=f"topics_pick_{kind}_0")],
                [InlineKeyboardButton(text="← Назад", callback_data="topics_menu")],
            ])
            await reply.answer(
                f"❌ Топик {tid} недоступен: {e}\n"
                f"Похоже, он закрыт или удалён. Выберите другой топик или отправляйте в общий чат.",
                reply_markup=kb)
            return
        await reply.answer(f"❌ Не удалось отправить проверку: {e}")
        return
    except Exception as e:
        logging.warning("Проверка топика %s не удалась: %s", tid, e)
        await reply.answer(f"❌ Не удалось отправить проверку: {e}")
        return
    # убираем тестовое сообщение, чтобы не засорять группу (если получится)
    try:
        await bot.delete_message(chat_id=GROUP_CHAT_ID, message_id=sent.message_id)
    except Exception as e:
        logging.debug("Тестовое сообщение не удалось удалить: %s", e)
    await reply.answer(f"✅ Проверка пройдена: сообщение ушло в {_topic_label(tid)}.")


async def _apply_topic(reply: Message, kind: str, tid):
    """Сохраняет топик и показывает меню топиков с подтверждением."""
    tid = settings.set_topic(kind, tid)
    what = "Голосования" if kind == "voting" else "Объявления"
    prefix = f"✅ {what} теперь идут в {_topic_label(tid)}.\n\n"
    await _edit_or_answer(reply, prefix + _topics_text(), _topics_menu_kb())


def _parse_topic_input(text):
    """'общий'/'general'/'off'/'0' → None (общий чат); число → int; иначе ValueError."""
    value = (text or "").strip().lower()
    if value in ("общий", "общий чат", "general", "off", "выкл", "0", "нет", "-"):
        return None
    if value.isdigit() and int(value) > 0:
        return int(value)
    raise ValueError("не число")


@private_router.callback_query(F.data.startswith("topics_"))
async def topics_callback(callback: CallbackQuery, state: FSMContext):
    if not is_bot_admin(callback.from_user.id):
        await callback.answer("❌ Только администраторы группы могут делать это.", show_alert=True)
        return
    data = callback.data
    if data == "topics_menu":
        await callback.answer()
        await state.clear()
        await _edit_or_answer(callback.message, _topics_text(), _topics_menu_kb())
        return
    if data in ("topics_kind_voting", "topics_kind_announce"):
        kind = data.rsplit("_", 1)[1]
        await callback.answer()
        await state.clear()
        await _edit_or_answer(callback.message, _topics_picker_text(kind), _topics_picker_kb(kind))
        return
    if data in ("topics_test_voting", "topics_test_announce"):
        kind = data.rsplit("_", 1)[1]
        await callback.answer()
        await _test_topic(callback.message, kind)
        return
    if data.startswith("topics_pick_"):
        await callback.answer()
        rest = data[len("topics_pick_"):]
        kind, _, raw_tid = rest.partition("_")
        if kind not in settings.TOPIC_KINDS or not raw_tid.lstrip("-").isdigit():
            return
        await state.clear()
        await _apply_topic(callback.message, kind, int(raw_tid))
        return
    if data.startswith("topics_manual_"):
        kind = data[len("topics_manual_"):]
        if kind not in settings.TOPIC_KINDS:
            await callback.answer()
            return
        await state.set_state(TopicSetup.waiting)
        await state.update_data(topic_kind=kind)
        await callback.answer()
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="← Отмена", callback_data="topics_menu")],
        ])
        what = "голосований" if kind == "voting" else "объявлений"
        await _edit_or_answer(
            callback.message,
            f"✏️ Введите ID топика для {what} (число из ссылки на топик t.me/c/…/<ID>).\n"
            f"Чтобы отправлять в общий чат (General), напишите «общий».",
            kb,
        )
        return
    await callback.answer()


@private_router.message(TopicSetup.waiting, F.text)
async def topics_manual_input(message: Message, state: FSMContext):
    if not is_bot_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    kind = data.get("topic_kind") or "voting"
    try:
        tid = _parse_topic_input(message.text)
    except ValueError:
        await message.answer("❌ Нужно число — ID топика, или слово «общий» для общего чата. Попробуйте ещё раз:")
        return
    await state.clear()
    tid = settings.set_topic(kind, tid)
    what = "Голосования" if kind == "voting" else "Объявления"
    await message.answer(
        f"✅ {what} теперь идут в {_topic_label(tid)}.\n\n" + _topics_text(),
        reply_markup=_topics_menu_kb(),
    )


@private_router.callback_query(F.data == "vote_menu")
async def voting_menu_back(callback: CallbackQuery):
    if not is_bot_admin(callback.from_user.id):
        await callback.answer("❌ Только администраторы группы могут делать это.", show_alert=True)
        return
    await callback.answer()
    await _edit_or_answer(callback.message, VOTING_MENU_TEXT, _voting_menu_kb())


async def _vote_genre(reply: Message):
    options = _genre_options(storage.load_books())
    if len(options) < 2:
        await reply.answer(
            "❌ Недостаточно жанров для голосования: нужно минимум 2 жанра "
            "среди книг, прошедших ревью и ещё не прочитанных."
        )
        return
    question = f"Какой жанр читаем в {_next_month_name()}?"
    await _start_poll(reply, "genre", question, options)


async def _vote_book(reply: Message):
    """Книга месяца: если жанр уже выбран — спрашиваем, голосовать по жанру или без.

    Если голосования по жанру ещё не было — предупреждаем и просим подтвердить.
    """
    chosen = voting.load().get("chosen_genre") or ""
    if chosen:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"🎭 По жанру «{chosen}»", callback_data="votebook_genre")],
            [InlineKeyboardButton(text="📚 Без жанра (все книги)", callback_data="votebook_any")],
        ])
        await reply.answer(
            f"В таблице выбран жанр «{chosen}». Среди каких книг голосуем?",
            reply_markup=kb,
        )
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Да, продолжить", callback_data="votebook_any")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="votebook_cancel")],
    ])
    await reply.answer(
        "⚠️ Голосования по жанрам ещё не было — жанр не выбран.\n"
        "Продолжить голосование по книге месяца среди всех непрочитанных книг?",
        reply_markup=kb,
    )


async def _start_book_poll(reply: Message, genre: str):
    df = storage.load_books()
    idxs = _book_candidates(df, genre)
    if not idxs:
        if genre:
            await reply.answer(f"❌ В жанре «{genre}» нет книг, прошедших ревью и ещё не прочитанных.")
        else:
            await reply.answer("❌ Нет книг, прошедших ревью и ещё не прочитанных.")
        return
    if len(idxs) < 2:
        if genre:
            await reply.answer(
                f"❌ В жанре «{genre}» только одна подходящая книга — нужно минимум 2 для голосования."
            )
        else:
            await reply.answer("❌ Подходящая книга только одна — нужно минимум 2 для голосования.")
        return
    if len(idxs) > 10:
        idxs = sorted(random.sample(idxs, 10))
    options = []
    used_texts = set()
    for idx in idxs:
        row = df.iloc[idx]
        text = _book_option_text(str(row["author"]), str(row["title"]))
        base, n = text, 2
        while text in used_texts:  # Telegram не любит одинаковые варианты опроса
            suffix = f" ({n})"
            text = base[:100 - len(suffix)].rstrip() + suffix
            n += 1
        used_texts.add(text)
        options.append({
            "text": text,
            "book_index": idx,
            "author": str(row["author"]),
            "title": str(row["title"]),
        })
    question = f"Какую книгу читаем в {_next_month_name()}?"
    scope = f"в жанре «{genre}»" if genre else "без жанра (все непрочитанные книги)"
    await _start_poll(reply, "book", question, options, scope=scope)


@dp.poll_answer()
async def on_poll_answer(poll_answer: PollAnswer):
    active = voting.get_active()
    if not active or str(active.get("poll_id")) != str(poll_answer.poll_id):
        return
    user = poll_answer.user
    if user is None:
        return
    voting.record_vote(poll_answer.poll_id, user.id, poll_answer.option_ids, user.full_name)


def _format_results(result):
    kind = result.get("type")
    title = "Голосование по жанру" if kind == "genre" else "Голосование по книге месяца"
    lines = [f"📊 {title} — итоги:"]
    options = result.get("options") or []
    counts = result.get("counts") or []
    voters = result.get("voters") or []
    for i, opt in enumerate(options):
        c = counts[i] if i < len(counts) else 0
        names = voters[i] if i < len(voters) else []
        line = f"• {opt.get('text', '')} — {c} {_plural_votes(c)}"
        if names:
            line += f" ({', '.join(names)})"
        lines.append(line)
    winner = result.get("winner")
    if winner is not None and winner < len(options):
        opt = options[winner]
        if kind == "genre":
            lines.append(f"🏆 Победил жанр: {opt.get('genre') or opt.get('text', '')}")
        else:
            lines.append(f"🏆 Книга месяца: {opt.get('author', '')} — {opt.get('title', '')}")
    elif any(counts):
        top = max(counts)
        leaders = [options[i].get("text", "") for i, c in enumerate(counts) if c == top and top > 0]
        lines.append(f"🤝 Ничья: {', '.join(leaders)} — решите, что выбрать.")
    else:
        lines.append("😕 Никто не проголосовал.")
    return "\n".join(lines)


async def _finish_vote(reply: Message):
    active = voting.get_active()
    if not active:
        await reply.answer("ℹ️ Нет активного голосования.")
        return
    counts = None
    try:
        poll = await bot.stop_poll(chat_id=active["chat_id"], message_id=active["message_id"])
        counts = [opt.voter_count for opt in poll.options]
    except Exception as e:
        logging.warning("stop_poll не удался, беру сохранённые голоса: %s", e)
    stored_counts, voters = voting.count_votes(active)
    if counts is None:
        counts = stored_counts
    else:
        # StopPoll мог вернуть счётчики, а имена есть только в poll_answer
        voters = voters if sum(counts) == sum(stored_counts) else [[] for _ in counts]
    result = voting.finish_poll(counts, voters)
    text = _format_results(result)
    await reply.answer("✅ Голосование завершено.")
    if GROUP_CHAT_ID:
        try:
            # итоги — в тот же топик, где был опрос (у старых опросов ключа нет — текущий)
            poll_thread = active["thread_id"] if "thread_id" in active else _UNSET
            await _send_to_group(text, thread_id=poll_thread)
        except Exception as e:
            logging.warning("Не удалось отправить итоги в группу: %s", e)
            await reply.answer(f"⚠️ Итоги не удалось отправить в группу: {e}")
    await reply.answer(text)


async def _view_results(reply: Message):
    data = voting.load()
    parts = []
    active = data.get("current")
    if active:
        counts, voters = voting.count_votes(active)
        parts.append(f"🗳 Идёт голосование: {active.get('question', '')}")
        for i, opt in enumerate(active.get("options") or []):
            c = counts[i] if i < len(counts) else 0
            names = voters[i] if i < len(voters) else []
            line = f"• {opt.get('text', '')} — {c} {_plural_votes(c)}"
            if names:
                line += f" ({', '.join(names)})"
            parts.append(line)
    else:
        parts.append("🗳 Активного голосования нет.")
    for kind in ("genre", "book"):
        res = (data.get("results") or {}).get(kind)
        if res:
            parts.append("")
            parts.append(_format_results(res))
    if data.get("chosen_genre"):
        parts.append(f"\n🎭 Выбранный жанр: {data['chosen_genre']}")
    bom = data.get("book_of_month")
    if bom:
        parts.append(f"📚 Книга месяца: {bom.get('author', '')} — {bom.get('title', '')}")
    await reply.answer("\n".join(parts))


def _norm_text(value):
    return " ".join(str(value or "").lower().replace("ё", "е").split())


async def _announce_book(reply: Message):
    bom = voting.load().get("book_of_month")
    if not bom:
        await reply.answer(
            "❌ Книга месяца ещё не выбрана — сначала завершите голосование по книге месяца."
        )
        return
    if not GROUP_CHAT_ID:
        await reply.answer("❌ GROUP_CHAT_ID не настроен — некуда отправлять объявление.")
        return
    df = storage.load_books()
    row = None
    idx = bom.get("book_index")
    if isinstance(idx, int) and 0 <= idx < len(df) and \
            _norm_text(df.iloc[idx]["title"]) == _norm_text(bom.get("title", "")):
        row = df.iloc[idx]
    else:
        found = storage.find_book(df, bom.get("author", ""), bom.get("title", ""))
        if found is not None:
            row = df.iloc[found]
    author = str(row["author"] if row is not None else bom.get("author", ""))
    title = str(row["title"] if row is not None else bom.get("title", ""))
    lines = [f"📖 Книга месяца: {author} — {title}"]
    if row is not None:
        meta = []
        if row.get("country"):
            meta.append(f"🌍 {row['country']}")
        if row.get("genre"):
            meta.append(f"🎭 {row['genre']}")
        if row.get("pages"):
            meta.append(f"🔢 {row['pages']} стр.")
        if meta:
            lines.append(" · ".join(meta))
        if row.get("description"):
            lines.append(f"📝 {row['description']}")
        if row.get("link"):
            lines.append(f"🔗 {row['link']}")
    text = "\n".join(lines)
    thread_id = target_thread_id("announce")
    try:
        await _send_to_group(text, thread_id=thread_id)
    except TelegramBadRequest as e:
        logging.warning("Не удалось отправить объявление в группу: %s", e)
        if thread_id and _is_topic_error(e):
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💬 Слать в общий чат (General)",
                                      callback_data="topics_pick_announce_0")],
                [InlineKeyboardButton(text="⚙️ Настроить топики", callback_data="topics_menu")],
            ])
            await reply.answer(
                f"❌ Не удалось отправить объявление в топик {thread_id}: {e}\n"
                f"Похоже, топик закрыт или удалён. Выберите другой топик или отправляйте в общий чат.",
                reply_markup=kb,
            )
            return
        await reply.answer(f"❌ Не удалось отправить объявление в группу: {e}")
        return
    except Exception as e:
        logging.warning("Не удалось отправить объявление в группу: %s", e)
        await reply.answer(f"❌ Не удалось отправить объявление в группу: {e}")
        return
    where = f"в топик {thread_id}" if thread_id else "в группу"
    await reply.answer(f"📣 Объявление отправлено {where}:\n{text}")


_VOTING_ACTIONS = {
    "vote_genre": _vote_genre,
    "vote_book": _vote_book,
    "vote_finish": _finish_vote,
    "vote_results": _view_results,
    "vote_announce": _announce_book,
}


@private_router.callback_query(F.data.in_(list(_VOTING_ACTIONS)))
async def voting_action(callback: CallbackQuery):
    if not is_bot_admin(callback.from_user.id):
        await callback.answer("❌ Только администраторы группы могут делать это.", show_alert=True)
        return
    await callback.answer()
    await _VOTING_ACTIONS[callback.data](callback.message)


@private_router.callback_query(F.data.in_(["votebook_genre", "votebook_any", "votebook_cancel"]))
async def voting_book_choice(callback: CallbackQuery):
    if not is_bot_admin(callback.from_user.id):
        await callback.answer("❌ Только администраторы группы могут делать это.", show_alert=True)
        return
    await callback.answer()
    if callback.data == "votebook_cancel":
        try:
            await callback.message.edit_text("❌ Голосование отменено.")
        except Exception:
            await callback.message.answer("❌ Голосование отменено.")
        return
    genre = ""
    if callback.data == "votebook_genre":
        genre = voting.load().get("chosen_genre") or ""
    await _start_book_poll(callback.message, genre)


# --- Запуск ---
async def auto_refresh_admins():
    while True:
        await refresh_bot_admins()
        await asyncio.sleep(600)  # Каждые 10 минут


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not GROUP_CHAT_ID or GROUP_CHAT_ID == -100123456789:
        logging.warning(
            "GROUP_CHAT_ID не задан или оставлен заглушкой (-100123456789) — "
            "участники группы не смогут пользоваться ботом."
        )
    try:
        me = await bot.get_me()
        logging.info("Бот: @%s (%s)", me.username, me.id)
    except TelegramUnauthorizedError:
        raise SystemExit("Telegram не принял BOT_TOKEN — проверьте токен в .env.") from None

    await refresh_bot_admins()
    asyncio.create_task(auto_refresh_admins())
    print("Бот запущен...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
