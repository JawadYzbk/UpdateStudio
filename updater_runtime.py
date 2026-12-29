from __future__ import annotations

import json
import os
import fnmatch
import hashlib
import posixpath
import re
import ctypes
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk


BACKUP_DIR = ".update_backups"
STUDIO_DIR = ".update_studio"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

INSTALLER_TEXT = {
    "en": {
        "title": "Application Update", "heading": "Application update",
        "release": "Release {start} → {end}   •   {count} files",
        "choose": "Choose installation", "choose_help": "Select the root folder of the deployed application.",
        "browse": "Browse", "review": "Review", "commands_tab": "Commands", "log_tab": "Live log",
        "choose_review": "Choose the deployed application to review this update.",
        "commands_heading": "Commands to run",
        "commands_help": "Uncheck commands this deployment does not need. Laravel maintenance enter/exit always runs.",
        "no_optional": "No optional commands in this profile.", "live_heading": "Live deployment log",
        "waiting": "Waiting to start deployment...", "install": "Install update", "deploying": "Deploying...",
        "rollback": "Rollback latest", "storage_link": "Create storage link", "laravel_about": "App info",
        "ready": "Ready to install", "env_check": "Environment validation", "readiness": "Deployment readiness",
        "services": "Required services", "running": "Running", "not_running": "Not running",
        "installed": "Installed", "package": "Package", "unknown": "Unknown",
        "changes": "{modified} modified • {added} added • {deleted} deleted",
        "migrations": "{count} migration(s) added: {names}", "dependencies": "Dependencies changed: {names}",
        "build_changed": "{path} changed", "review_title": "Review update", "commands": "Commands",
        "no_commands": "• No commands selected", "continue": "Continue with deployment?",
        "validating": "Validating and deploying...", "success_status": "Installed successfully. Log: {log}",
        "success_title": "Deployment complete", "success": "The application passed deployment checks.\n\nLog: {log}",
        "failed_status": "Deployment failed; application files were restored", "failed_title": "Update failed",
        "choose_first": "Choose the deployed application folder first.", "folder_title": "Choose deployed application folder",
        "storage_title": "Storage link", "storage_success": "Laravel storage link created.",
        "storage_failed": "Storage link failed", "about_title": "Application information",
        "about_heading": "Deployment environment", "about_help": "Laravel and runtime diagnostics from the installed application.",
        "about_failed": "Laravel diagnostics failed", "copy": "Copy", "close": "Close", "copied": "Copied to clipboard",
        "rollback_title": "Rollback update",
        "base_mismatch": "This update is for the version with commit {expected}, but this computer has {installed}. Installing it would mix two versions of the application, so nothing was changed.\n\nAsk for an update made for this computer.",
        "already_installed": "This update is already installed on this computer ({version}). Nothing was changed.",
        "install_anyway": "\n\nInstall it anyway? Only do this if you were told to.",
        "interrupted_title": "The previous update did not finish",
        "interrupted_question": "The update {name}, started {started}, did not finish (for example, the power went off).\n\nRestore the application to how it was before that update now?",
        "interrupted_blocked": "The previous update ({name}) did not finish. Open the updater again and answer Yes to restore the application first.",
        "recovered": "The application was restored to how it was before the unfinished update. You can install the update again now.",
        "recover_failed": "Could not restore automatically",
        "rollback_question": "Restore backup:\n{name}\n\nContinue?", "rollback_done": "Rollback completed",
        "rollback_done_title": "Rollback complete", "rollback_success": "The previous files were restored.",
        "rollback_failed": "Rollback failed",
        "restore_db_question": "Also restore the database from the backup taken before this update?\n{name}\n\nChanges made to the data since then will be lost.",
    },
    "ar": {
        "title": "تحديث التطبيق", "heading": "تحديث التطبيق",
        "release": "من {start} إلى {end}   •   عدد الملفات: {count}",
        "choose": "حدد مجلد التطبيق", "choose_help": "يمكنك اعتماد المسار المقترح أو اختيار مكان النسخة المثبتة.",
        "browse": "اختيار", "review": "مراجعة التحديث", "commands_tab": "خطوات النشر", "log_tab": "سجل التنفيذ",
        "choose_review": "حدد مجلد التطبيق لعرض تفاصيل التحديث قبل البدء.",
        "commands_heading": "الخطوات التي ستُنفّذ",
        "commands_help": "ألغِ أي خطوة لا يحتاجها هذا التحديث. وضع الصيانة يُفعّل ويُلغى تلقائياً.",
        "no_optional": "لا توجد خطوات اختيارية في هذا النمط.", "live_heading": "سجل التحديث المباشر",
        "waiting": "بانتظار بدء التحديث...", "install": "تثبيت التحديث", "deploying": "جارٍ التحديث...",
        "rollback": "استعادة النسخة السابقة", "storage_link": "إنشاء رابط ملفات التخزين", "laravel_about": "معلومات التطبيق",
        "ready": "جاهز للتثبيت", "env_check": "فحص إعدادات البيئة", "readiness": "جاهزية التطبيق",
        "services": "الخدمات المطلوبة", "running": "تعمل", "not_running": "متوقفة",
        "installed": "الإصدار المثبت", "package": "الإصدار الجديد", "unknown": "غير معروف",
        "changes": "{modified} ملفاً معدلاً • {added} مضافاً • {deleted} محذوفاً",
        "migrations": "ملفات ترحيل جديدة ({count}):\n{names}", "dependencies": "ملفات الاعتماد المتغيرة:\n{names}",
        "build_changed": "سيتم استبدال ملفات الواجهة في {path}", "review_title": "تأكيد التحديث",
        "commands": "الخطوات المحددة", "no_commands": "• لا توجد خطوات إضافية محددة",
        "continue": "هل تريد بدء تحديث التطبيق؟", "validating": "جارٍ فحص التطبيق وتنفيذ التحديث...",
        "success_status": "اكتمل تحديث التطبيق بنجاح", "success_title": "اكتمل التحديث",
        "success": "تم تحديث التطبيق واجتاز فحص التشغيل.\n\nسجل التنفيذ: {log}",
        "failed_status": "تعذر إكمال التحديث وتمت استعادة ملفات التطبيق", "failed_title": "فشل التحديث",
        "choose_first": "حدد مجلد النسخة المثبتة أولاً.", "folder_title": "اختيار مجلد التطبيق",
        "storage_title": "رابط ملفات التخزين", "storage_success": "تم إنشاء رابط ملفات التخزين بنجاح.",
        "storage_failed": "تعذر إنشاء رابط التخزين", "about_title": "معلومات التطبيق",
        "about_heading": "بيئة تشغيل التطبيق", "about_help": "تفاصيل إطار العمل وبيئة التشغيل في النسخة المثبتة.",
        "about_failed": "تعذر قراءة معلومات التطبيق", "copy": "نسخ", "close": "إغلاق", "copied": "تم النسخ",
        "rollback_title": "استعادة النسخة السابقة",
        "base_mismatch": "هذا التحديث مُعَدّ للإصدار ذي الرمز {expected}، لكن هذا الجهاز عليه {installed}. تثبيته سيخلط بين إصدارين من التطبيق، لذلك لم يتم تغيير أي شيء.\n\nاطلب تحديثاً مُعَدّاً لهذا الجهاز.",
        "already_installed": "هذا التحديث مثبت مسبقاً على هذا الجهاز ({version}). لم يتم تغيير أي شيء.",
        "install_anyway": "\n\nهل تريد تثبيته رغم ذلك؟ لا تفعل ذلك إلا إذا طُلب منك.",
        "interrupted_title": "التحديث السابق لم يكتمل",
        "interrupted_question": "التحديث {name} الذي بدأ في {started} لم يكتمل (مثلاً بسبب انقطاع الكهرباء).\n\nهل تريد الآن إعادة التطبيق إلى ما كان عليه قبل هذا التحديث؟",
        "interrupted_blocked": "التحديث السابق ({name}) لم يكتمل. افتح برنامج التحديث مرة أخرى وأجب بنعم لاستعادة التطبيق أولاً.",
        "recovered": "تمت إعادة التطبيق إلى ما كان عليه قبل التحديث الذي لم يكتمل. يمكنك تثبيت التحديث من جديد الآن.",
        "recover_failed": "تعذرت الاستعادة التلقائية",
        "rollback_question": "سيتم استعادة النسخة الاحتياطية:\n{name}\n\nهل تريد المتابعة؟",
        "rollback_done": "تمت استعادة النسخة السابقة", "rollback_done_title": "اكتملت الاستعادة",
        "rollback_success": "عادت ملفات التطبيق إلى حالتها السابقة.", "rollback_failed": "تعذرت استعادة النسخة السابقة",
        "restore_db_question": "هل تريد أيضاً استعادة قاعدة البيانات من النسخة الاحتياطية المأخوذة قبل هذا التحديث؟\n{name}\n\nستُفقد التعديلات التي أُجريت على البيانات بعد ذلك.",
    },
}

