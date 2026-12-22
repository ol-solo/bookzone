# -*- coding: utf-8 -*-
"""
Оффлайн-тесты для bot2.py и gigachat_meta.py (без сети и без Telegram).

Запуск (окружение book-zone):
    python test_bot2.py
"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

TOKEN = "123456:TEST_TOKEN_FOR_OFFLINE_TESTS"

_TMP = tempfile.mkdtemp(prefix="bookzone_test_")
# Подставляем тестовые значения ДО импорта bot2 (он читает .env при импорте).
os.environ["BOT_TOKEN"] = TOKEN
os.environ["GROUP_CHAT_ID"] = "-100999"
os.environ["GROUP_THREAD_ID"] = ""
os.environ["GIGACHAT_CREDENTIALS"] = "dGVzdDp0ZXN0"
os.environ["GIGACHAT_SCOPE"] = "GIGACHAT_API_PERS"
os.environ["GIGACHAT_BASE_URL"] = "https://api.giga.chat/v1"
os.environ["GIGACHAT_MODEL"] = "GigaChat-2-Max"

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
os.environ["GIGACHAT_CA_FILE"] = os.path.join(PROJECT_DIR, "certs", "russian_trusted_root_ca_pem.crt")
# Тесты работают в отдельной временной папке, чтобы не трогать настоящий books.xlsx:
# storage и bot2 обращаются к относительному пути "books.xlsx".
os.chdir(_TMP)

import storage

storage.BOOKS_FILE = os.path.join(_TMP, "books.xlsx")

import book_links
import bot2
import gigachat_meta
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.types import Update

class FakeSession(BaseSession):
    """Перехватывает все запросы к Telegram и записывает их."""

    sent = []
    admins = {1: ("creator",), 2: ("administrator",)}
    members = {1, 2, 3}  # 4 — не участник группы
    next_message_id = 1000
    poll_counts = None
    last_poll_options = None
    last_poll_id = None
    closed_threads = set()  # message_thread_id, при отправке в которые Telegram отвечает TOPIC_CLOSED
    failed = []              # запросы, отвергнутые Telegram (в sent не попадают)
    blocked_users = set()    # user_id, которые заблокировали бота в личке

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise NotImplementedError

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name in ("SendMessage", "SendPoll") and \
                getattr(method, "message_thread_id", None) in self.closed_threads:
            from aiogram.exceptions import TelegramBadRequest
            self.failed.append(method)
            raise TelegramBadRequest(method=method, message="Bad Request: TOPIC_CLOSED")
        if name == "SendMessage" and method.chat_id in self.blocked_users:
            from aiogram.exceptions import TelegramForbiddenError
            self.failed.append(method)
            raise TelegramForbiddenError(method=method, message="Forbidden: bot was blocked by the user")
        self.sent.append(method)
        if name == "DeleteMessage":
            return True
        if name == "GetMe":
            from aiogram.types import User
            return User(id=bot.id, is_bot=True, first_name="BookBot", username="book_bot")
        if name == "GetChatMember":
            uid = method.user_id
            if bot2.GROUP_CHAT_ID == -100999 and uid in self.members:
                from aiogram.types import ChatMemberMember, User
                return ChatMemberMember(user=User(id=uid, is_bot=False, first_name="U"))
            from aiogram.types import ChatMemberLeft, User
            return ChatMemberLeft(user=User(id=uid, is_bot=False, first_name="U"))
        if name == "GetChatAdministrators":
            from aiogram.types import ChatMemberOwner, ChatMemberAdministrator, User
            out = []
            for uid, (st,) in self.admins.items():
                user = User(id=uid, is_bot=False, first_name="A%d" % uid)
                if st == "creator":
                    out.append(ChatMemberOwner(user=user, is_anonymous=False))
                else:
                    out.append(ChatMemberAdministrator(user=user, can_be_edited=False, is_anonymous=False,
                                                       can_manage_chat=True, can_delete_messages=True,
                                                       can_manage_video_chats=True, can_restrict_members=True,
                                                       can_promote_members=False, can_change_info=True,
                                                       can_invite_users=True, can_post_messages=False))
            return out
        if name == "SendMessage":
            from aiogram.types import Message
            self.next_message_id += 1
            return Message(message_id=self.next_message_id, date=0,
                           chat={"id": method.chat_id, "type": "private"}, text=method.text)
        if name == "SendPoll":
            from aiogram.types import Message, Poll, PollOption
            self.next_message_id += 1
            poll = Poll(
                id="poll-%d" % self.next_message_id,
                question=method.question,
                options=[PollOption(text=t, voter_count=0) for t in method.options],
                total_voter_count=0,
                is_closed=False,
                is_anonymous=bool(method.is_anonymous),
                type="regular",
                allows_multiple_answers=False,
            )
            self.last_poll_options = list(method.options)
            FakeSession.last_poll_id = poll.id
            return Message(message_id=self.next_message_id, date=0,
                           chat={"id": method.chat_id, "type": "supergroup"},
                           text=method.question, poll=poll)
        if name == "StopPoll":
            from aiogram.types import Poll, PollOption
            active = bot2.voting.get_active()
            counts = self.poll_counts if self.poll_counts is not None else [0] * len(active["options"])
            poll = Poll(
                id=str(active.get("poll_id", "p")) if active else "p",
                question=active.get("question", "") if active else "",
                options=[PollOption(text=o["text"], voter_count=c)
                         for o, c in zip(active["options"], counts)] if active else [],
                total_voter_count=sum(counts),
                is_closed=True,
                is_anonymous=False,
                type="regular",
                allows_multiple_answers=False,
            )
            return poll
        if name == "EditMessageText":
            from aiogram.types import Message
            return Message(message_id=method.message_id or 11, date=0,
                           chat={"id": method.chat_id, "type": "private"}, text=method.text)
        if name == "AnswerCallbackQuery":
            return True
        if name == "GetUpdates":
            return []
        raise AssertionError("Неожиданный запрос к Telegram: %s" % name)


FakeSession.sent = []


def make_message(user_id, text=None, document=None):
    data = {
        "message_id": 10,
        "date": 0,
        "chat": {"id": user_id, "type": "private"},
        "from": {"id": user_id, "is_bot": False, "first_name": "U%d" % user_id},
    }
    if text is not None:
        data["text"] = text
    if document is not None:
        data["document"] = {"file_id": "f1", "file_unique_id": "u1", "file_name": document}
    return data


def make_callback(user_id, data, text="x"):
    return {
        "id": "cb1",
        "from": {"id": user_id, "is_bot": False, "first_name": "U%d" % user_id},
        "chat_instance": "ci",
        "data": data,
        "message": {"message_id": 11, "date": 0,
                    "chat": {"id": user_id, "type": "private"}, "text": text},
    }


async def feed(bot, dispatcher, **update_body):
    update = Update.model_validate({"update_id": 1, **update_body})
    await dispatcher.feed_update(bot, update)


def texts_of(sent):
    out = []
    for m in sent:
        text = getattr(m, "text", None)
        if text:
            out.append(text)
    return out


class BotFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        storage.save_books(storage.load_books().iloc[0:0])  # пустой временный books.xlsx
        bot2.bot_admins = set()
        bot2._member_cache.clear()
        FakeSession.sent = []
        FakeSession.poll_counts = None
        FakeSession.last_poll_options = None
        FakeSession.closed_threads = set()
        FakeSession.failed = []
        FakeSession.blocked_users = set()
        if os.path.exists(bot2.voting.VOTING_FILE):
            os.remove(bot2.voting.VOTING_FILE)
        if os.path.exists(bot2.settings.SETTINGS_FILE):
            os.remove(bot2.settings.SETTINGS_FILE)
        self.bot = Bot(token=TOKEN, session=FakeSession())
        bot2.bot = self.bot
        self.dp = bot2.dp
        bot2.storage_.storage.clear()  # свежий FSM на каждый тест
        await bot2.refresh_bot_admins()

    async def test_admins_loaded_from_group(self):
        self.assertEqual(bot2.bot_admins, {1, 2})

    async def test_start_user_and_admin(self):
        await feed(self.bot, self.dp, message=make_message(3, "/start"))
        texts = texts_of(FakeSession.sent)
        self.assertIn("📚 Добро пожаловать в книжный клуб!", texts)
        kb = [m.reply_markup for m in FakeSession.sent if getattr(m, "reply_markup", None)][0]
        buttons = [b.text for row in kb.keyboard for b in row]
        self.assertEqual(buttons, ["Библиотека"])
        self.assertEqual([[b.text for b in row] for row in kb.keyboard], [["Библиотека"]])

        FakeSession.sent = []
        await feed(self.bot, self.dp, message=make_message(1, "/start"))
        kb = [m.reply_markup for m in FakeSession.sent if getattr(m, "reply_markup", None)][0]
        buttons = [b.text for row in kb.keyboard for b in row]
        self.assertEqual(buttons, ["Библиотека", "Ревью книг", "Голосование"])
        # админская панель компактная: 3 кнопки в 2 ряда по две
        self.assertEqual([[b.text for b in row] for row in kb.keyboard],
                         [["Библиотека", "Ревью книг"], ["Голосование"]])

    async def test_non_member_is_rejected(self):
        await feed(self.bot, self.dp, message=make_message(4, "/start"))
        texts = texts_of(FakeSession.sent)
        self.assertEqual(len(texts), 1)
        self.assertIn("Я Вас не знаю", texts[0])

    async def test_suggest_book_flow_and_duplicate(self):
        await feed(self.bot, self.dp, message=make_message(3, "Предложить книгу"))
        await feed(self.bot, self.dp, message=make_message(3, "Фрэнк Герберт"))
        await feed(self.bot, self.dp, message=make_message(3, "Дюна"))
        df = storage.load_books()
        self.assertEqual(len(df), 1)
        self.assertEqual(df.loc[0, "author"], "Фрэнк Герберт")
        self.assertEqual(df.loc[0, "title"], "Дюна")
        self.assertFalse(df.loc[0, "reviewed"])
        # уведомление админам ушло
        admin_msgs = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.chat_id in (1, 2)]
        self.assertEqual(len(admin_msgs), 2)

        # повтор
        await feed(self.bot, self.dp, message=make_message(3, "Предложить книгу"))
        await feed(self.bot, self.dp, message=make_message(3, "фрэнк герберт"))
        await feed(self.bot, self.dp, message=make_message(3, "ДЮНА"))
        self.assertEqual(len(storage.load_books()), 1)
        self.assertIn("❗ Такая книга уже есть.", texts_of(FakeSession.sent))

    async def test_library_menu_and_lists(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "ToRead")
        df.loc[0, ["reviewed", "genre", "country", "pages", "description", "link"]] = [
            True, "Фантастика", "отечественная", 320, "Описание ToRead", "https://flibusta.club/b/1"]
        storage.add_suggestion(df, "B", "Read")
        df.loc[1, "reviewed"] = True
        df.loc[1, "read"] = True
        storage.add_suggestion(df, "C", "Pending")
        storage.save_books(df)

        await feed(self.bot, self.dp, message=make_message(3, "Библиотека"))
        kb_msg = [m for m in FakeSession.sent if getattr(m, "reply_markup", None)][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.text for b in buttons],
                         ["✍️ Предложить книгу", "📖 Список для чтения", "✅ Прочитанные книги"])
        self.assertEqual([b.callback_data for b in buttons],
                         ["library_offer", "library_reading", "library_read"])

        # список для чтения: только прошедшие ревью и непрочитанные, кнопкой на каждую
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_reading"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("📚 Для чтения (1)", kb_msg.text)
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.text for b in buttons], ["A — ToRead"])
        self.assertEqual([b.callback_data for b in buttons], ["bookcard_0"])

        # карточка книги из списка
        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_0"))
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 1)
        card = edits[0].text
        self.assertIn("📘 ToRead", card)
        self.assertIn("✍️ A", card)
        self.assertIn("🌍 отечественная", card)
        self.assertIn("🎭 Фантастика", card)
        self.assertIn("🔢 320 стр.", card)
        self.assertIn("📝 Описание ToRead", card)
        self.assertIn("🔗 https://flibusta.club/b/1", card)
        back_buttons = [b for row in edits[0].reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in back_buttons], ["back_reading"])

        # назад к списку
        await feed(self.bot, self.dp, callback_query=make_callback(3, "back_reading"))
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 2)
        self.assertIn("📚 Для чтения (1)", edits[1].text)

        # прочитанные
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_read"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("📖 Прочитаны (1)", kb_msg.text)
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["bookcard_1"])

    async def test_library_offer_starts_suggestion(self):
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_offer"))
        self.assertIn("✍️ Введите автора:", texts_of(FakeSession.sent))
        await feed(self.bot, self.dp, message=make_message(3, "Фрэнк Герберт"))
        await feed(self.bot, self.dp, message=make_message(3, "Дюна"))
        df = storage.load_books()
        self.assertEqual(len(df), 1)
        self.assertEqual(df.loc[0, "title"], "Дюна")

    async def test_library_lists_empty(self):
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_reading"))
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_read"))
        texts = texts_of(FakeSession.sent)
        self.assertEqual(texts.count("📭 Пусто."), 2)

    async def test_bookcard_hidden_for_unreviewed_and_stale(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Pending")
        storage.save_books(df)
        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_0"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(getattr(answers[-1], "show_alert", False))

        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_99"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(getattr(answers[-1], "show_alert", False))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"], [])

    async def test_old_text_list_buttons_still_work(self):
        """Старые текстовые кнопки оставлены как скрытые алиасы (у кого в чате
        осталась прежняя клавиатура) и открывают те же списки с карточками."""
        df = storage.load_books()
        storage.add_suggestion(df, "A", "ToRead")
        df.loc[0, "reviewed"] = True
        storage.add_suggestion(df, "B", "Read")
        df.loc[1, "reviewed"] = True
        df.loc[1, "read"] = True
        storage.save_books(df)

        await feed(self.bot, self.dp, message=make_message(3, "Список для чтения"))
        await feed(self.bot, self.dp, message=make_message(3, "Прочитанные книги"))
        msgs = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"]
        self.assertIn("📚 Для чтения (1)", msgs[-2].text)
        self.assertIn("📖 Прочитаны (1)", msgs[-1].text)
        kb = [m for m in msgs if getattr(m, "reply_markup", None)][-1].reply_markup
        buttons = [b for row in kb.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["bookcard_1"])

    async def test_review_non_admin_blocked(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Book")
        storage.save_books(df)
        await feed(self.bot, self.dp, message=make_message(3, "Ревью книг"))
        self.assertIn("❌ Только администраторы группы могут использовать эту команду.", texts_of(FakeSession.sent))

    GIGA_OK = {
        "found": True, "country": "зарубежная", "author_full": "Фрэнк Герберт",
        "title_full": "Дюна", "genre": "Фантастика", "pages": 608,
        "description": "Описание", "reason": "ok",
    }

    async def test_review_full_flow_with_gigachat_and_link(self):
        df = storage.load_books()
        storage.add_suggestion(df, "Фрэнк Герберт", "Дюна")
        storage.add_suggestion(df, "Второй", "Книга")
        storage.save_books(df)

        await feed(self.bot, self.dp, message=make_message(1, "Ревью книг"))
        kbs = [m.reply_markup for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup]
        self.assertEqual(len(kbs), 1)
        review_buttons = [b for row in kbs[0].inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in review_buttons], ["review_0", "review_1"])

        with patch.object(bot2.gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(bot2.book_links, "find_link", wraps=None,
                             return_value=("https://books.yandex.ru/books/dyuna-ABC123", "Яндекс Книги")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
            # GigaChat сам определил страну → кнопки страны нет
            texts = texts_of(FakeSession.sent)
            self.assertTrue(any("🔍 Спрашиваю GigaChat и ищу ссылку" in t for t in texts), texts)
            found = [t for t in texts if t.startswith("✅ Найдено")]
            self.assertEqual(len(found), 1)
            self.assertIn("🌍 зарубежная", found[0])
            self.assertIn("🎭 Фантастика", found[0])
            self.assertIn("🔗 https://books.yandex.ru/books/dyuna-ABC123 (Яндекс Книги)", found[0])
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_keep"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))

        df = storage.load_books()
        row = df.iloc[0]
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["author"], "Фрэнк Герберт")
        self.assertEqual(row["title"], "Дюна")
        self.assertEqual(row["genre"], "Фантастика")
        self.assertEqual(row["pages"], 608)
        self.assertEqual(row["description"], "Описание")
        self.assertEqual(row["link"], "https://books.yandex.ru/books/dyuna-ABC123")
        self.assertEqual(row["country"], "зарубежная")
        self.assertIn("✅ Книга добавлена в список!", texts_of(FakeSession.sent))

    async def test_review_link_lookup_uses_gigachat_canonical_names(self):
        df = storage.load_books()
        storage.add_suggestion(df, "стругацкие", "понедельник начинается в субботу")
        storage.save_books(df)
        giga = dict(self.GIGA_OK, country="отечественная", author_full="Аркадий и Борис Стругацкие",
                    title_full="Понедельник начинается в субботу", genre="Фантастика", pages=320)
        calls = []

        def fake_find(author, title):
            calls.append((author, title))
            return ("https://flibusta.club/b/404638", "Флибуста")

        with patch.object(bot2.gigachat_meta, "lookup_book", return_value=giga), \
                patch.object(bot2.book_links, "find_link", side_effect=fake_find):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_keep"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))
        self.assertEqual(calls, [("Аркадий и Борис Стругацкие", "Понедельник начинается в субботу")])
        found = [t for t in texts_of(FakeSession.sent) if t.startswith("✅ Найдено")][0]
        self.assertIn("https://flibusta.club/b/404638 (Флибуста)", found)
        self.assertIn("📘 Понедельник начинается в субботу", found)
        self.assertIn("✍️ Аркадий и Борис Стругацкие", found)
        self.assertIn("✏️ Написание обновится (было: стругацкие — понедельник начинается в субботу)", found)
        confirm = [t for t in texts_of(FakeSession.sent) if t.startswith("📋 Подтвердите")][0]
        self.assertIn("📘 Понедельник начинается в субботу", confirm)
        self.assertIn("✍️ Аркадий и Борис Стругацкие", confirm)
        # в таблицу сохраняются канонические автор и название
        row = storage.load_books().iloc[0]
        self.assertEqual(row["author"], "Аркадий и Борис Стругацкие")
        self.assertEqual(row["title"], "Понедельник начинается в субботу")
        self.assertTrue(row["reviewed"])

    async def test_review_no_rename_note_when_names_already_canonical(self):
        df = storage.load_books()
        storage.add_suggestion(df, "Фрэнк Герберт", "Дюна")
        storage.save_books(df)
        with patch.object(bot2.gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(bot2.book_links, "find_link", return_value=(None, None)):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
        found = [t for t in texts_of(FakeSession.sent) if t.startswith("✅ Найдено")][0]
        self.assertNotIn("Написание обновится", found)

    async def test_review_link_not_found_offers_no_link(self):
        df = storage.load_books()
        storage.add_suggestion(df, "Иван Петров", "Неизвестная")
        storage.save_books(df)
        with patch.object(bot2.gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(bot2.book_links, "find_link", return_value=(None, None)):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
        found = [t for t in texts_of(FakeSession.sent) if t.startswith("✅ Найдено")][0]
        self.assertIn("🔗 не найдена", found)
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["link_yes", "link_none"])

    async def test_review_found_link_question(self):
        df = storage.load_books()
        storage.add_suggestion(df, "Булгаков", "Мастер и Маргарита")
        storage.save_books(df)
        with patch.object(bot2.gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(bot2.book_links, "find_link",
                             return_value=("https://books.yandex.ru/books/master-i-margarita-MWxAop5b", "Яндекс Книги")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["link_keep", "link_yes", "link_none"])
        self.assertTrue(any("master-i-margarita-MWxAop5b" in t for t in texts_of(FakeSession.sent)))
        self.assertEqual(len(buttons), 3)

    async def test_review_manual_no_link_flow(self):
        """GigaChat не узнал → страна/жанр/страницы/описание вручную → «⏭ Без ссылки»."""
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Manual")
        storage.save_books(df)

        with patch.object(
            bot2.gigachat_meta, "lookup_book",
            return_value={"found": False, "country": "", "author_full": "", "title_full": "",
                          "genre": "", "pages": 0, "description": "", "reason": "no"},
        ):
            await feed(self.bot, self.dp, message=make_message(2, "Ревью книг"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "review_0"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "country_russia"))
            await feed(self.bot, self.dp, message=make_message(2, "Детектив"))
            await feed(self.bot, self.dp, message=make_message(2, "не число"))
            await feed(self.bot, self.dp, message=make_message(2, "320"))
            await feed(self.bot, self.dp, message=make_message(2, "Аннотация"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "link_none"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "save_book"))

        row = storage.load_books().iloc[0]
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["genre"], "Детектив")
        self.assertEqual(row["pages"], 320)
        self.assertEqual(row["link"], "")
        self.assertEqual(row["country"], "отечественная")
        self.assertTrue(any("🔗 —" in t for t in texts_of(FakeSession.sent)), texts_of(FakeSession.sent))

    async def test_link_step_has_no_file_upload_button(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Book")
        storage.save_books(df)
        with patch.object(bot2.gigachat_meta, "lookup_book", side_effect=gigachat_meta.GigaChatError("offline")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "country_russia"))
            await feed(self.bot, self.dp, message=make_message(1, "Жанр"))
            await feed(self.bot, self.dp, message=make_message(1, "10"))
            await feed(self.bot, self.dp, message=make_message(1, "Описание"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["link_yes", "link_none"])
        self.assertTrue(any("Нет ссылки" in b.text for b in buttons))
        self.assertFalse(any("Загрузить файл" in b.text for b in buttons))

    async def test_review_gigachat_error_falls_back_to_manual(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Book")
        storage.save_books(df)
        with patch.object(bot2.gigachat_meta, "lookup_book", side_effect=gigachat_meta.GigaChatError("нет связи")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
        texts = texts_of(FakeSession.sent)
        self.assertTrue(any("GigaChat недоступен" in t for t in texts), texts)
        self.assertTrue(any("Выберите страну вручную" in t for t in texts), texts)
        # после выбора страны — ручной жанр
        await feed(self.bot, self.dp, callback_query=make_callback(1, "country_russia"))
        self.assertIn("🎭 Жанр:", texts_of(FakeSession.sent))

    async def test_review_edit_manually_keeps_found_link(self):
        df = storage.load_books()
        storage.add_suggestion(df, "Фрэнк Герберт", "Дюна")
        storage.save_books(df)
        with patch.object(bot2.gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(bot2.book_links, "find_link",
                             return_value=("https://flibusta.club/b/74415", "Флибуста")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_0"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "edit_manually"))
            await feed(self.bot, self.dp, message=make_message(1, "Фантастика"))
            await feed(self.bot, self.dp, message=make_message(1, "600"))
            await feed(self.bot, self.dp, message=make_message(1, "Аннотация"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_keep"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))
        row = storage.load_books().iloc[0]
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["pages"], 600)
        self.assertEqual(row["country"], "зарубежная")
        self.assertEqual(row["link"], "https://flibusta.club/b/74415")

    async def test_review_list_only_unreviewed(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Reviewed")
        df.loc[0, "reviewed"] = True
        storage.add_suggestion(df, "B", "Pending")
        storage.save_books(df)
        await feed(self.bot, self.dp, message=make_message(1, "Ревью книг"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["review_1"])
        self.assertEqual(buttons[0].text, "B — Pending")

    async def test_non_admin_cannot_press_review_button(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Book")
        storage.save_books(df)
        await feed(self.bot, self.dp, callback_query=make_callback(3, "review_0"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(any(getattr(a, "show_alert", False) for a in answers))
        # никаких обычных сообщений (кнопка «Выберите страну» не показана)
        sent_texts = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"]
        self.assertEqual(len(sent_texts), 0)

    # --- Голосования ---

    def _seed_vote_books(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Фантаст 1")
        df.loc[len(df) - 1, ["reviewed", "genre", "country"]] = [True, "Фантастика", "отечественная"]
        storage.add_suggestion(df, "B", "Фантаст 2")
        df.loc[len(df) - 1, ["reviewed", "genre", "country"]] = [True, "фантастика", "зарубежная"]
        storage.add_suggestion(df, "C", "Детектив 1")
        df.loc[len(df) - 1, ["reviewed", "genre", "country"]] = [True, "Детектив", "зарубежная"]
        storage.add_suggestion(df, "D", "Прочитанный детектив")
        df.loc[len(df) - 1, ["reviewed", "genre", "read"]] = [True, "Детектив", True]
        storage.add_suggestion(df, "E", "Без ревью")
        df.loc[len(df) - 1, "genre"] = "Ужасы"
        storage.save_books(df)

    def _last_kb(self):
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        return [b for row in kb_msg.reply_markup.inline_keyboard for b in row]

    async def test_voting_menu_button(self):
        await feed(self.bot, self.dp, message=make_message(3, "Голосование"))
        self.assertIn("❌ Только администраторы группы могут использовать эту команду.",
                      texts_of(FakeSession.sent))

        FakeSession.sent = []
        await feed(self.bot, self.dp, message=make_message(1, "Голосование"))
        buttons = self._last_kb()
        self.assertEqual([b.text for b in buttons], [
            "🗳 Голосование по жанру",
            "📚 Голосование по книге месяца",
            "⏹ Завершить голосование",
            "📊 Просмотр результатов",
            "📣 Объявление книги месяца",
            "⚙️ Топики",
        ])
        self.assertEqual([b.callback_data for b in buttons], [
            "vote_genre", "vote_book", "vote_finish", "vote_results", "vote_announce", "topics_menu"])

    async def test_voting_callbacks_require_admin(self):
        data_list = ("vote_genre", "vote_book", "vote_finish", "vote_results", "vote_announce",
                     "votebook_any", "votebook_cancel", "votebook_genre",
                     "topics_menu", "topics_kind_voting", "topics_kind_announce",
                     "topics_test_voting", "topics_test_announce", "topics_pick_voting_42",
                     "topics_pick_announce_0", "topics_manual_voting", "topics_manual_announce",
                     "vote_menu")
        for data in data_list:
            await feed(self.bot, self.dp, callback_query=make_callback(3, data))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertEqual(len(answers), len(data_list))
        self.assertTrue(all(getattr(a, "show_alert", False) for a in answers))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ in ("SendPoll", "StopPoll")], [])

    async def test_genre_vote_full_flow(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(polls[0].chat_id, -100999)
        self.assertFalse(polls[0].is_anonymous)
        # жанры только из прошедших ревью и непрочитанных; «фантастика» и «Фантастика» склеились
        self.assertEqual(polls[0].options, ["Фантастика", "Детектив"])
        self.assertIn("Какой жанр читаем в", polls[0].question)
        active = bot2.voting.get_active()
        self.assertEqual(active["type"], "genre")
        self.assertEqual(active["poll_id"], FakeSession.last_poll_id)

        # повторный запуск, пока идёт голосование
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertEqual(len([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]), 1)
        self.assertTrue(any("Уже идёт голосование" in t for t in texts_of(FakeSession.sent)))

        # голоса приходят через poll_answer (вариант 0 — «Фантастика»: у неё 2 книги)
        poll_id = active["poll_id"]
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [0],
            "user": {"id": 1, "is_bot": False, "first_name": "Оля"},
        })
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": "чужой-poll", "option_ids": [0],
            "user": {"id": 2, "is_bot": False, "first_name": "Миша"},
        })
        active = bot2.voting.get_active()
        self.assertEqual(len(active["votes"]), 2)

        # «Просмотр результатов» показывает ход голосования и имена
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_results"))
        preview = texts_of(FakeSession.sent)[-1]
        self.assertIn("Идёт голосование", preview)
        self.assertIn("Фантастика — 2 голоса (Аня, Оля)", preview)
        self.assertIn("Детектив — 0 голосов", preview)

        # завершаем: счётчики из StopPoll
        FakeSession.poll_counts = [2, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        stop = [m for m in FakeSession.sent if type(m).__name__ == "StopPoll"]
        self.assertEqual(len(stop), 1)
        self.assertEqual(stop[0].chat_id, -100999)
        # итоги ушли и в группу, и админу
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        self.assertIn("Победил жанр: Фантастика", group_msgs[0].text)
        self.assertIn("Фантастика — 2 голоса (Аня, Оля)", group_msgs[0].text)
        data = bot2.voting.load()
        self.assertIsNone(data["current"])
        self.assertEqual(data["chosen_genre"], "Фантастика")
        self.assertEqual(data["results"]["genre"]["counts"], [2, 0])

        # без активного голосования
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        self.assertIn("ℹ️ Нет активного голосования.", texts_of(FakeSession.sent))

    async def test_vote_book_without_genre_uses_all_unread_reviewed(self):
        """Жанр не выбран — сначала предупреждение и подтверждение, затем опрос по всем книгам."""
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        # голосования по жанрам ещё не было → опрос не отправлен, спрашиваем подтверждение
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])
        self.assertIn("Голосования по жанрам ещё не было", texts_of(FakeSession.sent)[-1])
        buttons = self._last_kb()
        self.assertEqual([b.callback_data for b in buttons], ["votebook_any", "votebook_cancel"])
        self.assertEqual([b.text for b in buttons], ["✅ Да, продолжить", "❌ Отмена"])

        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_any"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertFalse(polls[0].is_anonymous)
        # A, B (Фантастика) и C (Детектив); D прочитана, E без ревью
        self.assertEqual(sorted(polls[0].options), ["A — Фантаст 1", "B — Фантаст 2", "C — Детектив 1"])
        active = bot2.voting.get_active()
        self.assertEqual(active["type"], "book")
        self.assertEqual([o["book_index"] for o in active["options"]], [0, 1, 2])

        await feed(self.bot, self.dp, poll_answer={
            "poll_id": active["poll_id"], "option_ids": [2],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        FakeSession.poll_counts = [0, 0, 1]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        data = bot2.voting.load()
        self.assertEqual(data["book_of_month"], {"author": "C", "title": "Детектив 1", "book_index": 2})
        self.assertIn("🏆 Книга месяца: C — Детектив 1", "\n".join(texts_of(FakeSession.sent)))

    async def test_vote_book_without_genre_cancel(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_cancel"))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])
        self.assertIsNone(bot2.voting.get_active())
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 1)
        self.assertIn("Голосование отменено", edits[0].text)

    async def test_vote_book_with_chosen_genre_offers_choice(self):
        self._seed_vote_books()
        data = bot2.voting.load()
        data["chosen_genre"] = "Фантастика"
        bot2.voting.save(data)

        # выбираем «по жанру»
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])
        buttons = self._last_kb()
        self.assertEqual([b.callback_data for b in buttons], ["votebook_genre", "votebook_any"])
        self.assertIn("Фантастика", buttons[0].text)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(sorted(polls[0].options), ["A — Фантаст 1", "B — Фантаст 2"])
        self.assertEqual([o["book_index"] for o in bot2.voting.get_active()["options"]], [0, 1])

        # сбрасываем и выбираем «без жанра»
        bot2.voting.clear_active()
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_any"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(len(polls[0].options), 3)
        self.assertIn("C — Детектив 1", polls[0].options)

    async def test_vote_book_needs_two_books(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Единственная")
        df.loc[0, ["reviewed", "genre"]] = [True, "Детектив"]
        storage.save_books(df)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_any"))
        self.assertTrue(any("нужно минимум 2" in t for t in texts_of(FakeSession.sent)))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])

        # жанр выбран, но в нём пусто
        data = bot2.voting.load()
        data["chosen_genre"] = "Поэзия"
        bot2.voting.save(data)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        self.assertTrue(any("В жанре «Поэзия» нет книг" in t for t in texts_of(FakeSession.sent)),
                        texts_of(FakeSession.sent))

    async def test_vote_tie_and_zero_votes(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        active = bot2.voting.get_active()
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": active["poll_id"], "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        # счётчики из StopPoll показывают ничью 1:1
        FakeSession.poll_counts = [1, 1]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        data = bot2.voting.load()
        self.assertIsNone(data["results"]["genre"]["winner"])
        self.assertEqual(data["chosen_genre"], "")
        self.assertIn("🤝 Ничья", "\n".join(texts_of(FakeSession.sent)))

        # нулевое голосование
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        FakeSession.poll_counts = [0, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        self.assertTrue(any("😕 Никто не проголосовал." in t for t in texts_of(FakeSession.sent)))

    async def test_vote_answer_ignores_stale_and_records_change(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        active = bot2.voting.get_active()
        poll_id = active["poll_id"]
        # голос за вариант 0, затем переголосовал за 1 (как в Telegram)
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [1],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        counts, voters = bot2.voting.count_votes(bot2.voting.get_active())
        self.assertEqual(counts, [0, 1])
        self.assertEqual(voters, [[], ["Аня"]])
        # отзыв голоса
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        counts, _ = bot2.voting.count_votes(bot2.voting.get_active())
        self.assertEqual(counts, [0, 0])

    async def test_vote_genre_requires_two_genres(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Книга")
        df.loc[0, ["reviewed", "genre"]] = [True, "Детектив"]
        storage.save_books(df)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertTrue(any("Недостаточно жанров" in t for t in texts_of(FakeSession.sent)))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])

    async def test_announce_book_of_month(self):
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        self.assertTrue(any("Книга месяца ещё не выбрана" in t for t in texts_of(FakeSession.sent)))

        df = storage.load_books()
        storage.add_suggestion(df, "Фрэнк Герберт", "Дюна")
        df.loc[0, ["country", "genre", "pages", "description", "link", "reviewed"]] = [
            "зарубежная", "Фантастика", 608, "Описание Дюны", "https://flibusta.club/b/74415", True]
        storage.save_books(df)
        data = bot2.voting.load()
        data["book_of_month"] = {"author": "Фрэнк Герберт", "title": "Дюна", "book_index": 0}
        bot2.voting.save(data)

        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        text = group_msgs[0].text
        self.assertIn("📖 Книга месяца: Фрэнк Герберт — Дюна", text)
        self.assertIn("🌍 зарубежная · 🎭 Фантастика · 🔢 608 стр.", text)
        self.assertIn("📝 Описание Дюны", text)
        self.assertIn("🔗 https://flibusta.club/b/74415", text)
        self.assertTrue(any("Объявление отправлено в группу" in t for t in texts_of(FakeSession.sent)))

    async def test_poll_max_ten_options(self):
        df = storage.load_books()
        for i in range(12):
            storage.add_suggestion(df, f"Автор {i}", f"Книга {i}")
            df.loc[i, ["reviewed", "genre"]] = [True, "Жанр %02d" % i]
        storage.save_books(df)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(len(polls[0].options), 10)

    async def test_voting_result_view_after_finish(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        active = bot2.voting.get_active()
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": active["poll_id"], "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        FakeSession.poll_counts = [1, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        await feed(self.bot, self.dp, callback_query=make_callback(2, "vote_results"))
        text = texts_of(FakeSession.sent)[-1]
        self.assertIn("Активного голосования нет", text)
        self.assertIn("Победил жанр: Фантастика", text)
        self.assertIn("🎭 Выбранный жанр: Фантастика", text)

    async def test_poll_send_failure_reports_error(self):
        self._seed_vote_books()
        with patch.object(bot2.bot, "send_poll", side_effect=RuntimeError("нет прав")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertIsNone(bot2.voting.get_active())
        self.assertTrue(any("Не удалось отправить голосование" in t for t in texts_of(FakeSession.sent)))

    async def test_group_message_is_ignored(self):
        await feed(self.bot, self.dp, message={
            "message_id": 1, "date": 0, "chat": {"id": -100999, "type": "supergroup"},
            "from": {"id": 3, "is_bot": False, "first_name": "U"}, "text": "Предложить книгу",
        })
        self.assertEqual(texts_of(FakeSession.sent), [])


def make_group_message(user_id, text, thread_id=None, chat_id=-100999):
    data = {
        "message_id": 50,
        "date": 0,
        "chat": {"id": chat_id, "type": "supergroup", "is_forum": True},
        "from": {"id": user_id, "is_bot": False, "first_name": "U%d" % user_id},
        "text": text,
    }
    if thread_id is not None:
        data["message_thread_id"] = thread_id
        data["is_topic_message"] = True
    return data


class TopicTests(unittest.IsolatedAsyncioTestCase):
    """Привязка голосований и объявлений к топику форума."""

    async def asyncSetUp(self):
        storage.save_books(storage.load_books().iloc[0:0])  # пустой временный books.xlsx
        bot2.bot_admins = set()
        bot2._member_cache.clear()
        FakeSession.sent = []
        FakeSession.poll_counts = None
        FakeSession.last_poll_options = None
        FakeSession.closed_threads = set()
        FakeSession.failed = []
        FakeSession.blocked_users = set()
        if os.path.exists(bot2.voting.VOTING_FILE):
            os.remove(bot2.voting.VOTING_FILE)
        if os.path.exists(bot2.settings.SETTINGS_FILE):
            os.remove(bot2.settings.SETTINGS_FILE)
        self.bot = Bot(token=TOKEN, session=FakeSession())
        bot2.bot = self.bot
        self.dp = bot2.dp
        bot2.storage_.storage.clear()
        await bot2.refresh_bot_admins()

    def _seed(self):
        df = storage.load_books()
        storage.add_suggestion(df, "A", "Фантаст 1")
        df.loc[len(df) - 1, ["reviewed", "genre"]] = [True, "Фантастика"]
        storage.add_suggestion(df, "B", "Детектив 1")
        df.loc[len(df) - 1, ["reviewed", "genre"]] = [True, "Детектив"]
        storage.save_books(df)

    async def test_default_no_thread_id(self):
        self._seed()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertIsNone(polls[0].message_thread_id)
        self.assertIsNone(bot2.voting.get_active().get("thread_id"))

    async def test_topic_command_sets_atomic_thread(self):
        # /topic в топике 42 от админа группы
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42))
        self.assertEqual(bot2.settings.get_thread_id(), 42)
        reply = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 42", reply.text)
        self.assertEqual(reply.chat_id, -100999)
        self.assertEqual(reply.message_thread_id, 42)

        # теперь опрос уходит в этот топик
        self._seed()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertEqual(poll.message_thread_id, 42)
        self.assertEqual(bot2.voting.get_active()["thread_id"], 42)

        # и итоги — в тот же топик, где был опрос
        FakeSession.poll_counts = [2, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999
                      and "итоги" in (m.text or "")]
        self.assertEqual(len(group_msgs), 1)
        self.assertEqual(group_msgs[0].message_thread_id, 42)

    async def test_topic_off_goes_to_general(self):
        bot2.settings.set_thread_id(7)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic off", thread_id=7))
        self.assertIsNone(bot2.settings.get_thread_id())
        self._seed()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertIsNone(poll.message_thread_id)

    async def test_topic_in_general_clears_thread(self):
        bot2.settings.set_thread_id(9)
        # сообщение в General: без message_thread_id/is_topic_message
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic"))
        self.assertIsNone(bot2.settings.get_thread_id())

    async def test_topic_manual_id_and_status(self):
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic 123"))
        self.assertEqual(bot2.settings.get_thread_id(), 123)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic status"))
        reply = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 123", reply.text)

    async def test_topic_command_only_for_admins(self):
        await feed(self.bot, self.dp, message=make_group_message(3, "/topic", thread_id=42))
        self.assertIsNone(bot2.settings.get_thread_id())
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendMessage"], [])

    async def test_topic_command_ignored_in_private_and_other_chats(self):
        await feed(self.bot, self.dp, message=make_message(1, "/topic"))
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42, chat_id=-100111))
        self.assertIsNone(bot2.settings.get_thread_id())

    async def test_announce_goes_to_topic(self):
        bot2.settings.set_thread_id(55)
        df = storage.load_books()
        storage.add_suggestion(df, "A", "B")
        df.loc[0, ["author", "title", "reviewed"]] = ["Фрэнк Герберт", "Дюна", True]
        storage.save_books(df)
        data = bot2.voting.load()
        data["book_of_month"] = {"author": "Фрэнк Герберт", "title": "Дюна", "book_index": 0}
        bot2.voting.save(data)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        self.assertEqual(group_msgs[0].message_thread_id, 55)
        self.assertIn("Книга месяца: Фрэнк Герберт — Дюна", group_msgs[0].text)
        self.assertIn("топик 55", texts_of(FakeSession.sent)[-1])

    async def test_settings_file_roundtrip(self):
        self.assertIsNone(bot2.settings.get_thread_id())
        bot2.settings.set_thread_id(3)
        self.assertEqual(bot2.settings.get_thread_id(), 3)
        bot2.settings.set_thread_id(None)
        self.assertIsNone(bot2.settings.get_thread_id())

    async def test_separate_topics_for_voting_and_announce(self):
        self._seed()
        bot2.settings.set_topic("voting", 11)
        bot2.settings.set_topic("announce", 22)
        self.assertEqual(bot2.target_thread_id("voting"), 11)
        self.assertEqual(bot2.target_thread_id("announce"), 22)

        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertEqual(poll.message_thread_id, 11)

        # объявление — в свой топик, голосование остаётся в своём
        df = storage.load_books()
        storage.add_suggestion(df, "A", "B")
        df.loc[2, ["author", "title", "reviewed"]] = ["Фрэнк Герберт", "Дюна", True]
        storage.save_books(df)
        data = bot2.voting.load()
        data["book_of_month"] = {"author": "Фрэнк Герберт", "title": "Дюна", "book_index": 2}
        bot2.voting.save(data)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999
                      and "Книга месяца" in (m.text or "")]
        self.assertEqual(len(group_msgs), 1)
        self.assertEqual(group_msgs[0].message_thread_id, 22)

    async def test_legacy_settings_file_reads_as_both_topics(self):
        with open(bot2.settings.SETTINGS_FILE, "w", encoding="utf-8") as f:
            f.write('{"thread_id": 3}')
        self.assertEqual(bot2.target_thread_id("voting"), 3)
        self.assertEqual(bot2.target_thread_id("announce"), 3)
        # смена одного топика переносит старый формат в новый и не теряет второй
        bot2.settings.set_topic("voting", 8)
        self.assertEqual(bot2.target_thread_id("voting"), 8)
        self.assertEqual(bot2.target_thread_id("announce"), 3)

    async def test_topic_command_in_closed_topic_replies_to_admin_in_private(self):
        FakeSession.closed_threads = {42}
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42))
        # в закрытый топик настройку не сохраняем
        self.assertIsNone(bot2.settings.get_topic("voting"))
        # в группу (общий чат) ничего не пишем
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(group_msgs, [])
        # ошибка ушла админу (id 1) в личку
        dm = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"]
        self.assertEqual(len(dm), 1)
        self.assertEqual(dm[0].chat_id, 1)
        self.assertIsNone(dm[0].message_thread_id)
        self.assertIn("в топике 42 не выполнена", dm[0].text)
        self.assertIn("Настройки не изменились", dm[0].text)

    async def test_topic_command_in_closed_topic_falls_back_to_group_when_dm_blocked(self):
        FakeSession.closed_threads = {42}
        FakeSession.blocked_users = {1}  # админ заблокировал личку бота
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42))
        self.assertIsNone(bot2.settings.get_topic("voting"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        self.assertIsNone(group_msgs[0].message_thread_id)  # запасной вариант — общий чат
        self.assertIn("в топике 42 не выполнена", group_msgs[0].text)

    async def test_topic_off_in_closed_topic_replies_to_admin_in_private(self):
        FakeSession.closed_threads = {42}
        bot2.settings.set_thread_id(42)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic off", thread_id=42))
        self.assertIsNone(bot2.settings.get_topic("voting"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(group_msgs, [])
        dm = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.chat_id == 1]
        self.assertEqual(len(dm), 1)
        self.assertIn("общий чат (General)", dm[0].text)

    async def test_topic_command_in_closed_topic_status_replies_to_admin_in_private(self):
        FakeSession.closed_threads = {42}
        bot2.settings.set_topic("voting", 7)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic status", thread_id=42))
        self.assertEqual(bot2.settings.get_topic("voting"), 7)
        dm = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.chat_id == 1]
        self.assertEqual(len(dm), 1)
        self.assertIn("в топике 42 не получилось", dm[0].text)
        self.assertIn("голосования идут в топик 7", dm[0].text)

    async def test_poll_into_closed_topic_offers_general_chat(self):
        self._seed()
        FakeSession.closed_threads = {42}
        bot2.settings.set_topic("voting", 42)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertIsNone(bot2.voting.get_active())
        last = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 42", last.text)
        self.assertIn("TOPIC_CLOSED", last.text)
        datas = [b.callback_data for row in last.reply_markup.inline_keyboard for b in row]
        self.assertIn("topics_pick_voting_0", datas)
        # кнопка «слать в общий чат» переключает настройку (опрос сам не перезапускается)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_pick_voting_0", last.text))
        self.assertIsNone(bot2.settings.get_topic("voting"))
        self.assertIsNone(bot2.voting.get_active())
        confirm = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("общий чат (General)", confirm.text)
        # и теперь голосование уходит в General
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertIsNone(poll.message_thread_id)
        self.assertIsNotNone(bot2.voting.get_active())

    async def test_announce_into_closed_topic_offers_general_chat(self):
        FakeSession.closed_threads = {55}
        bot2.settings.set_topic("announce", 55)
        df = storage.load_books()
        storage.add_suggestion(df, "A", "B")
        df.loc[0, ["author", "title", "reviewed"]] = ["Фрэнк Герберт", "Дюна", True]
        storage.save_books(df)
        data = bot2.voting.load()
        data["book_of_month"] = {"author": "Фрэнк Герберт", "title": "Дюна", "book_index": 0}
        bot2.voting.save(data)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        # попытка в закрытый топик не прошла, в группе ничего не появилось
        self.assertEqual([type(m).__name__ for m in FakeSession.failed], ["SendMessage"])
        self.assertEqual([m for m in FakeSession.sent
                          if type(m).__name__ == "SendMessage" and m.chat_id == -100999], [])
        last = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 55", last.text)
        datas = [b.callback_data for row in last.reply_markup.inline_keyboard for b in row]
        self.assertIn("topics_pick_announce_0", datas)

    async def test_seen_topics_remembered_from_group_messages(self):
        await feed(self.bot, self.dp, message=make_group_message(3, "привет", thread_id=77))
        await feed(self.bot, self.dp, message=make_group_message(3, "в General"))
        await feed(self.bot, self.dp, message=make_group_message(3, "чужой чат", thread_id=88, chat_id=-100111))
        self.assertEqual(list(bot2.settings.seen_topics()), [77])

    async def test_topics_menu_in_private_chat(self):
        await feed(self.bot, self.dp, message=make_message(1, "Голосование"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_menu"))
        # сообщение меню уже с текстом — бот редактирует его (EditMessageText)
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 1)
        self.assertIn("общий чат (General)", edits[0].text)
        labels = [b.text for row in edits[0].reply_markup.inline_keyboard for b in row]
        self.assertIn("🧪 Проверить голосования", labels)
        self.assertIn("🧪 Проверить объявления", labels)
        datas = [b.callback_data for row in edits[0].reply_markup.inline_keyboard for b in row]
        self.assertEqual(datas, [
            "topics_kind_voting", "topics_kind_announce",
            "topics_test_voting", "topics_test_announce", "vote_menu"])
        self.assertEqual(edits[0].chat_id, 1)  # личка админа

        # «← Назад» возвращает меню голосования со всеми шестью кнопками
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_menu", edits[0].text))
        back = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertEqual(back.text, bot2.VOTING_MENU_TEXT)
        self.assertEqual(len([b for row in back.reply_markup.inline_keyboard for b in row]), 6)

    async def test_manual_topic_input_in_private_chat(self):
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_manual_voting"))
        await feed(self.bot, self.dp, message=make_message(1, "abc"))
        self.assertTrue(any("Нужно число" in t for t in texts_of(FakeSession.sent)))
        await feed(self.bot, self.dp, message=make_message(1, "321"))
        self.assertEqual(bot2.target_thread_id("voting"), 321)
        self.assertIsNone(bot2.target_thread_id("announce"))
        self.assertTrue(any("топик 321" in t for t in texts_of(FakeSession.sent)))

        # «общий» возвращает в General
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_manual_announce"))
        await feed(self.bot, self.dp, message=make_message(1, "общий"))
        self.assertIsNone(bot2.target_thread_id("announce"))

    async def test_manual_topic_input_requires_admin(self):
        await feed(self.bot, self.dp, message=make_message(1, "321"))
        self.assertIsNone(bot2.target_thread_id("voting"))

    async def test_test_topic_success_deletes_probe(self):
        bot2.settings.set_topic("voting", 42)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_test_voting"))
        names = [type(m).__name__ for m in FakeSession.sent]
        self.assertIn("DeleteMessage", names)
        self.assertTrue(any("Проверка пройдена" in t for t in texts_of(FakeSession.sent)))

    async def test_test_topic_closed_offers_switch(self):
        FakeSession.closed_threads = {3}
        bot2.settings.set_topic("voting", 3)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_test_voting", "x"))
        self.assertTrue(any("недоступен" in t for t in texts_of(FakeSession.sent)))

    def test_parse_topic_input_variants(self):
        self.assertIsNone(bot2._parse_topic_input("общий"))
        self.assertIsNone(bot2._parse_topic_input("0"))
        self.assertEqual(bot2._parse_topic_input("42"), 42)
        with self.assertRaises(ValueError):
            bot2._parse_topic_input("topic_xyz")

    def test_private_topic_picker_text_and_kb(self):
        bot2.settings.remember_topic(3)
        text = bot2._topics_picker_text("announce")
        self.assertIn("Скопировать ссылку", text)
        datas = [b.callback_data for row in bot2._topics_picker_kb("voting").inline_keyboard for b in row]
        self.assertEqual(datas, ["topics_pick_voting_3", "topics_pick_voting_0",
                                 "topics_manual_voting", "topics_menu"])
        labels = [b.text for row in bot2._topics_picker_kb("voting").inline_keyboard for b in row]
        self.assertIn("💬 Общий чат (General)", labels)
        self.assertIn("Топик 3", labels)

    async def test_topics_kind_screen_in_private_chat(self):
        bot2.settings.remember_topic(3)
        bot2.settings.set_topic("voting", 42)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_kind_voting", bot2._topics_text()))
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("сейчас: топик 42", edit.text)
        self.assertIn("Скопировать ссылку", edit.text)
        labels = [b.text for row in edit.reply_markup.inline_keyboard for b in row]
        self.assertIn("Топик 3", labels)
        # выбор топика сохраняет его для голосований и не трогает объявления
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_pick_voting_3", edit.text))
        self.assertEqual(bot2.target_thread_id("voting"), 3)
        self.assertIsNone(bot2.target_thread_id("announce"))
        confirm = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("Голосования теперь идут в топик 3", confirm.text)


class GigaChatParseTests(unittest.TestCase):
    def ok(self, data):
        import json
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(data, ensure_ascii=False)}}]}

    def full(self, **kw):
        d = {"found": True, "country": "зарубежная", "author_full": "Фрэнк Герберт",
             "title_full": "Дюна", "genre": "Фантастика", "pages": 608,
             "description": "Описание", "reason": "по сюжету"}
        d.update(kw)
        return d

    def test_parse_ok(self):
        r = gigachat_meta.parse_response(self.ok(self.full(genre=" Фантастика ", description=" Описание ")))
        self.assertEqual(r, self.full(genre="Фантастика", description="Описание"))

    def test_parse_truncated(self):
        resp = self.ok(self.full())
        resp["choices"][0]["finish_reason"] = "length"
        with self.assertRaises(gigachat_meta.GigaChatError):
            gigachat_meta.parse_response(resp)

    def test_parse_bad_contract(self):
        for bad in (self.full(found="true"),
                    self.full(pages="0"),
                    {k: v for k, v in self.full().items() if k != "country"},
                    self.full(country=None)):
            with self.assertRaises(gigachat_meta.GigaChatError):
                gigachat_meta.parse_response(self.ok(bad))

    def test_negative_pages_clamped(self):
        r = gigachat_meta.parse_response(self.ok(self.full(pages=-5)))
        self.assertEqual(r["pages"], 0)

    def test_settings_missing_raises_gigachat_error(self):
        with patch.dict(os.environ, {"GIGACHAT_MODEL": ""}):
            with self.assertRaises(gigachat_meta.GigaChatError):
                gigachat_meta.lookup_book("A", "B")


class BookLinksTests(unittest.TestCase):
    def test_title_match_and_brackets(self):
        bl = book_links
        self.assertTrue(bl._title_matches("Дюна [litres]", "Дюна"))
        self.assertTrue(bl._title_matches("Мастер и Маргарита", "мастер и маргарита"))
        self.assertFalse(bl._title_matches("Дюна: Пол", "Дюна"))
        self.assertFalse(bl._title_matches("Долгая дорога в дюнах", "Дюна"))
        self.assertTrue(bl._title_matches("Понедельник начинается в субботу [иллюстрации]", "Понедельник начинается в субботу"))

    def test_author_match(self):
        bl = book_links
        self.assertTrue(bl._author_matches("Фрэнк Херберт", "Фрэнк Герберт"))  # варианты транслитерации
        self.assertFalse(bl._author_matches("Брайан Герберт", "Фрэнк Герберт"))  # Фрэнк ≠ Брайан
        self.assertFalse(bl._author_matches("Стивен Кинг", "Фрэнк Герберт"))
        self.assertTrue(bl._author_matches("Фрэнк Герберт", "Фрэнк Герберт"))
        self.assertTrue(bl._author_matches("Михаил Афанасьевич Булгаков", "Булгаков"))
        self.assertTrue(bl._author_matches("Аркадий Стругацкий, Борис Стругацкий", "стругацкие"))
        self.assertTrue(bl._author_matches("Кто угодно", ""))

    def test_parse_flibusta_search(self):
        html = """<html><body><li><a href=/b/352448>Демон в дюнах</a> - <a href=/a/1>Крис Грабенштайн</a>
        <li><a href=/b/193863><b>Дюна</b></a> - <a href=/a/4717>Фрэнк Херберт</a>
        <li><a href=/s/666>Дюна</a></li></body></html>"""
        books = book_links.parse_flibusta_search(html)
        self.assertEqual(len(books), 2)
        self.assertEqual(books[1], {"id": "193863", "name": "Дюна", "authors": ["Фрэнк Херберт"]})

    def test_parse_yandex_search(self):
        import json
        payload = {"rehydrate": {}, "events": [{"type": "next", "value": {"data": {"search": {"page": [
            {"book": {"initUuid": "MWxAop5b", "name": "Мастер и Маргарита",
                      "authors": [{"name": "Михаил Булгаков"}]}},
            {"book": {"initUuid": "TKUkSwtS", "name": "Мастер и Маргарита",
                      "authors": [{"name": "Михаил Булгаков"}]}},
            {"__typename": "Person"},
        ]}}}}]}
        html = ('<script>(window[Symbol.for("ApolloSSRDataTransport")] ??= []).push('
                + json.dumps(payload, ensure_ascii=False) + ');</script>')
        books = book_links.parse_yandex_search(html)
        self.assertEqual([b["uuid"] for b in books], ["MWxAop5b", "TKUkSwtS"])
        self.assertEqual(books[0]["authors"], ["Михаил Булгаков"])

    def test_find_link_prefers_yandex_then_flibusta(self):
        with patch.object(book_links, "search_yandex_books", return_value="https://books.yandex.ru/books/x"):
            self.assertEqual(book_links.find_link("A", "B"), ("https://books.yandex.ru/books/x", "Яндекс Книги"))
        with patch.object(book_links, "search_yandex_books", return_value=None), \
                patch.object(book_links, "search_flibusta", return_value="https://flibusta.club/b/1"):
            self.assertEqual(book_links.find_link("A", "B"), ("https://flibusta.club/b/1", "Флибуста"))
        with patch.object(book_links, "search_yandex_books", side_effect=RuntimeError("net")), \
                patch.object(book_links, "search_flibusta", return_value=None):
            self.assertEqual(book_links.find_link("A", "B"), (None, None))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
