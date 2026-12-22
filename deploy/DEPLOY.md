# 🚀 Развёртывание бота на ВМ (корпоративная или облачная, Ubuntu 22.04/24.04)

Бот работает через long polling: сам ходит к Telegram и GigaChat, входящий порт/домен/DNS
ему не нужны. Достаточно «всегда включённой» Linux-машины.

## Что нужно от инфраструктуры (доступы)

| Нужно | Зачем | Примечание |
|---|---|---|
| ВМ с Ubuntu 22.04 или 24.04, 1 vCPU / 1 ГБ RAM / 10–20 ГБ | среда запуска | Python 3.9+ (в 22.04 — 3.10, в 24.04 — 3.12) |
| SSH-доступ (логин с sudo, ключ или пароль) | установка и управление | лучше **свой пользователь с sudo**, а не `root` |
| Исходящий интернет по 443/tcp к `api.telegram.org` | Telegram Bot API (long polling) | входящие порты не нужны |
| Исходящий 443/tcp к `api.giga.chat` и `ngw.devices.sberbank.ru` (порт **9443**) | GigaChat + авторизация | только если используется ревью книг; если наружу закрыто — см. «Прокси» ниже |
| Исходящий 443/tcp к `books.yandex.ru`, `flibusta.club` | поиск ссылок при ревью (необязательно) | без них ревью работает, просто без ссылки |
| Исходящий 443/tcp к `pypi.org` (или внутренний зеркало) | установка зависимостей | либо принести зависимости офлайн |
| Права записи в `/opt/book-zone` (бот пишет `books.xlsx`, `voting.json`, `settings.json`) | данные бота | после установки всё живёт в этой папке |
| Автозапуск: systemd или cron `@reboot` | бот поднимается после перезагрузки/падения | если в корпоративной ВМ нет systemd — см. ниже |

В корпоративной сети попросите у администраторов: **ВМ Ubuntu 22.04+ с SSH и исходящим 443** (и 9443 к
`sberbank.ru` для GigaChat). VIP/домен/открытие портов не нужны.

## Быстрая проверка «без головной боли» (делать сначала на той машине, где будет бот)

Мы подготовили скрипт `deploy/check_env.py` — он проверяет всё ключевое и ничего не отправляет в группу
и не меняет данные:

```bash
python deploy/check_env.py
```

Что проверяет:
- версия Python и установленные модули (`aiogram`, `pandas`, `openpyxl`, `requests`, `bs4`, `lxml`, `python-dotenv`);
- наличие файлов (`bot2.py`, `.env`, `certs/`, данные) и заполненность `.env` (секреты маскируются);
- сеть: `api.telegram.org:443`, `getMe` (валидность токена), `getUpdates` (long polling; `409 Conflict` =
  где-то уже запущен бот с этим токеном), бот в группе и его статус, админы группы;
- GigaChat (пробный запрос по книге «Дюна») и поиск ссылки (Яндекс Книги / Флибуста).

`python deploy/check_env.py --no-network` — только окружение и файлы.

**Порядок проверки на корпоративной ВМ:**
1. Подключиться по SSH, скопировать проект в `/opt/book-zone` (или `~/book-zone`), поставить зависимости
   (`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`).
2. Запустить `.venv/bin/python deploy/check_env.py`. Если что-то ❌ — исправить по выводу (там подсказки).
3. **Важно**: перед первым запуском бота на ВМ остановите локального бота (тот же токен — иначе `409 Conflict`).
4. Запустить вручную на пару минут: `.venv/bin/python bot2.py` — должно появиться «Бот запущен...» и
   «Run polling...» без ошибок. Остановить Ctrl+C.
5. Написать боту `/start` в Telegram — проверить, что отвечает.
6. Настроить автозапуск (systemd-служба из `deploy/install.sh` или cron).

> Если в корпоративной ВМ нет доступа к `api.telegram.org` напрямую — узнайте у админов прокси.
> Бот умеет использовать `HTTPS_PROXY`/`HTTP_PROXY` из окружения (включается автоматически, если переменные
> заданы) и `deploy/check_env.py` тоже. Для разового запуска: `HTTPS_PROXY=http://user:pass@proxy:port python deploy/check_env.py`.

## Установка (Ubuntu, есть systemd и sudo)

```bash
cd /root/book-zone        # или папка, куда скопировали проект (с .env, books.xlsx, certs/)
sudo bash deploy/install.sh
```

Скрипт: ставит `python3-venv`, создаёт системного пользователя `bookzone`, переносит файлы в `/opt/book-zone`
(данные, если уже есть на сервере, не перезаписывает), создаёт `.venv`, ставит зависимости, ставит службу
`bookclub-bot` и запускает её. Проверка:

```bash
systemctl status bookclub-bot --no-pager
journalctl -u bookclub-bot -f
```

## Если systemd в ВМ нет (или не хочется трогать систему)

Запуск через cron при перезагрузке:

```bash
crontab -e
@reboot cd /opt/book-zone && PYTHONIOENCODING=utf-8 .venv/bin/python bot2.py >> /opt/book-zone/bot.log 2>&1
```

(пользователь cron должен иметь права на `/opt/book-zone`). Проверить `crontab -l`; после перезагрузки —
`tail -f /opt/book-zone/bot.log`.

## Перенос данных и обновления

- Скопировать: `bot2.py storage.py voting.py settings.py gigachat_meta.py book_links.py requirements.txt`
  (для тестов — ещё `test_bot2.py`), папку `certs/`, `.env`, `books.xlsx`, `voting.json`, `settings.json`.
  Остальные файлы проекта к боту не относятся.
- Обновление кода: скопировать изменённые файлы и `sudo systemctl restart bookclub-bot`
  (или снова `sudo bash deploy/install.sh`).
- Бэкап данных — по желанию, cron: копия `books.xlsx` и `voting.json` в другую папку раз в день.

## Если что-то не так

| Симптом | Что делать |
|---|---|
| `SystemExit: Telegram не принял BOT_TOKEN` | проверить `.env` (`BOT_TOKEN`) в `/opt/book-zone`, перезапустить службу |
| `409 Conflict` в логе | где-то ещё запущен экземпляр с тем же токеном — остановите локального бота |
| `ModuleNotFoundError` | `/opt/book-zone/.venv/bin/pip install -r /opt/book-zone/requirements.txt` |
| GigaChat: «не найден сертификат» | проверить `/opt/book-zone/certs/russian_trusted_root_ca_pem.crt` и `GIGACHAT_CA_FILE=certs/...` в `.env` |
| GigaChat: «нет связи» / timeout | проверить исходящий доступ к `api.giga.chat:443` и `ngw.devices.sberbank.ru:9443` (или задать `HTTPS_PROXY`) |
| Бот не отвечает в группе | бот должен быть в группе; в privacy mode команды — с `@book_bizone_bot`, либо выдать админку/выключить privacy в @BotFather |

## Что лежит в `deploy/`

- `INSTALL.md` — пошаговая инструкция установки на чужую ВМ (с удалением в конце).
- `setup_env.sh` — интерактивно (или `--non-interactive` с переменными окружения) заполняет `.env`.
- `check_env.py` — быстрая проверка окружения/сети/GigaChat (ничего не меняет).
- `install.sh` — установка/обновление на Ubuntu (идемпотентно; данные на сервере не перезаписывает).
- `uninstall.sh` — удаление бота с ВМ (служба, `/opt/book-zone`, пользователь `bookzone`).
- `bookclub-bot.service` — unit для systemd (автоперезапуск и старт после перезагрузки).