ARABIC_CHECKS = {
    "PHP executable found": "تم العثور على مفسّر: \u200ePHP\u200e",
    "artisan found": "ملف التشغيل موجود: \u200eartisan\u200e",
    "vendor/autoload.php exists": "مكتبات التطبيق مثبتة عبر: \u200eComposer\u200e",
    "APP_KEY configured": "مفتاح التطبيق مضبوط: \u200eAPP_KEY\u200e",
    "storage writable": "المجلد قابل للكتابة: \u200estorage\u200e",
    "bootstrap/cache writable": "مجلد التخزين المؤقت قابل للكتابة: \u200ebootstrap/cache\u200e",
    "Laravel storage link valid": "رابط ملفات التخزين سليم",
}

ARABIC_WARNINGS = {
    "composer.lock changed: run composer install": "تغيرت مكتبات الخادم. شغّل الأمر عند الحاجة: \u200ecomposer install\u200e",
    "package-lock.json changed: run npm ci": "تغيرت مكتبات الواجهة. شغّل الأمر عند بناء الواجهة محلياً: \u200enpm ci\u200e",
    "Frontend dependencies changed but public/build is excluded; assets may be outdated": "قد تظهر واجهة قديمة لأن مجلد البناء غير مضمن: \u200epublic/build\u200e",
}


def installer_text(language: str, key: str, **values) -> str:
    return INSTALLER_TEXT.get(language, INSTALLER_TEXT["en"])[key].format(**values)


class DeploymentError(RuntimeError):
    def __init__(self, message: str, database_applied: bool = False) -> None:
        super().__init__(message)
        self.database_applied = database_applied


class DeploymentLog:
    def __init__(self, installation: Path, progress=None) -> None:
        self.lines: list[str] = []
        self.progress = progress or (lambda _line: None)
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        self.path = installation / STUDIO_DIR / "logs" / f"deployment-{stamp}.log"

    def add(self, message: str) -> None:
        line = f"[{datetime.now():%H:%M:%S}] {message}"
        self.lines.append(line)
        self.progress(line)

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        return self.path


def resource_path(name: str) -> Path:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return root / name


def register_arabic_font() -> str:
    if os.name != "nt":
        return "Segoe UI"
    regular = next((path for path in [resource_path("NotoSansArabic.ttf"), resource_path("assets/fonts/NotoSansArabic.ttf")] if path.is_file()), None)
    semibold = next((path for path in [resource_path("NotoSansArabic-SemiBold.ttf"), resource_path("assets/fonts/NotoSansArabic-SemiBold.ttf")] if path.is_file()), None)
    if regular and ctypes.windll.gdi32.AddFontResourceExW(str(regular), 0x10, 0):
        if semibold:
            ctypes.windll.gdi32.AddFontResourceExW(str(semibold), 0x10, 0)
        return "Noto Sans Arabic"
    return "Segoe UI"


def ltr(value) -> str:
    return f"\u200e{value}\u200e"


def safe_path(root: Path, relative: str) -> Path:
    target = (root / relative).resolve()
    root = root.resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"Unsafe package path: {relative}")
    return target


def load_manifest() -> dict:
    return json.loads(resource_path("update_manifest.json").read_text(encoding="utf-8"))


# Bumped whenever the updater gains behaviour a package relies on. A package states the version it
# needs; an older updater refuses it instead of installing it the old way.
RUNTIME_VERSION = 4  # 3: version check and interrupted-update recovery; 4: install folder from the registry
PACKAGE_EXTENSION = ".usupdate"
PACKAGE_FORMAT = 1


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_runtime(manifest: dict) -> None:
    needed = int(manifest.get("runtime_version", 1))
    if needed > RUNTIME_VERSION:
        raise ValueError(
            f"This update needs a newer updater (version {needed}; this one is version {RUNTIME_VERSION}).\n"
            "Ask for this update as an EXE; it also updates the updater on this computer.\n\n"
            f"يحتاج هذا التحديث إلى نسخة أحدث من برنامج التحديث (الإصدار {needed})."
        )


def load_package_file(path: Path, workspace: Path | None = None) -> tuple[dict, Path]:
    """Open a small ``.usupdate`` file: (manifest, payload.zip extracted to a temporary folder)."""
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("update_manifest.json"))
            check_runtime(manifest)
            workspace = workspace or Path(tempfile.mkdtemp(prefix="usupdate-"))
            workspace.mkdir(parents=True, exist_ok=True)
            payload = workspace / "payload.zip"
            with archive.open("payload.zip") as source, payload.open("wb") as target:
                shutil.copyfileobj(source, target)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        if isinstance(error, ValueError) and "newer updater" in str(error):
            raise
        raise ValueError(f"{path.name} is not a valid update file: {error}") from error
    expected = manifest.get("payload_sha256", "")
    if expected and file_sha256(payload) != expected:
        raise ValueError(f"{path.name} is damaged (checksum mismatch). Ask for the update file again.")
    return manifest, payload


def locate_package(argv: list[str], folder: Path) -> Path | str | None:
    """Which update to open: a file given on the command line (double-click, drag and drop),
    the payload built into this EXE, the newest ``.usupdate`` next to it, or None to ask."""
    for argument in argv[1:]:
        if argument.lower().endswith(PACKAGE_EXTENSION) and Path(argument).is_file():
            return Path(argument)
    if resource_path("update_manifest.json").is_file() and resource_path("payload.zip").is_file():
        return "embedded"
    candidates = sorted(folder.glob(f"*{PACKAGE_EXTENSION}"), key=lambda path: path.stat().st_mtime, reverse=True) if folder.is_dir() else []
    return candidates[0] if candidates else None


def updater_home() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "UpdateStudio" / "Updater"


def install_updater_copy(executable: Path) -> Path:
    """Keep a copy of this updater in a fixed per-user folder and return its path.

    The first update a client gets is one self-contained EXE. Saving itself here lets later
    updates be small ``.usupdate`` files: they open with this copy, wherever the EXE was run from.
    A copy is replaced only by a newer updater version.
    """
    folder = updater_home()
    target = folder / "UpdateStudio-Updater.exe"
    marker = folder / "runtime_version.txt"
    try:
        current = int(marker.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        current = 0
    if target.is_file() and target.resolve() == executable.resolve():
        return target
    if current < RUNTIME_VERSION or not target.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".tmp")
        shutil.copy2(executable, temporary)
        os.replace(temporary, target)
        marker.write_text(str(RUNTIME_VERSION), encoding="utf-8")
    return target


def register_file_association(executable: Path) -> None:
    """Open ``.usupdate`` files with this updater (per user, no administrator rights needed)."""
    if os.name != "nt":
        return
    import winreg
    command = f'"{executable}" "%1"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PACKAGE_EXTENSION}") as key:
        winreg.SetValue(key, "", winreg.REG_SZ, "UpdateStudio.Update")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\UpdateStudio.Update") as key:
        winreg.SetValue(key, "", winreg.REG_SZ, "Application update")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\UpdateStudio.Update\shell\open\command") as key:
        winreg.SetValue(key, "", winreg.REG_SZ, command)
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


# An application's own installer can record where it is installed, so the updater opens with that
# folder filled in: HKLM (or HKCU) \SOFTWARE\UpdateStudio\Applications\<application name>, value InstallPath.
REGISTRY_APPLICATIONS = r"SOFTWARE\UpdateStudio\Applications"


def _registry_hives() -> list[tuple[str, int]]:
    import winreg
    return [("HKLM", winreg.HKEY_LOCAL_MACHINE), ("HKCU", winreg.HKEY_CURRENT_USER)]


def read_registry_value(hive: int, key_path: str, name: str) -> str | None:
    """A string value from the 64-bit registry view, or None when the key or value is missing."""
    import winreg
    try:
        with winreg.OpenKey(hive, key_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(value, str):
        return None
    return os.path.expandvars(value) if kind == winreg.REG_EXPAND_SZ else value


def registered_installation(application: str) -> Path | None:
    """The install folder the application's installer recorded, when it exists on this computer."""
    if os.name != "nt" or not application or any(char in application for char in "\\/"):
        return None
    for _, hive in _registry_hives():
        value = read_registry_value(hive, rf"{REGISTRY_APPLICATIONS}\{application}", "InstallPath")
        if value and Path(value).is_dir():
            return Path(value)
    return None


def record_registered_installation(installation: Path, manifest: dict) -> None:
    """After a successful update, write its version where the installer recorded the folder.

    Best effort: only the key whose InstallPath is this folder is changed, and a key this user may not
    write is left as it is.
    """
    application = profile_for(manifest).get("application", "")
    if os.name != "nt" or not application or any(char in application for char in "\\/"):
        return
    import winreg
    key_path = rf"{REGISTRY_APPLICATIONS}\{application}"
    for _, hive in _registry_hives():
        recorded = read_registry_value(hive, key_path, "InstallPath")
        if not recorded or os.path.normcase(os.path.abspath(recorded)) != os.path.normcase(os.path.abspath(installation)):
            continue
        try:
            with winreg.OpenKey(hive, key_path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
                for name, value in (
                    ("Version", manifest.get("version", "")),
                    ("Commit", manifest.get("end", "")),
                    ("UpdatedAt", datetime.now().astimezone().isoformat(timespec="seconds")),
                    ("UpdatedBy", f"Update Studio package {manifest.get('package_id', '')}"),
                ):
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))
        except OSError:
            pass
        return


