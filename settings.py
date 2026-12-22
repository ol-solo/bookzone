# -*- coding: utf-8 -*-
"""Настройки бота, сохраняемые между запусками (settings.json).

Хранятся топики (message_thread_id) форум-группы, куда бот отправляет
голосования и объявления:
  {"topics": {"voting": 12345, "announce": 12345}}
Значение null (или отсутствие ключа) — общий чат (General).
Старый формат {"thread_id": 3} читается как значение для обоих типов.
Если файла нет — используется переменная окружения GROUP_THREAD_ID.
"""
import json
import os
from datetime import datetime

# см. storage.DATA_DIR: в Docker задаётся DATA_DIR=/data
_DATA_DIR = os.getenv("DATA_DIR", "").strip()
SETTINGS_FILE = os.path.join(_DATA_DIR, "settings.json") if _DATA_DIR else "settings.json"


def _now():
    return datetime.now().isoformat(timespec="seconds")

TOPIC_KINDS = ("voting", "announce")
TOPIC_LABELS = {
    "voting": "голосований",
    "announce": "объявлений",
}


def _norm_tid(value):
    if value in (None, "", 0, "0"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load(path=None):
    path = path or SETTINGS_FILE
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(data, path=None):
    path = path or SETTINGS_FILE
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def get_topic(kind, default=None):
    """message_thread_id для указанного типа (voting/announce) или None (общий чат)."""
    data = load()
    topics = data.get("topics")
    if isinstance(topics, dict) and kind in topics:
        return _norm_tid(topics.get(kind))
    if "thread_id" in data:  # старый формат / прежние настройки
        return _norm_tid(data.get("thread_id"))
    return _norm_tid(default)


def set_topic(kind, thread_id):
    data = load()
    topics = data.get("topics")
    if not isinstance(topics, dict):
        topics = {}
    if "thread_id" in data:  # переносим старый формат в новый
        legacy = _norm_tid(data.pop("thread_id"))
        for k in TOPIC_KINDS:
            topics.setdefault(k, legacy)
    topics[kind] = _norm_tid(thread_id)
    data["topics"] = topics
    save(data)
    return topics[kind]


def get_topics(default=None):
    return {kind: get_topic(kind, default) for kind in TOPIC_KINDS}


def remember_topic(thread_id):
    """Запоминает, в каком топике бот видел сообщения (чтобы предложить его в меню)."""
    tid = _norm_tid(thread_id)
    if not tid:
        return None
    data = load()
    seen = data.get("seen_topics")
    if not isinstance(seen, dict):
        seen = {}
    if str(tid) in seen:
        return tid  # уже знаем этот топик — не пишем файл на каждое сообщение
    seen[str(tid)] = _now()
    # храним последние 20 топиков
    items = sorted(seen.items(), key=lambda kv: kv[1])[-20:]
    data["seen_topics"] = dict(items)
    save(data)
    return tid


def seen_topics():
    """Топики, в которых бот видел сообщения: {thread_id: "2026-01-01T12:00:00"}."""
    data = load()
    seen = data.get("seen_topics")
    if not isinstance(seen, dict):
        return {}
    out = {}
    for key, value in seen.items():
        tid = _norm_tid(key)
        if tid:
            out[tid] = value
    return out


def get_thread_id(default=None):
    """Устаревшая обёртка: топик для голосований (или default)."""
    return get_topic("voting", default)


def set_thread_id(thread_id):
    """Устаревшая обёртка: задать один топик сразу для голосований и объявлений."""
    for kind in TOPIC_KINDS:
        set_topic(kind, thread_id)
    return _norm_tid(thread_id)
