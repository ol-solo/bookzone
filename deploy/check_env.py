# -*- coding: utf-8 -*-
"""Быстрая проверка, что бот сможет работать на этой машине (ВМ).

Запуск из папки проекта (на ПК — в окружении book-zone, на сервере — через venv):
    python deploy/check_env.py              # проверить всё
    python deploy/check_env.py --no-network # только окружение и файлы

Ничего не отправляет в группу и не меняет книги/настройки.
Настройки берутся из переменных окружения (как в Docker с env_file), а если их нет —
из файла .env рядом с кодом. В Docker также задаётся DATA_DIR=/data — папка с данными.
Прокси (если из сети api.telegram.org доступен только через него) берётся из
переменных HTTPS_PROXY/HTTP_PROXY окружения или строки «http://user:pass@host:port»
в переменной PROC.
"""
import os
import socket
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

RESULTS = []  # (ok: bool|None, title)


def add(ok, title, detail=""):
    RESULTS.append((ok, title))
    mark = {True: "✅", False: "❌", None: "⚠️ "}[ok]
    print(f"{mark} {title}" + (f" — {detail}" if detail else ""), flush=True)


def _proxy_of():
    for key in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        if os.getenv(key):
            return os.getenv(key)
    return os.getenv("PROC") or None


def _req_proxies():
    proxy = _proxy_of()
    return {"http": proxy, "https": proxy} if proxy else None


def _mask(secret):
    s = str(secret or "")
    if not s:
        return "<пусто>"
    if len(s) <= 6:
        return "*" * len(s)
    return s[:2] + "…" + s[-2:] + f" ({len(s)} симв.)"


def _read_dotenv():
    path = os.path.join(ROOT, ".env")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            out = {}
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                out[key.strip()] = val.strip().strip('"').strip("'")
            return out
    except Exception:
        return {}


# В Docker .env передаётся переменными окружения (env_file в docker-compose.yml),
# а не файлом в папке: тогда берём их из os.environ, а файл — только как запасной вариант.
_DOTENV = _read_dotenv()
ENV_KEYS = (
    "BOT_TOKEN", "GROUP_CHAT_ID", "GROUP_THREAD_ID", "GIGACHAT_CREDENTIALS",
    "GIGACHAT_SCOPE", "GIGACHAT_BASE_URL", "GIGACHAT_MODEL", "GIGACHAT_CA_FILE",
)
ENV = {}
for _k in ENV_KEYS:
    _v = os.getenv(_k)
    if _v is None or _v == "":
        _v = _DOTENV.get(_k, "")
    ENV[_k] = (_v or "").strip()
ENV_FROM_PROCESS = any(os.getenv(k) for k in ENV_KEYS)
DATA_DIR = os.getenv("DATA_DIR", "").strip()


def _data_path(name):
    return os.path.join(DATA_DIR, name) if DATA_DIR else name


def check_python():
    v = sys.version_info
    add(v >= (3, 9), "Python", f"{v.major}.{v.minor}.{v.micro}" + ("" if v >= (3, 9) else " (нужен 3.9+)"))
    return v >= (3, 9)


def check_imports():
    mods = [
        ("aiogram", "aiogram"), ("pandas", "pandas"), ("openpyxl", "openpyxl"),
        ("requests", "requests"), ("aiohttp", "aiohttp"), ("dotenv", "python-dotenv"),
        ("bs4", "beautifulsoup4"), ("lxml", "lxml"),
    ]
    ok = True
    for mod, pip_name in mods:
        try:
            m = __import__(mod)
            add(True, f"Модуль {pip_name}", getattr(m, "__version__", ""))
        except Exception as e:
            ok = False
            add(False, f"Модуль {pip_name}", f"не установлен ({type(e).__name__}); pip install {pip_name}")
    return ok


