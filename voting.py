# -*- coding: utf-8 -*-
"""Хранение голосований книжного клуба в voting.json.

Структура файла:
  current       — активное голосование (или None):
                  {type: "genre"|"book", chat_id, message_id, poll_id, question,
                   options: [{text, ...}], votes: {"<user_id>": {"option_id": 0, "name": "..."}},
                   created_at}
  results       — последние завершённые голосования по типам: {"genre": {...}, "book": {...}}
  chosen_genre  — победитель последнего голосования по жанру
  book_of_month — выбранная книга месяца: {author, title, book_index}
"""
import json
import os
from datetime import datetime

# см. storage.DATA_DIR: в Docker задаётся DATA_DIR=/data
_DATA_DIR = os.getenv("DATA_DIR", "").strip()
VOTING_FILE = os.path.join(_DATA_DIR, "voting.json") if _DATA_DIR else "voting.json"


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _empty():
    return {
        "current": None,
        "results": {},
        "chosen_genre": "",
        "book_of_month": None,
    }


def load(path=None):
    path = path or VOTING_FILE
    if not os.path.exists(path):
        return _empty()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    out = _empty()
    out.update(data)
    if not isinstance(out.get("results"), dict):
        out["results"] = {}
    return out


def save(data, path=None):
    path = path or VOTING_FILE
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def get_active():
    return load().get("current")


def clear_active():
    """Сбрасывает активное голосование, не записывая результат."""
    data = load()
    if data.get("current") is not None:
        data["current"] = None
        save(data)


def start_poll(kind, chat_id, message_id, poll_id, question, options, thread_id=None):
    """Сохраняет созданный опрос как активный.

    options — список словарей; у каждого обязателен "text", остальные поля
    (genre / book_index / author / title) используются при завершении.
    thread_id — топик форума, где размещён опрос (None — общий чат).
    """
    data = load()
    data["current"] = {
        "type": kind,
        "chat_id": chat_id,
        "message_id": message_id,
        "poll_id": str(poll_id),
        "question": question,
        "options": options,
        "votes": {},  # {"<user_id>": {"option_id": 0, "name": "..."}}
        "thread_id": thread_id,
        "created_at": _now(),
    }
    save(data)
    return data["current"]


def record_vote(poll_id, user_id, option_ids, name=""):
    """Запоминает голос (или его отзыв, если option_ids пустой)."""
    data = load()
    cur = data.get("current")
    if not cur or str(cur.get("poll_id")) != str(poll_id):
        return False
    uid = str(user_id)
    votes = cur.setdefault("votes", {})
    if option_ids:
        votes[uid] = {"option_id": int(option_ids[0]), "name": name or ""}
    else:
        votes.pop(uid, None)
    save(data)
    return True


def count_votes(poll):
    """Возвращает (counts, voters) по сохранённым ответам участников."""
    counts = [0] * len(poll.get("options") or [])
    voters = [[] for _ in counts]
    for uid, v in (poll.get("votes") or {}).items():
        oid = v.get("option_id")
        if isinstance(oid, int) and 0 <= oid < len(counts):
            counts[oid] += 1
            voters[oid].append(v.get("name") or str(uid))
    return counts, voters


def finish_poll(counts, voters=None):
    """Завершает активный опрос: сохраняет результат и выбирает победителя.

    counts — число голосов по вариантам (обычно из StopPoll), voters — списки
    имён проголосовавших (для открытого голосования), если известны.
    Возвращает сохранённый результат или None, если активного опроса нет.
    """
    data = load()
    cur = data.get("current")
    if not cur:
        return None
    options = cur.get("options") or []
    n = len(options)
    counts = [int(c) if c else 0 for c in (counts or [])]
    counts = (counts + [0] * n)[:n]
    if voters is None:
        voters = [[] for _ in range(n)]
    else:
        voters = [list(v or []) for v in voters]
        voters = (voters + [[] for _ in range(n)])[:n]

    winner = None
    if n and max(counts) > 0:
        top = max(counts)
        leaders = [i for i, c in enumerate(counts) if c == top]
        if len(leaders) == 1:
            winner = leaders[0]

    result = {
        "type": cur.get("type"),
        "question": cur.get("question", ""),
        "options": options,
        "counts": counts,
        "voters": voters,
        "winner": winner,
        "thread_id": cur.get("thread_id"),
        "finished_at": _now(),
    }
    data["results"][cur.get("type")] = result

    if winner is not None:
        opt = options[winner]
        if cur.get("type") == "genre":
            data["chosen_genre"] = opt.get("genre") or opt.get("text", "")
        elif cur.get("type") == "book":
            data["book_of_month"] = {
                "author": opt.get("author", ""),
                "title": opt.get("title", ""),
                "book_index": opt.get("book_index"),
            }

    data["current"] = None
    save(data)
    return result
