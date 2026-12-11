import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from project_preferences import (
    PreferencesStore, ProjectSettings, add_client, client_runtime, find_client, last_release, normalize_remote, project_key,
    release_entry, remove_client, rename_client, set_release_status,
)
from update_package_gui import (
    DEPLOYMENT_PRESETS,
    build_profile,
    offline_commands,
    commit_after,
    commits_in_range,
    installed_deployment,
    load_commits,
    parse_lines,
    previous_release_tag,
)


def make_repo(root: Path) -> tuple[Path, list[str]]:
    repo = root / "repo"
    repo.mkdir()

    def run(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    run("init")
    run("config", "user.name", "Test")
    run("config", "user.email", "test@example.com")
    shas = []
    for index in range(4):
        (repo / f"file{index}.txt").write_text(str(index), encoding="utf-8")
        run("add", ".")
        run("commit", "-m", f"commit {index}")
        shas.append(run("rev-parse", "HEAD"))
        if index == 1:
            run("tag", "-a", "v1.0.0", "-m", "v1.0.0")
    return repo, shas


class SendToAllTest(unittest.TestCase):
    def test_each_client_starts_after_its_own_release_or_is_skipped(self):
        from update_package_gui import plan_batch
        with tempfile.TemporaryDirectory() as temp:
            repo, shas = make_repo(Path(temp))
            end = shas[-1]
            settings = ProjectSettings()

            def client(name, release_end=None, status="installed", kind="", runtime=0):
                entry = add_client(settings, name)
                if release_end:
                    release = release_entry("x", release_end)
                    release.update(kind=kind, runtime=runtime)
                    set_release_status(release, status)
                    entry["history"].append(release)

            client("Behind", shas[0])
            client("Has updater", shas[0], kind="update", runtime=99)
            client("Up to date", end, status="generated")
            client("New")
            client("Unknown base", "f" * 40)
            client("Only failed", shas[0], status="failed")
            client("Retired", shas[0])
            find_client(settings, "Retired")["active"] = False
            rows = {row["client"]: row for row in plan_batch(settings, repo, end)}
            self.assertEqual((rows["Behind"]["start"], rows["Behind"]["kind"], rows["Behind"]["skip"]), (shas[1], "EXE", ""))
            self.assertEqual((rows["Has updater"]["start"], rows["Has updater"]["kind"]), (shas[1], "update file"))
            self.assertIn("already has", rows["Up to date"]["skip"])
            self.assertIn("no release recorded", rows["New"]["skip"])
            self.assertIn("not in this repository", rows["Unknown base"]["skip"])
            # A failed package is never the base: that client has no usable release yet.
            self.assertIn("no release recorded", rows["Only failed"]["skip"])
            self.assertIn("inactive", rows["Retired"]["skip"])
            self.assertFalse(any(row["start"] for row in rows.values() if row["skip"]))


    def test_release_notes_list_user_facing_commits_only(self):
        from update_package_gui import commits_behind, release_notes
        with tempfile.TemporaryDirectory() as temp:
            repo, shas = make_repo(Path(temp))
            def commit(message):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--allow-empty", "-m", message],
                               cwd=repo, check=True, capture_output=True)
                return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
            first = commit("feat(reports): add the dues export")
            commit("chore(release): v1.2.0")
            commit("fix: wrong total on the dashboard")
            commit("refactor(api): split the service")
            end = commit("Tidy the login page")
            profile = {"application": "Sandok", "after_commands": ["php artisan migrate --force"]}
            notes = release_notes(repo, first, end, profile, "1.2.0", ["database/migrations/x.php"])
            self.assertTrue(notes.startswith("Sandok 1.2.0 update"))
            self.assertIn("New:\n- Add the dues export", notes)
            self.assertIn("Fixes:\n- Wrong total on the dashboard", notes)
            self.assertIn("Other changes:\n- Tidy the login page", notes)
            self.assertNotIn("release", notes.lower().split("update", 1)[1])
            self.assertNotIn("split the service", notes)
            self.assertIn("Database: 1 change(s) (backed up", notes)
            arabic = release_notes(repo, shas[-1], shas[-1], dict(profile, language="ar"), "1.0.0", [])
            self.assertTrue(arabic.startswith("تحديث Sandok 1.0.0"))
            self.assertEqual(commits_behind(repo, shas[0], end), len(shas) - 1 + 5)
            self.assertEqual(commits_behind(repo, end, end), 0)
            self.assertIsNone(commits_behind(repo, "f" * 40, end))


