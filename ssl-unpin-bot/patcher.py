#!/usr/bin/env python3
"""
patcher.py — Core SSL-unpinning logic (APK-file based).

This is a port of https://github.com/skyf0l/adb-ssl-unpinning that works on
APK files directly instead of pulling them from a device over ADB.

What it does (same as the original tool):
  1. Unpacks the APK with apktool (dex/sources are NOT decoded — `-s`).
  2. Adds `android:networkSecurityConfig="@xml/network_security_config"`
     to the <application> element of the base APK's AndroidManifest.xml.
  3. Writes res/xml/network_security_config.xml that makes the app trust
     user-installed CA certificates (Burp Suite / mitmproxy / Charles ...).
  4. Repacks the APK with apktool.
  5. Signs it with uber-apk-signer (debug signature, zipaligned).

For authorized security testing / pentesting only. Use responsibly.
"""

from __future__ import annotations

import os
import shutil
import subprocess as sp
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Iterable, List, Optional

ANDROID_NS = "{http://schemas.android.com/apk/res/android}"

# سقف ذاكرة Java — مهم للسيرفرات الصغيرة (1GB RAM).
# يفضّل مع swap نشط. غيّره من متغير البيئة JAVA_OPTS لو محتاج.
JAVA_OPTS = os.environ.get("JAVA_OPTS", "-Xms64m -Xmx512m").split()

BASE_DIR = Path(__file__).resolve().parent
APKTOOL_JAR = BASE_DIR / "apktool_2.6.1.jar"
SIGNER_JAR = BASE_DIR / "uber-apk-signer-1.2.1.jar"

NETWORK_SECURITY_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <debug-overrides>
        <trust-anchors>
            <certificates src="user" />
        </trust-anchors>
    </debug-overrides>
    <base-config cleartextTrafficPermitted="true">
        <trust-anchors>
            <certificates src="system" />
            <certificates src="user" />
        </trust-anchors>
    </base-config>
