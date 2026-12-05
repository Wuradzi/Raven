#!/bin/bash
# Raven installer for Debian-family Linux (incl. Raspberry Pi OS 64-bit). See docs/LINUX_RUNTIME.md.
#
# Safe by design: it never uses sudo, never prints or stores API keys, never overwrites an
# existing config.json or .env. System packages are only CHECKED: the apt command is printed
# for you to run as administrator. NOT validated on every distro (manual smoke test required).
#
# Usage: scripts/install_linux.sh [--profile desktop|edge|raspberry_pi] [--check-only]
# Python override: RAVEN_PYTHON=/path/to/python3.12 scripts/install_linux.sh
set -euo pipefail

PROFILE="desktop"
CHECK_ONLY=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --profile) [ "$#" -ge 2 ] || { echo "ПОМИЛКА: --profile потребує значення" >&2; exit 2; }
               PROFILE="$2"; shift ;;
    --check-only) CHECK_ONLY=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Невідомий параметр: $1 (див. --help)" >&2; exit 2 ;;
  esac
  shift
done
case "$PROFILE" in desktop|edge|raspberry_pi) ;; *) echo "ПОМИЛКА: невідомий профіль $PROFILE" >&2; exit 2 ;; esac

say() { printf '%s\n' "$*"; }
fail() { printf 'ПОМИЛКА: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Linux" ] || fail "Цей скрипт лише для Linux (uname = $(uname -s))."
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
say "Raven: установка на Linux ($(uname -m)), профіль $PROFILE, тека $ROOT"

# --- 1. Python >= 3.10 (3.12 recommended) ------------------------------------
find_python() {
  local candidate
  for candidate in "${RAVEN_PYTHON:-}" python3.12 python3.13 python3.11 python3.10 python3; do
    [ -n "$candidate" ] || continue
    command -v "$candidate" >/dev/null 2>&1 || continue
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}
PYTHON="$(find_python)" || fail "Потрібен Python 3.10+: sudo apt install python3 python3-venv"
say "Python: $("$PYTHON" --version 2>&1) ($PYTHON)"

# --- 2. System prerequisites: checked, never installed ------------------------
missing=""
"$PYTHON" -c 'import venv, ensurepip' >/dev/null 2>&1 || missing="$missing python3-venv"
if command -v ldconfig >/dev/null 2>&1; then
  ldconfig -p 2>/dev/null | grep -q 'libportaudio\.so' || missing="$missing libportaudio2"
fi
if [ -n "$missing" ]; then
  say "Бракує системних пакетів:$missing"
  say "  Встановіть самі, від адміністратора: sudo apt install$missing"
fi
command -v rhvoice.test >/dev/null 2>&1 || command -v RHVoice-test >/dev/null 2>&1 \
  || say "Озвучення (необов'язково): sudo apt install rhvoice rhvoice-ukrainian alsa-utils"

[ "$CHECK_ONLY" = 0 ] || say "--check-only: далі лише перевірка середовища."

# --- 3. Virtual environment and dependencies --------------------------------
if [ "$CHECK_ONLY" = 0 ]; then
  [ -z "$missing" ] || fail "Спершу встановіть пакети вище, потім запустіть скрипт знову."
  if [ ! -x .venv/bin/python ]; then
    say "Створюю .venv"
    "$PYTHON" -m venv .venv
  else
    say ".venv уже є — використовую його."
  fi
  .venv/bin/python install.py --profile "$PROFILE"
fi

# --- 4. Local config and .env (never overwritten) ---------------------------
if [ "$CHECK_ONLY" = 0 ]; then
  if [ -f config.json ]; then
    say "config.json уже є — не змінюю."
  else
    cp config.example.json config.json
    say "Створено config.json із config.example.json."
  fi
  if [ -f .env ]; then
    say ".env уже є — не змінюю."
  elif [ -f .env.example ]; then
    cp .env.example .env
    chmod 600 .env
    say "Створено порожній .env із шаблону. Додайте ключі самі (GROQ_API_KEY, GEMINI_API_KEY);"
    say "скрипт ключів не запитує й не зберігає."
  fi
  mkdir -p data cache logs models
fi

# --- 5. Readiness check (read-only) -------------------------------------------
if [ -x .venv/bin/python ]; then
  .venv/bin/python install.py --check --profile "$PROFILE" || say "Перевірка виявила зауваження (див. вище)."
else
  "$PYTHON" install.py --check --profile "$PROFILE" || true
fi

cat <<'TEXT'

Далі (див. docs/LINUX_RUNTIME.md):
  1. Ключі API — лише у .env, не в командному рядку.
  2. Перевірка: .venv/bin/python main.py --doctor
  3. Запуск: .venv/bin/python main.py --text-only, потім .venv/bin/python main.py
TEXT
