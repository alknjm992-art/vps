#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ai_video.py — مُولّد فيديوهات بالذكاء الاصطناعي (مجاني، ملف واحد)
=================================================================

يحوّل نصاً إلى فيديو MP4 عبر نماذج فيديو مجانية (Wan / Veo / Seedance / LTX)
باستخدام واجهة Pollinations المفتوحة.

المزايا:
  • ملف واحد مستقل — يعتمد على مكتبات بايثون القياسية فقط (لا pip install).
  • يعمل على الهاتف (Termux / Pydroid 3) وعلى أي سيرفر أو VPS.
  • وضع الفيديو المباشر (api): يحمّل ملف MP4 جاهزاً — لا يحتاج ffmpeg إطلاقاً.
  • وضع الشرائح (slideshow): صور AI + تعليق صوتي + حركة Ken Burns (يحتاج ffmpeg).
  • تبديل تلقائي للوضع البديل عند فشل نموذج الفيديو.

أمثلة سريعة:
    python ai_video.py "قطة سوداء تمشي في شارع ممطر ليلاً، إضاءة نيون"
    python ai_video.py "sunset timelapse over the ocean" -d 8 -r 16:9 -o sea.mp4
    python ai_video.py "رحلة في الفضاء" --mode slideshow --scenes 5 --narrate
    python ai_video.py --models

المفتاح المجاني (مطلوب غالباً لنماذج الفيديو):
    سجّل مجاناً في https://enter.pollinations.ai ثم:
        export POLLINATIONS_KEY="sk_..."          # Linux / Termux / macOS
        set POLLINATIONS_KEY=sk_...               # Windows CMD
    أو مرّره مباشرة:  --key sk_...

الرخصة: MIT — استخدمه وعدّله كما تشاء.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

__version__ = "1.0.0"

# ---------------------------------------------------------------------------
# إعدادات عامة
# ---------------------------------------------------------------------------

BASE_URL = os.environ.get("POLLINATIONS_BASE", "https://gen.pollinations.ai")
KEY_ENV_VARS = ("POLLINATIONS_KEY", "POLLINATIONS_API_KEY", "POLLI_KEY", "POLLINATIONS_TOKEN")
SIGNUP_URL = "https://enter.pollinations.ai"

# نماذج الفيديو المتاحة (تُقرأ ديناميكياً عبر --models، وهذه قيم احتياطية)
FALLBACK_VIDEO_MODELS = ["wan", "seedance", "veo", "ltx-2", "seedance-pro", "grok-video"]

# حدود المدة لكل نموذج (بالثواني) — تُستخدم للتصحيح التلقائي
MODEL_DURATION_LIMITS = {
    "veo": (4, 8),
    "seedance": (2, 10),
    "seedance-pro": (2, 10),
    "wan": (2, 10),
    "ltx-2": (2, 10),
    "grok-video": (2, 10),
}

ASPECT_SIZES = {
    "9:16": (720, 1280),   # ستوري / شورتس / ريلز
    "16:9": (1280, 720),   # يوتيوب عادي
    "1:1": (1024, 1024),   # مربع
}

USER_AGENT = f"ai_video.py/{__version__} (+https://github.com/alknjm992-art/vps)"

# ألوان الطرفية (تُعطّل تلقائياً إن لم تكن الطرفية تدعمها)
_TTY = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _TTY else text


def info(msg: str) -> None:
    print(f"{_c('36', '»')} {msg}", flush=True)