</network-security-config>
"""

# Stage callbacks: on_stage(stage_key)  — used by the bot to update status msgs
STAGES = {
    "decode": "📦 فك حزمة الـ APK (apktool)...",
    "patch": "🔧 تعديل إعدادات الشبكة (قتل توقيع SSL)...",
    "build": "🔨 إعادة بناء الـ APK...",
    "sign": "✍️ توقيع الـ APK...",
}


class PatchError(Exception):
    """Raised when the patching pipeline fails."""


def find_java() -> str:
    """Locate a Java runtime.

    Order: JAVA_BIN env var -> java on PATH -> jdk4py pip package.
    """
    env_java = os.environ.get("JAVA_BIN")
    if env_java and Path(env_java).exists():
        return env_java

    on_path = shutil.which("java")
    if on_path:
        return on_path

    try:
        import jdk4py  # pip install jdk4py

        if Path(jdk4py.JAVA).exists():
            return str(jdk4py.JAVA)
    except ImportError:
        pass

    raise PatchError(
        "لم يتم العثور على Java. ثبّت JRE أو نفّذ: pip install jdk4py "
        "أو عيّن متغير البيئة JAVA_BIN."
    )


def _run(java: str, jar: Path, *args: str) -> sp.CompletedProcess:
    cmd = [java, *JAVA_OPTS, "-jar", str(jar), *[str(a) for a in args]]
    proc = sp.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
        raise PatchError(f"فشل {jar.name}:\n" + "\n".join(tail))
    return proc


def patch_manifest(unpacked: Path) -> bool:
    """Add networkSecurityConfig attribute to <application> if missing.

    Returns True if the manifest was modified.
    """
    manifest_path = unpacked / "AndroidManifest.xml"
    if not manifest_path.exists():
        return False

    root = ET.parse(manifest_path).getroot()
    application = root.find("application")
    if application is None:
        return False

    if application.get(ANDROID_NS + "networkSecurityConfig") is None:
        application.set(
            ANDROID_NS + "networkSecurityConfig", "@xml/network_security_config"
        )
        manifest_path.write_text(ET.tostring(root).decode(), encoding="utf-8")
        return True
    return False


def add_network_security_config(unpacked: Path) -> None:
    res_xml = unpacked / "res" / "xml"
    res_xml.mkdir(parents=True, exist_ok=True)
    (res_xml / "network_security_config.xml").write_text(
        NETWORK_SECURITY_CONFIG, encoding="utf-8"
    )


def patch_one_apk(
    java: str,
    apk_path: Path,
    out_dir: Path,
    is_base: bool,
    on_stage: Optional[Callable[[str], None]] = None,
) -> Path:
    """Patch a single APK. Returns the path of the patched+signed APK."""
    name = apk_path.stem
    unpacked = out_dir / name / "unpacked"
    patched_out = out_dir / name
    unpacked.mkdir(parents=True, exist_ok=True)

    def stage(key: str) -> None:
        if on_stage:
            on_stage(key)

    # 1. Unpack — same flags as the original tool:
    #    -s  : don't decode dex (sources are left untouched)
    #    -r  : don't decode resources (only for non-base split APKs)
    stage("decode")
    args = ["d", apk_path, "-o", unpacked, "-s", "-f"]
    if not is_base:
        args.append("-r")
    _run(java, APKTOOL_JAR, *args)

    # 2. Disable SSL pinning (base APK only — that's where the manifest lives)
    if is_base:
        stage("patch")
        patch_manifest(unpacked)
        add_network_security_config(unpacked)

    # 3. Repack (fall back to aapt2, like the original tool)
    stage("build")
    packed = patched_out / f"{name}.repack.apk"
    build = sp.run(
        [java, *JAVA_OPTS, "-jar", str(APKTOOL_JAR), "b", str(unpacked), "-o", str(packed)],
        capture_output=True,
        text=True,
    )
    if build.returncode != 0:
        _run(java, APKTOOL_JAR, "b", str(unpacked), "-o", str(packed), "--use-aapt2")

    # 4. Sign (also zipaligns; debug signature v1+v2+v3)
    stage("sign")
    _run(java, SIGNER_JAR, "-a", packed)

    signed = patched_out / f"{name}.repack-aligned-debugSigned.apk"
    final = out_dir / f"{name}_patched.apk"
    if not signed.exists():
        raise PatchError(f"لم يتم العثور على الملف الموقّع: {signed.name}")
    shutil.move(str(signed), final)

    # cleanup work dir
    shutil.rmtree(patched_out, ignore_errors=True)
    return final


def pick_base(apk_paths: List[Path]) -> Path:
    """Choose the base APK among a set (split APKs): base.apk by name,
    else the largest file."""
    for p in apk_paths:
        if p.name.lower() == "base.apk":
            return p
    return max(apk_paths, key=lambda p: p.stat().st_size)


def patch_apks(
    apk_paths: Iterable[Path],
    work_dir: Optional[Path] = None,
    on_stage: Optional[Callable[[str], None]] = None,
) -> List[Path]:
    """Patch a set of APKs (a single APK, or all splits of an app).

    All APKs are rebuilt and signed with the same debug key so that
    split installs (`adb install-multiple` / SAI) keep working.

    Returns the list of patched APK paths.
    """
    apks = [Path(p) for p in apk_paths]
    if not apks:
        raise PatchError("لا توجد ملفات APK.")

    java = find_java()
    for jar in (APKTOOL_JAR, SIGNER_JAR):
        if not jar.exists():
            raise PatchError(f"ملف مفقود: {jar.name}")

    tmp = Path(work_dir or tempfile.mkdtemp(prefix="sslunpin-"))
    tmp.mkdir(parents=True, exist_ok=True)

    base = pick_base(apks)
    results: List[Path] = []

    try:
        for apk in apks:
            results.append(
                patch_one_apk(java, apk, tmp, is_base=(apk == base), on_stage=on_stage)
            )
    finally:
        # remove per-apk leftovers, keep results (they are flat in tmp/)
        for d in tmp.iterdir():
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)

    return results


if __name__ == "__main__":
    # CLI: python3 patcher.py app.apk [splits...]
    import sys

    if len(sys.argv) < 2:
        print("Usage: python3 patcher.py <app.apk | base.apk split1.apk ...>")
        sys.exit(1)

    def show(key: str) -> None:
        print(STAGES.get(key, key))

    outs = patch_apks([Path(a) for a in sys.argv[1:]], on_stage=show)
    for o in outs:
        print(f"✅ {o}")
