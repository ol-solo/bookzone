# Бот книжного клуба (bot2.py) в Docker.
# Сборка:  docker build -t bookzone-bot .
# Запуск:  docker compose up -d   (см. docker-compose.yml; .env должен лежать рядом)
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data

WORKDIR /app

# Зависимости отдельным слоем: пересобираются только при изменении requirements.txt
COPY requirements.txt .
RUN pip install -r requirements.txt

# Код бота и сертификат GigaChat
COPY bot2.py storage.py voting.py settings.py gigachat_meta.py book_links.py ./
COPY certs ./certs
COPY deploy/check_env.py deploy/check_env.py

# Непривилегированный пользователь; данные (books.xlsx, voting.json, settings.json) — в /data
RUN useradd --create-home --uid 1000 bookzone \
    && mkdir -p /data \
    && chown -R bookzone:bookzone /data /app
USER bookzone

VOLUME ["/data"]

CMD ["python", "bot2.py"]
