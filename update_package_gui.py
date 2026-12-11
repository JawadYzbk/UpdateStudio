from __future__ import annotations

import os
import json
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk

from updater_runtime import PACKAGE_EXTENSION, PACKAGE_FORMAT, RUNTIME_VERSION, file_sha256, load_package_file
from project_preferences import (
    PROTECTED_DEFAULTS, PROTECTED_MODES, PreferencesStore, ProjectSettings,
    add_client, client_runtime, find_client, last_release, release_entry, remove_client, rename_client, set_release_status,
)


CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
VERSION_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
INSTALLER_LANGUAGES = {"English": "en", "العربية": "ar"}

COMPLETE_PACKAGE_EXCLUDES = {".env", "config/local.php", "database/database.sqlite"}
COMPLETE_PACKAGE_EXCLUDED_DIRECTORIES = ("storage/", "public/storage/", "public/uploads/")

PROTECTED_MODE_LABELS = {
    "preserve_if_exists": "Keep the installed copy",
    "never_overwrite": "Never overwrite",
    "never_delete": "Never delete",
}

# `php artisan optimize` (Laravel 11+) caches config, events, routes and views, and also
# runs every package's registered optimize step, e.g. `filament:optimize` and
# `icons:cache`. `optimize:clear` removes those package caches too, so rebuilding them
# with config/route/view:cache alone left Blade Icons scanning its SVG sets on every
# request (about 0.8 s per page in SandokTa3adod).
DEPLOYMENT_PRESETS = {
    "Laravel": {
        "laravel": True,
        "before_commands": ["php artisan down"],
        "after_commands": [
            "composer install --no-dev --optimize-autoloader",
            "npm ci",
            "npm run build",
            "php artisan migrate --force",
            "php artisan optimize:clear",
            "php artisan optimize",
            "php artisan up",
        ],
    },
    "Laravel + Reverb": {
        "laravel": True,
        "before_commands": ["php artisan down"],
        "after_commands": [
            "composer install --no-dev --optimize-autoloader",
            "npm ci",
            "npm run build",
            "php artisan migrate --force",
            "php artisan optimize:clear",
            "php artisan optimize",
            "php artisan up",
        ],
        "required_services": [{"name": "Reverb", "host": "127.0.0.1", "port": 8080}],
    },
    "Node.js": {"before_commands": [], "after_commands": ["npm ci"]},
    "PHP Generic": {"before_commands": [], "after_commands": ["composer install --no-dev --optimize-autoloader"]},
    "Static Web App": {"before_commands": [], "after_commands": []},
    "Custom": {"before_commands": [], "after_commands": []},
}


@dataclass(frozen=True)
class Commit:
    sha: str
    date: str
    subject: str
    tags: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        tags = f"[{', '.join(self.tags)}]  " if self.tags else ""
        return f"{self.sha[:8]}  {self.date}  {tags}{self.subject}"


def validate_version(value: str) -> str:
    value = value.strip()
    if not VERSION_PATTERN.fullmatch(value):
        raise ValueError("Version must use SemVer, for example 2.7.0 or 2.7.0-beta.1.")
    return value


def validate_env_variable(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError("Version variable must be a valid environment name, for example APP_VERSION.")
    return value


def validate_destination(value: str) -> str:
    value = value.strip()
    if value and not os.path.isabs(value):
        raise ValueError("Default destination must be an absolute path, for example C:\\inetpub\\wwwroot\\app.")
    return value


def git(repo: Path, *args: str, text: bool = True) -> str | bytes:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=text,
        encoding="utf-8" if text else None,
        errors="replace" if text else None,
        creationflags=CREATE_NO_WINDOW,
    )
    return result.stdout


def find_repo(path: Path) -> Path:
    return Path(str(git(path, "rev-parse", "--show-toplevel")).strip())


def default_repo() -> Path:
    candidates = [Path.cwd()]
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent)
    candidates.append(Path(__file__).resolve().parent)
    for candidate in candidates:
        try:
            return find_repo(candidate)
        except (OSError, subprocess.SubprocessError):
            continue
    return Path.cwd()


def load_commits(repo: Path, limit: int = 500) -> list[Commit]:
    output = str(git(repo, "log", f"-n{limit}", "--date=short", "--decorate-refs=refs/tags", "--pretty=format:%H%x1f%ad%x1f%D%x1f%s"))
    commits = []
    for line in output.splitlines():
        if not line:
            continue
        sha, date, refs, subject = line.split("\x1f", 3)
        tags = tuple(ref.strip().removeprefix("tag: ") for ref in refs.split(",") if ref.strip().startswith("tag: "))
        commits.append(Commit(sha, date, subject, tags))
    return commits