def check_files():
    required = [
        "bot2.py", "storage.py", "voting.py", "settings.py", "gigachat_meta.py", "book_links.py",
        "certs/russian_trusted_root_ca_pem.crt",
    ]
    ok = True
    for name in required:
        exists = os.path.isfile(name)
        add(exists, f"Файл {name}", "" if exists else "отсутствует")
        ok = ok and exists
    if ENV_FROM_PROCESS:
        add(True, "Переменные окружения (.env)", "заданы в окружении (как в Docker)")
    elif os.path.isfile(".env"):
        add(True, "Файл .env", "есть")
    else:
        add(False, "Файл .env", "отсутствует (или задайте переменные окружения)")
        ok = False
    if DATA_DIR:
        writable = os.path.isdir(DATA_DIR) and os.access(DATA_DIR, os.W_OK)
        add(writable, "Папка данных DATA_DIR", DATA_DIR if writable else f"{DATA_DIR} — нет или недоступна для записи")
    for name in ("books.xlsx", "voting.json", "settings.json"):
        path = _data_path(name)
        if os.path.isfile(path):
            add(True, f"Данные {path}", "есть")
        else:
            add(None, f"Данные {path}", "ещё нет — создадутся при работе")
    return ok


def check_env():
    token = (ENV.get("BOT_TOKEN") or "").strip()
    parts = token.split(":", 1)
    ok_token = len(parts) == 2 and parts[0].isdigit() and len(parts[1]) > 10
    add(ok_token, "BOT_TOKEN", _mask(token) if token else "не задан")
    chat = (ENV.get("GROUP_CHAT_ID") or "").strip()
    ok_chat = chat.lstrip("-").isdigit() and chat.startswith("-")
    add(ok_chat, "GROUP_CHAT_ID", chat or "не задан")
    for key in ("GIGACHAT_CREDENTIALS", "GIGACHAT_SCOPE", "GIGACHAT_BASE_URL", "GIGACHAT_MODEL", "GIGACHAT_CA_FILE"):
        val = (ENV.get(key) or "").strip()
        shown = _mask(val) if "CREDENTIALS" in key else (val or "не задан")
        add(bool(val), key, shown)
    ca = (ENV.get("GIGACHAT_CA_FILE") or "").strip()
    if ca:
        ca_path = ca if os.path.isabs(ca) else os.path.join(ROOT, ca)
        add(os.path.isfile(ca_path), "Сертификат GigaChat", ca if os.path.isfile(ca_path) else f"не найден: {ca_path}")


def check_proxy():
    proxy = _proxy_of()
    if not proxy:
        add(True, "Прокси", "не используется (прямое подключение)")
        return
    from urllib.parse import urlparse
    p = urlparse(proxy)
    shown = f"{p.scheme}://{p.hostname}:{p.port}" if p.hostname else "задан"
    add(True, "Прокси", shown)


def check_tcp(host, port, timeout=10):
    try:
        t0 = time.time()
        with socket.create_connection((host, port), timeout=timeout):
            pass
        add(True, f"Сеть: {host}:{port} открыт (напрямую)", f"{time.time() - t0:.1f} с")
        return True
    except Exception as e:
        add(False, f"Сеть: {host}:{port} напрямую недоступен", f"{type(e).__name__}: {e}")
        return False


def check_telegram(token):
    if not token:
        add(False, "Telegram API", "нет BOT_TOKEN")
        return
    import requests
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=20, proxies=_req_proxies())
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code == 200 and data.get("ok"):
            u = data["result"]
            add(True, "Telegram API: getMe", f"@{u.get('username')} (id {u.get('id')})")
        else:
            add(False, "Telegram API: getMe", f"HTTP {r.status_code}: {str(data.get('description', ''))[:120]}")
    except Exception as e:
        add(False, "Telegram API: getMe", f"{type(e).__name__}: {e}")


def check_telegram_polling(token):
    """Проверка long polling. 409 Conflict означает, что бот с этим токеном уже запущен
    (например, локально на ПК, пока проверяете ВМ) — запускать второй экземпляр нельзя."""
    if not token:
        return
    import requests
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", params={"timeout": 0, "limit": 1},
                         timeout=20, proxies=_req_proxies())
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code == 409:
            add(None, "Long polling (getUpdates)", "409 Conflict — бот с этим токеном уже запущен где-то ещё "
                                                   "(скорее всего, локально на ПК). На новой машине перед запуском "
                                                   "остановите старый экземпляр")
        elif r.status_code == 200 and data.get("ok"):
            add(True, "Long polling (getUpdates)", "работает")
        else:
            add(False, "Long polling (getUpdates)", f"HTTP {r.status_code}: {str(data.get('description', ''))[:120]}")
    except Exception as e:
        add(False, "Long polling (getUpdates)", f"{type(e).__name__}: {e}")


