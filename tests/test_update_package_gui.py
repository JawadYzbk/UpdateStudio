import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from update_package_gui import package_manifest, package_outputs, write_package_file
from update_package_gui import DEPLOYMENT_PRESETS, changed_paths, create_package, deployment_analysis, detect_version, find_repo, validate_destination, validate_env_variable, validate_version
import updater_runtime
from updater_runtime import (
    DeploymentError,
    apply_update,
    command_selected_by_default,
    deployment_summary,
    deploy_update,
    installer_text,
    latest_database_backup,
    base_check,
    install_updater_copy,
    interrupted_update,
    recover_interrupted,
    load_package_file,
    locate_package,
    migrations_started,
    read_env_values,
    rollback_from,
    validate_environment,
)


class UpdatePackageGuiTest(unittest.TestCase):
    def test_current_repository_is_detected(self):
        repo = find_repo(Path(__file__).resolve().parent)

        self.assertEqual(repo, Path(__file__).resolve().parents[1])

    def test_inclusive_range_packages_full_files_and_reports_deletions(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            output = Path(temp) / "output"
            repo.mkdir()

            def run(*args: str) -> str:
                return subprocess.run(
                    ["git", *args], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()

            run("init")
            run("config", "user.name", "Test")
            run("config", "user.email", "test@example.com")
            (repo / "old.txt").write_text("old", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "first")
            (repo / "new.txt").write_text("complete file", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "second")
            start = run("rev-parse", "HEAD")
            (repo / "old.txt").unlink()
            run("add", "-A")
            run("commit", "-m", "third")
            end = run("rev-parse", "HEAD")

            included, deleted = changed_paths(repo, start, end)
            self.assertEqual(included, ["new.txt"])
            self.assertEqual(deleted, ["old.txt"])

            zip_path, folder, delete_manifest, count = create_package(
                repo, output, start, end, exclude_build=True, extract=True
            )
            self.assertTrue(zip_path.is_file())
            self.assertEqual(count, 1)
            self.assertEqual((folder / "new.txt").read_text(encoding="utf-8"), "complete file")
            self.assertEqual(delete_manifest.read_text(encoding="utf-8"), "old.txt\n")

    def test_updater_backs_up_applies_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installation = root / "installation"
            installation.mkdir()
            (installation / "changed.txt").write_text("before", encoding="utf-8")
            (installation / "deleted.txt").write_text("restore me", encoding="utf-8")
            payload = root / "payload.zip"
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr("added.txt", "new")
                archive.writestr("changed.txt", "after")
            manifest = {
                "package_id": "test-update",
                "included": ["added.txt", "changed.txt"],
                "deleted": ["deleted.txt"],
            }

            backup = apply_update(installation, payload, manifest)
            self.assertEqual((installation / "changed.txt").read_text(encoding="utf-8"), "after")
            self.assertEqual((installation / "added.txt").read_text(encoding="utf-8"), "new")
            self.assertFalse((installation / "deleted.txt").exists())

            rollback_from(installation, backup)
            self.assertEqual((installation / "changed.txt").read_text(encoding="utf-8"), "before")
            self.assertFalse((installation / "added.txt").exists())
            self.assertEqual((installation / "deleted.txt").read_text(encoding="utf-8"), "restore me")

    def test_build_directory_is_replaced_and_restored_as_a_unit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installation = root / "installation"
            old_build = installation / "public" / "build"
            old_build.mkdir(parents=True)
            (old_build / "old-hash.js").write_text("old", encoding="utf-8")
            payload = root / "payload.zip"
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr("public/build/new-hash.js", "new")
                archive.writestr("public/build/manifest.json", "{}")
            manifest = {
                "package_id": "build-replacement",
                "included": ["public/build/manifest.json", "public/build/new-hash.js"],
                "deleted": [],
                "replace_directories": ["public/build"],
            }

            backup = apply_update(installation, payload, manifest)

            self.assertFalse((old_build / "old-hash.js").exists())
            self.assertEqual((old_build / "new-hash.js").read_text(encoding="utf-8"), "new")
            rollback_from(installation, backup)
            self.assertEqual((old_build / "old-hash.js").read_text(encoding="utf-8"), "old")
            self.assertFalse((old_build / "new-hash.js").exists())

    def test_package_includes_ignored_working_build_when_requested(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            output = Path(temp) / "output"
            repo.mkdir()

            def run(*args: str) -> str:
                return subprocess.run(
                    ["git", *args], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()

            run("init")
            run("config", "user.name", "Test")
            run("config", "user.email", "test@example.com")
            (repo / ".gitignore").write_text("/public/build\n", encoding="utf-8")
            (repo / "app.txt").write_text("app", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "release")
            commit = run("rev-parse", "HEAD")
            build = repo / "public" / "build"
            build.mkdir(parents=True)
            (build / "manifest.json").write_text("{}", encoding="utf-8")

            zip_path, _, _, _ = create_package(
                repo, output, commit, commit, exclude_build=False, extract=False
            )
            with zipfile.ZipFile(zip_path) as archive:
                self.assertIn("public/build/manifest.json", archive.namelist())

    def test_complete_package_includes_dependencies_but_not_local_data(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            output = Path(temp) / "output"
            repo.mkdir()

            def run(*args: str) -> str:
                return subprocess.run(
                    ["git", *args], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()

            run("init")
            run("config", "user.name", "Test")
            run("config", "user.email", "test@example.com")
            (repo / ".gitignore").write_text("/vendor\n/node_modules\n", encoding="utf-8")
            (repo / "app.txt").write_text("app", encoding="utf-8")
            (repo / "storage" / "logs").mkdir(parents=True)
            (repo / "storage" / "logs" / "app.log").write_text("private", encoding="utf-8")
            (repo / ".env").write_text("APP_KEY=secret", encoding="utf-8")
            (repo / ".env.production").write_text("APP_KEY=production-secret", encoding="utf-8")
            (repo / ".env.example").write_text("APP_KEY=", encoding="utf-8")
            (repo / "config").mkdir()
            (repo / "config" / "local.php").write_text("local config", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "release")
            commit = run("rev-parse", "HEAD")
            (repo / "vendor").mkdir()
            (repo / "vendor" / "autoload.php").write_text("autoload", encoding="utf-8")
            (repo / "node_modules" / "package").mkdir(parents=True)
            (repo / "node_modules" / "package" / "index.js").write_text("module", encoding="utf-8")

            zip_path, _, _, _ = create_package(
                repo, output, commit, commit, exclude_build=True, extract=False, complete_app=True
            )

            with zipfile.ZipFile(zip_path) as archive:
                names = archive.namelist()
            self.assertIn("app.txt", names)
            self.assertIn("vendor/autoload.php", names)
            self.assertIn("node_modules/package/index.js", names)
            self.assertIn(".env.example", names)
            self.assertNotIn(".env", names)
            self.assertNotIn(".env.production", names)
            self.assertNotIn("config/local.php", names)
            self.assertFalse(any(name.startswith("storage/") for name in names))

    def test_export_ignore_files_are_still_packaged(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            output = Path(temp) / "output"
            repo.mkdir()

            def run(*args: str) -> str:
                return subprocess.run(
                    ["git", *args], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()

            run("init")
            run("config", "user.name", "Test")
            run("config", "user.email", "test@example.com")
            (repo / ".gitattributes").write_text(
                ".gitattributes export-ignore\ntests/ export-ignore\n",
                encoding="utf-8",
            )
            (repo / "app.txt").write_text("app", encoding="utf-8")
            (repo / "tests").mkdir()
            (repo / "tests" / "test.php").write_text("<?php", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "initial")
            start = run("rev-parse", "HEAD")

            (repo / "app.txt").write_text("v2", encoding="utf-8")
            (repo / "tests" / "test.php").write_text("<?php // v2", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "update")
            end = run("rev-parse", "HEAD")

            zip_path, _, _, count = create_package(
                repo, output, start, end, exclude_build=True, extract=False
            )

            with zipfile.ZipFile(zip_path) as archive:
                names = archive.namelist()
            self.assertIn("app.txt", names)
            self.assertIn("tests/test.php", names)
            self.assertIn(".gitattributes", names)
            self.assertEqual(count, 3)

    def test_web_deployment_protects_local_data_and_writes_metadata_and_log(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installation = root / "app"
            installation.mkdir()
            (installation / ".env").write_text('APP_KEY=local-secret\nFRONTEND_VERSION="1.0.0"\nEMPTY=\n', encoding="utf-8")
            (installation / "uploads").mkdir()
            (installation / "uploads" / "photo.jpg").write_text("local", encoding="utf-8")
            payload = root / "payload.zip"
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr(".env", "APP_KEY=package-secret\n")
                archive.writestr("app.txt", "deployed")
                archive.writestr("uploads/photo.jpg", "package")
            manifest = {
                "package_id": "web-1",
                "title": "Test App",
                "version": "2.0.0",
                "end": "abcdef123456",
                "included": [".env", "app.txt", "uploads/photo.jpg"],
                "deleted": [],
                "profile": {
                    "application": "Test App",
                    "version_variable": "FRONTEND_VERSION",
                    "required_env": ["APP_KEY"],
                    "before_commands": [],
                    "after_commands": [],
                    "protected_paths": [
                        {"path": ".env", "mode": "preserve_if_exists"},
                        {"path": "uploads/**", "mode": "never_overwrite"},
                    ],
                },
            }

            progress = []
            backup, log = deploy_update(installation, payload, manifest, progress.append)

            self.assertTrue(backup.is_dir())
            self.assertTrue(log.is_file())
            self.assertTrue(any("Installing: app.txt" in line for line in progress))
            self.assertEqual((installation / ".env").read_text(encoding="utf-8"), 'APP_KEY=local-secret\nFRONTEND_VERSION="2.0.0"\nEMPTY=\n')
            self.assertEqual((installation / "uploads" / "photo.jpg").read_text(encoding="utf-8"), "local")
            self.assertEqual((installation / "app.txt").read_text(encoding="utf-8"), "deployed")
            metadata = (installation / ".update_studio" / "deployment.json").read_text(encoding="utf-8")
            self.assertIn('"version": "2.0.0"', metadata)
            self.assertEqual(validate_environment(installation, manifest), [])

            rollback_from(installation, backup)
            self.assertFalse((installation / ".update_studio" / "deployment.json").exists())
            self.assertIn('FRONTEND_VERSION="1.0.0"', (installation / ".env").read_text(encoding="utf-8"))

    def test_version_is_taken_from_the_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)

            def run(*args: str) -> str:
                return subprocess.run(
                    ["git", *args], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()

            run("init")
            run("config", "user.name", "Test")
            run("config", "user.email", "test@example.com")
            (repo / "readme.txt").write_text("no version yet", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "first")
            self.assertEqual(detect_version(repo, run("rev-parse", "HEAD")), ("", ""))

            (repo / "package.json").write_text('{"version": "1.6.0"}', encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "manifest")
            self.assertEqual(detect_version(repo, run("rev-parse", "HEAD")), ("1.6.0", "package.json"))

            (repo / "package.json").write_text('{"version": "1.7.0"}', encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "chore(release): v1.7.0")
            run("tag", "-a", "v1.7.0", "-m", "v1.7.0")
            release = run("rev-parse", "HEAD")
            self.assertEqual(detect_version(repo, release), ("1.7.0", "release tag v1.7.0"))

            (repo / "readme.txt").write_text("after the release", encoding="utf-8")
            run("add", ".")
            run("commit", "-m", "feat: unreleased work")
            head = run("rev-parse", "HEAD")
            version, source = detect_version(repo, head)
            self.assertEqual(version, f"1.7.0+1.g{head[:7]}")
            self.assertIn("not a release", source)
            self.assertEqual(validate_version(version), version)

            # An older commit keeps the version it had, not the newest one.
            self.assertEqual(detect_version(repo, release)[0], "1.7.0")

    def test_application_version_requires_semver(self):
        self.assertEqual(validate_version(" 2.7.0-beta.1 "), "2.7.0-beta.1")
        for invalid in ("", "2.7", "v2.7.0", "2.07.0", "2.7.0 unsafe"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_version(invalid)

    def test_version_environment_variable_name_is_validated(self):
        self.assertEqual(validate_env_variable(" FRONTEND_VERSION "), "FRONTEND_VERSION")
        for invalid in ("", "APP-VERSION", "1APP_VERSION", "APP VERSION", "APP_VERSION="):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_env_variable(invalid)

    def test_default_destination_requires_an_absolute_path(self):
        self.assertEqual(validate_destination(""), "")
        self.assertEqual(validate_destination(" C:\\inetpub\\wwwroot\\app "), "C:\\inetpub\\wwwroot\\app")
        with self.assertRaises(ValueError):
            validate_destination("deployments/app")

    def test_arabic_installer_uses_deployment_specific_wording(self):
        self.assertEqual(installer_text("ar", "install"), "تثبيت التحديث")
        self.assertIn("استعادة", installer_text("ar", "rollback"))
        self.assertEqual(installer_text("ar", "about_heading"), "بيئة تشغيل التطبيق")
        self.assertEqual(installer_text("ar", "copy"), "نسخ")
        self.assertEqual(installer_text("unsupported", "install"), "Install update")

        with tempfile.TemporaryDirectory() as temp:
            summary = deployment_summary(Path(temp), {
                "version": "2.7.0", "end": "abcdef123456", "included": ["public/build/app.js"],
                "deleted": [], "changes": {"modified": 2, "added": 1}, "warnings": [],
                "migrations": ["database/migrations/2026_07_14_create_reports_table.php"],
            }, "ar")
        self.assertIn("الإصدار الجديد", summary)
        self.assertIn("\u200e2.7.0 (abcdef12)\u200e", summary)
        self.assertIn("سيتم استبدال ملفات الواجهة", summary)
        self.assertIn("\n• \u200e2026_07_14_create_reports_table.php\u200e", summary)

    def test_failed_health_check_rolls_back_files_and_allows_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installation = root / "app"
            installation.mkdir()
            (installation / "app.txt").write_text("before", encoding="utf-8")
            payload = root / "payload.zip"
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr("app.txt", "after")
            manifest = {
                "package_id": "health-failure",
                "included": ["app.txt"],
                "deleted": [],
                "profile": {
                    "before_commands": [],
                    "after_commands": [],
                    "health_url": "http://127.0.0.1:1/health",
                },
            }

            with self.assertRaises(DeploymentError):
                deploy_update(installation, payload, manifest)

            self.assertEqual((installation / "app.txt").read_text(encoding="utf-8"), "before")
            self.assertFalse((installation / ".update_backups" / "health-failure").exists())

    def test_dependency_and_migration_analysis_warns_about_excluded_assets(self):
        migrations, dependencies, warnings = deployment_analysis(
            ["composer.lock", "package.json", "database/migrations/2026_01_01_create_items.php"],
            exclude_build=True,
        )

        self.assertEqual(migrations, ["database/migrations/2026_01_01_create_items.php"])
        self.assertEqual(dependencies, ["composer.lock", "package.json"])
        self.assertTrue(any("public/build" in warning for warning in warnings))

    def test_deployment_commands_default_only_when_relevant(self):
        manifest = {
            "dependencies": ["composer.lock", "package-lock.json"],
            "migrations": ["database/migrations/new.php"],
            "included": ["composer.lock", "package-lock.json"],
        }

        self.assertTrue(command_selected_by_default("composer install --no-dev", manifest))
        self.assertTrue(command_selected_by_default("npm ci", manifest))
        self.assertTrue(command_selected_by_default("npm run build", manifest))
        self.assertTrue(command_selected_by_default("php artisan migrate --force", manifest))

        manifest["included"].extend(["vendor/autoload.php", "node_modules/package/index.js"])
        self.assertFalse(command_selected_by_default("composer install --no-dev", manifest))
        self.assertFalse(command_selected_by_default("npm ci", manifest))
        self.assertTrue(command_selected_by_default("npm run build", manifest))

        manifest["included"].append("public/build/manifest.json")
        self.assertFalse(command_selected_by_default("npm ci", manifest))
        self.assertFalse(command_selected_by_default("npm run build", manifest))
        self.assertTrue(command_selected_by_default("php artisan config:cache", manifest))
        self.assertTrue(command_selected_by_default("php artisan optimize", manifest))

    def test_laravel_presets_rebuild_all_caches_after_clearing(self):
        # optimize:clear also wipes package caches (Filament components, Blade icons);
        # `php artisan optimize` must follow it so they are rebuilt before going live.
        for name in ("Laravel", "Laravel + Reverb"):
            with self.subTest(preset=name):
                commands = DEPLOYMENT_PRESETS[name]["after_commands"]
                self.assertIn("php artisan optimize", commands)
                clear = commands.index("php artisan optimize:clear")
                optimize = commands.index("php artisan optimize")
                self.assertLess(clear, optimize)
                self.assertLess(optimize, commands.index("php artisan up"))
                self.assertGreater(optimize, commands.index("php artisan migrate --force"))


FAKE_ARTISAN = """
import sys
from pathlib import Path
mode = Path("artisan-mode.txt").read_text().strip()
if sys.argv[1:2] != ["migrate"]:
    print("ran", " ".join(sys.argv[1:]))
    sys.exit(0)
if mode == "stale-cache" and Path("bootstrap/cache/config.php").exists():
    mode = "boot-crash"
if mode == "boot-crash":
    print("include(vendor/composer/../../app/Providers/ReleaseNotesServiceProvider.php): Failed to open stream: No such file or directory")
    sys.exit(1)
print("   INFO  Running migrations.")
if Path("database/database.sqlite").exists():
    Path("database/database.sqlite").write_text("migrated")
if mode == "partial":
    print("  2026_12_01_000000_create_things_table ........ 3.10ms FAIL")
    sys.exit(1)
print("  2026_12_01_000000_create_things_table ........ 3.10ms DONE")
"""


class SmallPackageFileTest(unittest.TestCase):
    def make_zip(self, root: Path) -> Path:
        zip_path = root / "update-aaaa-bbbb.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("app.txt", "after")
        return zip_path

    def test_update_file_round_trips_and_installs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            zip_path = self.make_zip(root)
            manifest = package_manifest(zip_path, None, "a" * 40, "b" * 40, {"before_commands": [], "after_commands": []}, "1.2.3")
            package = write_package_file(root, zip_path, manifest)
            self.assertEqual(package.suffix, ".usupdate")
            loaded, payload = load_package_file(package, root / "work")
            self.assertEqual(loaded["version"], "1.2.3")
            self.assertEqual(loaded["runtime_version"], updater_runtime.RUNTIME_VERSION)
            installation = root / "app"
            installation.mkdir()
            (installation / "app.txt").write_text("before", encoding="utf-8")
            deploy_update(installation, payload, loaded)
            self.assertEqual((installation / "app.txt").read_text(encoding="utf-8"), "after")
            self.assertIn(f'"runtime_version": {updater_runtime.RUNTIME_VERSION}', (installation / ".update_studio" / "deployment.json").read_text(encoding="utf-8"))

    def test_damaged_or_too_new_update_files_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            zip_path = self.make_zip(root)
            manifest = package_manifest(zip_path, None, "a" * 40, "b" * 40, {}, "1.0.0")
            good = write_package_file(root, zip_path, manifest)
            damaged = root / "damaged.usupdate"
            with zipfile.ZipFile(good) as source, zipfile.ZipFile(damaged, "w") as target:
                target.writestr("update_manifest.json", source.read("update_manifest.json"))
                target.writestr("payload.zip", b"not the payload")
            with self.assertRaisesRegex(ValueError, "checksum"):
                load_package_file(damaged, root / "w1")
            newer = root / "newer.usupdate"
            with zipfile.ZipFile(newer, "w") as target:
                target.writestr("update_manifest.json", json.dumps(dict(manifest, runtime_version=99)))
                target.write(zip_path, "payload.zip")
            with self.assertRaisesRegex(ValueError, "newer updater"):
                load_package_file(newer, root / "w2")
            (root / "junk.usupdate").write_text("nope", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not a valid update file"):
                load_package_file(root / "junk.usupdate", root / "w3")

    def test_always_one_file_to_send(self):
        current = updater_runtime.RUNTIME_VERSION
        self.assertEqual(package_outputs(True, False, 0), (False, True))  # first time: one EXE
        self.assertEqual(package_outputs(True, False, current - 1), (False, True))  # old updater: EXE
        self.assertEqual(package_outputs(True, False, current), (True, False))  # has the updater: small file
        self.assertEqual(package_outputs(False, True, current), (False, True))
        self.assertEqual(package_outputs(False, False, current), (False, False))  # files only

    def test_first_exe_installs_itself_as_the_updater_once(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = root / "Downloads" / "App-Updater-1.exe"
            first.parent.mkdir()
            first.write_bytes(b"first updater")
            old = os.environ.get("LOCALAPPDATA")
            os.environ["LOCALAPPDATA"] = str(root / "local")
            try:
                installed = install_updater_copy(first)
                self.assertEqual(installed, root / "local" / "UpdateStudio" / "Updater" / "UpdateStudio-Updater.exe")
                self.assertEqual(installed.read_bytes(), b"first updater")
                second = root / "Downloads" / "App-Updater-2.exe"
                second.write_bytes(b"second, same version")
                self.assertEqual(install_updater_copy(second).read_bytes(), b"first updater")  # same version: kept
                self.assertEqual(install_updater_copy(installed), installed)  # running the copy itself
                (installed.parent / "runtime_version.txt").write_text("1", encoding="utf-8")
                self.assertEqual(install_updater_copy(second).read_bytes(), b"second, same version")  # older copy replaced
            finally:
                if old is None:
                    os.environ.pop("LOCALAPPDATA", None)
                else:
                    os.environ["LOCALAPPDATA"] = old

    def test_updater_finds_the_update_to_open(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self.assertIsNone(locate_package(["updater.exe"], folder))
            older, newer = folder / "older.usupdate", folder / "newer.usupdate"
            older.write_text("x", encoding="utf-8")
            newer.write_text("x", encoding="utf-8")
            os.utime(older, (1, 1))
            self.assertEqual(locate_package(["updater.exe"], folder), newer)
            self.assertEqual(locate_package(["updater.exe", str(older)], folder), older)


class VersionCheckAndRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        zip_path = root / "update-aaaa-bbbb.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("app.txt", "after")
        manifest = package_manifest(zip_path, None, "s" * 40, "e" * 40, {"before_commands": [], "after_commands": []}, "2.0.0", base="b" * 40)
        self.manifest, self.payload = load_package_file(write_package_file(root, zip_path, manifest), root / "work")
        self.app = root / "app"
        (self.app / ".update_studio").mkdir(parents=True)
        (self.app / "app.txt").write_text("before", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def installed(self, commit):
        (self.app / ".update_studio" / "deployment.json").write_text(json.dumps({"commit": commit, "version": "1.0.0"}), encoding="utf-8")

    def test_package_for_another_version_is_refused_unless_forced(self):
        self.assertEqual(self.manifest["base"], "b" * 40)
        self.installed("c" * 40)
        kind, message = base_check(self.app, self.manifest)
        self.assertEqual(kind, "mismatch")
        self.assertIn("cccccccc", message)
        with self.assertRaisesRegex(DeploymentError, "mix two versions"):
            deploy_update(self.app, self.payload, self.manifest)
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "before")
        self.assertIsNone(interrupted_update(self.app))
        deploy_update(self.app, self.payload, self.manifest, force=True)
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "after")
        self.assertEqual(base_check(self.app, self.manifest)[0], "installed")

    def test_matching_or_unknown_installed_version_fits(self):
        self.assertEqual(base_check(self.app, self.manifest), ("", ""))  # no record: cannot check
        self.installed("b" * 40)
        self.assertEqual(base_check(self.app, self.manifest), ("", ""))
        self.assertEqual(base_check(self.app, dict(self.manifest, base="")), ("", ""))  # complete app
        deploy_update(self.app, self.payload, self.manifest)
        self.assertEqual(json.loads((self.app / ".update_studio" / "deployment.json").read_text(encoding="utf-8"))["commit"], "e" * 40)
        self.assertIsNone(interrupted_update(self.app))

    def cut_power_during_update(self):
        original = updater_runtime.write_deployment_metadata
        def power_cut(*args, **kwargs):
            raise SystemExit("power cut")  # not an Exception: no rollback runs, like a real power failure
        updater_runtime.write_deployment_metadata = power_cut
        try:
            with self.assertRaises(SystemExit):
                deploy_update(self.app, self.payload, self.manifest)
        finally:
            updater_runtime.write_deployment_metadata = original

    def test_unfinished_update_is_found_blocked_and_undone(self):
        self.installed("b" * 40)
        self.cut_power_during_update()
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "after")  # half way
        marker = interrupted_update(self.app)
        self.assertEqual((marker["package_id"], marker["stage"]), (self.manifest["package_id"], "commands"))
        with self.assertRaisesRegex(DeploymentError, "did not finish"):
            deploy_update(self.app, self.payload, self.manifest)
        log = updater_runtime.DeploymentLog(self.app)
        self.assertEqual(recover_interrupted(self.app, log), "restored")
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "before")
        self.assertIsNone(interrupted_update(self.app))
        self.assertFalse((self.app / updater_runtime.BACKUP_DIR / self.manifest["package_id"]).exists())
        self.assertEqual(recover_interrupted(self.app, log), "nothing")
        deploy_update(self.app, self.payload, self.manifest)  # and the update installs normally afterwards
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "after")

    def test_update_that_finished_before_the_cut_is_left_alone(self):
        self.installed("b" * 40)
        deploy_update(self.app, self.payload, self.manifest)
        updater_runtime._write_marker(self.app, {"package_id": self.manifest["package_id"], "end": "e" * 40, "stage": "commands"})
        self.assertEqual(recover_interrupted(self.app, updater_runtime.DeploymentLog(self.app)), "finished")
        self.assertEqual((self.app / "app.txt").read_text(encoding="utf-8"), "after")
        self.assertIsNone(interrupted_update(self.app))


class LaravelDeploymentTest(unittest.TestCase):
    def deploy(self, mode: str, laravel: bool = True, commands: list[str] | None = None, artisan_file: bool = True, env: str = "", sqlite: bool = False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        installation = root / "app"
        cache = installation / "bootstrap" / "cache"
        cache.mkdir(parents=True)
        for name in ("config.php", "services.php", "packages.php", "routes-v7.php", "events.php"):
            (cache / name).write_text("<?php return [];", encoding="utf-8")
        (cache / ".gitignore").write_text("*\n!.gitignore\n", encoding="utf-8")
        if artisan_file:
            (installation / "artisan").write_text(FAKE_ARTISAN, encoding="utf-8")
        (installation / "artisan-mode.txt").write_text(mode, encoding="utf-8")
        (installation / "app.txt").write_text("before", encoding="utf-8")
        if env:
            (installation / ".env").write_text(env, encoding="utf-8")
        if sqlite:
            (installation / "database").mkdir()
            (installation / "database" / "database.sqlite").write_text("original", encoding="utf-8")
        payload = root / "payload.zip"
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("app.txt", "after")
        manifest = {
            "package_id": f"laravel-{mode}",
            "included": ["app.txt"],
            "deleted": [],
            "migrations": ["database/migrations/2026_12_01_000000_create_things_table.php"],
            "profile": {
                **({"laravel": True} if laravel else {}),
                "before_commands": [],
                "after_commands": [
                    command.replace("php artisan", f'"{sys.executable}" artisan')
                    for command in (["php artisan migrate --force"] if commands is None else commands)
                ],
            },
        }
        progress = []
        try:
            deploy_update(installation, payload, manifest, progress.append)
            return installation, None, progress
        except DeploymentError as error:
            return installation, error, progress

    def test_stale_bootstrap_cache_is_deleted_before_artisan_runs(self):
        installation, error, progress = self.deploy("stale-cache")

        self.assertIsNone(error)
        cache = installation / "bootstrap" / "cache"
        self.assertEqual(sorted(path.name for path in cache.iterdir()), [".gitignore"])
        self.assertTrue(any("Cleared cached bootstrap files" in line for line in progress))
        self.assertEqual((installation / "app.txt").read_text(encoding="utf-8"), "after")

    def test_custom_recipe_on_a_laravel_app_also_clears_the_cache(self):
        # SandokTa3adod uses the Custom recipe (offline clients: no composer, no npm).
        commands = ["php artisan migrate --force", "php artisan db:seed --class=AdminUserSeeder --force", "php artisan optimize:clear", "php artisan optimize", "php artisan up"]
        installation, error, progress = self.deploy("stale-cache", laravel=False, commands=commands)

        self.assertIsNone(error)
        self.assertFalse((installation / "bootstrap" / "cache" / "config.php").exists())
        self.assertTrue(any("ran db:seed --class=AdminUserSeeder --force" in line for line in progress))

    def test_non_laravel_apps_leave_bootstrap_cache_alone(self):
        installation, error, _ = self.deploy("ok", laravel=False, commands=[], artisan_file=False)

        self.assertIsNone(error)
        self.assertTrue((installation / "bootstrap" / "cache" / "config.php").is_file())

    def test_migrate_that_crashes_while_booting_does_not_claim_database_changes(self):
        installation, error, progress = self.deploy("boot-crash")

        self.assertIsNotNone(error)
        self.assertFalse(error.database_applied)
        self.assertNotIn("already applied", str(error))
        self.assertIn("No database migrations were run", str(error))
        self.assertFalse(any("manual database review" in line for line in progress))
        self.assertEqual((installation / "app.txt").read_text(encoding="utf-8"), "before")
        self.assertFalse((installation / ".update_backups" / "laravel-boot-crash").exists())

    def test_migrate_that_fails_midway_reports_database_review(self):
        installation, error, _ = self.deploy("partial")

        self.assertIsNotNone(error)
        self.assertTrue(error.database_applied)
        self.assertIn("manual database review may be required", str(error))
        self.assertEqual((installation / "app.txt").read_text(encoding="utf-8"), "before")

    def test_sqlite_database_is_backed_up_and_restored_when_migrations_fail(self):
        installation, error, progress = self.deploy("partial", env="DB_CONNECTION=sqlite\n", sqlite=True)

        self.assertIsNotNone(error)
        self.assertIn("database was restored", str(error))
        self.assertNotIn("manual database review", str(error))
        self.assertEqual((installation / "database" / "database.sqlite").read_text(encoding="utf-8"), "original")
        backups = list((installation / ".update_studio" / "db-backups").glob("laravel-partial-*.sqlite"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(latest_database_backup(installation, "laravel-partial"), backups[0])

    def test_successful_update_keeps_the_migrated_sqlite_database(self):
        installation, error, _ = self.deploy("ok", env="DB_CONNECTION=sqlite\n", sqlite=True)

        self.assertIsNone(error)
        self.assertEqual((installation / "database" / "database.sqlite").read_text(encoding="utf-8"), "migrated")

    def fake_mysql_tools(self, dump_fails: bool = False) -> Path:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        record = folder / "calls.log"
        (folder / "dump.py").write_text(
            "import sys\n"
            f"open({str(record)!r}, 'a').write('DUMP ' + ' '.join(sys.argv[1:]) + '\\n')\n"
            + ("sys.stderr.write('Access denied'); sys.exit(2)\n" if dump_fails else "")
            + "path = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--result-file='))\n"
            "open(path, 'w').write('CREATE TABLE users (id int);')\n",
            encoding="utf-8",
        )
        (folder / "mysql.py").write_text(
            "import sys\n"
            f"log = open({str(record)!r}, 'a')\n"
            "args = sys.argv[1:]\n"
            "if '-e' in args:\n"
            "    sql = args[args.index('-e') + 1]\n"
            "    if sql.startswith('SELECT'):\n"
            "        print('users\\tBASE TABLE'); print('things\\tBASE TABLE'); print('report_view\\tVIEW')\n"
            "    else:\n"
            "        log.write('EXEC ' + sql + '\\n')\n"
            "else:\n"
            "    log.write('IMPORT ' + sys.stdin.read() + '\\n')\n",
            encoding="utf-8",
        )
        updater_runtime.MYSQL_TOOLS.update({
            "mysqldump": [sys.executable, str(folder / "dump.py")],
            "mysql": [sys.executable, str(folder / "mysql.py")],
        })
        self.addCleanup(updater_runtime.MYSQL_TOOLS.clear)
        return record

    MYSQL_ENV = 'DB_CONNECTION=mysql\nDB_HOST=127.0.0.1\nDB_PORT=3306\nDB_DATABASE=sdae\nDB_USERNAME=root\nDB_PASSWORD="s3cret pass"\n'

    def test_mysql_database_is_dumped_and_restored_without_the_password_on_the_command_line(self):
        record = self.fake_mysql_tools()
        installation, error, _ = self.deploy("partial", env=self.MYSQL_ENV)

        self.assertIsNotNone(error)
        self.assertIn("database was restored", str(error))
        calls = record.read_text(encoding="utf-8")
        self.assertIn("--single-transaction", calls)
        self.assertNotIn("s3cret", calls)
        self.assertIn("DROP TABLE IF EXISTS `things`;", calls)
        self.assertIn("DROP VIEW IF EXISTS `report_view`;", calls)
        self.assertIn("IMPORT CREATE TABLE users (id int);", calls)
        self.assertLess(calls.index("EXEC"), calls.index("IMPORT"))

    def test_failed_database_backup_refuses_the_update_before_changing_files(self):
        self.fake_mysql_tools(dump_fails=True)
        installation, error, _ = self.deploy("ok", env=self.MYSQL_ENV)

        self.assertIsNotNone(error)
        self.assertIn("Database backup failed, so nothing was changed", str(error))
        self.assertEqual((installation / "app.txt").read_text(encoding="utf-8"), "before")
        self.assertFalse((installation / ".update_backups" / "laravel-ok").exists())

    def test_env_values_are_read_like_laravel(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / ".env"
            path.write_text('A=plain\nB="quoted # not a comment"\nC=value # comment\nexport D=\'single\'\n# E=no\n', encoding="utf-8")
            self.assertEqual(read_env_values(path), {"A": "plain", "B": "quoted # not a comment", "C": "value", "D": "single"})

    def test_migration_output_detection(self):
        self.assertTrue(migrations_started("   INFO  Running migrations.\n"))
        self.assertTrue(migrations_started("  2026_create_x ........ 12.5ms DONE"))
        self.assertTrue(migrations_started("Migrating: 2019_create_users"))
        self.assertFalse(migrations_started("include(app/Providers/X.php): Failed to open stream"))
        self.assertFalse(migrations_started("   INFO  Nothing to migrate."))



class RegisteredInstallationTest(unittest.TestCase):
    """An application's installer can record its folder under SOFTWARE\\UpdateStudio\\Applications."""

    def test_unsafe_or_missing_application_names_are_ignored(self):
        self.assertIsNone(updater_runtime.registered_installation(""))
        self.assertIsNone(updater_runtime.registered_installation("..\\Other"))
        self.assertIsNone(updater_runtime.registered_installation("Other/App"))

    @unittest.skipUnless(os.name == "nt", "the registry exists only on Windows")
    def test_reads_the_folder_and_records_the_installed_version(self):
        import uuid
        import winreg
        application = f"UpdateStudioTest-{uuid.uuid4().hex}"
        key_path = rf"{updater_runtime.REGISTRY_APPLICATIONS}\{application}"
        with tempfile.TemporaryDirectory() as folder:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY) as key:
                winreg.SetValueEx(key, "InstallPath", 0, winreg.REG_SZ, folder)
            try:
                self.assertEqual(updater_runtime.registered_installation(application), Path(folder))
                manifest = {"profile": {"application": application}, "version": "2.1.0", "end": "e" * 40, "package_id": "pkg"}
                updater_runtime.record_registered_installation(Path(folder), manifest)
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    self.assertEqual(winreg.QueryValueEx(key, "Version")[0], "2.1.0")
                    self.assertEqual(winreg.QueryValueEx(key, "Commit")[0], "e" * 40)
                other = Path(folder) / "other"
                other.mkdir()
                updater_runtime.record_registered_installation(other, {**manifest, "version": "9.9.9"})
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    self.assertEqual(winreg.QueryValueEx(key, "Version")[0], "2.1.0")
            finally:
                winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key_path, winreg.KEY_WOW64_64KEY, 0)

    @unittest.skipUnless(os.name == "nt", "the registry exists only on Windows")
    def test_a_recorded_folder_that_no_longer_exists_is_ignored(self):
        import uuid
        import winreg
        application = f"UpdateStudioTest-{uuid.uuid4().hex}"
        key_path = rf"{updater_runtime.REGISTRY_APPLICATIONS}\{application}"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY) as key:
            winreg.SetValueEx(key, "InstallPath", 0, winreg.REG_SZ, r"C:\does-not-exist\update-studio-test")
        try:
            self.assertIsNone(updater_runtime.registered_installation(application))
        finally:
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key_path, winreg.KEY_WOW64_64KEY, 0)

if __name__ == "__main__":
    unittest.main()
