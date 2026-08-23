#!/usr/bin/env bash
# send_to_telegram.sh — يبعت ملفات البوت لنفسك على تليجرام عبر البوت
#
# الاستخدام (على الـ VPS بتاعك):
#   BOT_TOKEN=التوكن CHAT_ID=الأيدي ./send_to_telegram.sh
#
# ⚠️ مهم: لازم تكون فتحت البوت على تليجرام وضغطت START مرة واحدة
#    قبل ما تشغل السكريبت ده — تليجرام ما يسمحش للبوت يكلم حد
#    ما كلموش الأول.

set -euo pipefail

BOT_TOKEN="${BOT_TOKEN:?ناقص BOT_TOKEN}"
CHAT_ID="${CHAT_ID:?ناقص CHAT_ID}"

FILE="${1:-ssl-unpin-bot.zip}"

if [[ ! -f "$FILE" ]]; then
  # الملف مش موجود؟ نجيبه من المستودع ونعمل zip
  echo "📥 بنجيب المشروع من GitHub..."
  git clone -q -b arena/01a02ed4-vps --depth 1 https://github.com/alknjm992-art/vps.git vps-repo
  cd vps-repo
  rm -rf ssl-unpin-bot/__pycache__ ssl-unpin-bot/venv 2>/dev/null || true
  echo "🗜️ بنضغط الملفات..."
  zip -qr ssl-unpin-bot.zip ssl-unpin-bot
  FILE="ssl-unpin-bot.zip"
fi

echo "📤 بنبعت $FILE لتليجرام (chat_id=$CHAT_ID)..."
RESP=$(curl -s --max-time 300 \
  -F "chat_id=$CHAT_ID" \
  -F "caption=🔒 ssl-unpin-bot — البوت كامل (فك الضغط وشغّل bot.py)" \
  -F "document=@$FILE" \
  "https://api.telegram.org/bot$BOT_TOKEN/sendDocument")

if echo "$RESP" | grep -q '"ok":true'; then
  echo "✅ تم الإرسال! افتح تليجرام وهتلاقي الملف."
else
  echo "❌ فشل الإرسال، رد تليجرام:"
  echo "$RESP" | head -c 500
  echo
  echo "لو الخطأ (bot can't initiate conversation / chat not found):"
  echo "→ افتح البوت على تليجرام، اضغط START، وشغّل السكريبت تاني."
fi