def check_group(token):
    chat = (ENV.get("GROUP_CHAT_ID") or "").strip()
    if not chat.lstrip("-").isdigit():
        return
    import asyncio

    import aiohttp
    from aiogram import Bot
    from aiogram.client.session.aiohttp import AiohttpSession

    class _EnvAiohttpSession(AiohttpSession):
        """Как бот: aiohttp-сессия с учётом HTTPS_PROXY (trust_env)."""

        async def create_session(self):
            if self._should_reset_connector:
                await self.close()
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(
                    connector=self._connector_type(**self._connector_init),
                    trust_env=True,
                )
                self._should_reset_connector = False
            return self._session

    async def run():
        bot = Bot(token=token, session=_EnvAiohttpSession())
        try:
            me = await bot.get_me()
            try:
                member = await bot.get_chat_member(int(chat), me.id)
                status = member.status
                is_admin = status in ("administrator", "creator")
                if is_admin:
                    add(True, "Бот в группе", f"статус: {status}")
                else:
                    add(None, "Бот в группе", f"статус: {status} — не админ: обычные сообщения и служебные "
                                              f"(топики) бот не видит; команды в группе — с @упоминанием. "
                                              f"Для работы это не блокирует")
            except Exception as e:
                add(False, "Бот в группе", f"не удалось проверить (возможно, бот не добавлен в группу): "
                                          f"{type(e).__name__}: {str(e)[:120]}")
            try:
                admins = await bot.get_chat_administrators(int(chat))
                add(True, "Админы группы получены", f"{len(admins)} чел.")
            except Exception as e:
                add(False, "Админы группы", f"{type(e).__name__}: {str(e)[:120]}")
        finally:
            await bot.session.close()

    try:
        asyncio.run(run())
    except Exception as e:
        add(False, "Проверка группы", f"{type(e).__name__}: {str(e)[:120]}")


def _load_env_into_process():
    for key in ENV_KEYS:
        if ENV.get(key) and not os.getenv(key):
            os.environ[key] = ENV[key]


def check_gigachat():
    _load_env_into_process()
    try:
        import gigachat_meta
    except Exception as e:
        add(False, "GigaChat", f"импорт не удался: {type(e).__name__}: {e}")
        return
    try:
        t0 = time.time()
        res = gigachat_meta.lookup_book("Фрэнк Герберт", "Дюна")
        ok = bool(res.get("found"))
        detail = (f"{res.get('author_full')} — {res.get('title_full')} | {res.get('genre')} | "
                  f"{time.time() - t0:.1f} с")
        add(ok, "GigaChat: тестовый запрос", detail)
    except Exception as e:
        add(False, "GigaChat: тестовый запрос", f"{type(e).__name__}: {str(e)[:150]}")


def check_links():
    try:
        import book_links
    except Exception as e:
        add(False, "Поиск ссылок", f"импорт не удался: {type(e).__name__}: {e}")
        return
    try:
        url, source = book_links.find_link("Фрэнк Герберт", "Дюна")
        add(bool(url), "Поиск ссылки (Яндекс Книги / Флибуста)", f"{source}: {url}" if url else "ссылка не найдена")
    except Exception as e:
        add(False, "Поиск ссылки", f"{type(e).__name__}: {str(e)[:150]}")


def main():
    no_network = "--no-network" in sys.argv
    print("=== Окружение и файлы ===")
    check_python()
    imports_ok = check_imports()
    files_ok = check_files()
    if files_ok:
        check_env()

    if imports_ok and files_ok and not no_network:
        token = (ENV.get("BOT_TOKEN") or "").strip()
        print("\n=== Сеть ===")
        check_proxy()
        reachable = check_tcp("api.telegram.org", 443)
        if not reachable and _proxy_of():
            add(None, "Сеть: api.telegram.org", "напрямую закрыт — проверяю через прокси")
        check_telegram(token)
        check_telegram_polling(token)
        check_group(token)
        print("\n=== GigaChat и поиск ссылок ===")
        check_gigachat()
        check_links()

    failed = [t for ok, t in RESULTS if ok is False]
    print("\n=== Итог ===")
    if failed:
        print(f"❌ Проблем: {len(failed)}")
        for t in failed:
            print("   -", t)
        sys.exit(1)
    print("✅ Всё ключевое в порядке — можно запускать бота.")


if __name__ == "__main__":
    main()