def remote_url(repo: Path) -> str:
    try:
        return str(git(repo, "remote", "get-url", "origin")).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def installed_deployment(destination: str | Path) -> dict | None:
    """The record the updater wrote at the last install (``.update_studio/deployment.json``)."""
    if not str(destination).strip():
        return None
    try:
        data = json.loads((Path(destination) / ".update_studio" / "deployment.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def resolve_commit(repo: Path, ref: str) -> str:
    """Full SHA of ``ref`` when it names a commit in the repository, otherwise ""."""
    if not ref:
        return ""
    try:
        return str(git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def commit_after(repo: Path, base: str, end: str) -> str:
    """First commit after ``base`` on the way to ``end``: the inclusive start of the next package.

    Returns "" when ``base`` is unknown, is not an ancestor of ``end``, or already is ``end``.
    """
    base = resolve_commit(repo, base)
    if not base:
        return ""
    try:
        output = str(git(repo, "rev-list", "--reverse", "--ancestry-path", "--first-parent", f"{base}..{end}"))
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = output.split()
    return lines[0] if lines else ""


def previous_release_tag(repo: Path, end: str) -> str:
    """The newest ``vX.Y.Z`` tag strictly before ``end`` (so a release package starts after it)."""
    try:
        return str(git(repo, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", f"{end}^")).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def commits_in_range(repo: Path, start: str, end: str) -> list[Commit]:
    """Every commit the inclusive range ``start..end`` packages, newest first."""
    parents = str(git(repo, "rev-list", "--parents", "-n1", start)).split()[1:]
    output = str(git(repo, "log", "--date=short", "--pretty=format:%H%x1f%ad%x1f%s", end, *(f"^{parent}" for parent in parents)))
    return [Commit(*line.split("\x1f", 2)) for line in output.splitlines() if line]


def is_ancestor(repo: Path, start: str, end: str) -> bool:
    return subprocess.run(
        ["git", "merge-base", "--is-ancestor", start, end],
        cwd=repo,
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    ).returncode == 0


def parse_lines(value: str) -> list[str]:
    """One item per line; commas and semicolons also separate, for pasted lists."""
    return [item.strip() for item in re.split(r"[\n;]", value) if item.strip()]


OFFLINE_COMMAND_PREFIXES = ("composer ", "npm ", "npx ", "yarn ", "pnpm ")


def offline_commands(commands: list[str]) -> list[str]:
    """Commands an offline client can run: no package managers (they need the internet)."""
    return [command for command in commands if not command.strip().lower().startswith(OFFLINE_COMMAND_PREFIXES)]


def build_profile(settings: ProjectSettings, repo_name: str, client: dict | None = None) -> dict:
    """The deployment profile embedded in the updater, from a project's (and client's) settings."""
    if settings.profile not in DEPLOYMENT_PRESETS:
        raise ValueError(f"Unknown recipe: {settings.profile}")
    preset = DEPLOYMENT_PRESETS[settings.profile]
    profile = {key: value for key, value in preset.items() if key not in {"before_commands", "after_commands", "required_services"}}
    for rule in settings.protected_paths:
        if rule.get("mode") not in PROTECTED_MODES or not str(rule.get("path", "")).strip():
            raise ValueError(f"Invalid protected path rule: {rule}")
    for service in settings.required_services:
        if not str(service.get("name", "")).strip() or not str(service.get("host", "")).strip():
            raise ValueError("Every required service needs a name and a host.")
        if not 0 < int(service.get("port", 0)) < 65536:
            raise ValueError(f"Port of {service.get('name')} must be between 1 and 65535.")
    if not 100 <= int(settings.health_status) <= 599:
        raise ValueError("Expected health status must be an HTTP status code, for example 200.")
    profile.update({
        "name": settings.profile,
        "application": settings.application.strip() or repo_name,
        "before_commands": list(preset.get("before_commands", [])) + list(settings.before_commands),
        "after_commands": list(preset.get("after_commands", [])) + list(settings.after_commands),
        "required_env": list(settings.required_env),
        "health_url": settings.health_url.strip(),
        "health_status": int(settings.health_status),
        "protected_paths": [{"path": rule["path"].strip(), "mode": rule["mode"]} for rule in settings.protected_paths],
        "required_services": list(preset.get("required_services", [])) + [
            {"name": service["name"].strip(), "host": service["host"].strip(), "port": int(service["port"])}
            for service in settings.required_services
        ],
        "version_variable": validate_env_variable(settings.version_variable),
        "default_destination": validate_destination(settings.destination),
        "language": settings.language if settings.language in INSTALLER_LANGUAGES.values() else "en",
    })
    if client:
        if client.get("language") in INSTALLER_LANGUAGES.values():
            profile["language"] = client["language"]
        if client.get("destination", "").strip():
            profile["default_destination"] = validate_destination(client["destination"])
        if client.get("offline"):
            profile["offline"] = True
            profile["before_commands"] = offline_commands(profile["before_commands"])
            profile["after_commands"] = offline_commands(profile["after_commands"])
    return profile


RELEASE_TAG_PATTERN = re.compile(r"^v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$")


def _semver_key(version: str) -> tuple:
    core, _, pre = version.partition("-")
    # A pre-release sorts before its release: 1.7.0-beta < 1.7.0.
    return (*map(int, core.split(".")), pre == "", pre)


def detect_version(repo: Path, commit: str) -> tuple[str, str]:
    """Return (version, source) for a commit from the repository's own versioning.

    1. A release tag on the commit itself (v1.7.0)            -> "1.7.0"
    2. Commits after the last release tag (3 after v1.7.0)    -> "1.7.0+3.g54c4ddf" (not a release)
    3. "version" in package.json / composer.json at the commit
    Returns ("", "") when the repository has no version, so it must be typed by hand.
    """
    tags = str(git(repo, "tag", "--points-at", commit)).split()
    releases = [match.group(1) for match in map(RELEASE_TAG_PATTERN.match, tags) if match]
    if releases:
        version = max(releases, key=_semver_key)
        return version, f"release tag v{version}"

    try:
        described = str(git(repo, "describe", "--tags", "--long", "--match", "v[0-9]*", commit)).strip()
    except subprocess.CalledProcessError:
        described = ""
    match = re.fullmatch(r"v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)-(\d+)-g([0-9a-f]+)", described)
    if match:
        base, count, sha = match.groups()
        return f"{base}+{count}.g{sha[:7]}", f"{count} commit(s) after v{base}, not a release"

    for manifest in ("package.json", "composer.json"):
        try:
            data = json.loads(str(git(repo, "show", f"{commit}:{manifest}")))
        except (subprocess.CalledProcessError, ValueError):
            continue
        version = str(data.get("version", "")).strip() if isinstance(data, dict) else ""
        if version and VERSION_PATTERN.fullmatch(version):
            return version, manifest
    return "", ""


def inclusive_base(repo: Path, start: str) -> str:
    parents = str(git(repo, "rev-list", "--parents", "-n1", start)).strip().split()
    if len(parents) > 1:
        return parents[1]
    result = subprocess.run(
        ["git", "hash-object", "-t", "tree", "--stdin"],
        cwd=repo,
        input=b"",
        check=True,
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )
    return result.stdout.decode().strip()


def changed_paths(repo: Path, start: str, end: str) -> tuple[list[str], list[str]]:
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", start, end],
        cwd=repo,
        check=True,
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )
    raw = bytes(git(repo, "diff", "--name-status", "-z", inclusive_base(repo, start), end, text=False))
    tokens = raw.decode("utf-8", errors="surrogateescape").rstrip("\0").split("\0") if raw else []
    included: list[str] = []
    deleted: list[str] = []
    index = 0
    while index < len(tokens):
        status = tokens[index]
        index += 1
        old_path = tokens[index]
        index += 1
        if status[0] in "RC":
            new_path = tokens[index]
            index += 1
            included.append(new_path)
            if status[0] == "R":
                deleted.append(old_path)
        elif status[0] == "D":
            deleted.append(old_path)
        else:
            included.append(old_path)
    return sorted(set(included)), sorted(set(deleted))


def change_details(repo: Path, start: str, end: str) -> dict:
    raw = str(git(repo, "diff", "--name-status", inclusive_base(repo, start), end))
    statuses = [line.split("\t", 1)[0] for line in raw.splitlines() if line]
    return {
        "added": sum(status.startswith("A") for status in statuses),
        "modified": sum(status.startswith(("M", "R", "C")) for status in statuses),
        "deleted": sum(status.startswith("D") for status in statuses),
    }


def deployment_analysis(included: list[str], exclude_build: bool) -> tuple[list[str], list[str], list[str]]:
    migrations = [path for path in included if path.startswith("database/migrations/") and path.endswith(".php")]
    dependencies = [path for path in included if Path(path).name in {"composer.json", "composer.lock", "package.json", "package-lock.json"}]
    warnings = []
    if "composer.lock" in dependencies:
        warnings.append("composer.lock changed: run composer install")
    if "package-lock.json" in dependencies:
        warnings.append("package-lock.json changed: run npm ci")
    if exclude_build and any(Path(path).name in {"package.json", "package-lock.json"} for path in included):
        warnings.append("Frontend dependencies changed but public/build is excluded; assets may be outdated")
    return migrations, dependencies, warnings


def added_migrations(repo: Path, start: str, end: str) -> list[str]:
    output = str(git(repo, "diff", "--diff-filter=A", "--name-only", inclusive_base(repo, start), end))
    return sorted(path for path in output.splitlines() if path.startswith("database/migrations/") and path.endswith(".php"))


def complete_package_excluded(relative: str) -> bool:
    relative = relative.replace("\\", "/").removeprefix("./")
    local_env = relative.startswith(".env.") and relative != ".env.example"
    return local_env or relative in COMPLETE_PACKAGE_EXCLUDES or relative.startswith(COMPLETE_PACKAGE_EXCLUDED_DIRECTORIES)


def dependency_files(repo: Path) -> list[tuple[Path, str]]:
    return [
        (path, path.relative_to(repo).as_posix())
        for directory in (repo / "vendor", repo / "node_modules")
        if directory.is_dir()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    ]


def composer_packages(data) -> dict[str, dict]:
    """name -> package from a composer.lock ("packages") or vendor/composer/installed.json."""
    if isinstance(data, dict):
        data = data.get("packages", [])
    return {package["name"]: package for package in data or [] if isinstance(package, dict) and package.get("name")}


def package_identity(package: dict | None) -> tuple[str, str]:
    package = package or {}
    reference = (package.get("dist") or {}).get("reference") or (package.get("source") or {}).get("reference") or ""
    return str(package.get("version", "")), str(reference)


def lock_packages(repo: Path, commit: str) -> dict[str, dict]:
    """Runtime (non-dev) packages locked at ``commit``; {} when it has no composer.lock."""
    try:
        return composer_packages(json.loads(str(git(repo, "show", f"{commit}:composer.lock"))))
    except (subprocess.CalledProcessError, ValueError):
        return {}


def composer_changes(repo: Path, start: str, end: str) -> tuple[list[str], list[str], bool]:
    """(changed or new packages, removed packages, whether composer.json/lock changed) in a range."""
    included, deleted = changed_paths(repo, start, end)
    if not {"composer.json", "composer.lock"} & set(included + deleted):
        return [], [], False
    old, new = lock_packages(repo, inclusive_base(repo, start)), lock_packages(repo, end)
    changed = sorted(name for name, package in new.items() if package_identity(package) != package_identity(old.get(name)))
    return changed, sorted(set(old) - set(new)), True


def build_vendor_delta(repo: Path, end: str, changed: list[str], removed: list[str], staging: Path, progress=None) -> dict:
    """The vendor files an offline client needs for ``end``, built cleanly with Composer here.

    ``composer install --no-dev --optimize-autoloader`` runs on a copy of the end commit, so the
    autoloader and ``installed.json`` match the shipped code. Only the changed packages, plus
    ``vendor/composer`` and ``vendor/autoload.php``, are shipped; the updater replaces each of
    those folders as a unit and checks that every other package is already installed.
    """
    progress = progress or (lambda _message: None)
    composer = shutil.which("composer")
    if not composer:
        raise FileNotFoundError("Composer is needed on this computer to prepare vendor for offline clients.")
    app = staging / "app"
    app.mkdir(parents=True)
    archive_path = staging / "source.zip"
    archive_path.write_bytes(bytes(git(repo, "archive", "--format=zip", end, text=False)))
    with zipfile.ZipFile(archive_path) as archive:
        archive.extractall(app)
    progress("Installing Composer packages for the offline client (no dev packages)")
    process = subprocess.Popen(
        [composer, "install", "--no-dev", "--optimize-autoloader", "--no-scripts", "--no-interaction", "--no-progress"],
        cwd=app, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    assert process.stdout is not None
    with process.stdout:
        for line in process.stdout:
            if line.strip():
                progress(line.rstrip())
    if process.wait():
        raise RuntimeError("composer install failed while preparing vendor; see the log.")
    installed = composer_packages(json.loads((app / "vendor" / "composer" / "installed.json").read_text(encoding="utf-8")))
    folders = {}
    for name, package in installed.items():
        if package.get("install-path"):
            folders[name] = posixpath.normpath(f"vendor/composer/{package['install-path']}")
    replace = sorted({folders[name] for name in changed if folders.get(name, "").startswith("vendor/")})
    remove = sorted({f"vendor/{name}" for name in removed} - set(replace) - set(folders.values()))
    files = []
    for folder in [*replace, "vendor/composer"]:
        for path in sorted((app / folder).rglob("*")):
            if path.is_file():
                files.append((path, path.relative_to(app).as_posix()))
    files.append((app / "vendor" / "autoload.php", "vendor/autoload.php"))
    return {
        "files": files,
        "replace": [*replace, "vendor/composer"],
        "remove": remove,
        "packages": {name: installed[name].get("version", "") for name in changed if name in installed},
    }


def replacement_directories_for(included: list[str], complete_app: bool, vendor: dict | None) -> list[str]:
    """Folders the updater replaces as a unit: the build, and vendor as a whole or per package."""
    directories = ["public/build"] if any(path.startswith("public/build/") for path in included) else []
    if complete_app:
        directories += [folder for folder in ("vendor", "node_modules") if any(path.startswith(f"{folder}/") for path in included)]
    elif vendor:
        directories += vendor["replace"] + vendor["remove"]
    return directories


def create_package(
    repo: Path,
    output_dir: Path,
    start: str,
    end: str,
    exclude_build: bool,
    extract: bool,
    complete_app: bool = False,
    vendor: dict | None = None,
) -> tuple[Path, Path | None, Path | None, int]:
    included, deleted = changed_paths(repo, start, end)
    git_included = [path for path in included if not path.startswith("public/build/")]
    deleted = [path for path in deleted if not path.startswith("public/build/") and not complete_package_excluded(path)]
    build_files: list[Path] = []
    if not exclude_build:
        build_dir = repo / "public" / "build"
        if not build_dir.is_dir():
            raise FileNotFoundError("public/build does not exist. Run the frontend build first (offline clients always get it), or turn off 'Include public/build'.")
        build_files = sorted(path for path in build_dir.rglob("*") if path.is_file())
        if not build_files:
            raise FileNotFoundError("public/build is empty. Run the frontend build first (offline clients always get it), or turn off 'Include public/build'.")
    build_paths = [path.relative_to(repo).as_posix() for path in build_files]
    dependencies = dependency_files(repo) if complete_app else list((vendor or {}).get("files", []))
    dependency_paths = [relative for _, relative in dependencies]
    included = sorted(set(git_included + build_paths + dependency_paths))
    if not included and not deleted:
        raise ValueError("No changed files exist in the selected range.")

    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"update-{start[:8]}-{end[:8]}-{stamp}"
    zip_path = output_dir / f"{name}.zip"
    folder_path = output_dir / name if extract else None
    deleted_path = output_dir / f"{name}.deleted.txt" if deleted else None

    if complete_app:
        tree_output = str(git(repo, "ls-tree", "-r", "--name-only", end))
        local_dependency_roots = tuple(f"{directory.name}/" for directory in (repo / "vendor", repo / "node_modules") if directory.is_dir())
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for filename in tree_output.splitlines():
                if complete_package_excluded(filename) or filename.startswith(("public/build/", *local_dependency_roots)):
                    continue
                data = bytes(git(repo, "show", f"{end}:{filename}", text=False))
                archive.writestr(filename, data)
        git_included = []
    elif git_included:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in git_included:
                data = bytes(git(repo, "show", f"{end}:{path}", text=False))
                archive.writestr(path, data)
    else:
        with zipfile.ZipFile(zip_path, "w"):
            pass
    if build_files or dependencies:
        with zipfile.ZipFile(zip_path, "a", compression=zipfile.ZIP_DEFLATED) as archive:
            for file, relative in zip(build_files, build_paths):
                archive.write(file, relative)
            for file, relative in dependencies:
                archive.write(file, relative)

    if complete_app:
        with zipfile.ZipFile(zip_path) as archive:
            included = sorted(name for name in archive.namelist() if not name.endswith("/"))

    if folder_path:
        folder_path.mkdir()
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(folder_path)

    if deleted_path:
        deleted_path.write_text("\n".join(deleted) + "\n", encoding="utf-8")

    with zipfile.ZipFile(zip_path) as archive:
        archived = sorted(name for name in archive.namelist() if not name.endswith("/"))
    if archived != included:
        raise RuntimeError("Package verification failed: archived paths differ from the selected files.")

    return zip_path, folder_path, deleted_path, len(included)


def package_manifest(
    zip_path: Path,
    deleted_path: Path | None,
    start: str,
    end: str,
    profile: dict | None = None,
    version: str = "",
    changes: dict | None = None,
    migrations: list[str] | None = None,
    dependencies: list[str] | None = None,
    warnings: list[str] | None = None,
    replace_directories: list[str] | None = None,
    vendor_delta: dict | None = None,
    base: str = "",
) -> dict:
    """The update manifest the updater reads, for a verified package archive.

    ``base`` is the commit the client must have for this package to apply (the parent of
    ``start``); the updater refuses the package on another version. "" skips that check.
    """
    with zipfile.ZipFile(zip_path) as archive:
        included = sorted(name for name in archive.namelist() if not name.endswith("/"))
    manifest = {
        "package_id": zip_path.stem,
        "format": PACKAGE_FORMAT,
        "runtime_version": RUNTIME_VERSION,
        "title": "Application Update",
        "start": start,
        "end": end,
        "base": base,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "included": included,
        "deleted": deleted_path.read_text(encoding="utf-8").splitlines() if deleted_path else [],
        "version": version,
        "profile": profile or {},
        "changes": changes or {},
        "migrations": migrations or [],
        "dependencies": dependencies or [],
        "warnings": warnings or [],
        "replace_directories": replace_directories if replace_directories is not None else [
            directory for directory in ("public/build", "vendor", "node_modules") if any(path.startswith(f"{directory}/") for path in included)
        ],
    }
    if vendor_delta:
        manifest["vendor_delta"] = {key: vendor_delta[key] for key in ("replace", "remove", "packages")}
    return manifest


def write_package_file(output_dir: Path, zip_path: Path, manifest: dict) -> Path:
    """A small ``.usupdate`` file (manifest + payload) opened by an updater the client already has."""
    manifest = dict(manifest, payload_sha256=file_sha256(zip_path))
    target = output_dir / f"{zip_path.stem}{PACKAGE_EXTENSION}"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("update_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.write(zip_path, "payload.zip")
    with tempfile.TemporaryDirectory(prefix="usupdate-check-") as check:
        load_package_file(target, Path(check))  # verify it opens
    return target


def _updater_sources() -> tuple[Path, list[Path]]:
    resource_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    fonts = [resource_root / "assets" / "fonts" / name for name in ("NotoSansArabic.ttf", "NotoSansArabic-SemiBold.ttf", "NotoSansArabic-OFL.txt")]
    return resource_root / "updater_runtime.py", fonts


def _pyinstaller() -> str:
    python = shutil.which("python") if getattr(sys, "frozen", False) else sys.executable
    if not python or subprocess.run([python, "-c", "import PyInstaller"], capture_output=True, creationflags=CREATE_NO_WINDOW).returncode:
        raise FileNotFoundError("Run 'python -m pip install pyinstaller' before creating an updater EXE.")
    return python


def _run_pyinstaller(python: str, name: str, distpath: Path, workdir: Path, datas: list[Path], source: Path, progress) -> None:
    process = subprocess.Popen(
        [python, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed", "--name", name,
         "--distpath", str(distpath), "--workpath", str(workdir / "work"), "--specpath", str(workdir / "spec"),
         *[argument for data in datas for argument in ("--add-data", f"{data}{os.pathsep}.")], str(source)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    assert process.stdout is not None
    with process.stdout:
        for line in process.stdout:
            if line.strip():
                progress(line.rstrip())
    if process.wait():
        raise subprocess.CalledProcessError(process.returncode, process.args)


def package_outputs(small: bool, create_exe: bool, client_runtime: int) -> tuple[bool, bool]:
    """(write a .usupdate file, build a self-contained EXE): always one file to send.

    A client that has the current updater (from a package marked installed) gets the small file.
    One that does not gets a self-contained EXE, which also installs the updater on its machine.
    """
    write_update = small and client_runtime >= RUNTIME_VERSION
    return write_update, create_exe or (small and not write_update)


def build_release(repo: Path, start: str, end: str, options: tuple, log) -> tuple[list[str], dict]:
    """Build one package for one client and return (result lines, release record).

    Runs in a worker thread: it only uses its arguments, never the window or the saved settings.
    """
    exclude_build, complete_app, extract, create_exe, output_dir, profile, version, offline, small, has_runtime, client_name = options
    log(f"Analyzing commits {start[:8]} → {end[:8]}")
    vendor = None
    with tempfile.TemporaryDirectory(prefix="update-vendor-") as staging:
        if offline and not complete_app:
            changed, removed, touched = composer_changes(repo, start, end)
            if touched:
                log(f"Offline client: composer files changed ({len(changed)} package(s) changed, {len(removed)} removed)")
                vendor = build_vendor_delta(repo, end, changed, removed, Path(staging), log)
                log(f"Vendor for the offline client: {len(vendor['files'])} file(s) in {len(vendor['replace'])} folder(s)")
        log("Creating and verifying package archive")
        zip_path, folder_path, deleted_path, count = create_package(repo, Path(output_dir), start, end, exclude_build, extract, complete_app, vendor)
    log(f"Verified package archive ({count} files)")
    with zipfile.ZipFile(zip_path) as archive:
        archived = [name for name in archive.namelist() if not name.endswith("/")]
    replace_directories = replacement_directories_for(archived, complete_app, vendor)
    included, _ = changed_paths(repo, start, end)
    _, dependencies, warnings = deployment_analysis(included, exclude_build)
    if vendor:
        warnings = [warning for warning in warnings if not warning.startswith("composer.lock changed")]
        warnings.append(f"Offline: {len(vendor['packages'])} changed vendor package(s) are shipped; Composer is not needed on the client")
    migrations = added_migrations(repo, start, end)
    changes = change_details(repo, start, end)
    log(f"Detected {len(migrations)} new migrations and {len(dependencies)} dependency manifests")
    lines = [f"ZIP: {zip_path}", f"Files: {count}"]
    artifacts = [str(path) for path in (zip_path, folder_path, deleted_path) if path]
    if folder_path:
        lines.append(f"Folder: {folder_path}")
    if deleted_path:
        lines.append(f"Delete manifest: {deleted_path}")
    # What the client must have installed for this package to fit; a complete app fits any.
    base = "" if complete_app else resolve_commit(repo, f"{start}^")
    write_update, build_exe = package_outputs(small, create_exe, has_runtime)
    output = str(zip_path)
    if write_update:
        manifest = package_manifest(zip_path, deleted_path, start, end, profile, version, changes, migrations,
                                    dependencies, warnings, replace_directories, vendor, base)
        package_file = write_package_file(Path(output_dir), zip_path, manifest)
        artifacts.append(str(package_file))
        output = str(package_file)
        log(f"Update file created ({package_file.stat().st_size / 1e6:.1f} MB)")
        lines.append(f"Update file: {package_file} ({package_file.stat().st_size / 1e6:.1f} MB)")
        lines.append(f"{client_name} has updater v{RUNTIME_VERSION}: send only this file; double-clicking it installs the update.")
    elif build_exe and small:
        log(f"{client_name} has no updater v{RUNTIME_VERSION} yet: one self-contained EXE this time")
        lines.append(f"First update for {client_name} with updater v{RUNTIME_VERSION}: send this one EXE. It also installs the updater, "
                     "so once you mark it Installed, the next updates are small .usupdate files.")
    if build_exe:
        exe = build_updater_exe(
            Path(output_dir), zip_path, deleted_path, start, end,
            profile, version, changes, migrations, dependencies, warnings,
            log, replace_directories, vendor, base,
        )
        log("Updater EXE created")
        lines.append(f"Auto-updater: {exe}")
        artifacts.append(str(exe))
        output = output if write_update else str(exe)
    notes_path = Path(output_dir) / f"{Path(zip_path).stem}-release-notes.txt"
    notes_path.write_text(release_notes(repo, start, end, profile, version, migrations), encoding="utf-8-sig")
    artifacts.append(str(notes_path))
    lines.append(f"Release notes for the client: {notes_path}")
    if migrations:
        lines.append(f"Migrations: {len(migrations)}")
    lines.extend(f"Warning: {warning}" for warning in warnings)
    release = release_entry(start, end, version, count, len(migrations), output)
    release["artifacts"] = artifacts
    release["kind"] = "update" if write_update else "exe" if build_exe else "zip"
    release["runtime"] = RUNTIME_VERSION if write_update or build_exe else 0
    return lines, release


CONVENTIONAL_SUBJECT = re.compile(r"^(?P<type>[a-z]+)(?:\([^)]*\))?!?:\s*(?P<text>.+)$")
# Conventional Commit types users care about; the others (chore, ci, build, test, docs, style,
# refactor, revert) are internal and stay out of the client's release notes.
CLIENT_FACING_TYPES = {"feat": "new", "fix": "fixes", "perf": "improvements"}
NOTES_TITLES = {"new": ("New", "جديد"), "fixes": ("Fixes", "إصلاحات"), "improvements": ("Improvements", "تحسينات"), "other": ("Other changes", "تغييرات أخرى")}


def release_notes(repo: Path, start: str, end: str, profile: dict, version: str, migrations: list[str]) -> str:
    """Plain-text notes to send with a package: the user-facing commits of the range, grouped."""
    arabic = (profile or {}).get("language") == "ar"
    groups: dict[str, list[str]] = {key: [] for key in NOTES_TITLES}
    for commit in reversed(commits_in_range(repo, start, end)):  # oldest first
        subject = commit.subject.strip()
        match = CONVENTIONAL_SUBJECT.match(subject)
        if match:
            group = CLIENT_FACING_TYPES.get(match["type"])
            if group is None:
                continue
            subject = match["text"].strip()
        else:
            group = "other"
        subject = subject[:1].upper() + subject[1:]
        if subject and subject not in groups[group]:
            groups[group].append(subject)
    name = f"{(profile or {}).get('application') or 'Application'} {version}".strip()
    lines = [f"تحديث {name}" if arabic else f"{name} update", f"{start[:8]} → {end[:8]}   {datetime.now():%Y-%m-%d}", ""]
    for key, items in groups.items():
        if items:
            lines.append(NOTES_TITLES[key][1 if arabic else 0] + ":")
            lines.extend(f"- {item}" for item in items)
            lines.append("")
    if not any(groups.values()):
        lines += ["صيانة وتحسينات داخلية." if arabic else "Maintenance and internal improvements.", ""]
    if migrations:
        backed_up = any("artisan migrate" in command for command in (profile or {}).get("after_commands", []))
        if arabic:
            lines.append(f"قاعدة البيانات: {len(migrations)} تعديل" + (" (تؤخذ نسخة احتياطية قبل تطبيقها)." if backed_up else "."))
        else:
            lines.append(f"Database: {len(migrations)} change(s)" + (" (backed up before they are applied)." if backed_up else "."))
    return "\n".join(lines).rstrip() + "\n"


def commits_behind(repo: Path, base: str, end: str) -> int | None:
    """How many commits ``end`` is ahead of ``base``; None when ``base`` is not on its history."""
    base = resolve_commit(repo, base)
    if not base or not is_ancestor(repo, base, end):
        return None
    return int(str(git(repo, "rev-list", "--count", f"{base}..{end}")).strip() or 0)


def plan_batch(settings: ProjectSettings, repo: Path, end: str) -> list[dict]:
    """One row per client for "Send to all": where its package starts, or why it is skipped.

    A client's package starts right after its last release. Clients with no release, or whose
    last release is not on the way to ``end``, are skipped rather than guessed: a package built
    for an unknown installation is how updates fail.
    """
    rows = []
    for client in settings.clients:
        row = {"client": client["name"], "start": "", "skip": "", "kind": ""}
        rows.append(row)
        if client.get("active", True) is False:
            row["skip"] = "inactive (turn it on in Edit…)"
            continue
        release = last_release(client)
        if release is None:
            row["skip"] = "no release recorded yet: send it a package on its own first"
            continue
        base = resolve_commit(repo, release["end"])
        if not base:
            row["skip"] = f"its last release {release['end'][:8]} is not in this repository"
        elif base == end:
            row["skip"] = f"already has {end[:8]} ({release['status']})"
        elif not is_ancestor(repo, base, end):
            row["skip"] = f"its last release {base[:8]} is not an ancestor of {end[:8]}"
        else:
            row["start"] = commit_after(repo, base, end)
            if not row["start"]:
                row["skip"] = f"no commit found between {base[:8]} and {end[:8]}"
                continue
            write_update, build_exe = package_outputs(settings.small_package, settings.create_exe, client_runtime(client))
            row["kind"] = "update file" if write_update else "EXE" if build_exe else "ZIP"
    return rows


def safe_file_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.") or "Application"


def build_updater_exe(
    output_dir: Path,
    zip_path: Path,
    deleted_path: Path | None,
    start: str,
    end: str,
    profile: dict | None = None,
    version: str = "",
    changes: dict | None = None,
    migrations: list[str] | None = None,
    dependencies: list[str] | None = None,
    warnings: list[str] | None = None,
    progress=None,
    replace_directories: list[str] | None = None,
    vendor_delta: dict | None = None,
    base: str = "",
) -> Path:
    progress = progress or (lambda _message: None)
    manifest = package_manifest(zip_path, deleted_path, start, end, profile, version, changes, migrations,
                                dependencies, warnings, replace_directories, vendor_delta, base)
    source, fonts = _updater_sources()
    arabic = bool(profile and profile.get("language") == "ar")
    if arabic and not all(path.is_file() for path in fonts):
        raise FileNotFoundError("Arabic font asset is missing. Rebuild Update Studio with assets/fonts included.")
    python = _pyinstaller()
    application = safe_file_name((profile or {}).get("application") or "Application")
    name = f"{application}-Updater-{start[:8]}-{end[:8]}"
    with tempfile.TemporaryDirectory(prefix="update-exe-") as temp:
        progress("Preparing embedded payload and deployment manifest")
        staging = Path(temp)
        payload = staging / "payload.zip"
        manifest_path = staging / "update_manifest.json"
        shutil.copy2(zip_path, payload)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        progress("Building self-contained updater EXE")
        _run_pyinstaller(python, name, output_dir, staging, [payload, manifest_path, *(fonts if arabic else [])], source, progress)
    exe = output_dir / f"{name}.exe"
    if not exe.is_file():
        raise RuntimeError("PyInstaller finished without creating the updater EXE.")
    return exe


BG = "#FAFAFA"
CARD = "#FFFFFF"
BORDER = "#E4E4E7"
INK = "#09090B"
TEXT = "#27272A"
MUTED = "#71717A"
FAINT = "#A1A1AA"
ACCENT = "#18181B"
ACCENT_HOVER = "#27272A"
GOOD = "#16A34A"
WARN = "#B45309"
BAD = "#B91C1C"
PROJECT_SEPARATOR = "   —   "


def font(size: int, weight: str = "normal", family: str = "Segoe UI"):
    return ctk.CTkFont(family, size, weight)


def secondary_button(parent, text: str, command, width: int = 90, height: int = 34):
    return ctk.CTkButton(
        parent, text=text, command=command, width=width, height=height, corner_radius=9,
        fg_color="#E4E4E7", hover_color="#D4D4D8", text_color=TEXT, font=font(11),
    )


class RowEditor(ctk.CTkFrame):
    """Editable rows of small inputs (instead of `a:b; c:d` strings) with add and remove buttons."""

    def __init__(self, parent, columns: list[dict], add_text: str) -> None:
        super().__init__(parent, fg_color="transparent")
        self.columns = columns
        self.grid_columnconfigure(0, weight=1)
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=(4, 40))
        for index, column in enumerate(columns):
            header.grid_columnconfigure(index, weight=column.get("weight", 0), minsize=column.get("width", 80))
            ctk.CTkLabel(header, text=column["title"], font=font(10, "bold"), text_color=MUTED, anchor="w").grid(row=0, column=index, sticky="w", padx=4)
        self.body = ctk.CTkScrollableFrame(self, fg_color="#FAFAFA", corner_radius=10, height=220)
        self.body.grid(row=1, column=0, sticky="nsew", pady=(4, 8))
        self.body.grid_columnconfigure(0, weight=1)
        self.rows: list[tuple[ctk.CTkFrame, list]] = []
        secondary_button(self, f"+  {add_text}", lambda: self.add_row(), width=150).grid(row=2, column=0, sticky="w")

    def add_row(self, values: list | None = None) -> None:
        values = values or [column.get("default", "") for column in self.columns]
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.grid(row=len(self.rows), column=0, sticky="ew", pady=2)
        widgets = []
        for index, (column, value) in enumerate(zip(self.columns, values)):
            row.grid_columnconfigure(index, weight=column.get("weight", 0), minsize=column.get("width", 80))
            variable = tk.StringVar(value=str(value))
            if column.get("choices"):
                widget = ctk.CTkComboBox(row, variable=variable, values=column["choices"], state="readonly", width=column.get("width", 80), height=32)
            else:
                widget = ctk.CTkEntry(row, textvariable=variable, placeholder_text=column.get("placeholder", ""), width=column.get("width", 80), height=32)
            widget.grid(row=0, column=index, sticky="ew", padx=4)
            widgets.append(variable)
        entry = (row, widgets)
        ctk.CTkButton(row, text="✕", width=30, height=30, fg_color="transparent", hover_color="#FEE2E2", text_color=BAD, command=lambda: self._remove(entry)).grid(row=0, column=len(self.columns), padx=(4, 0))
        self.rows.append(entry)

    def _remove(self, entry) -> None:
        entry[0].destroy()
        self.rows.remove(entry)
        for index, (row, _) in enumerate(self.rows):
            row.grid_configure(row=index)

    def set_rows(self, rows: list[list]) -> None:
        for entry in list(self.rows):
            self._remove(entry)
        for values in rows:
            self.add_row(values)

    def values(self) -> list[list[str]]:
        result = []
        for _, variables in self.rows:
            values = [variable.get().strip() for variable in variables]
            if any(values):
                result.append(values)
        return result


def lines_box(parent, lines: list[str], height: int = 90, readonly: bool = False):
    box = ctk.CTkTextbox(parent, height=height, corner_radius=9, border_width=1, border_color="#D4D4D8", fg_color="#FAFAFA" if not readonly else "#F4F4F5", font=font(11, family="Consolas"), wrap="none")
    box.insert("1.0", "\n".join(lines))
    if readonly:
        box.configure(state="disabled", text_color=MUTED)
    return box


def set_box_lines(box, lines: list[str]) -> None:
    box.configure(state="normal")
    box.delete("1.0", "end")
    box.insert("1.0", "\n".join(lines) if lines else "(none)")
    box.configure(state="disabled")


class ProjectSettingsDialog(ctk.CTkToplevel):
    """Deployment settings that rarely change, saved per project."""

    def __init__(self, master, settings: ProjectSettings, repo_name: str, on_save) -> None:
        super().__init__(master)
        self.title(f"Project settings — {repo_name}")
        self.geometry("760x600")
        self.minsize(680, 520)
        self.configure(fg_color=BG)
        self.transient(master)
        self.settings = settings
        self.repo_name = repo_name
        self.on_save = on_save
        self.application_var = tk.StringVar(value=settings.application)
        self.profile_var = tk.StringVar(value=settings.profile if settings.profile in DEPLOYMENT_PRESETS else "Laravel")
        language_names = {code: name for name, code in INSTALLER_LANGUAGES.items()}
        self.language_var = tk.StringVar(value=language_names.get(settings.language, "English"))
        self.version_variable_var = tk.StringVar(value=settings.version_variable)
        self.health_url_var = tk.StringVar(value=settings.health_url)
        self.health_status_var = tk.StringVar(value=str(settings.health_status))
        self._build()
        self.profile_var.trace_add("write", lambda *_: self._show_recipe())
        self._show_recipe()
        self.after(50, self._focus)

    def _focus(self) -> None:
        self.lift()
        self.focus_force()
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _field(self, parent, row: int, title: str, widget_factory, helper: str = "") -> None:
        ctk.CTkLabel(parent, text=title, font=font(11, "bold"), text_color=TEXT).grid(row=row, column=0, sticky="nw", padx=(4, 16), pady=(10, 0))
        widget = widget_factory(parent)
        widget.grid(row=row, column=1, sticky="ew", pady=(8, 0))
        if helper:
            ctk.CTkLabel(parent, text=helper, font=font(10), text_color=FAINT, anchor="w", justify="left", wraplength=480).grid(row=row + 1, column=1, sticky="w")

    def _build(self) -> None:
        tabs = ctk.CTkTabview(self, fg_color=CARD, segmented_button_selected_color=ACCENT, segmented_button_selected_hover_color=ACCENT_HOVER, corner_radius=14, border_width=1, border_color=BORDER)
        tabs.pack(fill="both", expand=True, padx=18, pady=(8, 0))

        general = tabs.add("General")
        general.grid_columnconfigure(1, weight=1)
        self._field(general, 0, "Application name", lambda p: ctk.CTkEntry(p, textvariable=self.application_var, placeholder_text=self.repo_name, height=34), "Shown in the installer and recorded at install time.")
        self._field(general, 2, "Recipe", lambda p: ctk.CTkComboBox(p, variable=self.profile_var, values=list(DEPLOYMENT_PRESETS), state="readonly", height=34), "The commands the updater runs; see the Commands tab.")
        self._field(general, 4, "Installer language", lambda p: ctk.CTkComboBox(p, variable=self.language_var, values=list(INSTALLER_LANGUAGES), state="readonly", height=34))
        self._field(general, 5, "Version .env variable", lambda p: ctk.CTkEntry(p, textvariable=self.version_variable_var, height=34), "The installer writes the new version into this .env variable when it exists.")
        self.required_env_box = lines_box(general, self.settings.required_env, height=110)
        self._field(general, 7, "Required .env names", lambda p: self.required_env_box, "One name per line. The installer refuses to continue while one is missing from .env.")

        commands = tabs.add("Commands")
        commands.grid_columnconfigure((0, 1), weight=1)
        commands.grid_rowconfigure((1, 3), weight=1)
        ctk.CTkLabel(commands, text="From the recipe (before)", font=font(11, "bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=4, pady=(8, 4))
        ctk.CTkLabel(commands, text="Your extra commands before, one per line", font=font(11, "bold"), text_color=TEXT).grid(row=0, column=1, sticky="w", padx=4, pady=(8, 4))
        self.recipe_before_box = lines_box(commands, [], readonly=True)
        self.recipe_before_box.grid(row=1, column=0, sticky="nsew", padx=4)
        self.before_box = lines_box(commands, self.settings.before_commands)
        self.before_box.grid(row=1, column=1, sticky="nsew", padx=4)
        ctk.CTkLabel(commands, text="From the recipe (after)", font=font(11, "bold"), text_color=TEXT).grid(row=2, column=0, sticky="w", padx=4, pady=(12, 4))
        ctk.CTkLabel(commands, text="Your extra commands after, one per line", font=font(11, "bold"), text_color=TEXT).grid(row=2, column=1, sticky="w", padx=4, pady=(12, 4))
        self.recipe_after_box = lines_box(commands, [], readonly=True)
        self.recipe_after_box.grid(row=3, column=0, sticky="nsew", padx=4)
        self.after_box = lines_box(commands, self.settings.after_commands)
        self.after_box.grid(row=3, column=1, sticky="nsew", padx=4)
        ctk.CTkLabel(commands, text="The installer lists every command as a checkbox, so each one can still be skipped at install time.", font=font(10), text_color=FAINT).grid(row=4, column=0, columnspan=2, sticky="w", padx=4, pady=(8, 0))

        protected = tabs.add("Protected paths")
        protected.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(protected, text="Files the updater must not replace or remove. Use ** for a whole folder.", font=font(11), text_color=MUTED).grid(row=0, column=0, sticky="w", padx=4, pady=(8, 6))
        self.protected_editor = RowEditor(protected, [
            {"title": "Rule", "width": 190, "choices": list(PROTECTED_MODE_LABELS.values()), "default": PROTECTED_MODE_LABELS["never_overwrite"]},
            {"title": "Path", "width": 300, "weight": 1, "placeholder": "storage/app/**"},
        ], "Add path")
        self.protected_editor.grid(row=1, column=0, sticky="nsew")
        self.protected_editor.set_rows([[PROTECTED_MODE_LABELS[rule["mode"]], rule["path"]] for rule in self.settings.protected_paths])
        secondary_button(protected, "Reset to defaults", lambda: self.protected_editor.set_rows([[PROTECTED_MODE_LABELS[rule["mode"]], rule["path"]] for rule in PROTECTED_DEFAULTS]), width=140).grid(row=2, column=0, sticky="e", pady=(0, 4))

        checks = tabs.add("Services & health")
        checks.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(checks, text="Services the installer checks before installing (for example MySQL on 127.0.0.1:3306).", font=font(11), text_color=MUTED).grid(row=0, column=0, sticky="w", padx=4, pady=(8, 2))
        self.recipe_services_label = ctk.CTkLabel(checks, text="", font=font(10), text_color=FAINT)
        self.recipe_services_label.grid(row=1, column=0, sticky="w", padx=4)
        self.services_editor = RowEditor(checks, [
            {"title": "Name", "width": 160, "placeholder": "MySQL"},
            {"title": "Host", "width": 200, "weight": 1, "default": "127.0.0.1"},
            {"title": "Port", "width": 90, "placeholder": "3306"},
        ], "Add service")
        self.services_editor.body.configure(height=130)
        self.services_editor.grid(row=2, column=0, sticky="nsew")
        self.services_editor.set_rows([[service["name"], service["host"], service["port"]] for service in self.settings.required_services])
        health = ctk.CTkFrame(checks, fg_color="transparent")
        health.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        health.grid_columnconfigure(1, weight=1)
        self._field(health, 0, "Health URL", lambda p: ctk.CTkEntry(p, textvariable=self.health_url_var, placeholder_text="http://localhost/up", height=34), "Checked after installing. When it does not answer as expected, files are restored. Leave empty to skip.")
        self._field(health, 2, "Expected status", lambda p: ctk.CTkEntry(p, textvariable=self.health_status_var, width=90, height=34))

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", padx=18, pady=14)
        ctk.CTkButton(actions, text="Save settings", command=self.save, height=38, fg_color=ACCENT, hover_color=ACCENT_HOVER, font=font(12, "bold")).pack(side="right")
        secondary_button(actions, "Cancel", self.destroy, height=38).pack(side="right", padx=10)

    def _show_recipe(self) -> None:
        preset = DEPLOYMENT_PRESETS.get(self.profile_var.get(), {})
        set_box_lines(self.recipe_before_box, preset.get("before_commands", []))
        set_box_lines(self.recipe_after_box, preset.get("after_commands", []))
        services = preset.get("required_services", [])
        self.recipe_services_label.configure(text="Always checked by the recipe: " + ", ".join(f"{s['name']} ({s['host']}:{s['port']})" for s in services) if services else "")

    def collect(self) -> ProjectSettings:
        modes = {label: mode for mode, label in PROTECTED_MODE_LABELS.items()}
        settings = ProjectSettings.from_dict(self.settings.to_dict())
        settings.application = self.application_var.get().strip()
        settings.profile = self.profile_var.get()
        settings.language = INSTALLER_LANGUAGES.get(self.language_var.get(), "en")
        settings.version_variable = self.version_variable_var.get().strip()
        settings.required_env = [name.strip() for name in re.split(r"[\n,;]", self.required_env_box.get("1.0", "end")) if name.strip()]
        settings.before_commands = parse_lines(self.before_box.get("1.0", "end"))
        settings.after_commands = parse_lines(self.after_box.get("1.0", "end"))
        settings.protected_paths = []
        for mode, path in self.protected_editor.values():
            if not path:
                raise ValueError("Every protected rule needs a path.")
            settings.protected_paths.append({"path": path.replace("\\", "/"), "mode": modes[mode]})
        settings.required_services = []
        for name, host, port in self.services_editor.values():
            if not port.isdigit():
                raise ValueError(f"Port of service '{name or host}' must be a number.")
            settings.required_services.append({"name": name, "host": host, "port": int(port)})
        status = self.health_status_var.get().strip()
        if not status.isdigit():
            raise ValueError("Expected status must be a number, for example 200.")
        settings.health_url = self.health_url_var.get().strip()
        settings.health_status = int(status)
        build_profile(settings, self.repo_name)
        return settings

    def save(self) -> None:
        try:
            settings = self.collect()
        except ValueError as error:
            messagebox.showwarning("Check the settings", str(error), parent=self)
            return
        self.on_save(settings)
        self.destroy()


class ClientDialog(ctk.CTkToplevel):
    """Name, install folder, installer language and offline mode of one client."""

    LANGUAGES = {"Project default": "", **INSTALLER_LANGUAGES}

    def __init__(self, master, client: dict, on_save) -> None:
        super().__init__(master)
        self.title(f"Client — {client['name']}")
        self.geometry("620x380")
        self.minsize(560, 360)
        self.configure(fg_color=BG)
        self.transient(master)
        self.client = client
        self.on_save = on_save
        names = {code: name for name, code in self.LANGUAGES.items()}
        self.name_var = tk.StringVar(value=client["name"])
        self.destination_var = tk.StringVar(value=client.get("destination", ""))
        self.language_var = tk.StringVar(value=names.get(client.get("language", ""), "Project default"))
        self.offline_var = tk.BooleanVar(value=bool(client.get("offline")))
        self.active_var = tk.BooleanVar(value=client.get("active", True) is not False)
        body = ctk.CTkFrame(self, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER)
        body.pack(fill="both", expand=True, padx=18, pady=(14, 0))
        body.grid_columnconfigure(1, weight=1)
        rows = (
            ("Name", lambda p: ctk.CTkEntry(p, textvariable=self.name_var, height=34), "For example the office or the server the application runs on."),
            ("Install folder", self._folder, "The installer's default folder on this client's machine."),
            ("Installer language", lambda p: ctk.CTkComboBox(p, variable=self.language_var, values=list(self.LANGUAGES), state="readonly", height=34), ""),
        )
        for index, (title, factory, helper) in enumerate(rows):
            ctk.CTkLabel(body, text=title, font=font(11, "bold"), text_color=TEXT).grid(row=index * 2, column=0, sticky="nw", padx=(16, 16), pady=(12, 0))
            factory(body).grid(row=index * 2, column=1, sticky="ew", padx=(0, 16), pady=(10, 0))
            if helper:
                ctk.CTkLabel(body, text=helper, font=font(10), text_color=FAINT, anchor="w").grid(row=index * 2 + 1, column=1, sticky="w")
        offline = ctk.CTkFrame(body, fg_color="transparent")
        offline.grid(row=6, column=0, columnspan=2, sticky="ew", padx=16, pady=(14, 10))
        ctk.CTkSwitch(offline, text="Active client", variable=self.active_var, font=font(11, "bold"), text_color=TEXT, progress_color=ACCENT).pack(anchor="w")
        ctk.CTkLabel(offline, text="Included in Send to all clients. Turn it off for a client you no longer update.", font=font(10), text_color=FAINT, justify="left", anchor="w").pack(anchor="w", padx=(48, 0), pady=(0, 8))
        ctk.CTkSwitch(offline, text="Offline client", variable=self.offline_var, font=font(11, "bold"), text_color=TEXT, progress_color=ACCENT).pack(anchor="w")
        ctk.CTkLabel(offline, text="No internet, Composer or npm: packages always ship public/build and the changed vendor packages,\nand composer / npm commands are left out of the installer.", font=font(10), text_color=FAINT, justify="left", anchor="w").pack(anchor="w", padx=(48, 0))
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", padx=18, pady=14)
        ctk.CTkButton(actions, text="Save client", command=self.save, height=38, fg_color=ACCENT, hover_color=ACCENT_HOVER, font=font(12, "bold")).pack(side="right")
        secondary_button(actions, "Cancel", self.destroy, height=38).pack(side="right", padx=10)
        self.after(50, lambda: (self.lift(), self.focus_force()))

    def _folder(self, parent):
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(box, textvariable=self.destination_var, height=34, placeholder_text="C:\\wamp64\\www\\app").grid(row=0, column=0, sticky="ew")
        secondary_button(box, "Browse", self._browse, width=80).grid(row=0, column=1, padx=(8, 0))
        return box

    def _browse(self) -> None:
        selected = filedialog.askdirectory(parent=self, initialdir=self.destination_var.get() or None, title="Install folder of this client")
        if selected:
            self.destination_var.set(os.path.normpath(selected))

    def save(self) -> None:
        values = {
            "name": self.name_var.get().strip(),
            "destination": self.destination_var.get().strip(),
            "language": self.LANGUAGES.get(self.language_var.get(), ""),
            "offline": self.offline_var.get(),
            "active": self.active_var.get(),
        }
        try:
            validate_destination(values["destination"])
            self.on_save(self.client, values)
        except ValueError as error:
            messagebox.showwarning("Check the client", str(error), parent=self)
            return
        self.destroy()


class UpdatePackageApp(ctk.CTk):
    def __init__(self, store: PreferencesStore | None = None, repo: Path | None = None) -> None:
        super().__init__()
        self.title("Update Studio")
        self.geometry("1180x720")
        self.minsize(1000, 640)
        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("blue")
        self.configure(fg_color=BG)
        self.store = store or PreferencesStore()
        self.repo: Path | None = None
        self.remote = ""
        self.settings = ProjectSettings()
        self.commits: list[Commit] = []
        self.installed: dict | None = None
        self.quick_starts: dict[str, str] = {}
        self.project_paths: dict[str, str] = {}
        self._loading = False
        self._busy = False
        self._save_job = None
        self._summary_job = None
        self._refresh_installed = False
        self._range_ok = False

        self.project_var = tk.StringVar()
        self.client_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.destination_var = tk.StringVar()
        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()
        self.include_build_var = tk.BooleanVar(value=False)
        self.complete_app_var = tk.BooleanVar(value=False)
        self.extract_var = tk.BooleanVar(value=True)
        self.create_exe_var = tk.BooleanVar(value=True)
        self.small_package_var = tk.BooleanVar(value=True)
        self.version_var = tk.StringVar()
        self.version_hint_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Open a project to begin")
        self.version_entry = None
        self._build()

        self.end_var.trace_add("write", lambda *_: (self._sync_version(), self._schedule_summary()))
        self.start_var.trace_add("write", lambda *_: self._schedule_summary())
        self.destination_var.trace_add("write", lambda *_: (self._schedule_save(), self._schedule_summary(refresh_installed=True)))
        for variable in (self.output_var, self.complete_app_var, self.extract_var, self.create_exe_var, self.small_package_var):
            variable.trace_add("write", lambda *_: self._schedule_save())
        self.include_build_var.trace_add("write", lambda *_: (self._schedule_save(), self._schedule_summary()))
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._refresh_projects()
        initial = repo or self._initial_repo()
        if initial:
            self.open_project(initial)

    # ----- layout -------------------------------------------------------------------------

    def _build(self) -> None:
        shell = ctk.CTkFrame(self, fg_color="transparent")
        shell.pack(fill="both", expand=True, padx=20, pady=14)
        shell.grid_columnconfigure(0, weight=11)
        shell.grid_columnconfigure(1, weight=9)
        shell.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(shell, fg_color="transparent")
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        header.grid_columnconfigure(1, weight=1)
        title = ctk.CTkFrame(header, fg_color="transparent")
        title.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(title, text="Update Studio", font=font(24, "bold"), text_color=INK).pack(anchor="w")
        ctk.CTkLabel(title, text="Verified update packages and rollback-ready installers", font=font(11), text_color=MUTED).pack(anchor="w")
        picker = ctk.CTkFrame(header, fg_color="transparent")
        picker.grid(row=0, column=1, sticky="e")
        ctk.CTkLabel(picker, text="Project", font=font(11, "bold"), text_color=TEXT).pack(side="left", padx=(0, 8))
        self.project_combo = ctk.CTkComboBox(picker, variable=self.project_var, values=[], width=360, height=36, state="readonly", command=self._project_picked, font=font(11), dropdown_font=font(11))
        self.project_combo.pack(side="left")
        secondary_button(picker, "Open…", self.choose_repo, width=80, height=36).pack(side="left", padx=(8, 0))
        self.settings_button = ctk.CTkButton(picker, text="⚙  Project settings", command=self.open_settings, width=150, height=36, corner_radius=9, fg_color=INK, hover_color="#18181B", font=font(11, "bold"))
        self.settings_button.pack(side="left", padx=(8, 0))

        main = ctk.CTkFrame(shell, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER)
        main.grid(row=1, column=0, sticky="nsew", padx=(0, 10))
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(0, weight=1)
        form = ctk.CTkScrollableFrame(main, fg_color="transparent", scrollbar_button_color="#D4D4D8", scrollbar_button_hover_color=FAINT)
        form.grid(row=0, column=0, sticky="nsew", padx=(2, 4), pady=(8, 0))
        form.grid_columnconfigure(0, weight=1)

        self._section(form, 0, "1", "Which client, and where is it installed?")
        installed = ctk.CTkFrame(form, fg_color="transparent")
        installed.grid(row=1, column=0, sticky="ew", padx=18)
        installed.grid_columnconfigure(0, weight=1)
        clients = ctk.CTkFrame(installed, fg_color="transparent")
        clients.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        clients.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(clients, text="Client", font=font(11, "bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.client_combo = ctk.CTkComboBox(clients, variable=self.client_var, values=[], height=36, corner_radius=9, border_color="#D4D4D8", fg_color="#FAFAFA", button_color="#E4E4E7", button_hover_color="#D4D4D8", text_color=TEXT, state="readonly", command=self._client_picked, font=font(11), dropdown_font=font(11))
        self.client_combo.grid(row=0, column=1, sticky="ew")
        secondary_button(clients, "+ New", self.new_client, width=64, height=36).grid(row=0, column=2, padx=(8, 0))
        secondary_button(clients, "Edit…", self.edit_client, width=64, height=36).grid(row=0, column=3, padx=(6, 0))
        ctk.CTkButton(clients, text="Remove", command=self.remove_current_client, width=70, height=36, corner_radius=9, fg_color="transparent", hover_color="#FEE2E2", border_width=1, border_color="#E4E4E7", text_color=BAD, font=font(11)).grid(row=0, column=4, padx=(6, 0))
        self.destination_entry = ctk.CTkEntry(installed, textvariable=self.destination_var, placeholder_text="Install folder, for example C:\\laragon\\www\\app", height=36, corner_radius=9, border_color="#D4D4D8", fg_color="#FAFAFA")
        self.destination_entry.grid(row=1, column=0, sticky="ew")
        secondary_button(installed, "Browse", self.choose_destination, width=80, height=36).grid(row=1, column=1, padx=(8, 0))
        self.client_label = ctk.CTkLabel(installed, text="", font=font(11), text_color=MUTED, anchor="w", justify="left", wraplength=520)
        self.client_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.installed_label = ctk.CTkLabel(installed, text="", font=font(11), text_color=MUTED, anchor="w", justify="left", wraplength=520)
        self.installed_label.grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self._section(form, 2, "2", "What goes in the package?")
        range_box = ctk.CTkFrame(form, fg_color="transparent")
        range_box.grid(row=3, column=0, sticky="ew", padx=18)
        range_box.grid_columnconfigure(1, weight=1)
        self.start_combo = self._commit_row(range_box, 0, "From", self.start_var, "first commit included")
        self.end_combo = self._commit_row(range_box, 1, "To", self.end_var, "usually the latest")
        quick = ctk.CTkFrame(range_box, fg_color="transparent")
        quick.grid(row=2, column=1, columnspan=2, sticky="w", pady=(6, 0))
        self.quick_buttons = {}
        for key, text in (("installed", "After installed"), ("tag", "After previous release"), ("package", "After client's last release"), ("latest", "Latest commit only")):
            button = ctk.CTkButton(quick, text=text, command=lambda key=key: self._use_quick_start(key), height=28, width=40, corner_radius=8, fg_color="#F4F4F5", hover_color="#E4E4E7", text_color=ACCENT, text_color_disabled="#A1A1AA", font=font(10, "bold"))
            button.pack(side="left", padx=(0, 6))
            self.quick_buttons[key] = button
        ctk.CTkLabel(range_box, text="Version", font=font(11, "bold"), text_color=TEXT).grid(row=3, column=0, sticky="w", padx=(0, 14), pady=(12, 0))
        version_box = ctk.CTkFrame(range_box, fg_color="transparent")
        version_box.grid(row=3, column=1, columnspan=2, sticky="ew", pady=(12, 0))
        self.version_entry = ctk.CTkEntry(version_box, textvariable=self.version_var, width=190, height=34, placeholder_text="e.g. 2.7.0", font=font(12, "bold"))
        self.version_entry.pack(side="left")
        ctk.CTkLabel(version_box, textvariable=self.version_hint_var, font=font(10), text_color=FAINT).pack(side="left", padx=10)

        self._section(form, 4, "3", "Output")
        output = ctk.CTkFrame(form, fg_color="transparent")
        output.grid(row=5, column=0, sticky="ew", padx=18)
        output.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(output, textvariable=self.output_var, height=36, corner_radius=9, border_color="#D4D4D8", fg_color="#FAFAFA").grid(row=0, column=0, sticky="ew")
        secondary_button(output, "Browse", self.choose_output, width=80, height=36).grid(row=0, column=1, padx=(8, 0))
        switches = ctk.CTkFrame(output, fg_color="#FAFAFA", corner_radius=12)
        switches.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        switches.grid_columnconfigure((0, 1), weight=1)
        self._switch(switches, 0, 0, "Small update file", "A few MB once the client has the updater (else one EXE)", self.small_package_var)
        self._switch(switches, 2, 0, "Always build the EXE", "About 30 MB: the updater with this update inside", self.create_exe_var)
        self._switch(switches, 0, 1, "Extracted folder", "Paste-ready copy of the files", self.extract_var)
        self._switch(switches, 1, 0, "Include public/build", "Ship the current frontend build", self.include_build_var)
        self._switch(switches, 1, 1, "Complete app", "Every file plus vendor and node_modules", self.complete_app_var)
        deployment = ctk.CTkFrame(form, fg_color="transparent")
        deployment.grid(row=6, column=0, sticky="ew", padx=18, pady=(12, 10))
        deployment.grid_columnconfigure(0, weight=1)
        self.deployment_label = ctk.CTkLabel(deployment, text="", font=font(10), text_color=MUTED, anchor="w", justify="left", wraplength=470)
        self.deployment_label.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(deployment, text="Edit", command=self.open_settings, width=50, height=26, fg_color="transparent", hover_color="#F4F4F5", text_color=ACCENT, font=font(10, "bold")).grid(row=0, column=1)

        actions = ctk.CTkFrame(main, fg_color="transparent")
        actions.grid(row=1, column=0, sticky="ew", padx=20, pady=(8, 16))
        self.generate_button = ctk.CTkButton(actions, text="Generate release", command=self.generate, height=44, corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER, font=font(13, "bold"))
        self.generate_button.pack(side="left")
        secondary_button(actions, "Send to all clients", self.generate_all, width=150, height=44).pack(side="left", padx=(10, 0))
        secondary_button(actions, "Refresh commits", self.refresh_commits, width=130, height=44).pack(side="left", padx=10)
        secondary_button(actions, "Open output folder", self.open_output, width=150, height=44).pack(side="left")

        side = ctk.CTkFrame(shell, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER)
        side.grid(row=1, column=1, sticky="nsew", padx=(10, 0))
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(3, weight=1)
        compare = ctk.CTkFrame(side, fg_color="#FAFAFA", corner_radius=12)
        compare.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        compare.grid_columnconfigure((1, 3), weight=1)
        for column, text in ((1, "Installed"), (3, "This package")):
            ctk.CTkLabel(compare, text=text, font=font(10, "bold"), text_color=MUTED).grid(row=0, column=column, sticky="w", padx=8, pady=(10, 0))
        ctk.CTkLabel(compare, text="→", font=font(18, "bold"), text_color=FAINT).grid(row=1, column=2, rowspan=2)
        self.compare_labels = {}
        for row, key in ((1, "version"), (2, "commit")):
            for column, side_name in ((1, "installed"), (3, "package")):
                label = ctk.CTkLabel(compare, text="—", font=font(16 if key == "version" else 10, "bold" if key == "version" else "normal", "Segoe UI" if key == "version" else "Consolas"), text_color=INK if key == "version" else MUTED, anchor="w")
                label.grid(row=row, column=column, sticky="w", padx=8, pady=(0, 10 if row == 2 else 0))
                self.compare_labels[(side_name, key)] = label
        self.summary_label = ctk.CTkLabel(side, text="", font=font(11, "bold"), text_color=TEXT, anchor="w", justify="left", wraplength=400)
        self.summary_label.grid(row=1, column=0, sticky="ew", padx=20)
        self.notice_label = ctk.CTkLabel(side, text="", font=font(10), text_color=WARN, anchor="w", justify="left", wraplength=400)
        self.notice_label.grid(row=2, column=0, sticky="ew", padx=20, pady=(2, 0))
        self.tabs = ctk.CTkTabview(side, fg_color="transparent", segmented_button_selected_color=ACCENT, segmented_button_selected_hover_color=ACCENT_HOVER, height=200)
        self.tabs.grid(row=3, column=0, sticky="nsew", padx=12, pady=(0, 6))
        commits_tab = self.tabs.add("Commits")
        clients_tab = self.tabs.add("Clients")
        history_tab = self.tabs.add("History")
        log_tab = self.tabs.add("Log")
        clients_tab.grid_columnconfigure(0, weight=1)
        clients_tab.grid_rowconfigure(1, weight=1)
        overview_bar = ctk.CTkFrame(clients_tab, fg_color="transparent")
        overview_bar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        secondary_button(overview_bar, "Mark all sent as Installed", self._mark_all_installed, width=190, height=28).pack(side="left")
        self.overview_list = ctk.CTkScrollableFrame(clients_tab, fg_color="#FAFAFA", corner_radius=10)
        self.overview_list.grid(row=1, column=0, sticky="nsew")
        self.overview_list.grid_columnconfigure(0, weight=1)
        self.history_list = ctk.CTkScrollableFrame(history_tab, fg_color="#FAFAFA", corner_radius=10)
        self.history_list.grid(row=0, column=0, sticky="nsew")
        self.history_list.grid_columnconfigure(0, weight=1)
        for tab in (commits_tab, history_tab, log_tab):
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(0, weight=1)
        self.commit_list = ctk.CTkTextbox(commits_tab, corner_radius=10, border_width=0, fg_color="#FAFAFA", text_color=TEXT, font=font(10, family="Consolas"), wrap="none")
        self.commit_list.grid(row=0, column=0, sticky="nsew")
        self.commit_list.configure(state="disabled")
        self.result = ctk.CTkTextbox(log_tab, corner_radius=10, border_width=0, fg_color="#18181B", text_color="#D4D4D8", font=font(10, family="Consolas"), wrap="word")
        self.result.grid(row=0, column=0, sticky="nsew")
        self.result.insert("1.0", "Your ZIP, extracted folder, deletion manifest, and updater EXE will be listed here.")
        self.result.configure(state="disabled")
        self.status_chip = ctk.CTkLabel(side, textvariable=self.status_var, height=30, corner_radius=8, fg_color="#F4F4F5", text_color=ACCENT, font=font(11))
        self.status_chip.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 16))

    def _section(self, parent, row: int, number: str, title: str) -> None:
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=row, column=0, sticky="ew", padx=18, pady=(10 if row else 4, 6))
        ctk.CTkLabel(box, text=number, width=24, height=24, corner_radius=12, fg_color=ACCENT, text_color="#FFFFFF", font=font(11, "bold")).pack(side="left")
        ctk.CTkLabel(box, text=title, font=font(15, "bold"), text_color=INK).pack(side="left", padx=10)

    def _commit_row(self, parent, row: int, title: str, variable, helper: str):
        ctk.CTkLabel(parent, text=title, font=font(11, "bold"), text_color=TEXT).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=3)
        combo = ctk.CTkComboBox(parent, variable=variable, values=[], height=36, corner_radius=9, border_color="#D4D4D8", fg_color="#FAFAFA", button_color="#E4E4E7", button_hover_color="#D4D4D8", text_color=TEXT, dropdown_font=font(10, family="Consolas"), font=font(10, family="Consolas"), state="readonly")
        combo.grid(row=row, column=1, sticky="ew", pady=3)
        ctk.CTkLabel(parent, text=helper, font=font(9), text_color=FAINT, width=110, anchor="w").grid(row=row, column=2, sticky="w", padx=(8, 0))
        return combo

    def _switch(self, parent, row: int, column: int, title: str, helper: str, variable) -> None:
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=row, column=column, sticky="nsew", padx=12, pady=5)
        ctk.CTkSwitch(box, text=title, variable=variable, font=font(11, "bold"), text_color=TEXT, progress_color=ACCENT).pack(anchor="w")
        ctk.CTkLabel(box, text=helper, font=font(9), text_color=FAINT, anchor="w").pack(anchor="w", padx=(48, 0))

    # ----- projects and preferences -------------------------------------------------------

    def _initial_repo(self) -> Path | None:
        last = self.store.last_project()
        if last and Path(last).is_dir():
            return Path(last)
        if getattr(sys, "frozen", False):
            try:
                return find_repo(Path(sys.executable).resolve().parent)
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            return find_repo(Path.cwd())
        except (OSError, subprocess.SubprocessError):
            return None

    def _refresh_projects(self) -> None:
        self.project_paths = {}
        for name, path in self.store.recent():
            self.project_paths[f"{name}{PROJECT_SEPARATOR}{path}"] = path
        if self.repo and not any(Path(path) == self.repo for path in self.project_paths.values()):
            self.project_paths[f"{self.repo.name}{PROJECT_SEPARATOR}{self.repo}"] = str(self.repo)
        self.project_combo.configure(values=list(self.project_paths) or ["No projects yet — use Open…"])
        if self.repo:
            current = next((label for label, path in self.project_paths.items() if Path(path) == self.repo), "")
            self.project_var.set(current)

    def _project_picked(self, label: str) -> None:
        path = self.project_paths.get(label)
        if path and (not self.repo or Path(path) != self.repo):
            self.open_project(Path(path))

    def choose_repo(self) -> None:
        selected = filedialog.askdirectory(initialdir=self.repo or Path.cwd(), title="Choose the Git repository to package")
        if selected:
            self.open_project(Path(selected))

    def open_project(self, path: Path) -> bool:
        try:
            repo = find_repo(Path(path))
        except (OSError, subprocess.SubprocessError) as error:
            messagebox.showerror("Not a Git repository", f"{path}\n\n{error}")
            self._refresh_projects()
            return False
        if self.repo:
            self.save_preferences()
        self.repo = repo
        self.remote = remote_url(repo)
        settings = self.store.get(repo, self.remote)
        settings.application = settings.application or repo.name
        settings.output_dir = settings.output_dir or str(repo.parent)
        if not settings.destination and installed_deployment(repo):
            # The application is installed in its own working folder (local development box).
            settings.destination = str(repo)
        if not settings.clients:
            add_client(settings, "Default", settings.destination)
        client = find_client(settings, settings.client) or settings.clients[0]
        settings.client = client["name"]
        settings.destination = client["destination"] or settings.destination
        self.settings = settings
        self._loading = True
        try:
            self.output_var.set(settings.output_dir)
            self.client_var.set(settings.client)
            self.client_combo.configure(values=[item["name"] for item in settings.clients])
            self.destination_var.set(settings.destination)
            self.include_build_var.set(not settings.exclude_build)
            self.complete_app_var.set(settings.complete_app)
            self.extract_var.set(settings.extract)
            self.create_exe_var.set(settings.create_exe)
            self.small_package_var.set(settings.small_package)
        finally:
            self._loading = False
        self.title(f"Update Studio — {repo.name}")
        self.installed = installed_deployment(settings.destination)
        self._refresh_installed = False
        self.refresh_commits(default_range=True)
        self._show_deployment()
        self._show_history()
        self.save_preferences()
        self._refresh_projects()
        return True

    def _collect_settings(self) -> None:
        self.settings.output_dir = self.output_var.get().strip()
        self.settings.destination = self.destination_var.get().strip()
        client = self._client()
        if client is not None:
            client["destination"] = self.settings.destination
        self.settings.exclude_build = not self.include_build_var.get()
        self.settings.complete_app = self.complete_app_var.get()
        self.settings.extract = self.extract_var.get()
        self.settings.create_exe = self.create_exe_var.get()
        self.settings.small_package = self.small_package_var.get()

    def save_preferences(self) -> None:
        if self._save_job:
            self.after_cancel(self._save_job)
            self._save_job = None
        if not self.repo:
            return
        self._collect_settings()
        try:
            self.store.put(self.repo, self.settings, self.remote, self.repo.name)
        except OSError as error:
            self.status_var.set(f"Could not save preferences: {error}")

    def _schedule_save(self) -> None:
        if self._loading or not self.repo:
            return
        if self._save_job:
            self.after_cancel(self._save_job)
        self._save_job = self.after(700, self.save_preferences)

    def open_settings(self) -> None:
        if not self.repo:
            messagebox.showinfo("Open a project", "Open a Git repository first.")
            return
        self._collect_settings()
        ProjectSettingsDialog(self, self.settings, self.repo.name, self._settings_saved)

    def _settings_saved(self, settings: ProjectSettings) -> None:
        self._collect_settings()
        for name in ("application", "profile", "language", "version_variable", "required_env", "before_commands", "after_commands", "protected_paths", "required_services", "health_url", "health_status"):
            setattr(self.settings, name, getattr(settings, name))
        self.save_preferences()
        self._show_deployment()
        self.status_var.set("Project settings saved")

    def _show_deployment(self) -> None:
        settings = self.settings
        client = self._client() or {}
        code = client.get("language") or settings.language
        language = next((name for name, value in INSTALLER_LANGUAGES.items() if value == code), "English")
        health = f"health check {settings.health_url}" if settings.health_url else "no health check"
        extra = len(settings.before_commands) + len(settings.after_commands)
        services = len(settings.required_services) + len(DEPLOYMENT_PRESETS.get(settings.profile, {}).get("required_services", []))
        self.deployment_label.configure(text=(
            f"Deployment: {settings.profile} recipe{f' + {extra} extra command(s)' if extra else ''} · {language} installer · "
            f"{len(settings.protected_paths)} protected path(s) · {services} service check(s) · {health}"
            + (" · OFFLINE client: no composer/npm, build and vendor changes shipped" if client.get("offline") else "")
        ))

    # ----- clients and release history ----------------------------------------------------

    def _client(self) -> dict | None:
        return find_client(self.settings, self.settings.client) if self.settings.client else None

    def _client_base(self) -> str:
        """End commit of what the current client last received (see ``last_release``)."""
        return resolve_commit(self.repo, (last_release(self._client()) or {}).get("end", "")) if self.repo else ""

    def _client_picked(self, name: str) -> None:
        if not self.repo or name == self.settings.client:
            return
        self._collect_settings()
        client = find_client(self.settings, name)
        if client is None:
            return
        self.settings.client = client["name"]
        self._loading = True
        try:
            self.destination_var.set(client["destination"])
        finally:
            self._loading = False
        self.installed = installed_deployment(client["destination"])
        self.save_preferences()
        self._show_history()
        self._show_deployment()
        self.refresh_commits(default_range=True)
        self._schedule_summary()

    def new_client(self) -> None:
        if not self.repo:
            messagebox.showinfo("Open a project", "Open a Git repository first.")
            return
        name = ctk.CTkInputDialog(title="New client", text="Client name (for example the office or server it runs on):").get_input()
        if not name or not name.strip():
            return
        self._collect_settings()
        try:
            client = add_client(self.settings, name)
        except ValueError as error:
            messagebox.showwarning("New client", str(error))
            return
        self.client_combo.configure(values=[item["name"] for item in self.settings.clients])
        self.client_var.set(client["name"])
        self.settings.client = ""
        self._client_picked(client["name"])

    def edit_client(self) -> None:
        client = self._client()
        if client is None:
            return
        self._collect_settings()
        ClientDialog(self, client, self._client_saved)

    def _client_saved(self, client: dict, values: dict) -> None:
        rename_client(self.settings, client["name"], values["name"])
        client.update({key: values[key] for key in ("destination", "language", "offline", "active")})
        self.client_combo.configure(values=[item["name"] for item in self.settings.clients])
        self.client_var.set(client["name"])
        self._loading = True
        try:
            self.destination_var.set(client["destination"])
        finally:
            self._loading = False
        self.installed = installed_deployment(client["destination"])
        self.save_preferences()
        self._show_deployment()
        self._show_history()
        self._schedule_summary()
        self.status_var.set(f"Client {client['name']} saved")

    def remove_current_client(self) -> None:
        client = self._client()
        if client is None:
            return
        releases = len(client["history"])
        if not messagebox.askyesno("Remove client", f"Remove {client['name']} and its {releases} release record(s)?\n\nPackage files on disk are kept."):
            return
        remove_client(self.settings, client["name"])
        if not self.settings.clients:
            add_client(self.settings, "Default")
            self.settings.client = "Default"
        current = self._client()
        self.client_combo.configure(values=[item["name"] for item in self.settings.clients])
        self.client_var.set(current["name"])
        self._loading = True
        try:
            self.destination_var.set(current["destination"])
        finally:
            self._loading = False
        self.installed = installed_deployment(current["destination"])
        self.save_preferences()
        self._show_deployment()
        self._show_history()
        self.refresh_commits(default_range=True)
        self._schedule_summary()

    def _show_client(self) -> None:
        client = self._client()
        release = last_release(client)
        if not client:
            self.client_label.configure(text="", text_color=MUTED)
        elif not release:
            self.client_label.configure(text=f"No release recorded for {client['name']} yet.", text_color=MUTED)
        else:
            state = {"installed": "installed", "generated": "generated (not marked installed yet)"}[release["status"]]
            when = (release.get("status_at") if release["status"] == "installed" else release.get("created_at")) or "earlier"
            self.client_label.configure(
                text=f"Last release to {client['name']}: {release.get('version') or '?'} "
                     f"({release['start'][:8]} → {release['end'][:8]}), {state} · {str(when)[:16].replace('T', ' ')}",
                text_color=GOOD if release["status"] == "installed" else WARN,
            )

    def _show_history(self) -> None:
        for widget in self.history_list.winfo_children():
            widget.destroy()
        client = self._client()
        history = (client or {}).get("history", [])
        self._show_client()
        if not history:
            ctk.CTkLabel(self.history_list, text="Packages generated for this client are listed here.", font=font(10), text_color=FAINT).grid(row=0, column=0, sticky="w", padx=8, pady=8)
            return
        colors = {"installed": GOOD, "failed": BAD, "generated": WARN}
        for row, index in enumerate(reversed(range(len(history)))):
            release = history[index]
            card = ctk.CTkFrame(self.history_list, fg_color=CARD, corner_radius=10, border_width=1, border_color=BORDER)
            card.grid(row=row, column=0, sticky="ew", padx=2, pady=3)
            card.grid_columnconfigure(0, weight=1)
            created = str(release.get("created_at", ""))[:16].replace("T", " ") or "before history"
            ctk.CTkLabel(card, text=f"{release.get('version') or '?'}   {release['start'][:8]} → {release['end'][:8]}   {created}", font=font(11, "bold"), text_color=INK, anchor="w").grid(row=0, column=0, sticky="w", padx=10, pady=(6, 0))
            status = release["status"].capitalize()
            if release.get("status_at") and release["status"] != "generated":
                status += f" {release['status_at'][:16].replace('T', ' ')}"
            details = f"{status}   ·   {release.get('files', 0)} file(s)   ·   {release.get('migrations', 0)} migration(s)"
            artifacts = release.get("artifacts") or []
            if artifacts and not any(Path(item).exists() for item in artifacts):
                details += "   ·   files missing (Rebuild makes them again)"
            ctk.CTkLabel(card, text=details, font=font(10), text_color=colors[release["status"]], anchor="w").grid(row=1, column=0, sticky="w", padx=10)
            if release.get("notes"):
                ctk.CTkLabel(card, text=release["notes"], font=font(10), text_color=TEXT, anchor="w", justify="left", wraplength=360).grid(row=2, column=0, sticky="w", padx=10)
            if release.get("output"):
                ctk.CTkLabel(card, text=release["output"], font=font(9, family="Consolas"), text_color=FAINT, anchor="w").grid(row=3, column=0, sticky="w", padx=10)
            buttons = ctk.CTkFrame(card, fg_color="transparent")
            buttons.grid(row=4, column=0, sticky="w", padx=6, pady=(2, 6))
            for text, command, color in (
                ("Installed", lambda i=index: self._mark_release(i, "installed"), GOOD),
                ("Failed", lambda i=index: self._mark_release(i, "failed"), BAD),
                ("Notes…", lambda i=index: self._edit_release_notes(i), ACCENT),
                ("Rebuild", lambda i=index: self._rebuild_release(i), ACCENT),
                ("Folder", lambda i=index: self._open_release_folder(i), TEXT),
                ("Delete", lambda i=index: self._delete_release(i), BAD),
            ):
                ctk.CTkButton(buttons, text=text, command=command, width=40, height=24, corner_radius=7, fg_color="#F4F4F5", hover_color="#E4E4E7", text_color=color, font=font(10, "bold")).pack(side="left", padx=(0, 4))

    def _show_overview(self) -> None:
        """Every client at a glance: what it has, what was sent, how far behind To it is."""
        for widget in self.overview_list.winfo_children():
            widget.destroy()
        end = self._selected(self.end_var)
        if not self.settings.clients:
            ctk.CTkLabel(self.overview_list, text="Clients of this project are listed here.", font=font(10), text_color=FAINT).grid(row=0, column=0, sticky="w", padx=8, pady=8)
        for row, client in enumerate(self.settings.clients):
            card = ctk.CTkFrame(self.overview_list, fg_color=CARD, corner_radius=10, border_width=1, border_color=BORDER)
            card.grid(row=row, column=0, sticky="ew", padx=2, pady=3)
            card.grid_columnconfigure(0, weight=1)
            badges = [word for word, on in (("inactive", client.get("active", True) is False), ("offline", client.get("offline"))) if on]
            title = client["name"] + (f"   ({', '.join(badges)})" if badges else "")
            ctk.CTkLabel(card, text=title, font=font(11, "bold"), text_color=FAINT if "inactive" in badges else INK, anchor="w").grid(row=0, column=0, sticky="w", padx=10, pady=(6, 0))
            history = client["history"]
            installed = next((item for item in reversed(history) if item["status"] == "installed"), None)
            pending = history[-1] if history and history[-1]["status"] == "generated" else None
            parts = [f"Installed: {installed.get('version') or '?'} ({installed['end'][:8]}, {installed['status_at'][:10]})" if installed else "Nothing marked installed"]
            if pending:
                parts.append(f"sent {pending.get('version') or '?'} ({pending['end'][:8]}), waiting")
            base = last_release(client)
            color = TEXT
            if base and end:
                behind = commits_behind(self.repo, base["end"], end)
                parts.append("up to date with To" if behind == 0 else f"{behind} commit(s) behind To" if behind is not None else "not on the way to To")
                color = GOOD if behind == 0 else WARN
            ctk.CTkLabel(card, text="   ·   ".join(parts), font=font(10), text_color=color, anchor="w", justify="left", wraplength=380).grid(row=1, column=0, sticky="w", padx=10)
            buttons = ctk.CTkFrame(card, fg_color="transparent")
            buttons.grid(row=2, column=0, sticky="w", padx=6, pady=(2, 6))
            actions = [("History", lambda name=client["name"]: self._open_client_history(name), ACCENT)]
            if pending:
                actions.insert(0, ("Installed", lambda c=client: self._mark_sent_installed([c]), GOOD))
            for text, command, color in actions:
                ctk.CTkButton(buttons, text=text, command=command, width=40, height=24, corner_radius=7, fg_color="#F4F4F5", hover_color="#E4E4E7", text_color=color, font=font(10, "bold")).pack(side="left", padx=(0, 4))

    def _open_client_history(self, name: str) -> None:
        self._client_picked(name)
        self.client_var.set(self.settings.client)
        self.tabs.set("History")

    def _mark_sent_installed(self, clients: list[dict]) -> None:
        for client in clients:
            if client["history"] and client["history"][-1]["status"] == "generated":
                set_release_status(client["history"][-1], "installed")
        self._history_changed()

    def _mark_all_installed(self) -> None:
        pending = [client for client in self.settings.clients if client["history"] and client["history"][-1]["status"] == "generated"]
        if not pending:
            messagebox.showinfo("Nothing to mark", "No client has a package waiting for confirmation.")
            return
        listing = "\n".join(f"{client['name']}: {client['history'][-1].get('version') or '?'} ({client['history'][-1]['end'][:8]})" for client in pending)
        if messagebox.askyesno("Mark as Installed", f"Mark the package last sent to these clients as Installed?\n\n{listing}"):
            self._mark_sent_installed(pending)

    def _history_changed(self) -> None:
        self.save_preferences()
        self._show_history()
        self._schedule_summary()

    def _mark_release(self, index: int, status: str) -> None:
        set_release_status(self._client()["history"][index], status)
        self._history_changed()
        end = self._selected(self.end_var)
        if end:
            # The client's base changed: start the next package right after it.
            start = self._default_start(end)
            if self._label_for(start):
                self.start_var.set(self._label_for(start))

    def _edit_release_notes(self, index: int) -> None:
        release = self._client()["history"][index]
        dialog = ctk.CTkToplevel(self)
        dialog.title("Release notes and feedback")
        dialog.geometry("520x320")
        dialog.configure(fg_color=BG)
        dialog.transient(self)
        ctk.CTkLabel(dialog, text=f"{release.get('version') or '?'}  ({release['start'][:8]} → {release['end'][:8]})", font=font(13, "bold"), text_color=INK).pack(anchor="w", padx=18, pady=(14, 2))
        ctk.CTkLabel(dialog, text="How did the deployment go? Feedback from users, problems, follow-ups.", font=font(10), text_color=MUTED).pack(anchor="w", padx=18)
        box = ctk.CTkTextbox(dialog, corner_radius=9, border_width=1, border_color="#D4D4D8", fg_color="#FAFAFA", font=font(11), wrap="word")
        box.pack(fill="both", expand=True, padx=18, pady=8)
        box.insert("1.0", release.get("notes", ""))

        def save() -> None:
            release["notes"] = box.get("1.0", "end").strip()
            dialog.destroy()
            self._history_changed()

        actions = ctk.CTkFrame(dialog, fg_color="transparent")
        actions.pack(fill="x", padx=18, pady=(0, 14))
        ctk.CTkButton(actions, text="Save", command=save, height=34, fg_color=ACCENT, hover_color=ACCENT_HOVER, font=font(11, "bold")).pack(side="right")
        secondary_button(actions, "Cancel", dialog.destroy).pack(side="right", padx=8)
        dialog.after(50, lambda: (dialog.lift(), dialog.focus_force(), box.focus_set()))

    def _delete_release(self, index: int) -> None:
        history = self._client()["history"]
        release = history[index]
        artifacts = [Path(path) for path in release.get("artifacts", []) if Path(path).exists()]
        question = f"Delete the record of {release.get('version') or '?'} ({release['start'][:8]} → {release['end'][:8]})?"
        if artifacts:
            answer = messagebox.askyesnocancel(
                "Delete release",
                f"{question}\n\nAlso delete its package files from disk?\n" + "\n".join(str(path) for path in artifacts)
                + "\n\nYes: record and files.   No: record only.   Cancel: keep both.",
            )
            if answer is None:
                return
        else:
            if not messagebox.askyesno("Delete release", question):
                return
            answer = False
        failed = []
        if answer:
            for path in artifacts:
                try:
                    shutil.rmtree(path) if path.is_dir() else path.unlink()
                except OSError as error:
                    failed.append(f"{path}: {error}")
        del history[index]
        self._history_changed()
        if failed:
            messagebox.showwarning("Some files were not deleted", "\n".join(failed))

    def _record_release(self, release: dict, client_name: str = "") -> None:
        client = find_client(self.settings, client_name) if client_name else self._client()
        if client is None:
            client = add_client(self.settings, "Default", self.destination_var.get().strip())
            self.settings.client = client["name"]
        client["history"].append(release)
        self._show_history()

    def _on_close(self) -> None:
        self.save_preferences()
        self.destroy()

    # ----- folders ------------------------------------------------------------------------

    def choose_output(self) -> None:
        selected = filedialog.askdirectory(initialdir=self.output_var.get() or None, title="Where should packages be written?")
        if selected:
            self.output_var.set(os.path.normpath(selected))

    def choose_destination(self) -> None:
        selected = filedialog.askdirectory(initialdir=self.destination_var.get() or None, title="Where is the application installed?")
        if selected:
            self.destination_var.set(os.path.normpath(selected))

    def open_output(self) -> None:
        folder = self.output_var.get().strip()
        if folder and Path(folder).is_dir():
            os.startfile(folder)  # type: ignore[attr-defined]

    # ----- commits and range --------------------------------------------------------------

    def _label_for(self, sha: str) -> str:
        return next((commit.label for commit in self.commits if commit.sha == sha), "")

    def _selected(self, variable) -> str:
        return next((commit.sha for commit in self.commits if commit.label == variable.get()), "")

    def _selected_end(self) -> str | None:
        return self._selected(self.end_var) or None

    def refresh_commits(self, default_range: bool = False) -> None:
        if not self.repo:
            return
        start, end = self._selected(self.start_var), self._selected(self.end_var)
        try:
            self.commits = load_commits(self.repo)
        except (OSError, subprocess.SubprocessError) as error:
            messagebox.showerror("Git error", str(error))
            return
        labels = [commit.label for commit in self.commits]
        self.start_combo.configure(values=labels)
        self.end_combo.configure(values=labels)
        if not labels:
            self.start_var.set("")
            self.end_var.set("")
            self.status_var.set("This repository has no commits")
            return
        if default_range or not end:
            self.end_var.set(labels[0])
            self.start_var.set(self._label_for(self._default_start(self.commits[0].sha)) or labels[min(1, len(labels) - 1)])
        else:
            self.end_var.set(self._label_for(end) or labels[0])
            self.start_var.set(self._label_for(start) or labels[min(1, len(labels) - 1)])
        self.status_var.set(f"Loaded {len(labels)} commits")

    def _quick_start_candidates(self, end: str) -> dict[str, str]:
        installed = resolve_commit(self.repo, (self.installed or {}).get("commit", ""))
        tag = previous_release_tag(self.repo, end)
        return {
            "installed": end if installed == end else commit_after(self.repo, installed, end),
            "tag": commit_after(self.repo, tag, end) if tag else "",
            "package": end if self._client_base() == end else commit_after(self.repo, self._client_base(), end),
            "latest": end,
            "_tag": tag,
        }

    def _default_start(self, end: str) -> str:
        """Start right after what is installed, else right after the last package made."""
        candidates = self._quick_start_candidates(end)
        for key in ("installed", "package") if self.installed else ("package",):
            if candidates[key] and self._label_for(candidates[key]):
                return candidates[key]
        return ""

    def _use_quick_start(self, key: str) -> None:
        sha = self.quick_starts.get(key, "")
        label = self._label_for(sha)
        if label:
            self.start_var.set(label)
        elif sha:
            messagebox.showinfo("Commit not listed", "That commit is older than the 500 commits shown.")

    def _schedule_summary(self, refresh_installed: bool = False) -> None:
        if refresh_installed:
            self._refresh_installed = True
        if self._summary_job:
            self.after_cancel(self._summary_job)
        self._summary_job = self.after(150, self._update_summary)

    def _update_summary(self) -> None:
        self._summary_job = None
        if not self.repo:
            return
        self._show_overview()
        if self._refresh_installed:
            self._refresh_installed = False
            self.installed = installed_deployment(self.destination_var.get())
        self._show_installed()
        self._show_client()
        start, end = self._selected(self.start_var), self._selected(self.end_var)
        if not start or not end:
            return
        try:
            self.quick_starts = self._quick_start_candidates(end)
        except (OSError, subprocess.SubprocessError):
            self.quick_starts = {}
        tag = self.quick_starts.get("_tag", "")
        self.quick_buttons["tag"].configure(text=f"After {tag}" if tag else "After previous release")
        for key, button in self.quick_buttons.items():
            button.configure(state="normal" if self.quick_starts.get(key) else "disabled")

        end_commit = next(commit for commit in self.commits if commit.sha == end)
        self.compare_labels[("package", "version")].configure(text=self.version_var.get() or "?")
        self.compare_labels[("package", "commit")].configure(text=f"{end[:8]}  {end_commit.date}")
        if not is_ancestor(self.repo, start, end):
            self._range_ok = False
            self.summary_label.configure(text="“From” must be the same commit as “To” or an older one.", text_color=BAD)
            self.notice_label.configure(text="")
            set_box_lines(self.commit_list, [])
            return
        self._range_ok = True
        try:
            commits = commits_in_range(self.repo, start, end)
            changes = change_details(self.repo, start, end)
            included, _ = changed_paths(self.repo, start, end)
            _, _, warnings = deployment_analysis(included, not self.include_build_var.get())
            migrations = added_migrations(self.repo, start, end)
        except (OSError, subprocess.SubprocessError) as error:
            self.summary_label.configure(text=f"Could not read the range: {error}", text_color=BAD)
            return
        files = changes["added"] + changes["modified"] + changes["deleted"]
        parts = [f"{len(commits)} commit(s)", f"{files} file(s): {changes['added']} added, {changes['modified']} changed, {changes['deleted']} deleted"]
        if migrations:
            parts.append(f"{len(migrations)} new migration(s)")
        self.summary_label.configure(text="  ·  ".join(parts), text_color=TEXT)

        notices = []
        installed = resolve_commit(self.repo, (self.installed or {}).get("commit", ""))
        if installed:
            expected = self.quick_starts.get("installed", "")
            if installed == end:
                notices.append("This commit is already installed.")
            elif not is_ancestor(self.repo, installed, end):
                notices.append("The installed commit is not part of this history; check the range.")
            elif start != expected and installed != start and is_ancestor(self.repo, installed, start):
                missing = len(str(git(self.repo, "rev-list", f"{installed}..{start}")).split()) - 1
                notices.append(f"Gap: {missing} commit(s) after the installed one are not in this package. Use “After installed”.")
            elif start != expected:
                notices.append("This package starts before the installed commit; files already installed are sent again.")
        elif (self.installed or {}).get("commit"):
            notices.append("The installed commit is not in this repository.")
        if (self._client() or {}).get("offline") and not self.complete_app_var.get():
            try:
                changed, removed, touched = composer_changes(self.repo, start, end)
            except (OSError, subprocess.SubprocessError):
                changed, removed, touched = [], [], False
            warnings = [warning for warning in warnings if "public/build is excluded" not in warning]
            if touched:
                warnings = [warning for warning in warnings if not warning.startswith("composer.lock changed")]
                names = ", ".join(changed[:6]) + (" …" if len(changed) > 6 else "")
                notices.append(f"Offline client: {len(changed)} changed vendor package(s) will be shipped{f' ({names})' if names else ''}"
                               f"{f', {len(removed)} removed' if removed else ''}. Composer runs on this computer while generating.")
        notices.extend(warnings)
        self.notice_label.configure(text="\n".join(f"⚠  {notice}" for notice in notices))
        set_box_lines(self.commit_list, [f"{commit.sha[:8]}  {commit.date}  {commit.subject}" for commit in commits])

    def _show_installed(self) -> None:
        installed = self.installed
        destination = self.destination_var.get().strip()
        if installed:
            version = installed.get("version") or "?"
            commit = str(installed.get("commit", ""))[:8]
            when = str(installed.get("installed_at", ""))[:16].replace("T", " ")
            self.installed_label.configure(text=f"✓  {installed.get('application', '')} {version} installed on {when} (commit {commit})", text_color=GOOD)
            self.compare_labels[("installed", "version")].configure(text=version)
            self.compare_labels[("installed", "commit")].configure(text=f"{commit}  {when[:10]}")
        else:
            if not destination:
                text = "Set the install folder to compare with what is installed. It is also the installer's default folder."
            elif not Path(destination).is_dir():
                text = "This folder does not exist on this computer; it is still the installer's default folder."
            else:
                text = "No Update Studio install is recorded in this folder yet."
            self.installed_label.configure(text=text, text_color=MUTED)
            self.compare_labels[("installed", "version")].configure(text="—")
            self.compare_labels[("installed", "commit")].configure(text="")

    def _sync_version(self) -> None:
        """Take the version from the repository (tag / package.json) for the selected end commit.

        When the repository has its own version the field is locked, so a package can never
        claim a version the code does not have. Only repositories without one are typed by hand.
        """
        end = self._selected_end()
        if not end or self.version_entry is None or not self.repo:
            return
        try:
            version, source = detect_version(self.repo, end)
        except (OSError, subprocess.SubprocessError):
            version, source = "", ""
        if version:
            self.version_entry.configure(state="normal")
            self.version_var.set(version)
            self.version_entry.configure(state="disabled")
            self.version_hint_var.set(f"Automatic: {source}")
        else:
            if str(self.version_entry.cget("state")) == "disabled":
                self.version_entry.configure(state="normal")
                self.version_var.set("")
            self.version_hint_var.set("No version in the repository; type it")

    # ----- generation ---------------------------------------------------------------------

    def generate(self) -> None:
        if self._busy or not self.repo:
            return
        start, end = self._selected(self.start_var), self._selected(self.end_var)
        if not start or not end:
            messagebox.showwarning("Select commits", "Choose both a start and end commit.")
            return
        if not is_ancestor(self.repo, start, end):
            messagebox.showwarning("Check the range", "“From” must be the same commit as “To” or an older one.")
            return
        self._collect_settings()
        if not self.settings.output_dir:
            messagebox.showwarning("Choose an output folder", "Choose where the package should be written.")
            return
        try:
            client = self._client()
            version = validate_version(self.version_var.get())
            options = self._options_for(client, version, self.settings.output_dir)
        except (KeyError, ValueError) as error:
            messagebox.showwarning("Check the settings", str(error))
            return
        self._start_busy("Generation started")
        threading.Thread(target=self._generate, args=(self.repo, start, end, options, (client or {}).get("name", "")), daemon=True).start()

    def _options_for(self, client: dict | None, version: str, output_dir: str) -> tuple:
        """Everything ``build_release`` needs for ``client``, taken now in the main thread."""
        settings = self.settings
        profile = build_profile(settings, self.repo.name, client)
        offline = bool(profile.get("offline"))
        return (settings.exclude_build and not offline, settings.complete_app, settings.extract, settings.create_exe, output_dir,
                profile, version, offline, settings.small_package, client_runtime(client), (client or {}).get("name", "the client"))

    def _start_busy(self, message: str) -> None:
        self.save_preferences()
        self._busy = True
        self.status_var.set("Generating...")
        self.generate_button.configure(state="disabled", text="Generating...")
        self.tabs.set("Log")
        self._reset_log()
        self._append_log(message)

    def _end_busy(self, status: str) -> None:
        self._busy = False
        self.status_var.set(status)
        self.generate_button.configure(state="normal", text="Generate release")

    # ----- send to all clients and rebuild ------------------------------------------------

    def generate_all(self) -> None:
        """Build the selected To for every client, each from right after its own last release."""
        if self._busy or not self.repo:
            return
        end = self._selected(self.end_var)
        if not end:
            messagebox.showwarning("Select a commit", "Choose the To commit to send.")
            return
        self._collect_settings()
        if not self.settings.output_dir:
            messagebox.showwarning("Choose an output folder", "Choose where the packages should be written.")
            return
        try:
            version = validate_version(self.version_var.get())
        except ValueError as error:
            messagebox.showwarning("Check the settings", str(error))
            return
        jobs, planned, skipped = [], [], []
        for row in plan_batch(self.settings, self.repo, end):
            if row["skip"]:
                skipped.append(f"Skip {row['client']}: {row['skip']}")
                continue
            client = find_client(self.settings, row["client"])
            try:
                options = self._options_for(client, version, str(Path(self.settings.output_dir) / safe_file_name(row["client"])))
            except (KeyError, ValueError) as error:
                skipped.append(f"Skip {row['client']}: {error}")
                continue
            jobs.append((row["client"], row["start"], options))
            planned.append(f"{row['client']}: {row['start'][:8]} → {end[:8]} as {row['kind']}")
        if not jobs:
            messagebox.showinfo("Nothing to send", "\n".join(skipped) or "This project has no clients.")
            return
        question = (f"Build {len(jobs)} package(s) of {end[:8]} (version {version}):\n\n" + "\n".join(planned + skipped)
                    + "\n\nEach client's files go to its own folder inside the output folder.")
        if not messagebox.askyesno("Send to all clients", question):
            return
        self._start_busy(f"Send to all clients: {len(jobs)} package(s)")
        for line in planned + skipped:
            self._append_log(line)
        threading.Thread(target=self._generate_all, args=(self.repo, end, jobs), daemon=True).start()

    def _generate_all(self, repo: Path, end: str, jobs: list) -> None:
        results = []
        for name, start, options in jobs:
            self._append_log(f"===== {name} =====")
            try:
                lines, release = build_release(repo, start, end, options, self._append_log)
                results.append((name, "\n".join(lines), release, ""))
            except Exception as error:  # one client's failure must not stop the others
                self._append_log(f"FAILED for {name}: {error}")
                results.append((name, "", None, str(error)))
        self.after(0, self._show_batch_done, repo, results)

    def _show_batch_done(self, repo: Path, results: list) -> None:
        if self.repo == repo:
            for name, _, release, _ in results:
                if release:
                    self._record_release(release, name)
            self.save_preferences()
        for name, text, release, error in results:
            self._append_log_line("")
            self._append_log_line(f"{name}: FAILED: {error}" if error else f"{name}:")
            if text:
                self._append_log_line(text)
        done = sum(1 for result in results if result[2])
        self._end_busy(f"{done} of {len(results)} package(s) created")
        self._schedule_summary()
        summary = "\n".join(f"{name}: failed: {error}" if error else f"{name}: {Path(release['output']).name}"
                             for name, _, release, error in results)
        show = messagebox.showinfo if done == len(results) else messagebox.showwarning
        show("Send to all clients", summary + "\n\nEach package is recorded in its client's History tab.")

    def _rebuild_release(self, index: int) -> None:
        """Build a recorded release again, same commits and version, with the current settings."""
        if self._busy or not self.repo:
            return
        self._collect_settings()
        client = self._client()
        release = client["history"][index]
        start, end = resolve_commit(self.repo, release["start"]), resolve_commit(self.repo, release["end"])
        if not start or not end:
            messagebox.showwarning("Cannot rebuild", "This release's commits are no longer in the repository.")
            return
        if not self.settings.output_dir:
            messagebox.showwarning("Choose an output folder", "Choose where the package should be written.")
            return
        try:
            version = validate_version(release.get("version") or self.version_var.get())
            options = self._options_for(client, version, self.settings.output_dir)
        except (KeyError, ValueError) as error:
            messagebox.showwarning("Check the settings", str(error))
            return
        if not messagebox.askyesno("Rebuild release", f"Rebuild {start[:8]} → {end[:8]} (version {version}) for {client['name']} "
                                   "with the current settings and Update Studio version?\n\n"
                                   "This record is updated and set back to Generated. The old files are kept."):
            return
        self._start_busy(f"Rebuilding {start[:8]} → {end[:8]} for {client['name']}")
        key = (release.get("created_at", ""), release["start"], release["end"])
        threading.Thread(target=self._generate, args=(self.repo, start, end, options, client["name"], key), daemon=True).start()

    def _open_release_folder(self, index: int) -> None:
        release = self._client()["history"][index]
        paths = [Path(item) for item in [release.get("output", "")] + list(release.get("artifacts", [])) if item]
        folder = next((item.parent for item in paths if item.parent.is_dir()), None)
        if folder:
            os.startfile(folder)  # type: ignore[attr-defined]
        else:
            messagebox.showinfo("Folder not found", "The package folder no longer exists. Use Rebuild to make the package again.")

    def _generate(self, repo: Path, start: str, end: str, options: tuple, client_name: str, rebuild: tuple | None = None) -> None:
        try:
            lines, release = build_release(repo, start, end, options, self._append_log)
            self.after(0, self._show_success, "\n".join(lines), repo, start, end, release, client_name, rebuild)
        except Exception as error:
            self.after(0, self._show_error, str(error))

    def _show_success(self, result: str, repo: Path, start: str, end: str, release: dict,
                      client_name: str = "", rebuild: tuple | None = None) -> None:
        if self.repo == repo:
            client = find_client(self.settings, client_name) if client_name else self._client()
            target = next((item for item in (client or {}).get("history", [])
                           if rebuild and (item.get("created_at", ""), item["start"], item["end"]) == rebuild), None)
            if target is not None:
                for key in ("version", "files", "migrations", "output", "artifacts", "kind", "runtime"):
                    target[key] = release[key]
                set_release_status(target, "generated")
                target["notes"] = (target.get("notes", "") + f"\nRebuilt {datetime.now():%Y-%m-%d %H:%M}").strip()
                self._show_history()
            else:
                self.settings.last_start_commit = start
                self.settings.last_end_commit = end
                self._record_release(release, client_name)
            self.save_preferences()
        self._append_log_line("Generation completed")
        self._append_log_line("")
        self._append_log_line(result)
        self._end_busy("Package created and verified")
        self._schedule_summary()
        client = client_name or self.settings.client or "the client"
        messagebox.showinfo("Done", f"Update package created successfully.\n\nIt is recorded in the History tab for {client}. Mark it Installed or Failed there once you hear back.")

    def _reset_log(self) -> None:
        self.result.configure(state="normal")
        self.result.delete("1.0", "end")
        self.result.configure(state="disabled")

    def _append_log(self, message: str) -> None:
        self.after(0, self._append_log_line, message)

    def _append_log_line(self, message: str) -> None:
        self.result.configure(state="normal")
        self.result.insert("end", message + "\n")
        self.result.see("end")
        self.result.configure(state="disabled")

    def _show_error(self, error: str) -> None:
        self._append_log_line(f"FAILED: {error}")
        self._end_busy("Failed")
        messagebox.showerror("Package generation failed", error)


if __name__ == "__main__":
    UpdatePackageApp().mainloop()
