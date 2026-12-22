# -*- coding: utf-8 -*-
"""
Поиск ссылки на книгу: Яндекс Книги (books.yandex.ru), затем Флибуста (flibusta.club).

Ссылка ищется по названию/автору, который вернул GigaChat (или введён админом).
Совпадение проверяется строго: название книги должно совпасть (после нормализации,
с учётом уточнений в скобках вроде «[litres]»), а фамилия автора — встречаться
в авторах найденной книги.

Обе функции возвращают None при отсутствии результата или ошибке сети —
ревью от этого не ломается.
"""
import json
import re

import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"}
TIMEOUT = 20

YANDEX_SEARCH = "https://books.yandex.ru/search/books/"
YANDEX_BOOK = "https://books.yandex.ru/books/"
FLIBUSTA_HOST = "https://flibusta.club"
FLIBUSTA_BOOK = FLIBUSTA_HOST + "/b/"


def _norm(s):
    s = str(s or "").lower().replace("ё", "е")
    s = s.replace("«", " ").replace("»", " ").replace('"', " ")
    return re.sub(r"\s+", " ", s).strip()


def _strip_brackets(s):
    """«Дюна [litres]» → «дюна», «Мастер и Маргарита [самодел]» → «мастер и маргарита»."""
    s = _norm(s)
    s = re.sub(r"\s*[\[(][^\])]*[\])]", "", s)
    return s.strip(" .,;:-")


def _title_matches(candidate, title):
    c, t = _strip_brackets(candidate), _strip_brackets(title)
    if not c or not t:
        return False
    return c == t or c.startswith(t + " ")


def _words_match(a, b):
    """Слова совпадают или различаются одной буквой (Герберт/Херберт, Йенсен/Иенсен)."""
    if a == b:
        return True
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


def _author_matches(candidate_author, author):
    """Автор из запроса встречается среди авторов книги.

    Фамилия (последнее длинное слово запроса) должна найтись в имени автора книги
    с точностью до одной буквы (Герберт/Херберт). Если в запросе есть и имя,
    а у кандидата тоже указано имя — имя тоже должно совпасть (Фрэнк Герберт ≠
    Брайан Герберт). Если автор не указан — не можем проверить, пропускаем.
    """
    words = [w for w in re.findall(r"[a-zа-я0-9]{4,}", _norm(author))]
    if not words:
        return True
    surname = words[-1]
    name_words = re.findall(r"[a-zа-я0-9]{4,}", _norm(candidate_author))
    if not any(_words_match(surname, w) for w in name_words):
        return False
    if len(words) >= 2 and len(name_words) >= 2:
        given = words[0]
        return any(_words_match(given, w) for w in name_words)
    return True


# ---------- Яндекс Книги ----------

def _apollo_pushes(html):
    """Достаёт JSON-объекты, которые страница Яндекс Книг отдаёт в ApolloSSRDataTransport."""
    out = []
    for m in re.finditer(r"ApolloSSRDataTransport[^\n]{0,40}?\.push\(", html):
        start = m.end()
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(html)):
            c = html[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    out.append(html[start:i + 1])
                    break
    return out


def parse_yandex_search(html):
    """Возвращает список книг из HTML страницы поиска: [{uuid, name, authors}]."""
    books = []
    seen = set()
    for p in _apollo_pushes(html):
        try:
            obj = json.loads(p)
        except ValueError:
            continue
        for ev in obj.get("events", []) or []:
            data = (ev.get("value") or {}).get("data") or {}
            node = data.get("search") if isinstance(data, dict) else None
            if not isinstance(node, dict):
                continue
            for page in node.get("page") or []:
                bk = (page or {}).get("book") or {}
                uuid = bk.get("initUuid")
                if not uuid or uuid in seen:
                    continue
                seen.add(uuid)
                books.append({
                    "uuid": uuid,
                    "name": bk.get("name") or "",
                    "authors": [a.get("name") or "" for a in (bk.get("authors") or [])],
                })
    return books


def _yandex_fetch(query):
    try:
        r = requests.get(YANDEX_SEARCH + requests.utils.quote(query), headers=UA, timeout=TIMEOUT)
    except requests.RequestException:
        return []
    if r.status_code != 200:
        return []
    return parse_yandex_search(r.text)


def search_yandex_books(author, title):
    """Ссылка на книгу в Яндекс Книгах (https://books.yandex.ru/books/...) или None."""
    title = str(title or "").strip()
    author = str(author or "").strip()
    if not title:
        return None
    queries = []
    if author:
        queries.append(f"{title} {author}")
    queries.append(title)
    for q in queries:
        for bk in _yandex_fetch(q):
            if _title_matches(bk["name"], title) and _author_matches(" ".join(bk["authors"]), author):
                url = YANDEX_BOOK + bk["uuid"]
                try:
                    r = requests.get(url, headers=UA, timeout=TIMEOUT, allow_redirects=True)
                    if r.status_code == 200 and r.url:
                        url = r.url.split("?")[0]
                except requests.RequestException:
                    pass
                return url
    return None


# ---------- Флибуста ----------

def parse_flibusta_search(html):
    """Возвращает список книг со страницы поиска Флибусты: [{id, name, authors: [..]}]."""
    soup = BeautifulSoup(html, "lxml")
    out = []
    for li in soup.find_all("li"):
        a = li.find("a", href=re.compile(r"^/b/\d+"))
        if not a:
            continue
        m = re.match(r"^/b/(\d+)", a["href"])
        if not m:
            continue
        authors = [x.get_text(" ", strip=True)
                   for x in li.find_all("a", href=re.compile(r"^/a/\d+"))]
        out.append({"id": m.group(1), "name": a.get_text(" ", strip=True), "authors": authors})
    return out


def _flibusta_fetch(query):
    try:
        r = requests.get(FLIBUSTA_HOST + "/booksearch", params={"ask": query}, headers=UA, timeout=TIMEOUT)
    except requests.RequestException:
        return []
    if r.status_code != 200:
        return []
    return parse_flibusta_search(r.text)


def search_flibusta(author, title):
    """Ссылка на книгу на Флибусте (https://flibusta.club/b/...) или None."""
    title = str(title or "").strip()
    author = str(author or "").strip()
    if not title:
        return None
    for bk in _flibusta_fetch(title):
        if _title_matches(bk["name"], title) and _author_matches(" ".join(bk["authors"]), author):
            return FLIBUSTA_BOOK + bk["id"]
    return None


# ---------- Общий вход ----------

def find_link(author, title):
    """Ищет ссылку: сначала Яндекс Книги, потом Флибуста.

    Возвращает (url, source) или (None, None). source — "Яндекс Книги" / "Флибуста".
    """
    for source, fn in (("Яндекс Книги", search_yandex_books), ("Флибуста", search_flibusta)):
        try:
            url = fn(author, title)
        except Exception:
            url = None
        if url:
            return url, source
    return None, None