def profile_for(manifest: dict) -> dict:
    return manifest.get("profile") or {}


def protected_mode(relative: str, manifest: dict) -> str | None:
    relative = relative.replace("\\", "/")
    for rule in profile_for(manifest).get("protected_paths", []):
        pattern = rule["path"].replace("\\", "/")
        if pattern.startswith("./"):
            pattern = pattern[2:]
        if fnmatch.fnmatchcase(relative, pattern) or (
            pattern.endswith("/**") and (relative == pattern[:-3] or relative.startswith(pattern[:-2]))
        ):
            return rule["mode"]
    return None


def affected_paths(installation: Path, manifest: dict) -> tuple[list[str], list[str]]:
    included = []
    for relative in manifest["included"]:
        mode = protected_mode(relative, manifest)
        if mode == "never_overwrite" or (mode == "preserve_if_exists" and safe_path(installation, relative).exists()):
            continue
        included.append(relative)
    deleted = [relative for relative in manifest["deleted"] if protected_mode(relative, manifest) not in {"never_delete", "never_overwrite", "preserve_if_exists"}]
    return included, deleted


def replacement_directories(installation: Path, manifest: dict) -> list[tuple[str, Path]]:
    directories = []
    for relative in manifest.get("replace_directories", []):
        target = safe_path(installation, relative)
        if target == installation.resolve():
            raise ValueError("The installation root cannot be replaced.")
        directories.append((relative, target))
    return directories


def read_env_names(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    names = set()
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() and value.strip().strip("'\""):
            names.add(name.strip())
    return names


def validate_environment(installation: Path, manifest: dict) -> list[str]:
    required = profile_for(manifest).get("required_env", [])
    present = read_env_names(installation / ".env")
    return [name for name in required if name not in present]


def update_env_version(installation: Path, version: str, variable: str = "APP_VERSION") -> bool:
    if not version or "\n" in version or "\r" in version:
        return False
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable):
        raise ValueError(f"Invalid version environment variable: {variable}")
    path = installation / ".env"
    if not path.is_file():
        return False
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    changed = False
    for index, line in enumerate(lines):
        ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
        content = line[:-len(ending)] if ending else line
        match = re.match(rf"^(\s*(?:export\s+)?{re.escape(variable)}\s*=\s*)(.*)$", content)
        if not match:
            continue
        old_value = match.group(2).strip()
        quote = old_value[0] if len(old_value) >= 2 and old_value[0] == old_value[-1] and old_value[0] in "'\"" else ""
        lines[index] = f"{match.group(1)}{quote}{version}{quote}{ending}"
        changed = True
    if changed:
        temporary = path.with_name(path.name + ".update_tmp")
        temporary.write_bytes((b"\xef\xbb\xbf" if bom else b"") + "".join(lines).encode("utf-8"))
        os.replace(temporary, path)
    return changed


def is_laravel_installation(installation: Path, manifest: dict) -> bool:
    """A Laravel recipe, or any recipe (e.g. Custom, for offline clients) on a Laravel app on disk."""
    if profile_for(manifest).get("laravel"):
        return True
    return (installation / "artisan").is_file() and (installation / "bootstrap" / "cache").is_dir()


def clear_laravel_bootstrap_cache(installation: Path) -> list[str]:
    """Delete Laravel's cached bootstrap files (config, services, packages, routes, events).

    When config is cached, Laravel 11 takes ``app.providers`` from ``bootstrap/cache/config.php``
    instead of ``bootstrap/providers.php``. A package that deletes a service provider then crashes
    every artisan command (``migrate`` included) with "include(...): Failed to open stream" until
    the cache is gone, and ``php artisan optimize:clear`` cannot help because it boots the same
    way. Plain file deletion does not boot Laravel; the app then runs uncached (and rebuilds
    packages.php / services.php by itself) until ``php artisan optimize`` runs again.
    """
    cache = installation / "bootstrap" / "cache"
    removed = []
    if cache.is_dir():
        for path in sorted(cache.glob("*.php")):
            if path.is_file():
                path.unlink()
                removed.append(path.name)
    return removed


MIGRATIONS_STARTED = re.compile(r"Running migrations|Migrating:|Migrated:|Migration table created|\.\s*(?:[\d.]+\s*m?s\s+)?(?:DONE|FAIL)\b")


def migrations_started(output: str) -> bool:
    """Whether ``php artisan migrate`` output shows it reached the database (not a boot crash)."""
    return bool(MIGRATIONS_STARTED.search(output))


def _composer_packages(data) -> dict[str, dict]:
    if isinstance(data, dict):
        data = data.get("packages", [])
    return {package["name"]: package for package in data or [] if isinstance(package, dict) and package.get("name")}


def _package_identity(package: dict | None) -> tuple[str, str]:
    package = package or {}
    reference = (package.get("dist") or {}).get("reference") or (package.get("source") or {}).get("reference") or ""
    return str(package.get("version", "")), str(reference)