class ProjectPreferencesTest(unittest.TestCase):
    def test_settings_persist_across_store_instances_per_project(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "UpdateStudio" / "projects.json"
            first = ProjectSettings(
                destination="C:\\apps\\sandok",
                output_dir="D:\\releases",
                profile="Laravel + Reverb",
                version_variable="FRONTEND_VERSION",
                required_env=["APP_KEY", "REDIS_HOST"],
                language="ar",
                health_url="http://localhost/up",
                health_status=204,
                before_commands=["php artisan down"],
                after_commands=["php artisan queue:restart"],
                protected_paths=[{"path": "uploads/**", "mode": "never_overwrite"}],
                required_services=[{"name": "MySQL", "host": "127.0.0.1", "port": 3306}],
                exclude_build=False,
                complete_app=True,
                extract=False,
                create_exe=False,
                last_end_commit="abc123",
            )
            PreferencesStore(path).put(Path(temp) / "one", first, name="one")
            PreferencesStore(path).put(Path(temp) / "two", ProjectSettings(destination="E:\\other"), name="two")

            reloaded = PreferencesStore(path)
            self.assertEqual(reloaded.get(Path(temp) / "one").to_dict(), ProjectSettings.from_dict(first.to_dict()).to_dict())
            self.assertEqual(reloaded.get(Path(temp) / "two").destination, "E:\\other")
            self.assertEqual(reloaded.get(Path(temp) / "two").profile, "Laravel")
            self.assertEqual(reloaded.last_project(), str(Path(temp) / "two"))
            self.assertEqual([name for name, _ in reloaded.recent()], ["two", "one"])

    def test_unknown_project_gets_defaults_and_is_not_stored(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PreferencesStore(Path(temp) / "projects.json")
            settings = store.get(Path(temp) / "new")
            self.assertEqual(settings.profile, "Laravel")
            self.assertTrue(settings.exclude_build)
            self.assertFalse(store.has(Path(temp) / "new"))
            self.assertFalse((Path(temp) / "projects.json").exists())

    def test_project_key_ignores_slash_style_and_trailing_separator(self):
        self.assertEqual(project_key("C:\\Work\\App\\"), project_key("C:/Work/App"))

    def test_a_moved_repository_is_found_again_by_its_remote(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PreferencesStore(Path(temp) / "projects.json")
            store.put(Path(temp) / "old-place", ProjectSettings(destination="C:\\live"), remote="git@github.com:Owner/App.git")
            moved = Path(temp) / "new-place"
            self.assertTrue(store.has(moved, "https://github.com/owner/app"))
            self.assertEqual(store.get(moved, "https://github.com/owner/app.git").destination, "C:\\live")

            store.put(moved, store.get(moved, "https://github.com/owner/app"), remote="https://github.com/owner/app")
            self.assertEqual(len(store.recent()), 1)
            self.assertEqual(store.recent()[0][1], str(moved))

    def test_remote_urls_normalize_to_one_form(self):
        forms = ["git@github.com:Owner/App.git", "https://github.com/owner/app", "ssh://git@github.com/Owner/App.git"]
        self.assertEqual({normalize_remote(form) for form in forms}, {"github.com/owner/app"})

    def test_damaged_file_is_kept_aside_and_replaced_by_an_empty_store(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "projects.json"
            path.write_text("{ not json", encoding="utf-8")
            store = PreferencesStore(path)
            self.assertEqual(store.recent(), [])
            self.assertTrue(path.with_suffix(".damaged.json").is_file())
            store.put(Path(temp) / "repo", ProjectSettings(destination="C:\\x"))
            self.assertEqual(PreferencesStore(path).get(Path(temp) / "repo").destination, "C:\\x")

    def test_invalid_stored_values_fall_back_to_defaults(self):
        settings = ProjectSettings.from_dict({
            "destination": 5,
            "health_status": "oops",
            "exclude_build": "yes",
            "protected_paths": [{"path": "a", "mode": "bogus"}, {"path": "b", "mode": "never_delete"}, "text"],
            "required_services": [{"name": "x", "host": "h", "port": "nope"}, {"name": "MySQL", "host": "h", "port": "3306"}],
            "unknown_key": 1,
        })
        self.assertEqual(settings.destination, "")
        self.assertEqual(settings.health_status, 200)
        self.assertTrue(settings.exclude_build)
        self.assertEqual(settings.protected_paths, [{"path": "b", "mode": "never_delete"}])
        self.assertEqual(settings.required_services, [{"name": "MySQL", "host": "h", "port": 3306}])

    def test_store_file_lives_where_asked_and_is_valid_json(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "nested" / "projects.json"
            PreferencesStore(path).put(Path(temp) / "repo", ProjectSettings())
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["version"], 2)
            self.assertEqual(len(data["projects"]), 1)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_profile_is_built_from_structured_settings(self):
        settings = ProjectSettings(
            application="Sandok",
            profile="Laravel + Reverb",
            before_commands=["echo before"],
            after_commands=["echo after"],
            required_services=[{"name": "MySQL", "host": "127.0.0.1", "port": 3306}],
            destination="C:\\apps\\sandok",
            language="ar",
        )
        profile = build_profile(settings, "repo")
        self.assertEqual(profile["application"], "Sandok")
        self.assertEqual(profile["language"], "ar")
        self.assertEqual(profile["default_destination"], "C:\\apps\\sandok")
        self.assertEqual(profile["before_commands"], ["php artisan down", "echo before"])
        self.assertEqual(profile["after_commands"][-1], "echo after")
        self.assertEqual([service["name"] for service in profile["required_services"]], ["Reverb", "MySQL"])
        self.assertTrue(profile["laravel"])
        self.assertEqual(build_profile(ProjectSettings(), "fallback-name")["application"], "fallback-name")
        self.assertEqual(DEPLOYMENT_PRESETS["Laravel"]["after_commands"][-1], "php artisan up")

    def test_profile_rejects_bad_settings(self):
        for bad in (
            ProjectSettings(profile="Nope"),
            ProjectSettings(version_variable="BAD-NAME"),
            ProjectSettings(destination="relative/path"),
            ProjectSettings(health_status=42),
            ProjectSettings(required_services=[{"name": "x", "host": "h", "port": 70000}]),
        ):
            with self.subTest(settings=bad), self.assertRaises(ValueError):
                build_profile(bad, "repo")

    def test_multi_line_lists_split_on_lines_and_semicolons(self):
        self.assertEqual(parse_lines("a\n b ;c\n\n"), ["a", "b", "c"])


class ClientHistoryTest(unittest.TestCase):
    def test_version_1_project_becomes_a_default_client_with_its_last_package(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "projects.json"
            path.write_text(json.dumps({"version": 1, "last_project": "", "projects": {project_key("C:/repo"): {
                "repo": "C:/repo", "name": "repo",
                "settings": {"destination": "C:/wamp64/www/app", "last_start_commit": "aaa", "last_end_commit": "bbb"},
            }}}), encoding="utf-8")
            settings = PreferencesStore(path).get("C:/repo")
            self.assertEqual(settings.client, "Default")
            client = find_client(settings, "default")
            self.assertEqual(client["destination"], "C:/wamp64/www/app")
            self.assertEqual([(r["start"], r["end"], r["status"]) for r in client["history"]], [("aaa", "bbb", "generated")])

    def test_last_release_prefers_installed_and_skips_failed(self):
        settings = ProjectSettings()
        client = add_client(settings, "Office A", "C:\app")
        self.assertIsNone(last_release(client))
        first, second, third = release_entry("a", "b"), release_entry("c", "d"), release_entry("e", "f")
        client["history"] += [first, second, third]
        self.assertIs(last_release(client), third)  # nothing marked: newest generated
        set_release_status(first, "installed")
        self.assertIs(last_release(client), first)  # a known install wins over unconfirmed ones
        set_release_status(third, "failed")
        set_release_status(first, "failed")
        self.assertIs(last_release(client), second)
        self.assertTrue(first["status_at"])
        with self.assertRaises(ValueError):
            set_release_status(first, "bogus")

    def test_clients_and_history_round_trip_with_notes_and_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "projects.json"
            settings = ProjectSettings()
            add_client(settings, "Office A", "C:\a")
            add_client(settings, "Office B", "D:\b")
            with self.assertRaises(ValueError):
                add_client(settings, "office a")
            release = release_entry("a", "b", "1.9.1", 12, 1, "C:/out/x.exe")
            release["notes"] = "Users report the dues report loads fine."
            release["artifacts"] = ["C:/out/x.zip", "C:/out/x.exe"]
            set_release_status(release, "installed")
            find_client(settings, "Office B")["history"].append(release)
            settings.client = "Office B"
            PreferencesStore(path).put(Path(temp) / "repo", settings)

            reloaded = PreferencesStore(path).get(Path(temp) / "repo")
            self.assertEqual(reloaded.client, "Office B")
            self.assertEqual([client["name"] for client in reloaded.clients], ["Office A", "Office B"])
            self.assertEqual(last_release(find_client(reloaded, "Office B")), release)

    def test_clients_can_be_renamed_and_removed(self):
        settings = ProjectSettings()
        add_client(settings, "Office A")
        add_client(settings, "Office B")
        settings.client = "Office A"
        rename_client(settings, "office a", "Head office")
        self.assertEqual(settings.client, "Head office")
        rename_client(settings, "Head office", "HEAD OFFICE")  # case-only rename of itself is fine
        with self.assertRaises(ValueError):
            rename_client(settings, "HEAD OFFICE", "office b")
        with self.assertRaises(ValueError):
            rename_client(settings, "HEAD OFFICE", " ")
        remove_client(settings, "head office")
        self.assertEqual(settings.client, "Office B")
        self.assertEqual([client["name"] for client in settings.clients], ["Office B"])
        with self.assertRaises(ValueError):
            remove_client(settings, "missing")

    def test_client_settings_shape_the_installer_profile(self):
        settings = ProjectSettings(
            profile="Custom", language="en", destination="C:/project-default",
            before_commands=["php artisan down"],
            after_commands=["composer install --no-dev", "npm ci", "php artisan migrate --force", "php artisan up"],
        )
        client = add_client(settings, "Offline office", "C:/wamp64/www/app")
        client.update({"offline": True, "language": "ar"})
        profile = build_profile(settings, "repo", client)
        self.assertTrue(profile["offline"])
        self.assertEqual(profile["language"], "ar")
        self.assertEqual(profile["default_destination"], "C:/wamp64/www/app")
        self.assertEqual(profile["after_commands"], ["php artisan migrate --force", "php artisan up"])
        online = build_profile(settings, "repo", add_client(settings, "Online office"))
        self.assertNotIn("offline", online)
        self.assertEqual(online["language"], "en")
        self.assertIn("npm ci", online["after_commands"])
        self.assertEqual(offline_commands(["  NPM run build", "Composer install", "php artisan up"]), ["php artisan up"])
        reloaded = ProjectSettings.from_dict(settings.to_dict())
        self.assertTrue(find_client(reloaded, "offline office")["offline"])
        self.assertEqual(find_client(reloaded, "offline office")["language"], "ar")

    def test_known_updater_version_comes_from_installed_releases(self):
        settings = ProjectSettings()
        client = add_client(settings, "Office")
        exe, update, files = release_entry("a", "b"), release_entry("c", "d"), release_entry("e", "f")
        exe.update(kind="exe", runtime=1)
        update.update(kind="update", runtime=2)
        files.update(kind="zip", runtime=0)
        client["history"] += [exe, update, files]
        self.assertEqual(client_runtime(client), 0)
        set_release_status(exe, "installed")
        self.assertEqual(client_runtime(client), 1)
        set_release_status(update, "installed")
        set_release_status(files, "installed")
        self.assertEqual(client_runtime(client), 2)
        self.assertEqual(client_runtime(None), 0)

    def test_old_projects_switch_to_small_update_files(self):
        self.assertFalse(ProjectSettings.from_dict({"create_exe": True, "destination": "C:/x"}).create_exe)
        self.assertTrue(ProjectSettings.from_dict({"create_exe": True, "small_package": False}).create_exe)
        self.assertTrue(ProjectSettings().small_package)

    def test_clients_are_active_unless_turned_off(self):
        settings = ProjectSettings.from_dict({"clients": [{"name": "A"}, {"name": "B", "active": False}, {"name": "C", "active": "no"}]})
        self.assertEqual([client["active"] for client in settings.clients], [True, False, True])
        self.assertTrue(add_client(settings, "D")["active"])

    def test_damaged_client_records_are_dropped(self):
        settings = ProjectSettings.from_dict({"clients": [
            "text", {"name": ""}, {"name": "A", "history": [{"start": "x"}, {"end": "e", "status": "weird", "files": "n"}]},
            {"name": "a"},
        ], "client": "missing"})
        self.assertEqual([client["name"] for client in settings.clients], ["A"])
        self.assertEqual(settings.client, "A")
        self.assertEqual([(r["end"], r["status"], r["files"]) for r in settings.clients[0]["history"]], [("e", "generated", 0)])


class GitHelpersTest(unittest.TestCase):
    def test_installed_commit_gives_the_next_start_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, shas = make_repo(Path(temp))
            self.assertEqual(commit_after(repo, shas[1], shas[3]), shas[2])
            self.assertEqual(commit_after(repo, shas[3], shas[3]), "")
            self.assertEqual(commit_after(repo, "deadbeef", shas[3]), "")
            self.assertEqual(commit_after(repo, "", shas[3]), "")

    def test_previous_release_tag_and_tags_in_commit_labels(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, shas = make_repo(Path(temp))
            self.assertEqual(previous_release_tag(repo, shas[3]), "v1.0.0")
            self.assertEqual(previous_release_tag(repo, shas[1]), "")
            commits = {commit.sha: commit for commit in load_commits(repo)}
            self.assertEqual(commits[shas[1]].tags, ("v1.0.0",))
            self.assertIn("[v1.0.0]", commits[shas[1]].label)
            self.assertEqual(commits[shas[2]].tags, ())

    def test_range_lists_every_included_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, shas = make_repo(Path(temp))
            self.assertEqual([commit.sha for commit in commits_in_range(repo, shas[1], shas[3])], [shas[3], shas[2], shas[1]])
            self.assertEqual([commit.sha for commit in commits_in_range(repo, shas[0], shas[0])], [shas[0]])

    def test_installed_deployment_reads_the_updater_record(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(installed_deployment(temp))
            self.assertIsNone(installed_deployment(""))
            record = Path(temp) / ".update_studio"
            record.mkdir()
            (record / "deployment.json").write_text('{"version": "1.6.1", "commit": "abc"}', encoding="utf-8")
            self.assertEqual(installed_deployment(temp), {"version": "1.6.1", "commit": "abc"})
            (record / "deployment.json").write_text("garbage", encoding="utf-8")
            self.assertIsNone(installed_deployment(temp))


if __name__ == "__main__":
    unittest.main()
