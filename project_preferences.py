"""Per-project preferences for Update Studio.

Settings live in a per-user file (``%APPDATA%\\UpdateStudio\\projects.json``), never inside the
target repository. Each project is keyed by its normalized repository path; when a repository
moves or is cloned again, its settings are found again through the git remote URL.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

STORE_VERSION = 2
RELEASE_STATUSES = ("generated", "installed", "failed")
DEFAULT_CLIENT = "Default"
CLIENT_LANGUAGES = ("", "en", "ar")
PROTECTED_MODES = ("preserve_if_exists", "never_overwrite", "never_delete")
PROTECTED_DEFAULTS = [
    {"path": ".env", "mode": "preserve_if_exists"},
    {"path": "storage/app/**", "mode": "never_overwrite"},
    {"path": "storage/logs/**", "mode": "never_overwrite"},
    {"path": "public/uploads/**", "mode": "never_overwrite"},
    {"path": "public/storage/**", "mode": "never_overwrite"},
    {"path": "database/database.sqlite", "mode": "preserve_if_exists"},
    {"path": "config/local.php", "mode": "preserve_if_exists"},
]


def config_dir() -> Path:
    override = os.environ.get("UPDATE_STUDIO_CONFIG_DIR")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "UpdateStudio"


def project_key(repo: Path | str) -> str:
    """A stable key for a repository path: absolute, forward slashes, case-folded on Windows."""
    path = os.path.normpath(os.path.abspath(str(repo))).replace("\\", "/").rstrip("/")
    return path.lower() if os.name == "nt" else path


def normalize_remote(url: str) -> str:
    url = url.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    for prefix in ("https://", "http://", "ssh://git@", "ssh://", "git@"):
        if url.startswith(prefix):
            url = url[len(prefix):]
            break
    host, separator, path = url.partition(":")
    if separator and "/" not in host:
        url = f"{host}/{path}"
    return url.lower()


@dataclass
class ProjectSettings:
    application: str = ""
    output_dir: str = ""
    destination: str = ""
    profile: str = "Laravel"
    version_variable: str = "APP_VERSION"
    required_env: list[str] = field(default_factory=list)
    language: str = "en"
    health_url: str = ""
    health_status: int = 200
    before_commands: list[str] = field(default_factory=list)
    after_commands: list[str] = field(default_factory=list)
    protected_paths: list[dict] = field(default_factory=lambda: [dict(rule) for rule in PROTECTED_DEFAULTS])
    required_services: list[dict] = field(default_factory=list)
    exclude_build: bool = True
    complete_app: bool = False
    extract: bool = True
    create_exe: bool = True
    # A small .usupdate file opened by the reusable updater, instead of a 30 MB EXE every time.
    small_package: bool = True
    last_start_commit: str = ""
    last_end_commit: str = ""
    # Deployment targets of this project, each {"name", "destination", "history": [release...]}.
    clients: list[dict] = field(default_factory=list)
    client: str = ""

    @classmethod
    def from_dict(cls, data: dict | None) -> "ProjectSettings":
        """Build settings from stored data, ignoring unknown keys and values of the wrong type."""
        settings = cls()
        if not isinstance(data, dict):
            return settings
        for item in fields(cls):
            if item.name not in data:
                continue
            value = data[item.name]
            default = getattr(settings, item.name)
            if isinstance(default, bool):
                if isinstance(value, bool):
                    setattr(settings, item.name, value)
            elif isinstance(default, int):
                try:
                    setattr(settings, item.name, int(value))
                except (TypeError, ValueError):
                    pass
            elif isinstance(default, list):
                if isinstance(value, list):
                    setattr(settings, item.name, list(value))
            elif isinstance(value, str):
                setattr(settings, item.name, value)
        settings.protected_paths = [
            {"path": str(rule["path"]), "mode": rule["mode"]}
            for rule in settings.protected_paths
            if isinstance(rule, dict) and rule.get("path") and rule.get("mode") in PROTECTED_MODES
        ]
        services = []
        for service in settings.required_services:
            try:
                services.append({"name": str(service["name"]), "host": str(service["host"]), "port": int(service["port"])})
            except (KeyError, TypeError, ValueError):
                continue
        settings.required_services = services
        settings.required_env = [str(name) for name in settings.required_env if str(name).strip()]
        settings.before_commands = [str(command) for command in settings.before_commands if str(command).strip()]
        settings.after_commands = [str(command) for command in settings.after_commands if str(command).strip()]
        if data and "small_package" not in data:
            # Saved before small update files existed: send those instead of a 30 MB EXE each time.
            settings.create_exe = False
        settings.clients = clean_clients(settings.clients)
        if not settings.clients and (settings.destination or settings.last_end_commit):
            # Version 1 stores had one destination and the last package per project: they
            # become the project's first client, so its last release is not forgotten.
            history = []
            if settings.last_end_commit:
                history.append(release_entry(settings.last_start_commit, settings.last_end_commit, created_at=""))
            settings.clients = [{"name": DEFAULT_CLIENT, "destination": settings.destination, "history": history}]
        if settings.clients and not find_client(settings, settings.client):
            settings.client = settings.clients[0]["name"]
        return settings

    def to_dict(self) -> dict:
        return asdict(self)


def release_entry(start: str, end: str, version: str = "", files: int = 0, migrations: int = 0,
                  output: str = "", status: str = "generated", created_at: str | None = None) -> dict:
    return {
        "created_at": datetime.now().isoformat(timespec="seconds") if created_at is None else created_at,
        "start": start, "end": end, "version": version, "files": files,
        "migrations": migrations, "output": output, "status": status,
        "status_at": "", "notes": "", "artifacts": [],
        # kind: "update" (.usupdate file), "exe" (self-contained updater) or "zip" (files only);
        # runtime: the updater version the package needs, so we know which updater a client has.
        "kind": "", "runtime": 0,
    }


def clean_clients(clients) -> list[dict]:
    """Keep well-formed clients (unique names) and releases, dropping anything damaged."""
    cleaned, names = [], set()
    for client in clients if isinstance(clients, list) else []:
        if not isinstance(client, dict) or not str(client.get("name", "")).strip():
            continue
        name = str(client["name"]).strip()
        if name.lower() in names:
            continue
        names.add(name.lower())
        history = []
        for release in client.get("history") or []:
            if not isinstance(release, dict) or not release.get("end"):
                continue
            entry = release_entry(str(release.get("start", "")), str(release["end"]), created_at=str(release.get("created_at", "")))
            for key in ("version", "output", "status_at", "notes", "kind"):
                entry[key] = str(release.get(key, ""))
            entry["artifacts"] = [str(path) for path in release.get("artifacts") or [] if str(path).strip()]
            for key in ("files", "migrations", "runtime"):
                try:
                    entry[key] = int(release.get(key, 0))
                except (TypeError, ValueError):
                    pass
            entry["status"] = release.get("status") if release.get("status") in RELEASE_STATUSES else "generated"
            history.append(entry)
        cleaned.append({
            "name": name,
            "destination": str(client.get("destination", "")),
            # Offline clients have no Composer or npm (nor internet): everything ships ready.
            "offline": client.get("offline") is True,
            # Inactive clients (no longer updated) are left out of "Send to all clients".
            "active": client.get("active") is not False,
            # Installer language for this client; "" uses the project's language.
            "language": client.get("language") if client.get("language") in CLIENT_LANGUAGES else "",
            "history": history,
        })
    return cleaned


def find_client(settings: ProjectSettings, name: str) -> dict | None:
    return next((client for client in settings.clients if client["name"].lower() == name.strip().lower()), None)


def add_client(settings: ProjectSettings, name: str, destination: str = "") -> dict:
    name = name.strip()
    if not name:
        raise ValueError("A client needs a name.")
    if find_client(settings, name):
        raise ValueError(f"A client named '{name}' already exists.")
    client = {"name": name, "destination": destination, "offline": False, "active": True, "language": "", "history": []}
    settings.clients.append(client)
    return client


def rename_client(settings: ProjectSettings, old: str, new: str) -> dict:
    client = find_client(settings, old)
    if client is None:
        raise ValueError(f"No client named '{old}'.")
    new = new.strip()
    if not new:
        raise ValueError("A client needs a name.")
    other = find_client(settings, new)
    if other is not None and other is not client:
        raise ValueError(f"A client named '{new}' already exists.")
    if settings.client.lower() == client["name"].lower():
        settings.client = new
    client["name"] = new
    return client


def remove_client(settings: ProjectSettings, name: str) -> None:
    """Remove a client and its history; the first remaining client becomes the selected one."""
    client = find_client(settings, name)
    if client is None:
        raise ValueError(f"No client named '{name}'.")
    settings.clients.remove(client)
    if settings.client.lower() == client["name"].lower():
        settings.client = settings.clients[0]["name"] if settings.clients else ""


def last_release(client: dict | None) -> dict | None:
    """What the client last received: its newest installed release, else its newest not failed."""
    history = (client or {}).get("history", [])
    for wanted in (("installed",), ("installed", "generated")):
        for release in reversed(history):
            if release["status"] in wanted:
                return release
    return None


def set_release_status(release: dict, status: str) -> None:
    if status not in RELEASE_STATUSES:
        raise ValueError(f"Unknown release status: {status}")
    release["status"] = status
    release["status_at"] = datetime.now().isoformat(timespec="seconds")


def client_runtime(client: dict | None) -> int:
    """Newest updater version the client is known to have: from packages marked installed."""
    return max((release.get("runtime", 0) for release in (client or {}).get("history", [])
                if release["status"] == "installed" and release.get("kind") in {"update", "exe"}), default=0)


class PreferencesStore:
    """Reads and writes ``projects.json``. Every save is atomic, and a damaged file is kept aside."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "projects.json"
        self.data = self._load()

    def _load(self) -> dict:
        empty = {"version": STORE_VERSION, "last_project": "", "projects": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return empty
        except (OSError, ValueError):
            try:
                self.path.replace(self.path.with_suffix(".damaged.json"))
            except OSError:
                pass
            return empty
        if not isinstance(data, dict) or not isinstance(data.get("projects"), dict):
            return empty
        # Version 1 entries are migrated by ProjectSettings.from_dict when read.
        data["version"] = STORE_VERSION
        data.setdefault("last_project", "")
        return data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(prefix="projects-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(self.data, file, ensure_ascii=False, indent=2)
            os.replace(temp, self.path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise

    def _find(self, repo: Path | str, remote: str = "") -> str | None:
        key = project_key(repo)
        if key in self.data["projects"]:
            return key
        wanted = normalize_remote(remote) if remote else ""
        if wanted:
            for other_key, entry in self.data["projects"].items():
                if entry.get("remote") and normalize_remote(entry["remote"]) == wanted:
                    return other_key
        return None

    def has(self, repo: Path | str, remote: str = "") -> bool:
        return self._find(repo, remote) is not None

    def get(self, repo: Path | str, remote: str = "") -> ProjectSettings:
        key = self._find(repo, remote)
        return ProjectSettings.from_dict(self.data["projects"][key].get("settings") if key else None)

    def put(self, repo: Path | str, settings: ProjectSettings, remote: str = "", name: str = "") -> None:
        key = project_key(repo)
        old_key = self._find(repo, remote)
        if old_key and old_key != key and not Path(self.data["projects"][old_key].get("repo", "")).is_dir():
            # The repository moved: carry its settings to the new path instead of keeping both.
            self.data["projects"].pop(old_key, None)
        self.data["projects"][key] = {
            "repo": str(repo),
            "remote": remote,
            "name": name or Path(str(repo)).name,
            "updated_at": datetime.now().isoformat(timespec="microseconds"),
            "settings": settings.to_dict(),
        }
        self.data["last_project"] = key
        self.save()

    def forget(self, repo: Path | str) -> None:
        if self.data["projects"].pop(project_key(repo), None) is not None:
            self.save()

    def last_project(self) -> str:
        entry = self.data["projects"].get(self.data.get("last_project", ""))
        return entry["repo"] if entry else ""

    def recent(self) -> list[tuple[str, str]]:
        """(name, repo path) of every known project, most recently used first."""
        entries = sorted(self.data["projects"].values(), key=lambda entry: entry.get("updated_at", ""), reverse=True)
        return [(entry.get("name") or Path(entry["repo"]).name, entry["repo"]) for entry in entries if entry.get("repo")]
