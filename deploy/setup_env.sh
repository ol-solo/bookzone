#!/usr/bin/env bash
# Заполнение .env для бота книжного клуба.
#
#   bash deploy/setup_env.sh                    # спросит значения, запишет ./.env
#   sudo bash deploy/setup_env.sh /opt/book-zone   # записать /opt/book-zone/.env
#   BOT_TOKEN=... GROUP_CHAT_ID=... bash deploy/setup_env.sh --non-interactive
#
# Секреты (BOT_TOKEN, GIGACHAT_CREDENTIALS) при вводе не отображаются.
# Если .env уже есть — текущие значения показываются (секреты — замаскированы),
# Enter оставляет значение как есть. Файл создаётся с правами 600.
set -euo pipefail

TARGET_DIR="."
NON_INTERACTIVE=0
for arg in "$@"; do
  case "$arg" in
    --non-interactive|-n) NON_INTERACTIVE=1 ;;
    -h|--help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    -*) echo "Неизвестный ключ: $arg" >&2; exit 2 ;;
    *) TARGET_DIR="$arg" ;;
  esac
done

if [ ! -d "$TARGET_DIR" ]; then
  echo "❌ Папка не найдена: $TARGET_DIR" >&2
  exit 1
fi
TARGET_DIR="$(cd "$TARGET_DIR" && pwd)"
ENV_FILE="$TARGET_DIR/.env"
umask 077

existing() {  # значение ключа из текущего .env (если файл есть)
  [ -f "$ENV_FILE" ] || return 0
  grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}

mask() {  # секрет -> «AB…YZ (N симв.)»
  local s="$1"
  if [ -z "$s" ]; then echo "<не задан>"; return; fi
  if [ "${#s}" -le 6 ]; then echo "******"; return; fi
  echo "${s:0:2}…${s: -2} (${#s} симв.)"
}

quote_val() {  # безопасно записать значение в .env
  local v="$1"
  if [[ "$v" =~ [[:space:]\"\'#] ]]; then
    v="${v//\\/\\\\}"
    v="${v//\"/\\\"}"
    printf '"%s"' "$v"
  else
    printf '%s' "$v"
  fi
}

validate() {  # validate VAR VALUE -> печатает текст ошибки и возвращает 1, если значение не подходит
  local var="$1" val="$2"
  if [ -z "$val" ]; then return 0; fi
  case "$var" in
    BOT_TOKEN)
      [[ "$val" =~ ^[0-9]+:[A-Za-z0-9_-]{20,}$ ]] || { echo "Не похоже на токен от @BotFather (нужен формат 123456789:AA…)."; return 1; } ;;
    GROUP_CHAT_ID)
      [[ "$val" =~ ^-[0-9]+$ ]] || { echo "ID супергруппы Telegram — отрицательное число (например -1001234567890)."; return 1; } ;;
    GROUP_THREAD_ID)
      [[ "$val" =~ ^[0-9]+$ ]] || { echo "ID топика — положительное число (или оставьте пустым)."; return 1; } ;;
  esac
  return 0
}

ask() {  # ask VAR "Вопрос" "значение по умолчанию" [secret|required|optional]
  local var="$1" prompt="$2" def="${3:-}" mode="${4:-optional}"
  local cur env_val input shown err
  cur="$(existing "$var" || true)"
  env_val="${!var:-}"

  if [ "$NON_INTERACTIVE" = "1" ]; then
    # без вопросов: значение из окружения, иначе из существующего .env, иначе default
    input="$env_val"
    [ -n "$input" ] || input="$cur"
    [ -n "$input" ] || input="$def"
    if [ "$mode" = "required" ] && [ -z "$input" ]; then
      echo "❌ Не задано обязательное значение $var (передайте $var=... в окружении)." >&2
      exit 1
    fi
    if ! err="$(validate "$var" "$input")"; then
      echo "❌ $var: $err" >&2
      exit 1
    fi
    printf -v "$var" '%s' "$input"
    return 0
  fi

  if [ "$mode" = "secret" ]; then
    shown="$(mask "$cur")"
  else
    shown="$cur"
  fi
  while true; do
    if [ "$mode" = "secret" ]; then
      printf '%s' "$prompt"
      [ -n "$cur" ] && printf ' [сейчас: %s, Enter — оставить]' "$shown"
      printf ': '
      IFS= read -rs input || true
      printf '\n'
    else
      printf '%s' "$prompt"
      [ -n "$shown" ] && printf ' [%s]' "$shown"
      printf ': '
      IFS= read -r input || true
    fi
    if [ -z "$input" ]; then input="$cur"; fi
    if [ "$mode" = "required" ] && [ -z "$input" ]; then
      echo "  ⚠️  Значение обязательно, попробуйте ещё раз."
      continue
    fi
    if ! err="$(validate "$var" "$input")"; then
      echo "  ⚠️  $err Попробуйте ещё раз."
      continue
    fi
    printf -v "$var" '%s' "$input"
    return 0
  done
}

