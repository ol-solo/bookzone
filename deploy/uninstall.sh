#!/usr/bin/env bash
# Полное удаление бота с ВМ (например, если ВМ была одолжена).
#   sudo bash deploy/uninstall.sh            # спросит подтверждение
#   sudo bash deploy/uninstall.sh --yes      # без вопросов
#   sudo bash deploy/uninstall.sh --keep-data  # оставить books.xlsx/voting.json/settings.json/.env
# Удаляет службу systemd bookclub-bot, папку /opt/book-zone и системного пользователя bookzone.
set -euo pipefail

APP_DIR="/opt/book-zone"
SERVICE="bookclub-bot"
YES=0
KEEP_DATA=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y) YES=1 ;;
    --keep-data) KEEP_DATA=1 ;;
    -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Неизвестный ключ: $arg" >&2; exit 2 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "Запустите через sudo: sudo bash deploy/uninstall.sh" >&2
  exit 1
fi

if [ "$YES" != "1" ]; then
  echo "Будут удалены:"
  echo "  - служба systemd $SERVICE (/etc/systemd/system/$SERVICE.service)"
  echo "  - папка $APP_DIR$( [ "$KEEP_DATA" = "1" ] && echo " (кроме .env, books.xlsx, voting.json, settings.json)" || echo " целиком")"
  echo "  - системный пользователь bookzone"
  printf 'Продолжить? [y/N]: '
  read -r ans || true
  case "$ans" in y|Y|yes|да|д) ;; *) echo "Отменено."; exit 0 ;; esac
fi

# 1. Служба
if systemctl list-unit-files "$SERVICE.service" >/dev/null 2>&1; then
  systemctl disable --now "$SERVICE" >/dev/null 2>&1 || true
fi
rm -f "/etc/systemd/system/$SERVICE.service"
systemctl daemon-reload 2>/dev/null || true

# 2. Файлы
if [ "$KEEP_DATA" = "1" ]; then
  find "$APP_DIR" -mindepth 1 -maxdepth 1 \
    ! -name .env ! -name books.xlsx ! -name voting.json ! -name settings.json \
    -exec rm -rf {} + 2>/dev/null || true
  echo "Оставлены данные в $APP_DIR:"
  ls -la "$APP_DIR" 2>/dev/null | sed 's/^/   /' || true
else
  rm -rf "$APP_DIR"
fi

# 3. Пользователь
if id bookzone >/dev/null 2>&1; then
  if [ "$KEEP_DATA" != "1" ]; then
    userdel bookzone 2>/dev/null || true
  fi
fi

# 4. Напоминание про cron (если ставили @reboot вручную)
if crontab -l 2>/dev/null | grep -q "bot2.py"; then
  echo "⚠️  В crontab текущего пользователя есть запись с bot2.py — удалите её вручную: crontab -e"
fi

echo "✅ Готово: бот удалён с этой ВМ."
