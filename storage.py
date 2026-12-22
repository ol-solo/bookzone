# -*- coding: utf-8 -*-
"""Работа с books.xlsx: схема совместима с ботом (лист 'books')."""
import os
import pandas as pd

# Папка для данных (books.xlsx, voting.json, settings.json). По умолчанию — текущая папка;
# в Docker задаётся DATA_DIR=/data (см. docker-compose.yml). Если папки ещё нет — она
# создаётся при первой записи (save_books), поэтому чтение отсутствующего файла безопасно.
DATA_DIR = os.getenv("DATA_DIR", "").strip()
BOOKS_FILE = os.path.join(DATA_DIR, "books.xlsx") if DATA_DIR else "books.xlsx"
SHEET = "books"

# Колонки как у бота + кто предложил (необязательная)
COLUMNS = [
    "author", "title", "country", "genre", "pages", "read", "reviewed",
    "description", "link", "file_id", "suggested_by",
]


def _to_bool(v):
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    s = str(v).strip().lower()
    return s in ("true", "1", "да", "yes", "y", "true", "истина")


def load_books(path=BOOKS_FILE):
    if not os.path.exists(path):
        df = pd.DataFrame(columns=COLUMNS)
        return df
    df = pd.read_excel(path, sheet_name=SHEET, keep_default_na=False, dtype=str)
    # Пустые колонки из чисел/булевых приводим к строкам
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df["read"] = df["read"].map(_to_bool)
    df["reviewed"] = df["reviewed"].map(_to_bool)
    # pages: храним числом, если получится
    df["pages"] = df["pages"].map(lambda v: int(float(v)) if str(v).strip() not in ("", "0") else 0)
    return df[COLUMNS].reset_index(drop=True)


def save_books(df, path=BOOKS_FILE):
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    out = df[COLUMNS].copy()
    with pd.ExcelWriter(path, mode="w", engine="openpyxl") as writer:
        out.to_excel(writer, sheet_name=SHEET, index=False)


def _norm(s):
    return " ".join(str(s or "").lower().replace("ё", "е").split())


def find_book(df, author, title):
    a, t = _norm(author), _norm(title)
    for i, row in df.iterrows():
        if _norm(row["title"]) == t and _norm(row["author"]) == a:
            return i
    return None


def add_suggestion(df, author, title, suggested_by=""):
    """Добавляет книгу, если её ещё нет. Возвращает True, если добавлена."""
    author, title = str(author or "").strip(), str(title or "").strip()
    if not title:
        return False
    if find_book(df, author, title) is not None:
        return False
    new = {c: "" for c in COLUMNS}
    new.update(author=author, title=title, pages=0, read=False, reviewed=False,
               suggested_by=str(suggested_by or "").strip())
    df.loc[len(df)] = new
    return True