echo "=== Настройка .env для бота книжного клуба ==="
echo "Файл: $ENV_FILE"
[ -f "$ENV_FILE" ] && echo "(файл уже есть — Enter оставляет текущие значения)"
echo
echo "--- Telegram ---"
ask BOT_TOKEN "BOT_TOKEN (токен от @BotFather, ввод скрыт)" "" secret
ask GROUP_CHAT_ID "GROUP_CHAT_ID (ID группы клуба, с минусом)" "" required
ask GROUP_THREAD_ID "GROUP_THREAD_ID (топик по умолчанию, можно пусто)" "" optional
echo
echo "--- GigaChat (для ревью книг) ---"
ask GIGACHAT_CREDENTIALS "GIGACHAT_CREDENTIALS (ключ Basic из личного кабинета, ввод скрыт)" "" secret
ask GIGACHAT_SCOPE "GIGACHAT_SCOPE" "GIGACHAT_API_PERS" optional
ask GIGACHAT_BASE_URL "GIGACHAT_BASE_URL" "https://api.giga.chat/v1" optional
ask GIGACHAT_MODEL "GIGACHAT_MODEL" "GigaChat-2-Max" optional
ask GIGACHAT_CA_FILE "GIGACHAT_CA_FILE (сертификат Минцифры)" "certs/russian_trusted_root_ca_pem.crt" optional

# Значения по умолчанию, если пользователь оставил пустыми
[ -n "${GIGACHAT_SCOPE:-}" ] || GIGACHAT_SCOPE="GIGACHAT_API_PERS"
[ -n "${GIGACHAT_BASE_URL:-}" ] || GIGACHAT_BASE_URL="https://api.giga.chat/v1"
[ -n "${GIGACHAT_MODEL:-}" ] || GIGACHAT_MODEL="GigaChat-2-Max"
[ -n "${GIGACHAT_CA_FILE:-}" ] || GIGACHAT_CA_FILE="certs/russian_trusted_root_ca_pem.crt"

tmp="$ENV_FILE.tmp.$$"
{
  echo "# .env бота книжного клуба (создан deploy/setup_env.sh $(date '+%Y-%m-%d %H:%M'))"
  echo "# Не коммитить и не пересылать: содержит токены."
  echo
  echo "# --- Telegram (bot2.py) ---"
  echo "BOT_TOKEN=$(quote_val "$BOT_TOKEN")"
  echo "GROUP_CHAT_ID=$(quote_val "$GROUP_CHAT_ID")"
  echo "GROUP_THREAD_ID=$(quote_val "${GROUP_THREAD_ID:-}")"
  echo
  echo "# --- GigaChat ---"
  echo "GIGACHAT_CREDENTIALS=$(quote_val "${GIGACHAT_CREDENTIALS:-}")"
  echo "GIGACHAT_SCOPE=$(quote_val "$GIGACHAT_SCOPE")"
  echo "GIGACHAT_BASE_URL=$(quote_val "$GIGACHAT_BASE_URL")"
  echo "GIGACHAT_MODEL=$(quote_val "$GIGACHAT_MODEL")"
  echo "GIGACHAT_CA_FILE=$(quote_val "$GIGACHAT_CA_FILE")"
} > "$tmp"
mv -f "$tmp" "$ENV_FILE"
chmod 600 "$ENV_FILE"

# Если пишем в /opt/book-zone и пользователь службы уже есть — отдаём файл ему
if [ "$TARGET_DIR" = "/opt/book-zone" ] && id bookzone >/dev/null 2>&1; then
  chown bookzone:bookzone "$ENV_FILE" 2>/dev/null || true
fi

echo
echo "✅ .env сохранён: $ENV_FILE (права 600)"
echo "   BOT_TOKEN: $(mask "$BOT_TOKEN")"
echo "   GROUP_CHAT_ID: $GROUP_CHAT_ID"
echo "   GROUP_THREAD_ID: ${GROUP_THREAD_ID:-<пусто — общий чат>}"
echo "   GIGACHAT_CREDENTIALS: $(mask "${GIGACHAT_CREDENTIALS:-}")"
if [ -z "${GIGACHAT_CREDENTIALS:-}" ]; then
  echo "   ⚠️  GIGACHAT_CREDENTIALS пуст — ревью книг не сможет спрашивать GigaChat (остальное будет работать)."
fi
if [ -f "$TARGET_DIR/deploy/check_env.py" ] || [ -f "$TARGET_DIR/check_env.py" ]; then
  echo
  echo "Дальше: проверить окружение и сеть:"
  echo "   python3 $TARGET_DIR/deploy/check_env.py   (или из venv: $TARGET_DIR/.venv/bin/python ...)"
fi
