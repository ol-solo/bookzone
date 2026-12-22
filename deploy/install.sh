#!/usr/bin/env bash
# Установка бота книжного клуба на Ubuntu 22.04/24.04 (запускать из папки проекта на сервере).
#   sudo bash deploy/install.sh
# Скрипт идемпотентный: можно запускать повторно после обновления файлов.
set -euo pipefail

APP_DIR="/opt/book-zone"
SERVICE="bookclub-bot"

if [ "$(id -u)" -ne 0 ]; then
  echo "Запустите через sudo: sudo bash deploy/install.sh" >&2
  exit 1
fi

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "Источник: $SRC_DIR"
echo "Проект: $APP_DIR"

# 1. Пакеты Python
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip rsync >/dev/null

# 2. Пользователь службы
if ! id bookzone >/dev/null 2>&1; then
  adduser --system --group --home "$APP_DIR" bookzone
fi

# 3. Файлы бота (копируем из папки проекта, не трогая данные)
mkdir -p "$APP_DIR/certs"
for f in bot2.py storage.py voting.py settings.py gigachat_meta.py book_links.py requirements.txt test_bot2.py; do
  if [ -f "$SRC_DIR/$f" ]; then
    cp -f "$SRC_DIR/$f" "$APP_DIR/$f"
  else
    echo "❌ Не найден файл $SRC_DIR/$f" >&2
    exit 1
  fi
done
cp -rf "$SRC_DIR/certs/." "$APP_DIR/certs/"
mkdir -p "$APP_DIR/deploy"
cp -f "$SRC_DIR/deploy/check_env.py" "$APP_DIR/deploy/check_env.py"
cp -f "$SRC_DIR/deploy/setup_env.sh" "$APP_DIR/deploy/setup_env.sh"
cp -f "$SRC_DIR/deploy/uninstall.sh" "$APP_DIR/deploy/uninstall.sh"
cp -f "$SRC_DIR/deploy/DEPLOY.md" "$APP_DIR/deploy/DEPLOY.md" 2>/dev/null || true
cp -f "$SRC_DIR/deploy/INSTALL.md" "$APP_DIR/deploy/INSTALL.md" 2>/dev/null || true
chmod +x "$APP_DIR/deploy/setup_env.sh" "$APP_DIR/deploy/uninstall.sh" 2>/dev/null || true

# 4. Данные: при первом запуске копируем; если уже есть на сервере — НЕ перезаписываем
for f in .env books.xlsx voting.json settings.json; do
  if [ -f "$SRC_DIR/$f" ] && [ ! -f "$APP_DIR/$f" ]; then
    cp -f "$SRC_DIR/$f" "$APP_DIR/$f"
    echo "Скопировано: $f"
  elif [ -f "$APP_DIR/$f" ]; then
    echo "Оставлено как есть (уже есть на сервере): $f"
  fi
done
cp -f "$SRC_DIR/.env.example" "$APP_DIR/.env.example" 2>/dev/null || true

NEED_ENV=0
if [ ! -f "$APP_DIR/.env" ]; then
  NEED_ENV=1
fi
[ -f "$APP_DIR/.env" ] && chmod 600 "$APP_DIR/.env"

# 5. Виртуальное окружение
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

chown -R bookzone:bookzone "$APP_DIR"
[ -f "$APP_DIR/.env" ] && chmod 600 "$APP_DIR/.env"

if [ "$NEED_ENV" = "1" ]; then
  echo
  echo "⚠️  Файла $APP_DIR/.env ещё нет — служба пока не запущена."
  echo "   1) Заполните .env скриптом:"
  echo "        sudo bash $APP_DIR/deploy/setup_env.sh $APP_DIR"
  echo "   2) Проверьте окружение:"
  echo "        sudo $APP_DIR/.venv/bin/python $APP_DIR/deploy/check_env.py"
  echo "   3) Запустите службу:"
  echo "        sudo systemctl enable --now $SERVICE"
  echo "   Подробнее: $APP_DIR/deploy/INSTALL.md"
  exit 0
fi

# 6. Служба systemd
cp -f "$SRC_DIR/deploy/$SERVICE.service" "/etc/systemd/system/$SERVICE.service"
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null
systemctl restart "$SERVICE"
sleep 3
systemctl --no-pager --lines=15 status "$SERVICE" || true

echo
echo "Готово. Лог: journalctl -u $SERVICE -f"
echo "Обновление после правок: скопировать файлы в $APP_DIR (или снова sudo bash deploy/install.sh) и:"
echo "  sudo systemctl restart $SERVICE"