def vendor_problems(installation: Path, payload: Path, manifest: dict) -> list[str]:
    """Packages an offline (vendor delta) update relies on but this installation does not have.

    The package ships only the vendor folders that changed. Every other package listed in its
    ``vendor/composer/installed.json`` must already be installed here, at the same version.
    """
    delta = manifest.get("vendor_delta")
    if not delta:
        return []
    with zipfile.ZipFile(payload) as archive:
        wanted = _composer_packages(json.loads(archive.read("vendor/composer/installed.json")))
    current_file = installation / "vendor" / "composer" / "installed.json"
    try:
        current = _composer_packages(json.loads(current_file.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return ["vendor/composer/installed.json is missing on this computer (Composer packages were never installed here)"]
    shipped = set(delta.get("replace", []))
    problems = []
    for name, package in sorted(wanted.items()):
        if not package.get("install-path"):
            continue
        folder = posixpath.normpath(f"vendor/composer/{package['install-path']}")
        if folder in shipped:
            continue
        have = current.get(name)
        if not have or _package_identity(have) != _package_identity(package) or not (installation / folder).is_dir():
            problems.append(f"{name} {package.get('version', '')} (installed here: {have.get('version', '?') if have else 'missing'})")
    return problems


def run_command(command: str, installation: Path, log: DeploymentLog) -> None:
    log.add(f"Running: {command}")
    process = subprocess.Popen(
        command,
        cwd=installation,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    output = []
    assert process.stdout is not None
    with process.stdout:
        for line in process.stdout:
            if line.strip():
                output.append(line.rstrip())
                log.add(line.rstrip())
    if process.wait():
        raise DeploymentError(f"Command failed ({process.returncode}): {command}\n" + "\n".join(output))


DB_BACKUP_DIR = "db-backups"
DB_BACKUPS_KEPT = 5
# Tests may point these at fake tools: {"mysqldump": [...], "mysql": [...]}.
MYSQL_TOOLS: dict[str, list[str]] = {}
MYSQL_SEARCH = (
    "C:/wamp64/bin/mysql/*/bin", "C:/wamp64/bin/mariadb/*/bin", "C:/wamp/bin/mysql/*/bin",
    "C:/wamp/bin/mariadb/*/bin", "C:/laragon/bin/mysql/*/bin", "C:/laragon/bin/mariadb/*/bin",
    "C:/xampp/mysql/bin", "C:/Program Files/MySQL/*/bin", "C:/Program Files/MariaDB*/bin",
)


def read_env_values(path: Path) -> dict[str, str]:
    values = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[name] = value
    return values


def find_mysql_tool(name: str) -> list[str] | None:
    if name in MYSQL_TOOLS:
        return list(MYSQL_TOOLS[name])
    found = shutil.which(name)
    if found:
        return [found]
    import glob
    for pattern in MYSQL_SEARCH:
        for folder in sorted(glob.glob(pattern), reverse=True):
            candidate = Path(folder) / f"{name}.exe"
            if candidate.is_file():
                return [str(candidate)]
    return None


def _mysql_options(env: dict[str, str], folder: Path) -> Path:
    """Connection settings in a temporary option file, so the password is not on a command line."""
    def quote(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    options = folder / "connection.cnf"
    options.write_text(
        "[client]\n"
        f"host={quote(env.get('DB_HOST') or '127.0.0.1')}\n"
        f"port={env.get('DB_PORT') or '3306'}\n"
        f"user={quote(env.get('DB_USERNAME') or 'root')}\n"
        f"password={quote(env.get('DB_PASSWORD', ''))}\n"
        "default-character-set=utf8mb4\n",
        encoding="utf-8",
    )
    return options


def _run_tool(command: list[str], stdin=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        command, stdin=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )


def _sqlite_path(installation: Path, env: dict[str, str]) -> Path:
    database = env.get("DB_DATABASE", "").strip()
    if not database:
        return installation / "database" / "database.sqlite"
    path = Path(database)
    return path if path.is_absolute() else installation / path


def database_backup_dir(installation: Path) -> Path:
    return installation / STUDIO_DIR / DB_BACKUP_DIR


def backup_database(installation: Path, manifest: dict, log: DeploymentLog) -> Path | None:
    """Back up the application's database before migrations run.

    MySQL/MariaDB are dumped with mysqldump, SQLite is copied. When spatie/laravel-backup is
    installed, its ``backup:run --only-db`` also runs so the app's own backups have a copy.
    Returns the backup file used for automatic restore, or None when there is nothing to restore
    from. A failed dump raises DeploymentError, before anything was changed.
    """
    env = read_env_values(installation / ".env")
    connection = (env.get("DB_CONNECTION") or "").lower()
    folder = database_backup_dir(installation)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{manifest['package_id']}-{stamp}"
    backup: Path | None = None
    if connection in {"mysql", "mariadb"}:
        dump = find_mysql_tool("mysqldump")
        if not dump:
            log.add("Database backup skipped: mysqldump was not found on this computer")
        else:
            backup = folder / f"{name}.sql"
            log.add(f"Backing up database {env.get('DB_DATABASE', '')} to {backup}")
            with tempfile.TemporaryDirectory(prefix="update-db-") as temp:
                options = _mysql_options(env, Path(temp))
                result = _run_tool([*dump, f"--defaults-extra-file={options}", "--single-transaction", "--triggers",
                                    "--no-tablespaces", "--skip-lock-tables", f"--result-file={backup}", env.get("DB_DATABASE", "")])
            if result.returncode or not backup.is_file():
                backup.unlink(missing_ok=True)
                raise DeploymentError(f"Database backup failed, so nothing was changed:\n{result.stderr.strip() or result.stdout.strip()}")
            log.add(f"Database backup saved ({backup.stat().st_size // 1024} KB)")
    elif connection == "sqlite":
        source = _sqlite_path(installation, env)
        if source.is_file():
            backup = folder / f"{name}.sqlite"
            shutil.copy2(source, backup)
            log.add(f"Database backup saved: {backup}")
    else:
        log.add(f"Database backup skipped: connection '{connection or 'unknown'}' is not supported")
    if (installation / "vendor" / "spatie" / "laravel-backup").is_dir():
        try:
            run_command("php artisan backup:run --only-db --disable-notifications", installation, log)
        except DeploymentError as error:
            log.add(f"spatie/laravel-backup could not make its own backup (continuing): {str(error).splitlines()[0]}")
    old = sorted((path for path in folder.iterdir() if path.suffix in {".sql", ".sqlite"}), key=lambda path: path.stat().st_mtime)
    for path in old[:-DB_BACKUPS_KEPT]:
        if path != backup:
            path.unlink(missing_ok=True)
    return backup


def restore_database(installation: Path, backup: Path, log: DeploymentLog) -> None:
    """Put the database back to the state saved by ``backup_database``."""
    env = read_env_values(installation / ".env")
    if backup.suffix == ".sqlite":
        target = _sqlite_path(installation, env)
        shutil.copy2(backup, target)
        log.add(f"Database restored from {backup}")
        return
    mysql = find_mysql_tool("mysql")
    if not mysql:
        raise RuntimeError("mysql was not found on this computer")
    database = env.get("DB_DATABASE", "")
    with tempfile.TemporaryDirectory(prefix="update-db-") as temp:
        options = _mysql_options(env, Path(temp))
        base = [*mysql, f"--defaults-extra-file={options}"]
        listing = _run_tool([*base, "-N", "-B", "-e",
                             "SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = DATABASE()", database])
        if listing.returncode:
            raise RuntimeError(listing.stderr.strip() or "could not list the tables")
        # Drop everything first: tables created by the failed migrations are not in the dump.
        drops = ["SET FOREIGN_KEY_CHECKS=0;"]
        for line in listing.stdout.splitlines():
            if "\t" not in line:
                continue
            table, kind = line.split("\t", 1)
            drops.append(f"DROP {'VIEW' if 'VIEW' in kind.upper() else 'TABLE'} IF EXISTS `{table.replace('`', '``')}`;")
        if len(drops) > 1:
            dropped = _run_tool([*base, "-e", " ".join(drops), database])
            if dropped.returncode:
                raise RuntimeError(dropped.stderr.strip() or "could not clear the database")
        with backup.open("rb") as dump:
            result = subprocess.run([*base, database], stdin=dump, capture_output=True, creationflags=CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or "the import failed")
    log.add(f"Database restored from {backup}")


def latest_database_backup(installation: Path, package_id: str) -> Path | None:
    folder = database_backup_dir(installation)
    if not folder.is_dir():
        return None
    matches = [path for path in folder.iterdir() if path.name.startswith(f"{package_id}-") and path.suffix in {".sql", ".sqlite"}]
    return max(matches, key=lambda path: path.stat().st_mtime) if matches else None


def health_check(profile: dict, log: DeploymentLog) -> None:
    url = profile.get("health_url", "").strip()
    if not url:
        return
    expected = int(profile.get("health_status", 200))
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
    except Exception as error:
        raise DeploymentError(f"Health check failed: {error}") from error
    elapsed = round((time.monotonic() - started) * 1000)
    log.add(f"Health check: HTTP {status} ({elapsed} ms)")
    if status != expected:
        raise DeploymentError(f"Health check failed: HTTP {status}; expected {expected}.")


def deployment_readiness(installation: Path, manifest: dict) -> list[tuple[bool, str]]:
    profile = profile_for(manifest)
    if not profile.get("laravel"):
        return []
    php = shutil.which("php")
    env = read_env_names(installation / ".env")
    checks = [
        (bool(php), "PHP executable found"),
        ((installation / "artisan").is_file(), "artisan found"),
        ((installation / "vendor" / "autoload.php").is_file(), "vendor/autoload.php exists"),
        ("APP_KEY" in env, "APP_KEY configured"),
        (os.access(installation / "storage", os.W_OK), "storage writable"),
        (os.access(installation / "bootstrap" / "cache", os.W_OK), "bootstrap/cache writable"),
    ]
    storage_link = installation / "public" / "storage"
    checks.append((storage_link.is_symlink() and storage_link.resolve() == (installation / "storage" / "app" / "public").resolve(), "Laravel storage link valid"))
    return checks


def service_statuses(manifest: dict) -> list[tuple[bool, str]]:
    statuses = []
    for service in profile_for(manifest).get("required_services", []):
        try:
            with socket.create_connection((service.get("host", "127.0.0.1"), int(service["port"])), timeout=1):
                statuses.append((True, service["name"]))
        except OSError:
            statuses.append((False, service["name"]))
    return statuses


def deployment_summary(installation: Path, manifest: dict, language: str = "en") -> str:
    metadata_path = installation / STUDIO_DIR / "deployment.json"
    installed = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else {}
    changes = manifest.get("changes", {})
    unknown = installer_text(language, "unknown")
    installed_commit = installed.get("commit", "")
    package_commit = manifest.get("end", "")
    display = ltr if language == "ar" else str
    installed_details = f"{installed.get('version') or unknown} ({installed_commit[:8] or unknown})"
    package_details = f"{manifest.get('version') or unknown} ({package_commit[:8] or unknown})"
    lines = [
        f"{installer_text(language, 'installed')}: {display(installed_details)}",
        f"{installer_text(language, 'package')}: {display(package_details)}",
        "",
        installer_text(language, "changes", modified=changes.get("modified", 0), added=changes.get("added", 0), deleted=len(manifest.get("deleted", []))),
    ]
    migrations = manifest.get("migrations", [])
    if migrations:
        names = [Path(path).name for path in migrations]
        migration_names = "\n".join(f"• {display(name)}" for name in names) if language == "ar" else ", ".join(names)
        lines.append(installer_text(language, "migrations", count=len(migrations), names=migration_names))
    dependencies = manifest.get("dependencies", [])
    if dependencies:
        dependency_names = "\n".join(f"• {display(name)}" for name in dependencies) if language == "ar" else ", ".join(dependencies)
        lines.append(installer_text(language, "dependencies", names=dependency_names))
    if any(path.startswith("public/build/") for path in manifest.get("included", [])):
        lines.append(installer_text(language, "build_changed", path=display("public/build")))
    warnings = manifest.get("warnings", [])
    if language == "ar":
        warnings = [ARABIC_WARNINGS.get(warning, warning) for warning in warnings]
    lines.extend(warnings)
    return "\n".join(lines)


def command_selected_by_default(command: str, manifest: dict) -> bool:
    command = command.lower()
    dependencies = {Path(path).name for path in manifest.get("dependencies", [])}
    included = manifest.get("included", [])
    if command.startswith("composer install"):
        return bool(dependencies & {"composer.json", "composer.lock"}) and not any(path.startswith("vendor/") for path in included)
    if "artisan migrate" in command:
        return bool(manifest.get("migrations"))
    if command.startswith(("npm ci", "npm install")):
        build_included = any(path.startswith("public/build/") for path in included)
        modules_included = any(path.startswith("node_modules/") for path in included)
        return bool(dependencies & {"package.json", "package-lock.json"}) and not build_included and not modules_included
    if command.startswith("npm run build"):
        build_included = any(path.startswith("public/build/") for path in included)
        return bool(dependencies & {"package.json", "package-lock.json"}) and not build_included
    return True


def backup_paths(installation: Path, manifest: dict, progress=None) -> Path:
    progress = progress or (lambda _message: None)
    backup = installation / BACKUP_DIR / manifest["package_id"]
    if backup.exists():
        raise FileExistsError("This update was already applied. Roll it back before applying it again.")
    files_root = backup / "files"
    directories_root = backup / "directories"
    records = []
    directories = []
    try:
        backup.mkdir(parents=True)
        for relative, source in replacement_directories(installation, manifest):
            existed = source.is_dir()
            directories.append({"path": relative, "existed": existed})
            if existed:
                progress(f"Backing up directory: {relative}")
                destination = safe_path(directories_root, relative)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source, destination, symlinks=True)
        included, deleted = affected_paths(installation, manifest)
        metadata = [f"{STUDIO_DIR}/deployment.json"]
        if manifest.get("version"):
            metadata.append(".env")
        affected = sorted(set(included + deleted + metadata))
        for relative in affected:
            source = safe_path(installation, relative)
            existed = source.is_file()
            records.append({"path": relative, "existed": existed})
            if existed:
                progress(f"Backing up: {relative}")
                destination = safe_path(files_root, relative)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        (backup / "rollback.json").write_text(
            json.dumps({"package": manifest, "files": records, "directories": directories}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        shutil.rmtree(backup, ignore_errors=True)
        raise
    return backup


def rollback_from(installation: Path, backup: Path) -> None:
    rollback = json.loads((backup / "rollback.json").read_text(encoding="utf-8"))
    files_root = backup / "files"
    for record in rollback["files"]:
        target = safe_path(installation, record["path"])
        if record["existed"]:
            source = safe_path(files_root, record["path"])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        elif target.exists():
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
    for record in rollback.get("directories", []):
        target = safe_path(installation, record["path"])
        if target.exists():
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
        if record["existed"]:
            source = safe_path(backup / "directories", record["path"])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target, symlinks=True)


def apply_update(installation: Path, payload: Path, manifest: dict, progress=None) -> Path:
    progress = progress or (lambda _message: None)
    installation = installation.resolve()
    if not installation.is_dir():
        raise NotADirectoryError("Choose a valid installation folder.")
    backup = backup_paths(installation, manifest, progress)
    try:
        included, deleted = affected_paths(installation, manifest)
        for relative, target in replacement_directories(installation, manifest):
            if target.exists():
                progress(f"Removing old directory: {relative}")
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
                else:
                    target.unlink()
        with zipfile.ZipFile(payload) as archive:
            archived = sorted(name for name in archive.namelist() if not name.endswith("/"))
            if archived != sorted(manifest["included"]):
                raise RuntimeError("Embedded update files failed verification.")
            for relative in included:
                progress(f"Installing: {relative}")
                target = safe_path(installation, relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + ".update_tmp")
                with archive.open(relative) as source, temporary.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
                os.replace(temporary, target)
        for relative in deleted:
            progress(f"Deleting: {relative}")
            target = safe_path(installation, relative)
            if target.is_file() or target.is_symlink():
                target.unlink()
        return backup
    except Exception:
        progress("File installation failed; restoring backup")
        rollback_from(installation, backup)
        progress("Original files restored")
        shutil.rmtree(backup, ignore_errors=True)
        raise


def write_deployment_metadata(installation: Path, manifest: dict) -> Path:
    profile = profile_for(manifest)
    path = installation / STUDIO_DIR / "deployment.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "application": profile.get("application") or manifest.get("title", "Application"),
                "version": manifest.get("version", ""),
                "commit": manifest.get("end", ""),
                "package_id": manifest["package_id"],
                "runtime_version": RUNTIME_VERSION,
                "installed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def deploy_update(installation: Path, payload: Path, manifest: dict, progress=None, force: bool = False) -> tuple[Path, Path]:
    """Install the update. ``force`` installs a package built for another installed version."""
    installation = installation.resolve()
    log = DeploymentLog(installation, progress)
    backup: Path | None = None
    database_backup: Path | None = None
    database_applied = False
    maintenance_enabled = False
    marker: dict | None = None
    language = profile_for(manifest).get("language", "en")
    try:
        unfinished = interrupted_update(installation)
        if unfinished is not None:
            raise DeploymentError(installer_text(language, "interrupted_blocked", name=unfinished.get("package_id", "?")))
        kind, message = base_check(installation, manifest)
        if kind == "installed" or (kind == "mismatch" and not force):
            raise DeploymentError(message)
        if kind == "mismatch":
            log.add(f"Installed commit {installed_record(installation).get('commit', '')[:8]} is not this update's base "
                    f"{manifest.get('base', '')[:8]}; installing anyway as confirmed")
        missing = validate_environment(installation, manifest)
        if missing:
            raise DeploymentError("Missing required environment variables: " + ", ".join(missing))
        log.add("Environment validation passed")
        problems = vendor_problems(installation, payload, manifest)
        if problems:
            raise DeploymentError(
                "The Composer packages on this computer do not match what this update expects, so nothing was changed.\n"
                + "\n".join(f"• {problem}" for problem in problems)
                + "\n\nAsk for a complete package (Complete app) for this computer."
            )
        if manifest.get("vendor_delta"):
            log.add(f"Vendor check passed: {len(manifest['vendor_delta'].get('packages', {}))} changed package(s) will be replaced")
        # From here on the installation changes: leave a marker that only success or a completed
        # rollback removes, so an update cut off by a power failure is found and undone next time.
        marker = {
            "package_id": manifest["package_id"], "start": manifest.get("start", ""), "end": manifest.get("end", ""),
            "started_at": datetime.now().astimezone().isoformat(timespec="seconds"), "stage": "before",
            "maintenance": any("artisan down" in command.lower() for command in profile_for(manifest).get("before_commands", [])),
            "database_backup": "",
        }
        _write_marker(installation, marker)
        for command in profile_for(manifest).get("before_commands", []):
            run_command(command, installation, log)
            maintenance_enabled = maintenance_enabled or "artisan down" in command.lower()
        if any("artisan migrate" in command.lower() for command in profile_for(manifest).get("after_commands", [])):
            # Taken before any file changes (and after maintenance mode is on), so the dump
            # matches the code that is still installed and no request writes in between.
            database_backup = backup_database(installation, manifest, log)
        marker.update(stage="files", database_backup=str(database_backup or ""))
        _write_marker(installation, marker)
        log.add("Backing up affected files and installing payload")
        backup = apply_update(installation, payload, manifest, log.add)
        included, deleted = affected_paths(installation, manifest)
        log.add(f"{len(included)} files installed")
        log.add(f"{len(deleted)} files deleted")
        version_variable = profile_for(manifest).get("version_variable", "APP_VERSION")
        if update_env_version(installation, manifest.get("version", ""), version_variable):
            log.add(f"Updated {version_variable} to {manifest['version']}")
        else:
            log.add(f"{version_variable} is not present in .env; skipped")
        if is_laravel_installation(installation, manifest):
            removed = clear_laravel_bootstrap_cache(installation)
            log.add(f"Cleared cached bootstrap files: {', '.join(removed)}" if removed else "No cached bootstrap files to clear")
        marker["stage"] = "commands"
        _write_marker(installation, marker)
        for command in profile_for(manifest).get("after_commands", []):
            migrate = "artisan migrate" in command.lower()
            try:
                run_command(command, installation, log)
            except DeploymentError as error:
                # Only a migrate that reached the database counts; one that crashed while
                # booting Laravel changed nothing.
                database_applied = database_applied or (migrate and migrations_started(str(error)))
                raise
            if "artisan up" in command.lower():
                maintenance_enabled = False
            if migrate:
                database_applied = True
                log.add(f"{len(manifest.get('migrations', []))} migrations applied")
        health_check(profile_for(manifest), log)
        write_deployment_metadata(installation, manifest)
        record_registered_installation(installation, manifest)
        _clear_marker(installation)
        log.add("Deployment successful")
        return backup, log.save()
    except Exception as error:
        if backup and backup.exists():
            rollback_from(installation, backup)
            log.add("Files rolled back successfully")
            shutil.rmtree(backup, ignore_errors=True)
        database_restored = False
        if database_applied and database_backup:
            try:
                restore_database(installation, database_backup, log)
                database_restored = True
            except Exception as restore_error:
                log.add(f"Could not restore the database automatically: {restore_error}")
        if database_applied and not database_restored:
            log.add("Database migrations were already applied; manual database review may be required")
        if maintenance_enabled:
            try:
                run_command("php artisan up", installation, log)
            except Exception as recovery_error:
                log.add(f"Could not disable maintenance mode: {recovery_error}")
        if marker is not None:
            _clear_marker(installation)  # rolled back above; a crash before this keeps the marker
        log.add(f"Deployment failed: {error}")
        log.save()
        if isinstance(error, DeploymentError):
            error.database_applied = database_applied
            if database_restored:
                error.args = (f"{error}\n\nFiles rolled back successfully. The database was restored from the backup taken before the update ({database_backup}).",)
            elif database_applied:
                kept = f" A backup from before the update is at {database_backup}." if database_backup else ""
                error.args = (f"{error}\n\nFiles rolled back successfully. Database migrations were already applied; manual database review may be required.{kept}",)
            elif backup:
                error.args = (f"{error}\n\nFiles rolled back successfully. No database migrations were run.",)
            raise
        raise DeploymentError(str(error), database_applied) from error


IN_PROGRESS_FILE = "update-in-progress.json"


def installed_record(installation: Path) -> dict:
    """What .update_studio/deployment.json says is installed, or {} when there is no readable record."""
    try:
        data = json.loads((installation / STUDIO_DIR / "deployment.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def base_check(installation: Path, manifest: dict) -> tuple[str, str]:
    """Whether this package fits what is installed: ("", "") when it does, else (kind, message).

    kind is "installed" when this update is already there, or "mismatch" when the installed
    commit is not the one the package was built on (a delta applied to another version mixes
    two versions). Without a record of what is installed, or for a complete-app package that
    has no base, nothing can be checked and the package fits.
    """
    language = profile_for(manifest).get("language", "en")
    shown = ltr if language == "ar" else str
    installed = installed_record(installation)
    commit = str(installed.get("commit", ""))
    if commit and commit == manifest.get("end"):
        return "installed", installer_text(language, "already_installed", version=shown(f"{installed.get('version') or ''} {commit[:8]}".strip()))
    expected = manifest.get("base", "")
    if expected and commit and commit != expected:
        return "mismatch", installer_text(language, "base_mismatch", expected=shown(expected[:8]),
                                          installed=shown(f"{installed.get('version') or '?'} ({commit[:8]})"))
    return "", ""


def interrupted_update(installation: Path) -> dict | None:
    """The marker an update leaves while it runs; still there means it never finished."""
    path = installation / STUDIO_DIR / IN_PROGRESS_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def _write_marker(installation: Path, marker: dict) -> None:
    path = installation / STUDIO_DIR / IN_PROGRESS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(marker, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())  # survive a power cut right after this point
    os.replace(temporary, path)


def _clear_marker(installation: Path) -> None:
    (installation / STUDIO_DIR / IN_PROGRESS_FILE).unlink(missing_ok=True)


def recover_interrupted(installation: Path, log: DeploymentLog) -> str:
    """Undo an update that stopped half way (power cut, crash): files, database, cache, maintenance.

    Returns "nothing", "finished" (it had completed; only the marker was left) or "restored".
    """
    installation = installation.resolve()
    marker = interrupted_update(installation)
    if marker is None:
        return "nothing"
    log.add(f"Recovering the unfinished update {marker.get('package_id', '?')} (started {marker.get('started_at', '?')})")
    if marker.get("end") and installed_record(installation).get("commit") == marker.get("end"):
        log.add("That update had finished; nothing to restore")
        _clear_marker(installation)
        log.save()
        return "finished"
    package_id = str(marker.get("package_id", ""))
    backup = safe_path(installation / BACKUP_DIR, package_id) if package_id else None
    if backup and (backup / "rollback.json").is_file():
        rollback_from(installation, backup)
        shutil.rmtree(backup, ignore_errors=True)
        log.add("Files restored from the backup taken before the update")
    elif backup and backup.exists():
        shutil.rmtree(backup, ignore_errors=True)
        log.add("The update stopped while backing up; no application files had been changed")
    database = str(marker.get("database_backup", ""))
    if database and marker.get("stage") == "commands" and Path(database).is_file():
        restore_database(installation, Path(database), log)
    if is_laravel_installation(installation, {}):
        removed = clear_laravel_bootstrap_cache(installation)
        if removed:
            log.add(f"Cleared cached bootstrap files: {', '.join(removed)}")
    if marker.get("maintenance"):
        try:
            run_command("php artisan up", installation, log)
        except Exception as error:
            log.add(f"Could not disable maintenance mode: {error}")
    _clear_marker(installation)
    log.add("Recovered from the unfinished update")
    log.save()
    return "restored"


def latest_backup(installation: Path) -> Path:
    root = installation / BACKUP_DIR
    backups = sorted(
        (path for path in root.iterdir() if (path / "rollback.json").is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    ) if root.is_dir() else []
    if not backups:
        raise FileNotFoundError("No rollback backup was found in this installation.")
    return backups[0]


class UpdaterApp(ctk.CTk):
    def __init__(self, manifest: dict | None = None, payload: Path | None = None) -> None:
        super().__init__()
        self.manifest = manifest or load_manifest()
        self.profile = profile_for(self.manifest)
        self.language = self.profile.get("language", "en")
        if self.language not in INSTALLER_TEXT:
            self.language = "en"
        self.font_family = register_arabic_font() if self.language == "ar" else "Segoe UI"
        self.payload = payload or resource_path("payload.zip")
        registered = registered_installation(self.profile.get("application", ""))
        self.installation_var = tk.StringVar(value=str(registered) if registered else self.profile.get("default_destination", ""))
        self.status_var = tk.StringVar(value=self.t("ready"))
        self.title(self.t("title"))
        self.geometry("780x720" if self.language == "ar" else "780x760")
        self.minsize(720, 640 if self.language == "ar" else 680)
        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("blue")
        self.configure(fg_color="#F3F6FA")
        self._build()
        self.after(400, self.check_interrupted)

    def t(self, key: str, **values) -> str:
        return installer_text(self.language, key, **values)

    def font(self, size: int, weight: str = "normal"):
        if self.language == "ar" and self.font_family == "Noto Sans Arabic" and weight == "bold":
            return ctk.CTkFont("Noto Sans Arabic SemBd", size + 2)
        return ctk.CTkFont(self.font_family, size + (2 if self.language == "ar" else 0), weight)

    def _build(self) -> None:
        compact = self.language == "ar"
        root = ctk.CTkFrame(self, fg_color="transparent")
        root.pack(fill="both", expand=True, padx=22 if compact else 30, pady=14 if compact else 28)
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(2, weight=1)
        anchor = "e" if self.language == "ar" else "w"
        ctk.CTkLabel(root, text=self.t("heading"), font=self.font(23 if compact else 27, "bold"), text_color="#172B4D").grid(row=0, column=0, sticky=anchor)
        ctk.CTkLabel(
            root,
            text=self.t("release", start=ltr(self.manifest["start"][:8]), end=ltr(self.manifest["end"][:8]), count=ltr(len(self.manifest["included"]))),
            font=self.font(12),
            text_color="#64748B",
        ).grid(row=1, column=0, sticky=anchor, pady=(2 if compact else 4, 10 if compact else 20))

        card = ctk.CTkFrame(root, fg_color="#FFFFFF", corner_radius=16, border_width=1, border_color="#E2E8F0")
        card.grid(row=2, column=0, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(3, weight=1)
        ctk.CTkLabel(card, text=self.t("choose"), font=self.font(16, "bold"), text_color="#1E293B").grid(row=0, column=0, sticky=anchor, padx=24, pady=(14 if compact else 24, 2 if compact else 4))
        ctk.CTkLabel(card, text=self.t("choose_help"), font=self.font(11), text_color="#64748B").grid(row=1, column=0, sticky=anchor, padx=24)

        folder = ctk.CTkFrame(card, fg_color="transparent")
        folder.grid(row=2, column=0, sticky="ew", padx=24, pady=(10 if compact else 18, 10 if compact else 16))
        folder.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(folder, textvariable=self.installation_var, height=44, corner_radius=10, border_color="#CBD5E1", fg_color="#F8FAFC", placeholder_text="C:\\path\\to\\application", justify="left").grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(folder, text=self.t("browse"), command=self.choose_folder, width=90, height=44, corner_radius=10, fg_color="#E2E8F0", hover_color="#CBD5E1", text_color="#334155", font=self.font(11)).grid(row=0, column=1, padx=(10, 0))

        self.details = ctk.CTkTabview(card, height=220 if compact else 290, fg_color="#F8FAFC", segmented_button_selected_color="#2563EB")
        self.details._segmented_button.configure(font=self.font(11, "bold"))
        self.details.grid(row=3, column=0, sticky="nsew", padx=24, pady=(0, 10 if compact else 14))
        self.review_tab_name = self.t("review")
        self.commands_tab_name = self.t("commands_tab")
        self.log_tab_name = self.t("log_tab")
        review_tab = self.details.add(self.review_tab_name)
        commands_tab = self.details.add(self.commands_tab_name)
        log_tab = self.details.add(self.log_tab_name)

        self.preview = ctk.CTkTextbox(review_tab, corner_radius=10, fg_color="#F8FAFC", text_color="#334155", font=self.font(11) if self.language == "ar" else ctk.CTkFont("Consolas", 10), wrap="word")
        self.preview.pack(fill="both", expand=True, padx=4, pady=4)
        self.preview.tag_config("rtl", justify="right", rmargin=8)
        self.preview.insert("1.0", self.t("choose_review"), "rtl" if self.language == "ar" else None)
        self.preview.configure(state="disabled")

        command_card = ctk.CTkFrame(commands_tab, fg_color="transparent")
        command_card.pack(fill="both", expand=True)
        ctk.CTkLabel(command_card, text=self.t("commands_heading"), font=self.font(11, "bold"), text_color="#334155").pack(anchor=anchor, padx=14, pady=(10, 2))
        ctk.CTkLabel(command_card, text=self.t("commands_help"), font=self.font(9), text_color="#64748B").pack(anchor=anchor, padx=14, pady=(0, 5))
        command_list = ctk.CTkScrollableFrame(command_card, fg_color="transparent")
        command_list.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.command_vars: dict[tuple[str, int], tk.BooleanVar] = {}
        selectable = 0
        for phase in ("before_commands", "after_commands"):
            for index, command in enumerate(profile_for(self.manifest).get(phase, [])):
                if command.lower() in {"php artisan down", "php artisan up"}:
                    continue
                variable = tk.BooleanVar(value=command_selected_by_default(command, self.manifest))
                self.command_vars[(phase, index)] = variable
                ctk.CTkCheckBox(command_list, text=command, variable=variable, height=24, checkbox_width=18, checkbox_height=18, font=ctk.CTkFont("Consolas", 10)).pack(anchor="w", padx=4, pady=2)
                selectable += 1
        if not selectable:
            ctk.CTkLabel(command_list, text=self.t("no_optional"), text_color="#94A3B8", font=self.font(10)).pack(anchor=anchor, padx=4, pady=4)

        log_card = ctk.CTkFrame(log_tab, fg_color="#111C2F", corner_radius=12)
        log_card.pack(fill="both", expand=True, padx=4, pady=4)
        ctk.CTkLabel(log_card, text=self.t("live_heading"), font=self.font(11, "bold"), text_color="#BFDBFE").pack(anchor=anchor, padx=14, pady=(10, 2))
        self.live_log = ctk.CTkTextbox(log_card, fg_color="transparent", text_color="#CBD5E1", font=ctk.CTkFont("Consolas", 9), wrap="word")
        self.live_log.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.live_log.insert("1.0", self.t("waiting") + "\n")
        self.live_log.configure(state="disabled")

        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", padx=24)
        self.install_button = ctk.CTkButton(actions, text=self.t("install"), command=self.install, height=44, corner_radius=10, fg_color="#2563EB", hover_color="#1D4ED8", font=self.font(12, "bold"))
        self.install_button.pack(side="left")
        ctk.CTkButton(actions, text=self.t("rollback"), command=self.rollback, height=44, corner_radius=10, fg_color="transparent", hover_color="#FEF2F2", border_width=1, border_color="#CBD5E1", text_color="#B91C1C", font=self.font(11)).pack(side="left", padx=10)
        if profile_for(self.manifest).get("laravel"):
            ctk.CTkButton(actions, text=self.t("storage_link"), command=self.create_storage_link, height=44, corner_radius=10, fg_color="transparent", border_width=1, border_color="#CBD5E1", text_color="#334155", font=self.font(10)).pack(side="left")
            ctk.CTkButton(actions, text=self.t("laravel_about"), command=self.laravel_about, height=44, corner_radius=10, fg_color="transparent", border_width=1, border_color="#CBD5E1", text_color="#334155", font=self.font(10)).pack(side="left", padx=(10, 0))
        ctk.CTkLabel(card, textvariable=self.status_var, height=34, corner_radius=9, fg_color="#F8FAFC", text_color="#475569", font=self.font(10)).grid(row=5, column=0, sticky="ew", padx=24, pady=(10 if compact else 18, 14 if compact else 24))

    def choose_folder(self) -> None:
        selected = filedialog.askdirectory(title=self.t("folder_title"), initialdir=self.installation_var.get() or None)
        if selected:
            self.installation_var.set(selected)
            self.show_preview()
            self.check_interrupted()

    def installation(self) -> Path:
        if not self.installation_var.get().strip():
            raise ValueError(self.t("choose_first"))
        return Path(self.installation_var.get())

    def selected_manifest(self) -> dict:
        manifest = dict(self.manifest)
        profile = dict(profile_for(self.manifest))
        for phase in ("before_commands", "after_commands"):
            profile[phase] = [
                command for index, command in enumerate(profile.get(phase, []))
                if command.lower() in {"php artisan down", "php artisan up"}
                or self.command_vars[(phase, index)].get()
            ]
        manifest["profile"] = profile
        return manifest

    def show_preview(self) -> None:
        try:
            installation = self.installation().resolve()
            lines = [deployment_summary(installation, self.manifest, self.language), "", self.t("env_check")]
            missing = set(validate_environment(installation, self.manifest))
            for name in profile_for(self.manifest).get("required_env", []):
                lines.append(f"{'✗' if name in missing else '✓'} {ltr(name) if self.language == 'ar' else name}")
            readiness = deployment_readiness(installation, self.manifest)
            if readiness:
                lines.extend(["", self.t("readiness")])
                lines.extend(f"{'✓' if ok else '✗'} {ARABIC_CHECKS.get(label, label) if self.language == 'ar' else label}" for ok, label in readiness)
            services = service_statuses(self.manifest)
            if services:
                lines.extend(["", self.t("services")])
                lines.extend(f"{self.t('running') if ok else self.t('not_running')}  {ltr(name) if self.language == 'ar' else name}" for ok, name in services)
            self.preview.configure(state="normal")
            self.preview.delete("1.0", "end")
            self.preview.insert("1.0", "\n".join(lines), "rtl" if self.language == "ar" else None)
            self.preview.configure(state="disabled")
        except Exception as error:
            self.status_var.set(str(error))

    def create_storage_link(self) -> None:
        try:
            installation = self.installation().resolve()
            log = DeploymentLog(installation)
            run_command("php artisan storage:link", installation, log)
            log.save()
            self.show_preview()
            messagebox.showinfo(self.t("storage_title"), self.t("storage_success"))
        except Exception as error:
            messagebox.showerror(self.t("storage_failed"), str(error))

    def laravel_about(self) -> None:
        try:
            installation = self.installation().resolve()
            result = subprocess.run(
                ["php", "artisan", "about"], cwd=installation, check=True,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
            self.show_app_info(result.stdout.strip())
        except Exception as error:
            messagebox.showerror(self.t("about_failed"), str(error))

    def show_app_info(self, output: str) -> None:
        modal = ctk.CTkToplevel(self)
        modal.title(self.t("about_title"))
        modal.configure(fg_color="#F3F6FA")
        modal.transient(self)
        modal.grid_columnconfigure(0, weight=1)
        modal.grid_rowconfigure(1, weight=1)

        width = min(900, self.winfo_screenwidth() - 80)
        height = min(700, self.winfo_screenheight() - 80)
        x = max(20, self.winfo_rootx() + (self.winfo_width() - width) // 2)
        y = max(20, self.winfo_rooty() + (self.winfo_height() - height) // 2)
        modal.geometry(f"{width}x{height}+{x}+{y}")
        modal.minsize(680, 500)

        anchor = "e" if self.language == "ar" else "w"
        header = ctk.CTkFrame(modal, fg_color="#FFFFFF", corner_radius=0, height=90)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1 if self.language == "ar" else 0, weight=1)
        icon_column = 0 if self.language == "ar" else 1
        text_column = 1 if self.language == "ar" else 0
        text = ctk.CTkFrame(header, fg_color="transparent")
        text.grid(row=0, column=text_column, sticky="ew", padx=24, pady=18)
        ctk.CTkLabel(text, text=self.t("about_heading"), font=self.font(18, "bold"), text_color="#172B4D").pack(anchor=anchor)
        ctk.CTkLabel(text, text=self.t("about_help"), font=self.font(10), text_color="#64748B").pack(anchor=anchor, pady=(3, 0))
        ctk.CTkLabel(header, text="i", width=42, height=42, corner_radius=21, fg_color="#2563EB", text_color="#FFFFFF", font=ctk.CTkFont("Segoe UI", 20, "bold")).grid(row=0, column=icon_column, padx=24)

        body = ctk.CTkFrame(modal, fg_color="#FFFFFF", corner_radius=14, border_width=1, border_color="#E2E8F0")
        body.grid(row=1, column=0, sticky="nsew", padx=24, pady=18)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)
        diagnostics = ctk.CTkTextbox(body, fg_color="#0F172A", text_color="#E2E8F0", font=ctk.CTkFont("Consolas", 11), wrap="word", corner_radius=10)
        diagnostics.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        diagnostics.insert("1.0", "\n".join(ltr(line) for line in output.splitlines()))
        diagnostics.configure(state="disabled")

        footer = ctk.CTkFrame(modal, fg_color="transparent")
        footer.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 20))
        copied = ctk.CTkLabel(footer, text="", font=self.font(10), text_color="#16A34A")
        copied.pack(side="left")

        def copy_output() -> None:
            self.clipboard_clear()
            self.clipboard_append(output)
            copied.configure(text=self.t("copied"))

        ctk.CTkButton(footer, text=self.t("close"), command=modal.destroy, width=110, height=40, font=self.font(11, "bold")).pack(side="right")
        ctk.CTkButton(footer, text=self.t("copy"), command=copy_output, width=110, height=40, fg_color="transparent", border_width=1, border_color="#CBD5E1", text_color="#334155", font=self.font(11)).pack(side="right", padx=10)
        modal.bind("<Escape>", lambda _event: modal.destroy())
        modal.protocol("WM_DELETE_WINDOW", modal.destroy)
        modal.after(50, modal.grab_set)
        modal.focus_force()
        return modal

    def _reset_live_log(self) -> None:
        self.live_log.configure(state="normal")
        self.live_log.delete("1.0", "end")
        self.live_log.configure(state="disabled")

    def _queue_live_log(self, line: str) -> None:
        self.after(0, self._append_live_log, line)

    def _append_live_log(self, line: str) -> None:
        self.live_log.configure(state="normal")
        self.live_log.insert("end", line + "\n")
        self.live_log.see("end")
        self.live_log.configure(state="disabled")

    def check_interrupted(self) -> bool:
        """Offer to undo an update that never finished. True when it is safe to go on."""
        try:
            installation = self.installation()
        except ValueError:
            return True
        marker = interrupted_update(installation) if installation.is_dir() else None
        if marker is None:
            return True
        shown = ltr if self.language == "ar" else str
        question = self.t("interrupted_question", name=shown(marker.get("package_id", "?")),
                          started=shown(str(marker.get("started_at", "?"))[:16].replace("T", " ")))
        if not messagebox.askyesno(self.t("interrupted_title"), question, icon="warning"):
            return False
        try:
            self.status_var.set(self.t("validating"))
            self.update_idletasks()
            recover_interrupted(installation, DeploymentLog(installation, self._queue_live_log))
        except Exception as error:
            self.status_var.set(self.t("recover_failed"))
            messagebox.showerror(self.t("recover_failed"), str(error))
            return False
        self.status_var.set(self.t("ready"))
        self.show_preview()
        messagebox.showinfo(self.t("interrupted_title"), self.t("recovered"))
        return True

    def install(self) -> None:
        try:
            installation = self.installation()
            if not self.check_interrupted():
                return
            self.show_preview()
            manifest = self.selected_manifest()
            force = False
            kind, message = base_check(installation, manifest)
            if kind == "installed":
                messagebox.showinfo(self.t("review_title"), message)
                return
            if kind == "mismatch":
                if not messagebox.askyesno(self.t("review_title"), message + self.t("install_anyway"), icon="warning", default="no"):
                    return
                force = True
            commands = profile_for(manifest).get("before_commands", []) + profile_for(manifest).get("after_commands", [])
            summary = deployment_summary(installation, manifest, self.language)
            command_summary = "\n".join(f"• {ltr(command) if self.language == 'ar' else command}" for command in commands) or self.t("no_commands")
            if not messagebox.askyesno(self.t("review_title"), f"{summary}\n\n{self.t('commands')}:\n{command_summary}\n\n{self.t('continue')}"):
                return
            self.status_var.set(self.t("validating"))
            self.install_button.configure(state="disabled", text=self.t("deploying"))
            self._reset_live_log()
            self.details.set(self.log_tab_name)
            threading.Thread(target=self._install_worker, args=(installation, manifest, force), daemon=True).start()
        except Exception as error:
            self._install_failed(str(error))

    def _install_worker(self, installation: Path, manifest: dict, force: bool = False) -> None:
        try:
            backup, log = deploy_update(installation, self.payload, manifest, self._queue_live_log, force)
            self.after(0, self._install_succeeded, backup, log)
        except Exception as error:
            self.after(0, self._install_failed, str(error))

    def _install_succeeded(self, _backup: Path, log: Path) -> None:
        display_log = ltr(log) if self.language == "ar" else log
        self.status_var.set(self.t("success_status", log=display_log))
        self.install_button.configure(state="normal", text=self.t("install"))
        self.show_preview()
        messagebox.showinfo(self.t("success_title"), self.t("success", log=display_log))

    def _install_failed(self, error: str) -> None:
        self._append_live_log(f"FAILED: {error}")
        self.status_var.set(self.t("failed_status"))
        self.install_button.configure(state="normal", text=self.t("install"))
        messagebox.showerror(self.t("failed_title"), error)

    def rollback(self) -> None:
        try:
            installation = self.installation()
            backup = latest_backup(installation)
            backup_name = ltr(backup.name) if self.language == "ar" else backup.name
            if not messagebox.askyesno(self.t("rollback_title"), self.t("rollback_question", name=backup_name)):
                return
            rollback_from(installation, backup)
            shutil.rmtree(backup)
            database = latest_database_backup(installation, backup.name)
            if database and messagebox.askyesno(self.t("rollback_title"), self.t("restore_db_question", name=ltr(database.name) if self.language == "ar" else database.name)):
                log = DeploymentLog(installation)
                restore_database(installation, database, log)
                log.save()
            self.status_var.set(self.t("rollback_done"))
            messagebox.showinfo(self.t("rollback_done_title"), self.t("rollback_success"))
        except Exception as error:
            self.status_var.set(self.t("rollback_failed"))
            messagebox.showerror(self.t("rollback_failed"), str(error))


def main(argv: list[str]) -> None:
    executable = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    found = locate_package(argv, executable.parent)
    if getattr(sys, "frozen", False):
        try:
            register_file_association(install_updater_copy(executable))
        except OSError:
            pass
    if found == "embedded":
        manifest = load_manifest()
        try:
            check_runtime(manifest)
        except ValueError as error:
            messagebox.showerror("Update", str(error))
            return
        UpdaterApp(manifest).mainloop()
        return
    if found is None:
        chooser = tk.Tk()
        chooser.withdraw()
        selected = filedialog.askopenfilename(
            parent=chooser, title="Choose the update file / اختر ملف التحديث",
            filetypes=[("Update", f"*{PACKAGE_EXTENSION}"), ("All files", "*.*")],
        )
        chooser.destroy()
        if not selected:
            return
        found = Path(selected)
    try:
        manifest, payload = load_package_file(Path(found))
    except ValueError as error:
        messagebox.showerror("Update", str(error))
        return
    try:
        UpdaterApp(manifest, payload).mainloop()
    finally:
        shutil.rmtree(payload.parent, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv)
