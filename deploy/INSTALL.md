# 📦 Установка бота книжного клуба на ВМ — пошаговая инструкция

Рассчитано на **чужую (одолженную) ВМ с Ubuntu 22.04/24.04**: ставим в отдельную папку
`/opt/book-zone` под отдельного системного пользователя `bookzone`, ничего системного не
трогаем, в конце есть скрипт полного удаления — вернуть ВМ «как было».

Все команды выполняются на ВМ по SSH (подключение: `ssh <логин>@<IP>`), кроме шага 1 (он на вашем ПК).

> Есть второй вариант — **Docker**: вместо шагов 3–6 достаточно `docker compose up -d --build`
> (см. `deploy/DOCKER.md`). Ниже — установка без Docker (systemd).

---

## 0. Что понадобится

- ВМ: Ubuntu 22.04 или 24.04, 1 vCPU / 1 ГБ RAM / 10–20 ГБ (хватит с запасом).
- Логин с `sudo` (root или пользователь из группы sudo).
- Значения для `.env`:
  - `BOT_TOKEN` — токен от [@BotFather](https://t.me/BotFather) (у бота должен быть выключен webhook: `getWebhookInfo` → пустой `url`; по умолчанию так и есть);
  - `GROUP_CHAT_ID` — ID группы клуба с минусом (например `-1003495246242`);
  - `GIGACHAT_CREDENTIALS` — ключ Basic из личного кабинета GigaChat (нужен для ревью книг);
  - `GROUP_THREAD_ID` — необязательно (топик по умолчанию; проще потом задать в боте: «Голосование» → «⚙️ Топики»).
- Исходящий доступ с ВМ: `api.telegram.org:443`, `api.giga.chat:443`, `ngw.devices.sberbank.ru:9443`,
  `pypi.org:443` (если закрыто — см. раздел «Прокси» внизу).
- **Остановленный локальный бот**: с тем же `BOT_TOKEN` два экземпляра работать не будут (`409 Conflict`).

---

## 1. Скопировать файлы на ВМ (с вашего ПК)

В PowerShell или Git Bash, замените `USER` и `IP`:

```bash
cd C:/Users/o.soloveva/Documents/dev/projects/book-zone
ssh USER@IP "mkdir -p ~/book-zone"
scp -r bot2.py storage.py voting.py settings.py gigachat_meta.py book_links.py requirements.txt test_bot2.py .env.example certs deploy USER@IP:~/book-zone/
```

Если хотите перенести текущие данные клуба (книги, голосования, настройки топиков) — скопируйте и их:

```bash
scp books.xlsx voting.json settings.json USER@IP:~/book-zone/
```

`books.xlsx` при отсутствии создастся сам (пустой); `voting.json`/`settings.json` — тоже.

> `.env` копировать не нужно — его создадим на ВМ скриптом в шаге 4, чтобы токены не
> светились в истории команд вашего ПК.

---

## 2. Подключиться к ВМ и поставить системные пакеты

```bash
ssh USER@IP
cd ~/book-zone
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip
python3 --version          # должно быть 3.10+ (Ubuntu 22.04) или 3.12+ (24.04)
```

---

## 3. Установить бота в /opt/book-zone (файлы, venv, зависимости)

```bash
sudo bash deploy/install.sh
```

Скрипт `install.sh`:
1. создаёт системного пользователя `bookzone`;
2. копирует код в `/opt/book-zone` (данные, если уже есть на сервере, **не перезаписывает**);
3. создаёт `/opt/book-zone/.venv` и ставит зависимости из `requirements.txt`;
4. создаёт и запускает службу systemd `bookclub-bot`.

При первом запуске (когда `.env` ещё нет) скрипт поставит venv и зависимости, но службу не
запустит — выведет подсказку и предложит заполнить `.env` (шаг 4). Если `.env` уже есть —
служба сразу стартует, и шаг 6 можно пропустить.

---

## 4. Заполнить `.env` скриптом `setup_env.sh`

Скрипт `deploy/setup_env.sh` спрашивает значения и записывает `/opt/book-zone/.env` с правами `600`.
Секреты (`BOT_TOKEN`, `GIGACHAT_CREDENTIALS`) при вводе **не отображаются**; значения проверяются
на формат (токен `123456789:AA…`, ID группы — отрицательное число). Повторный запуск не ломает файл:
уже заполненные значения показываются (секреты — замаскированы), Enter оставляет их как есть.

```bash
sudo bash /opt/book-zone/deploy/setup_env.sh /opt/book-zone
```

Пример диалога:

```
--- Telegram ---
BOT_TOKEN (токен от @BotFather, ввод скрыт):            ← вставьте токен, Enter (символы не видны)
GROUP_CHAT_ID (ID группы клуба, с минусом): -1003495246242
GROUP_THREAD_ID (топик по умолчанию, можно пусто):      ← просто Enter
--- GigaChat (для ревью книг) ---
GIGACHAT_CREDENTIALS (ключ Basic …, ввод скрыт):        ← вставьте ключ, Enter
GIGACHAT_SCOPE [GIGACHAT_API_PERS]:                     ← Enter
GIGACHAT_BASE_URL [https://api.giga.chat/v1]:           ← Enter
GIGACHAT_MODEL [GigaChat-2-Max]:                        ← Enter
GIGACHAT_CA_FILE (сертификат Минцифры) [certs/russian_trusted_root_ca_pem.crt]:  ← Enter
```

Если не хочется отвечать на вопросы (например, вставляете команду из скрипта) — можно передать
значения переменными окружения (попадут в историю shell — после установки очистите: `history -c`):

```bash
sudo BOT_TOKEN='123456789:AA…' GROUP_CHAT_ID='-1003495246242' \
     GIGACHAT_CREDENTIALS='…' \
     bash /opt/book-zone/deploy/setup_env.sh /opt/book-zone --non-interactive
```

Проверить, что файл создан и не читается другими:

```bash
sudo ls -l /opt/book-zone/.env        # -rw------- bookzone bookzone
```

---

## 5. Проверить окружение и сеть (до запуска службы)

```bash
sudo /opt/book-zone/.venv/bin/python /opt/book-zone/deploy/check_env.py
```

Скрипт ничего не отправляет в группу и не меняет данные. Смотрим вывод:
- `✅ Telegram API: getMe — @…` — токен валиден;
- `✅ Long polling (getUpdates) — работает` — можно запускать (если `409 Conflict` — где-то ещё запущен бот с этим токеном, остановите его);
- `✅ GigaChat: тестовый запрос` и `✅ Поиск ссылки` — ревью книг будет работать;
- `⚠️ Бот в группе — статус: member` — не ошибка (просто команды в группе нужно писать с `@имя_бота`).

---

## 6. Запустить службу и убедиться, что бот работает

```bash
sudo systemctl enable --now bookclub-bot
sudo systemctl status bookclub-bot --no-pager
sudo journalctl -u bookclub-bot -f
```

В логе должно быть:

```
Бот: @book_bizone_bot (…)
Бот запущен...
Run polling for bot @book_bizone_bot …
```

Проверка в Telegram: напишите боту `/start` в личке — должна прийти кнопка «Библиотека».
Затем «Голосование» → «⚙️ Топики» — при желании выберите топики для голосований и объявлений.

---

## 7. Обновление кода

```bash
# с вашего ПК — скопировать изменённые файлы
scp bot2.py storage.py voting.py settings.py gigachat_meta.py book_links.py test_bot2.py USER@IP:~/book-zone/
# на ВМ
sudo bash ~/book-zone/deploy/install.sh     # файлы обновятся, данные и .env сохранятся, служба перезапустится
```

Быстрая проверка после обновления: `sudo systemctl status bookclub-bot --no-pager`.

---

## 8. Когда ВМ нужно вернуть — полное удаление

```bash
sudo bash ~/book-zone/deploy/uninstall.sh              # спросит подтверждение
sudo bash ~/book-zone/deploy/uninstall.sh --yes        # без вопросов
sudo bash ~/book-zone/deploy/uninstall.sh --yes --keep-data   # удалить код/службу, оставить .env и данные
```

Удаляет службу `bookclub-bot`, папку `/opt/book-zone` и пользователя `bookzone`. Скрипт
подскажет, если в crontab осталась запись с `bot2.py` (её нужно убрать через `crontab -e`).

---

## Полезные команды

| Что | Команда |
|---|---|
| Статус службы | `sudo systemctl status bookclub-bot --no-pager` |
| Лог в реальном времени | `sudo journalctl -u bookclub-bot -f` |
| Последние 100 строк лога | `sudo journalctl -u bookclub-bot -n 100 --no-pager` |
| Перезапуск | `sudo systemctl restart bookclub-bot` |
| Остановить | `sudo systemctl stop bookclub-bot` |
| Проверка окружения | `sudo /opt/book-zone/.venv/bin/python /opt/book-zone/deploy/check_env.py` |
| Обновить `.env` | `sudo bash /opt/book-zone/deploy/setup_env.sh /opt/book-zone` |

## Если что-то не так

| Симптом | Причина / решение |
|---|---|
| `SystemExit: Telegram не принял BOT_TOKEN` | неверный `BOT_TOKEN` в `.env`; поправьте через `setup_env.sh` и `systemctl restart` |
| `409 Conflict` в логе | бот с этим токеном уже запущен в другом месте — остановите локального бота |
| `ModuleNotFoundError` | `sudo /opt/book-zone/.venv/bin/pip install -r /opt/book-zone/requirements.txt` |
| `GigaChat: не найден сертификат` | нет `/opt/book-zone/certs/russian_trusted_root_ca_pem.crt` — скопируйте папку `certs/` |
| `GigaChat: нет связи` / timeout | с ВМ закрыт исходящий доступ к `api.giga.chat:443` / `ngw.devices.sberbank.ru:9443` — спросите у админов прокси (ниже) |
| Бот не отвечает в группе | бот должен быть в группе; без прав админа команды пишутся с `@book_bizone_bot` |
| Служба не стартует, `status` показывает ошибку | `sudo journalctl -u bookclub-bot -n 50 --no-pager` — там текст ошибки |

### Прокси (если ВМ не пускает напрямую)

Если из сети ВМ нет доступа к Telegram/GigaChat напрямую, но есть HTTP-прокси — добавьте в
`/etc/systemd/system/bookclub-bot.service` в секцию `[Service]` строку

```ini
Environment=HTTPS_PROXY=http://user:pass@proxy.company.local:3128
```

и выполните `sudo systemctl daemon-reload && sudo systemctl restart bookclub-bot`. Бот сам начнёт
ходить через прокси (поддержка `HTTPS_PROXY`/`HTTP_PROXY` встроена). Для разовой проверки:
`sudo HTTPS_PROXY=http://user:pass@proxy:3128 /opt/book-zone/.venv/bin/python /opt/book-zone/deploy/check_env.py`.
