# 🐳 Запуск бота в Docker

В репозитории есть `Dockerfile`, `docker-compose.yml` и `.dockerignore`.
Контейнер — один процесс `bot2.py`, данные лежат в томе `bookzone-data` (папка `/data` внутри).

## Что нужно

- Docker Engine 20.10+ и плагин `docker compose` (на Ubuntu: `sudo apt-get install -y docker.io docker-compose-v2` или по официальной инструкции Docker).
- Файл `.env` рядом с `docker-compose.yml` (в него же `docker compose` подставляет переменные через `env_file`).
- Тот же `BOT_TOKEN` не должен быть запущен где-то ещё (локальный бот или systemd-служба) — иначе `409 Conflict`.

## Быстрый старт

```bash
cd ~/book-zone                      # папка с проектом (bot2.py, Dockerfile, docker-compose.yml, deploy/, certs/)
bash deploy/setup_env.sh .          # один раз: заполнить .env (спросит токены, секреты не отображаются)
docker compose up -d --build        # собрать образ и запустить контейнер
docker compose logs -f              # смотреть лог: «Бот запущен...», «Run polling...»
```

Остановить / перезапустить / обновить:

```bash
docker compose stop
docker compose restart
docker compose down                 # остановить и удалить контейнер (том с данными остаётся)
git pull && docker compose up -d --build   # обновить код и пересобрать
```

## Проверка окружения внутри контейнера

`deploy/check_env.py` умеет читать настройки из переменных окружения (как их передаёт Docker) и
учитывать `DATA_DIR`:

```bash
docker compose run --rm --no-deps bot python deploy/check_env.py
```

Он ничего не отправляет в группу и не меняет данные. `409 Conflict` в строке `getUpdates` означает,
что бот с этим токеном уже запущен где-то ещё (включая сам этот контейнер — тогда это нормально).

## Данные и бэкап

- В контейнере `DATA_DIR=/data`; туда пишутся `books.xlsx`, `voting.json`, `settings.json`.
- Том `bookzone-data` создаётся при первом запуске и сохраняется при `docker compose down` и пересборке образа.
- Скопировать данные с локального ПК в том (например, чтобы перенести текущие книги):

  ```bash
  docker compose cp books.xlsx bot:/data/books.xlsx      # контейнер должен быть запущен
  docker compose cp voting.json bot:/data/voting.json
  docker compose cp settings.json bot:/data/settings.json
  docker compose restart
  ```

- Забрать данные с ВМ обратно: `docker compose cp bot:/data/books.xlsx ./books.xlsx`.
- Бэкап тома: `docker run --rm -v book-zone_bookzone-data:/data -v "$PWD":/backup alpine tar czf /backup/bookzone-data.tgz -C /data .`

## Если ВМ не пускает наружу напрямую (прокси)

Добавьте в `docker-compose.yml` в сервис `bot`:

```yaml
    environment:
      HTTPS_PROXY: http://user:pass@proxy.company.local:3128
```

и `docker compose up -d`. Бот использует `HTTPS_PROXY`/`HTTP_PROXY` из окружения (поддержка встроена).

## Частые вопросы

| Вопрос | Ответ |
|---|---|
| Где `.env`? | Рядом с `docker-compose.yml`; в образ он **не копируется** (`.dockerignore`), передаётся как `env_file`. |
| Как поменять `.env`? | Отредактируйте файл и выполните `docker compose up -d` (пересоздаст контейнер). |
| Контейнер перезапускается сам? | Да, `restart: unless-stopped` — после падения и после перезагрузки ВМ (если включён Docker). |
| Как зайти внутрь? | `docker compose exec bot sh` (образ на `python:3.11-slim`, shell есть). |
| Где логи? | `docker compose logs -f`; драйвер json-file, ротация 10 МБ × 3. |
| Нужно ли ставить systemd-службу? | Нет, `restart: unless-stopped` её заменяет. Не запускайте одновременно `install.sh` (systemd) и контейнер с одним токеном. |
| Как удалить всё? | `docker compose down -v` (с томом данных!) и `docker rmi bookzone-bot:latest`. |
