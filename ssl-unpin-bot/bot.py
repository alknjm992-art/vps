#!/usr/bin/env python3
"""
ssl-unpin-bot — بوت تليجرام لقتل توقيع SSL في تطبيقات أندرويد (SSL Pinning Bypass)

مبني على أداة skyf0l/adb-ssl-unpinning، بس بدل ما تحتاج موبايل موصول بـ USB،
تبعت ملف الـ APK للبوت على تليجرام وهو يرجّعلك نسخة معدّيلة وموقّعة
بتثق في شهادات المستخدم (Burp Suite / mitmproxy / Charles ...).

الاستخدام:
    export BOT_TOKEN=123456:ABC...     # التوكن من @BotFather
    python3 bot.py

للاختبارات الأمنية المخوّلة فقط — استخدمها بمسؤولية.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import patcher
from patcher import PatchError, STAGES

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
MAX_CONCURRENT_JOBS = int(os.environ.get("MAX_JOBS", "1"))

# حدود Bot API: تنزيل 20MB / رفع 50MB
TG_DL_LIMIT = 20 * 1024 * 1024
TG_UL_LIMIT = 50 * 1024 * 1024

APK_EXTENSIONS = {".apk"}
ARCHIVE_EXTENSIONS = {".zip", ".apks", ".xapk"}

logging.basicConfig(
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("ssl-unpin-bot")

DISCLAIMER = (
    "⚠️ <b>تنبيه:</b> الأداة دي مخصصة للاختبارات الأمنية المخوّلة "
    "(Penetration Testing) على تطبيقات تملكها أو عندك إذن باختبارها فقط."
)

WELCOME = (
    "🔒 <b>أهلاً بك في بوت قتل توقيع SSL</b>\n"
    "(SSL Pinning Bypass Bot)\n\n"
    "الطريقة:\n"
    "1️⃣ ابعتلي ملف الـ <b>APK</b> هنا كـ مستند (Document)\n"
    "2️⃣ هفكه وأعدّل إعدادات الشبكة وأبنيه وأوقّعه\n"
    "3️⃣ هبعتلك النسخة المعدّيلة — ثبّتها عادي في موبايلك\n"
    "4️⃣ ثبّت شهادة الـ CA بتاعتك (Burp/mitmproxy) في إعدادات أندرويد\n\n"
    "💡 كمان تقدر تبعت ملف <b>ZIP</b> فيه كل أجزاء التطبيق (base.apk + splits)\n"
    "لو التطبيق متقسّم (App Bundle).\n\n"
    f"{DISCLAIMER}"
)

HELP_TEXT = (
    "ℹ️ <b>طريقة الاستخدام التفصيلية</b>\n\n"
    "• ابعت ملف <code>.apk</code> — أو <code>.zip/.apks/.xapk</code> فيه عدة APKs للتطبيقات المتقسّمة.\n"
    "• الحد الأقصى لحجم الملف: <b>20MB</b> (حد Bot API للتنزيل).\n"
    "• الناتج: APK موقّع ب debug signature — لازم <b>تحذف النسخة الأصلية</b> من التطبيق قبل تثبيت المعدّل (التوقيع مختلف).\n"
    "• بعد التثبيت: ثبّت شهادة الـ CA (زي شهادة Burp Suite) من: الإعدادات ← الأمان ← تشفير وبيانات الاعتماد ← تثبيت شهادة (CA).\n\n"
    "<b>الأوامر:</b>\n"
    "/start — بدء الاستخدام\n"
    "/help — المساعدة\n"
    "/about — عن الأداة والمصدر\n\n"
    f"{DISCLAIMER}"
)

ABOUT_TEXT = (
    "📦 <b>عن الأداة</b>\n\n"
    "البوت مبني على مشروع "
    "<a href='https://github.com/skyf0l/adb-ssl-unpinning'>skyf0l/adb-ssl-unpinning</a>\n"
    "المحوّل للعمل كخدمة تليجرام على ملفات APK مباشرة بدون ADB.\n\n"
    "المكوّنات:\n"
    "• <a href='https://apktool.org'>ApkTool 2.6.1</a> — فك وبناء الـ APK\n"
    "• <a href='https://github.com/patrickfav/uber-apk-signer'>uber-apk-signer</a> — التوقيع والـ zipalign\n\n"
    f"{DISCLAIMER}"
)


# --------------------------------------------------------------------------- #
# Handlers
# --------------------------------------------------------------------------- #

job_semaphore: asyncio.Semaphore | None = None


async def cmd_start(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(WELCOME, parse_mode=ParseMode.HTML)


async def cmd_help(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(HELP_TEXT, parse_mode=ParseMode.HTML)


async def cmd_about(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        ABOUT_TEXT, parse_mode=ParseMode.HTML, disable_web_page_preview=True
    )


def _ext(name: str) -> str:
    return Path(name).suffix.lower()


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    doc = msg.document
    if doc is None:
        return

    ext = _ext(doc.file_name or "")
    is_apk = ext in APK_EXTENSIONS
    is_archive = ext in ARCHIVE_EXTENSIONS
    if not (is_apk or is_archive):
        await msg.reply_text(
            "❌ ابعتلي ملف <code>.apk</code> أو <code>.zip</code> فيه الـ APKs.",
            parse_mode=ParseMode.HTML,
        )
        return

    if doc.file_size and doc.file_size > TG_DL_LIMIT:
        await msg.reply_text(
            f"❌ حجم الملف {doc.file_size / 1024 / 1024:.1f}MB — "
            f"الحد الأقصى <b>20MB</b> (حد Bot API). جرّب نسخة أخف من التطبيق.",
            parse_mode=ParseMode.HTML,
        )
        return

    status = await msg.reply_text("⬇️ جاري تنزيل الملف...")

    work = Path(tempfile.mkdtemp(prefix=f"job{msg.chat_id}-"))
    try:
        # ---- download -------------------------------------------------- #
        tg_file = await doc.get_file()
        in_path = work / (doc.file_name or "input.apk")
        await tg_file.download_to_drive(custom_path=str(in_path))
        await status.edit_text("✅ تم التنزيل.")

        # ---- queue / concurrency limit ---------------------------------- #
        if job_semaphore.locked():
            await status.edit_text("⏳ في طلبات شغّالة قدامك — استنى دورك شوية...")
        async with job_semaphore:
            await _process_job(context, status, in_path, is_archive, work)
    except PatchError as e:
        await status.edit_text(f"❌ فشل التعديل:\n<code>{e}</code>", parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("job failed")
        await status.edit_text("❌ حصل خطأ غير متوقع أثناء المعالجة. جرّب تاني.")
    finally:
        shutil.rmtree(work, ignore_errors=True)


async def _process_job(
    context: ContextTypes.DEFAULT_TYPE,
    status,
    in_path: Path,
    is_archive: bool,
    work: Path,
) -> None:
    """Extract (if archive), patch, and send back the result."""

    # ---- collect APKs ---------------------------------------------------- #
    if is_archive:
        await status.edit_text("📂 فك الضغط واستخراج ملفات الـ APK...")
        extract_dir = work / "extracted"
        extract_dir.mkdir()
        with zipfile.ZipFile(in_path) as zf:
            zf.extractall(extract_dir)
        apks = sorted(
            p for p in extract_dir.rglob("*") if p.suffix.lower() == ".apk"
        )
        if not apks:
            raise PatchError("الأرشيف فاضي — مفيش فيه أي ملف .apk")

        # XAPK: أحياناً فيه ملفات تانية غير قابلة للتثبيت كـ splits
        if in_path.suffix.lower() == ".xapk":
            apks = [p for p in apks if "config." not in p.name] or apks

        names = "\n".join(f"• <code>{p.name}</code>" for p in apks[:15])
        await status.edit_text(
            f"🔎 لقيت {len(apks)} ملف APK:\n{names}",
            parse_mode=ParseMode.HTML,
        )
    else:
        apks = [in_path]

    # ---- patch (in a worker thread; apktool is blocking) ------------------ #
    loop = asyncio.get_running_loop()
    last_stage = {"key": None}

    def on_stage(key: str) -> None:
        last_stage["key"] = key

    async def progress_reporter() -> None:
        seen = None
        while True:
            await asyncio.sleep(2)
            key = last_stage["key"]
            if key and key != seen:
                seen = key
                try:
                    await status.edit_text(STAGES.get(key, key))
                except BadRequest:
                    pass

    reporter = asyncio.create_task(progress_reporter())
    try:
        patched = await loop.run_in_executor(
            None, lambda: patcher.patch_apks(apks, work_dir=work, on_stage=on_stage)
        )
    finally:
        reporter.cancel()

    # ---- send result ------------------------------------------------------ #
    total = sum(p.stat().st_size for p in patched)
    if total > TG_UL_LIMIT:
        raise PatchError(
            f"حجم الناتج {total / 1024 / 1024:.0f}MB أكبر من حد الرفع (50MB)."
        )

    await status.edit_text("📤 جاري رفع الملف المعدّيل...")

    if len(patched) == 1:
        out = patched[0]
        caption = (
            "✅ <b>تم قتل توقيع SSL بنجاح!</b>\n\n"
            "1. احذف النسخة الأصلية من التطبيق\n"
            "2. ثبّت الملف ده\n"
            "3. ثبّت شهادة الـ CA بتاعتك في إعدادات أندرويد\n"
            f"{DISCLAIMER}"
        )
        await context.bot.send_document(
            chat_id=status.chat_id,
            document=out.open("rb"),
            filename=out.name,
            caption=caption,
            parse_mode=ParseMode.HTML,
        )
    else:
        # multiple splits -> zip them back
        zip_path = work / "patched_splits.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in patched:
                zf.write(p, arcname=p.name)
        caption = (
            "✅ <b>تم قتل توقيع SSL لكل الأجزاء!</b>\n\n"
            "التطبيق متقسّم — ثبّت الملفات دي كلها مع بعض بأداة زي "
            "<a href='https://github.com/Aefyr/SAI'>SAI</a> "
            "(Split APKs Installer) أو <code>adb install-multiple</code>.\n"
            f"{DISCLAIMER}"
        )
        await context.bot.send_document(
            chat_id=status.chat_id,
            document=zip_path.open("rb"),
            filename=zip_path.name,
            caption=caption,
            parse_mode=ParseMode.HTML,
        )

    await status.edit_text("🎉 تم! ملفك فوق ⬆️")
    await context.bot.send_chat_action(status.chat_id, ChatAction.UPLOAD_DOCUMENT)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Exception:", exc_info=context.error)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main() -> None:
    global job_semaphore
    job_semaphore = asyncio.Semaphore(MAX_CONCURRENT_JOBS)

    if not BOT_TOKEN:
        print(
            "❌ مفيش توكن!\n"
            "1. كلّم @BotFather على تليجرام واعمل بوت جديد: /newbot\n"
            "2. شغّل البوت كده:\n"
            "   export BOT_TOKEN=123456:ABC-DEF...\n"
            "   python3 bot.py"
        )
        sys.exit(1)

    # Fail fast on missing Java / jars
    patcher.find_java()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("about", cmd_about))
    app.add_handler(
        MessageHandler(filters.Document.ALL & ~filters.COMMAND, handle_document)
    )
    app.add_error_handler(error_handler)

    log.info("🤖 البوت شغّال... ابعتله APK في تليجرام")
    print("🤖 البوت شغّال... اضغط Ctrl+C للإيقاف")
    app.run_polling(allowed_updates=["message"])


if __name__ == "__main__":
    main()