def ok(msg: str) -> None:
    print(f"{_c('32', '✓')} {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"{_c('33', '!')} {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"{_c('31', '✗')} {msg}", file=sys.stderr, flush=True)


class ApiError(Exception):
    """خطأ قادم من الخادم مع رسالة مفهومة."""

    def __init__(self, message: str, status: int = 0, hint: str = ""):
        super().__init__(message)
        self.status = status
        self.hint = hint


# ---------------------------------------------------------------------------
# طبقة HTTP (stdlib فقط)
# ---------------------------------------------------------------------------

def _auth_headers(key: str | None) -> dict:
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _decode_error(body: bytes, status: int) -> str:
    """يستخرج رسالة الخطأ من رد JSON إن وُجد."""
    text = body.decode("utf-8", "replace").strip()
    try:
        data = json.loads(text)
        err = data.get("error", data)
        if isinstance(err, dict):
            return err.get("message") or err.get("code") or json.dumps(err, ensure_ascii=False)[:300]
        return str(err)[:300]
    except Exception:
        return (text[:300] or f"HTTP {status}")


def _hint_for_status(status: int) -> str:
    return {
        401: f"المفتاح مفقود أو غير صالح — احصل على مفتاح مجاني من {SIGNUP_URL} ثم مرّره بـ --key",
        402: f"الرصيد المجاني (Pollen) انتهى — انتظر التجديد الأسبوعي أو جرّب --mode slideshow",
        403: "المفتاح لا يملك صلاحية هذا النموذج — جرّب نموذجاً آخر عبر -m",
        404: "المسار أو النموذج غير موجود — شغّل --models لعرض النماذج المتاحة",
        429: "تجاوزت حد الطلبات — انتظر قليلاً ثم أعد المحاولة",
    }.get(status, "")


def http_get(
    url: str,
    key: str | None = None,
    timeout: int = 300,
    retries: int = 3,
    accept: str | None = None,
) -> tuple[bytes, str]:
    """
    ينفّذ GET مع إعادة محاولة تصاعدية.
    يُرجع (المحتوى، نوع المحتوى).
    """
    headers = _auth_headers(key)
    if accept:
        headers["Accept"] = accept

    last: Exception | None = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(), (resp.headers.get("Content-Type") or "").lower()
        except urllib.error.HTTPError as exc:
            body = b""
            try:
                body = exc.read()
            except Exception:
                pass
            message = _decode_error(body, exc.code)
            hint = _hint_for_status(exc.code)
            # أخطاء المصادقة/الرصيد لا فائدة من إعادتها
            if exc.code in (400, 401, 402, 403, 404):
                raise ApiError(message, exc.code, hint) from None
            last = ApiError(message, exc.code, hint)
        except urllib.error.URLError as exc:
            last = ApiError(f"تعذّر الاتصال بالخادم: {exc.reason}", 0,
                            "تحقّق من الإنترنت أو من إعدادات الوكيل (proxy)")
        except TimeoutError:
            last = ApiError("انتهت مهلة الاتصال", 0, "زد المهلة بـ --timeout")
        except Exception as exc:  # pragma: no cover - احتياطي
            last = ApiError(f"خطأ غير متوقع: {exc}")

        if attempt < retries:
            delay = min(2 ** attempt + random.uniform(0, 1.5), 20)
            warn(f"محاولة {attempt}/{retries} فشلت ({last}) — إعادة بعد {delay:.1f} ثانية")
            time.sleep(delay)

    raise last if last else ApiError("فشل الطلب")


def build_url(path: str, params: dict | None = None) -> str:
    """يبني رابطاً مع ترميز صحيح للنص العربي في المسار."""
    quoted = urllib.parse.quote(path, safe="/")
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    query = urllib.parse.urlencode(clean, quote_via=urllib.parse.quote)
    return f"{BASE_URL}/{quoted.lstrip('/')}" + (f"?{query}" if query else "")


def resolve_key(cli_key: str | None) -> str | None:
    if cli_key:
        return cli_key.strip()
    for var in KEY_ENV_VARS:
        val = os.environ.get(var)
        if val and val.strip():
            return val.strip()
    # ملف اختياري بجانب السكربت أو في المنزل
    for candidate in (Path(__file__).with_name(".pollinations_key"),
                      Path.home() / ".pollinations_key"):
        try:
            if candidate.is_file():
                val = candidate.read_text(encoding="utf-8").strip()
                if val:
                    return val
        except Exception:
            pass
    return None


# ---------------------------------------------------------------------------
# أدوات مساعدة
# ---------------------------------------------------------------------------

def human_size(num: int) -> str:
    step = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if step < 1024 or unit == "GB":
            return f"{step:.1f} {unit}" if unit != "B" else f"{int(step)} B"
        step /= 1024
    return f"{step:.1f} GB"


def safe_slug(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^\w\u0600-\u06FF-]+", "_", text.strip(), flags=re.UNICODE).strip("_")
    return (slug[:limit] or "video")


def unique_path(path: Path) -> Path:
    """يمنع استبدال ملف موجود: out.mp4 → out_1.mp4"""
    if not path.exists():
        return path
    stem, suffix, parent = path.stem, path.suffix, path.parent
    for i in range(1, 1000):
        candidate = parent / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
    return parent / f"{stem}_{int(time.time())}{suffix}"


def find_ffmpeg() -> str | None:
    """يبحث عن ffmpeg في النظام، ثم في حزمة imageio-ffmpeg إن كانت مثبّتة."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def looks_like_video(content_type: str, data: bytes) -> bool:
    if content_type.startswith("video/"):
        return True
    # توقيع ملفات MP4/MOV: ....ftyp ضمن أول 32 بايت
    return b"ftyp" in data[:32]


def looks_like_image(content_type: str, data: bytes) -> bool:
    if content_type.startswith("image/"):
        return True
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"


def clamp_duration(model: str, duration: int) -> int:
    lo, hi = MODEL_DURATION_LIMITS.get(model, (2, 10))
    fixed = max(lo, min(hi, duration))
    if model == "veo" and fixed not in (4, 6, 8):  # veo يقبل 4/6/8 فقط
        fixed = min((4, 6, 8), key=lambda v: abs(v - fixed))
    if fixed != duration:
        warn(f"النموذج «{model}» يقبل {lo}-{hi} ثانية — تم ضبط المدة إلى {fixed} ثانية")
    return fixed


# ---------------------------------------------------------------------------
# 1) الوضع المباشر: نص → فيديو AI
# ---------------------------------------------------------------------------

def list_models(key: str | None, timeout: int = 60) -> list[str]:
    try:
        data, _ = http_get(build_url("video/models"), key, timeout=timeout, retries=2)
        parsed = json.loads(data.decode("utf-8", "replace"))
        models: list[str] = []
        if isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, str):
                    models.append(item)
                elif isinstance(item, dict):
                    name = item.get("name") or item.get("id") or item.get("model")
                    if name:
                        models.append(str(name))
        elif isinstance(parsed, dict):
            models = [str(k) for k in parsed.keys()]
        return models or FALLBACK_VIDEO_MODELS
    except Exception as exc:
        warn(f"تعذّر جلب قائمة النماذج ({exc}) — سأعرض القائمة الافتراضية")
        return FALLBACK_VIDEO_MODELS


def generate_video_api(
    prompt: str,
    out: Path,
    model: str,
    duration: int,
    aspect: str,
    seed: int | None,
    audio: bool,
    negative: str | None,
    key: str | None,
    timeout: int,
    retries: int,
) -> Path:
    """يطلب فيديو جاهزاً من نموذج AI ويحفظه — لا يحتاج ffmpeg."""
    duration = clamp_duration(model, duration)
    params = {
        "model": model,
        "duration": duration,
        "aspectRatio": aspect,
        "seed": seed,
        "negative_prompt": negative,
        "nologo": "true",
        "private": "true",
    }
    if audio:
        params["audio"] = "true"

    url = build_url(f"video/{prompt}", params)
    info(f"النموذج: {_c('1', model)} | المدة: {duration}s | الأبعاد: {aspect}")
    info("جارٍ التوليد... قد يستغرق من 30 ثانية إلى عدة دقائق ⏳")

    started = time.time()
    data, ctype = http_get(url, key, timeout=timeout, retries=retries, accept="video/mp4,*/*")

    if not looks_like_video(ctype, data):
        raise ApiError(
            f"الخادم لم يُرجع فيديو (نوع المحتوى: {ctype or 'غير معروف'}): "
            f"{_decode_error(data, 200)}",
            hint="جرّب نموذجاً آخر بـ -m أو الوضع البديل --mode slideshow",
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    ok(f"تم في {time.time() - started:.1f} ثانية — {out} ({human_size(len(data))})")
    return out


# ---------------------------------------------------------------------------
# 2) الوضع البديل: صور AI + صوت + حركة → فيديو
# ---------------------------------------------------------------------------

def make_scene_prompts(prompt: str, count: int, key: str | None, timeout: int) -> list[str]:
    """يقسّم الفكرة إلى مشاهد بصرية عبر نموذج نصي، مع بديل محلي عند الفشل."""
    instruction = (
        f"Split this idea into exactly {count} short cinematic scene descriptions in English "
        f"for an AI image generator. Reply with a JSON array of strings only, no extra text. "
        f"Idea: {prompt}"
    )
    try:
        url = build_url(f"text/{instruction}", {"model": "openai", "private": "true"})
        data, _ = http_get(url, key, timeout=timeout, retries=2)
        text = data.decode("utf-8", "replace").strip()
        match = re.search(r"\[.*\]", text, re.S)
        if match:
            scenes = [str(s).strip() for s in json.loads(match.group(0)) if str(s).strip()]
            if scenes:
                ok(f"تم تقسيم الفكرة إلى {len(scenes)} مشهد")
                return scenes[:count]
    except Exception as exc:
        warn(f"تعذّر توليد وصف المشاهد ({exc}) — سأستخدم تنويعات محلية")

    angles = [
        "wide establishing shot, cinematic lighting",
        "close-up detail shot, shallow depth of field",
        "dynamic medium shot, dramatic light",
        "aerial view, golden hour",
        "low angle shot, volumetric fog",
        "side profile shot, soft rim light",
    ]
    return [f"{prompt}, {angles[i % len(angles)]}, highly detailed, 4k" for i in range(count)]


def download_images(
    scenes: list[str], workdir: Path, aspect: str, seed: int | None,
    img_model: str, key: str | None, timeout: int,
) -> list[Path]:
    width, height = ASPECT_SIZES.get(aspect, ASPECT_SIZES["9:16"])
    paths: list[Path] = []
    for idx, scene in enumerate(scenes, 1):
        info(f"الصورة {idx}/{len(scenes)}: {scene[:60]}...")
        params = {
            "model": img_model, "width": width, "height": height,
            "seed": (seed + idx) if seed is not None else random.randint(1, 10**9),
            "nologo": "true", "private": "true",
        }
        try:
            data, ctype = http_get(build_url(f"image/{scene}", params), key,
                                   timeout=timeout, retries=3, accept="image/jpeg,*/*")
            if not looks_like_image(ctype, data):
                warn(f"تخطّي المشهد {idx}: الرد ليس صورة")
                continue
            path = workdir / f"scene_{idx:02d}.jpg"
            path.write_bytes(data)
            paths.append(path)
        except ApiError as exc:
            warn(f"فشل المشهد {idx}: {exc}")
    return paths


def make_narration(text: str, workdir: Path, voice: str, key: str | None, timeout: int) -> Path | None:
    """تعليق صوتي: عبر الواجهة أولاً، ثم gTTS محلياً كبديل."""
    info("جارٍ توليد التعليق الصوتي...")
    try:
        url = build_url(f"audio/{text}", {"model": "openai-audio", "voice": voice})
        data, ctype = http_get(url, key, timeout=timeout, retries=2, accept="audio/mpeg,*/*")
        if data[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3") or "audio" in ctype:
            path = workdir / "narration.mp3"
            path.write_bytes(data)
            ok("تم توليد الصوت")
            return path
        warn("الرد لم يكن ملفاً صوتياً")
    except Exception as exc:
        warn(f"تعذّر توليد الصوت عبر الواجهة ({exc})")

    try:
        from gtts import gTTS  # type: ignore
        lang = "ar" if re.search(r"[\u0600-\u06FF]", text) else "en"
        path = workdir / "narration.mp3"
        gTTS(text=text, lang=lang).save(str(path))
        ok(f"تم توليد الصوت محلياً عبر gTTS ({lang})")
        return path
    except Exception as exc:
        warn(f"تعذّر gTTS أيضاً ({exc}) — سيكون الفيديو بلا صوت")
        return None


def media_duration(ffmpeg: str, path: Path) -> float:
    """يقرأ مدة ملف صوتي عبر ffprobe أو بتحليل مخرجات ffmpeg."""
    probe = shutil.which("ffprobe")
    if probe:
        try:
            res = subprocess.run(
                [probe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(path)],
                capture_output=True, text=True, timeout=60,
            )
            return float(res.stdout.strip())
        except Exception:
            pass
    try:
        res = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True, text=True, timeout=60)
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", res.stderr)
        if match:
            h, m, s = match.groups()
            return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        pass
    return 0.0


def build_slideshow(
    ffmpeg: str, images: list[Path], audio: Path | None, out: Path,
    aspect: str, per_scene: float, fps: int, motion: bool,
) -> Path:
    """يركّب الصور في فيديو مع تكبير/تحريك Ken Burns وتلاشٍ بين المشاهد."""
    width, height = ASPECT_SIZES.get(aspect, ASPECT_SIZES["9:16"])
    frames = max(int(round(per_scene * fps)), 2)
    zoom_max = 1.18  # نسبة التكبير الكلية عبر المشهد

    cmd: list[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-stats"]
    for img in images:
        if motion:
            # إطار واحد فقط: zoompan هو من يولّد الإطارات (d=frames).
            # لو كان المدخل حلقة (-loop) لضرب zoompan العدد في كل إطار وطالت المدة.
            cmd += ["-i", str(img)]
        else:
            cmd += ["-loop", "1", "-framerate", str(fps), "-t", f"{per_scene:.3f}", "-i", str(img)]
    if audio:
        cmd += ["-i", str(audio)]

    parts: list[str] = []
    for i in range(len(images)):
        if motion:
            # معدّل التكبير محسوب على طول المشهد ليبقى ثابتاً مهما تغيّرت المدة
            step = (zoom_max - 1.0) / max(frames - 1, 1)
            if i % 2 == 0:  # تكبير تدريجي
                zoom = f"min(1+{step:.6f}*on,{zoom_max})"
            else:           # تصغير تدريجي
                zoom = f"max({zoom_max}-{step:.6f}*on,1.0)"
            chain = (
                f"[{i}:v]scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
                f"crop={width * 2}:{height * 2},"
                f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={frames}:s={width}x{height}:fps={fps},"
                f"trim=end_frame={frames},setpts=PTS-STARTPTS,"
                f"setsar=1,format=yuv420p[v{i}]"
            )
        else:
            chain = (
                f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1,fps={fps},format=yuv420p[v{i}]"
            )
        parts.append(chain)

    labels = "".join(f"[v{i}]" for i in range(len(images)))
    parts.append(f"{labels}concat=n={len(images)}:v=1:a=0[vout]")
    filter_complex = ";".join(parts)

    cmd += ["-filter_complex", filter_complex, "-map", "[vout]"]
    if audio:
        cmd += ["-map", f"{len(images)}:a", "-c:a", "aac", "-b:a", "128k", "-shortest"]
    cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-r", str(fps), str(out),
    ]

    info("جارٍ تركيب الفيديو بـ ffmpeg...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise ApiError(
            "فشل ffmpeg في تركيب الفيديو:\n" + (res.stderr or "")[-800:],
            hint="جرّب --no-motion أو قلّل عدد المشاهد بـ --scenes",
        )
    return out


def generate_slideshow(
    prompt: str, out: Path, scenes_count: int, aspect: str, duration: int,
    seed: int | None, narrate: bool, voice: str, img_model: str,
    fps: int, motion: bool, key: str | None, timeout: int,
) -> Path:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise ApiError(
            "ffmpeg غير مثبّت — وضع الشرائح يحتاجه",
            hint="Termux: pkg install ffmpeg -y | Ubuntu: apt install ffmpeg -y | "
                 "أو: pip install imageio-ffmpeg",
        )

    with tempfile.TemporaryDirectory(prefix="aivideo_") as tmp:
        workdir = Path(tmp)
        scenes = make_scene_prompts(prompt, scenes_count, key, timeout)
        images = download_images(scenes, workdir, aspect, seed, img_model, key, timeout)
        if not images:
            raise ApiError("لم يتم تحميل أي صورة — تعذّر إنشاء الفيديو")

        audio_path = make_narration(prompt, workdir, voice, key, timeout) if narrate else None

        total = float(duration)
        if audio_path:
            measured = media_duration(ffmpeg, audio_path)
            if measured > 0:
                total = measured + 0.6
                info(f"مدة التعليق الصوتي: {measured:.1f} ثانية")
        per_scene = max(total / len(images), 1.2)

        out.parent.mkdir(parents=True, exist_ok=True)
        build_slideshow(ffmpeg, images, audio_path, out, aspect, per_scene, fps, motion)

    size = out.stat().st_size
    ok(f"تم — {out} ({human_size(size)}، {len(images)} مشهد، ~{per_scene * len(images):.0f} ثانية)")
    return out


# ---------------------------------------------------------------------------
# واجهة سطر الأوامر
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai_video.py",
        description="مولّد فيديوهات بالذكاء الاصطناعي — مجاني وبملف واحد.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""أمثلة:
  python ai_video.py "قطة تمشي في شارع ممطر ليلاً"
  python ai_video.py "ocean sunset timelapse" -d 8 -r 16:9 -m veo --audio
  python ai_video.py "رحلة إلى المريخ" --mode slideshow --scenes 5 --narrate
  python ai_video.py --models

المفتاح المجاني: سجّل في https://enter.pollinations.ai ثم
  export POLLINATIONS_KEY="sk_..."
""",
    )
    parser.add_argument("prompt", nargs="*", help="وصف الفيديو المطلوب (عربي أو إنجليزي)")
    parser.add_argument("-o", "--out", help="مسار ملف الإخراج (افتراضي: اسم من النص)")
    parser.add_argument("-d", "--duration", type=int, default=5, help="مدة الفيديو بالثواني (افتراضي: 5)")
    parser.add_argument("-r", "--aspect", default="9:16", choices=list(ASPECT_SIZES),
                        help="نسبة الأبعاد (افتراضي: 9:16)")
    parser.add_argument("-m", "--model", default="wan",
                        help="نموذج الفيديو: wan | seedance | veo | ltx-2 ... (افتراضي: wan)")
    parser.add_argument("--mode", default="auto", choices=["auto", "api", "slideshow"],
                        help="auto: فيديو AI ثم الشرائح عند الفشل | api: فيديو AI فقط | slideshow: صور+صوت")
    parser.add_argument("--seed", type=int, help="بذرة عشوائية لإعادة إنتاج نفس النتيجة")
    parser.add_argument("--audio", action="store_true", help="تفعيل الصوت في نموذج الفيديو (veo)")
    parser.add_argument("--negative", help="وصف ما لا تريده في الفيديو")
    parser.add_argument("--key", help="مفتاح Pollinations (أو متغيّر البيئة POLLINATIONS_KEY)")
    parser.add_argument("--timeout", type=int, default=420, help="مهلة الطلب بالثواني (افتراضي: 420)")
    parser.add_argument("--retries", type=int, default=3, help="عدد المحاولات عند الفشل (افتراضي: 3)")
    parser.add_argument("--models", action="store_true", help="عرض نماذج الفيديو المتاحة والخروج")

    group = parser.add_argument_group("خيارات وضع الشرائح (slideshow)")
    group.add_argument("--scenes", type=int, default=4, help="عدد المشاهد/الصور (افتراضي: 4)")
    group.add_argument("--narrate", action="store_true", help="إضافة تعليق صوتي للنص")
    group.add_argument("--voice", default="nova", help="اسم الصوت (افتراضي: nova)")
    group.add_argument("--image-model", default="flux", help="نموذج الصور (افتراضي: flux)")
    group.add_argument("--fps", type=int, default=24, help="عدد الإطارات بالثانية (افتراضي: 24)")
    group.add_argument("--no-motion", action="store_true", help="تعطيل حركة Ken Burns")

    parser.add_argument("--base-url", help="تغيير عنوان الواجهة (للاختبار أو وكيل خاص)")
    parser.add_argument("-V", "--version", action="version", version=f"ai_video.py {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    global BASE_URL
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.base_url:
        BASE_URL = args.base_url.rstrip("/")

    key = resolve_key(args.key)

    if args.models:
        info(f"جارٍ جلب النماذج من {BASE_URL} ...")
        for name in list_models(key, timeout=60):
            limits = MODEL_DURATION_LIMITS.get(name)
            extra = f"  ({limits[0]}-{limits[1]} ثانية)" if limits else ""
            print(f"  • {name}{extra}")
        return 0

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        parser.print_help()
        print()
        fail("اكتب وصف الفيديو، مثال:  python ai_video.py \"قطة تمشي تحت المطر\"")
        return 2

    out = Path(args.out) if args.out else Path(f"{safe_slug(prompt)}.mp4")
    if out.suffix.lower() != ".mp4":
        out = out.with_suffix(".mp4")
    out = unique_path(out)

    if not key:
        warn(f"لا يوجد مفتاح — قد ترفض الخدمة الطلب. مفتاح مجاني من: {SIGNUP_URL}")

    print()
    info(f"الفكرة: {_c('1', prompt)}")

    # --- وضع الشرائح مباشرة ---
    if args.mode == "slideshow":
        try:
            generate_slideshow(
                prompt, out, args.scenes, args.aspect, args.duration, args.seed,
                args.narrate, args.voice, args.image_model, args.fps,
                not args.no_motion, key, args.timeout,
            )
            return 0
        except ApiError as exc:
            fail(str(exc))
            if exc.hint:
                info(f"اقتراح: {exc.hint}")
            return 1

    # --- وضع الفيديو المباشر (api / auto) ---
    try:
        generate_video_api(
            prompt, out, args.model, args.duration, args.aspect, args.seed,
            args.audio, args.negative, key, args.timeout, args.retries,
        )
        return 0
    except ApiError as exc:
        fail(str(exc))
        if exc.hint:
            info(f"اقتراح: {exc.hint}")
        if args.mode == "api":
            return 1

    # --- التبديل التلقائي للوضع البديل ---
    print()
    warn("تعذّر توليد فيديو AI مباشر — سأجرّب الوضع البديل (صور + صوت)")
    try:
        generate_slideshow(
            prompt, out, args.scenes, args.aspect, max(args.duration, 8), args.seed,
            True, args.voice, args.image_model, args.fps,
            not args.no_motion, key, args.timeout,
        )
        return 0
    except ApiError as exc:
        fail(str(exc))
        if exc.hint:
            info(f"اقتراح: {exc.hint}")
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        fail("تم الإلغاء بواسطة المستخدم")
        sys.exit(130)
