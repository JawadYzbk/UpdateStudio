import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from update_package_gui import build_vendor_delta, composer_changes, create_package, replacement_directories_for
from updater_runtime import DeploymentError, deploy_update, vendor_problems

COMPOSER = shutil.which("composer")


def write_package(folder: Path, name: str, version: str, body: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    namespace = "Acme\\\\" + name.split("/")[1].capitalize() + "\\\\"
    (folder / "composer.json").write_text(json.dumps({
        "name": name, "version": version, "autoload": {"psr-4": {namespace.replace("\\\\", "\\"): "src/"}},
    }), encoding="utf-8")
    (folder / "src").mkdir(exist_ok=True)
    (folder / "src" / "Thing.php").write_text(f"<?php // {name} {version} {body}\n", encoding="utf-8")


@unittest.skipUnless(COMPOSER, "Composer is not installed")
class OfflineVendorTest(unittest.TestCase):
    """Offline clients get only the vendor packages that changed (local path repos, no internet)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        packages = self.root / "packages"
        write_package(packages / "foo", "acme/foo", "1.0.0", "old")
        write_package(packages / "bar", "acme/bar", "1.0.0", "same")
        write_package(packages / "gone", "acme/gone", "1.0.0", "removed later")
        self.packages = packages
        self.run_git("init")
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.com")
        (self.repo / ".gitignore").write_text("/vendor\n", encoding="utf-8")
        (self.repo / "app").mkdir()
        (self.repo / "app" / "Model.php").write_text("<?php namespace App; class Model {}\n", encoding="utf-8")
        self.write_composer({"acme/foo": "*", "acme/bar": "*", "acme/gone": "*"})
        self.composer("update")
        self.run_git("add", ".")
        self.run_git("commit", "-m", "base")
        self.base = self.run_git("rev-parse", "HEAD")
        # The client runs the base release with its own vendor folder.
        self.client = self.root / "client"
        shutil.copytree(self.repo, self.client, ignore=shutil.ignore_patterns(".git"))

        write_package(packages / "foo", "acme/foo", "1.1.0", "new")
        self.write_composer({"acme/foo": "*", "acme/bar": "*"})
        self.composer("update")
        (self.repo / "app" / "Model.php").write_text("<?php namespace App; class Model { /* v2 */ }\n", encoding="utf-8")
        self.run_git("add", ".")
        self.run_git("commit", "-m", "upgrade foo, drop gone")
        self.end = self.run_git("rev-parse", "HEAD")

    def run_git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def composer(self, *args):
        subprocess.run([COMPOSER, *args, "--no-interaction", "--no-progress", "--no-scripts"], cwd=self.repo, check=True, capture_output=True)

    def write_composer(self, require: dict) -> None:
        (self.repo / "composer.json").write_text(json.dumps({
            "name": "test/app",
            "repositories": [
                {"type": "path", "url": str(self.packages / "*").replace("\\", "/"), "options": {"symlink": False}},
                {"packagist.org": False},
            ],
            "require": require,
            "autoload": {"psr-4": {"App\\": "app/"}},
        }, indent=2), encoding="utf-8")

    def package(self):
        changed, removed, touched = composer_changes(self.repo, self.end, self.end)
        self.assertTrue(touched)
        self.assertEqual((changed, removed), (["acme/foo"], ["acme/gone"]))
        staging = self.root / "staging"
        vendor = build_vendor_delta(self.repo, self.end, changed, removed, staging)
        zip_path, _, _, _ = create_package(self.repo, self.root / "out", self.end, self.end, True, False, False, vendor)
        with zipfile.ZipFile(zip_path) as archive:
            included = sorted(name for name in archive.namelist() if not name.endswith("/"))
        manifest = {
            "package_id": "offline-vendor",
            "included": included,
            "deleted": [],
            "replace_directories": replacement_directories_for(included, False, vendor),
            "vendor_delta": {key: vendor[key] for key in ("replace", "remove", "packages")},
            "profile": {"before_commands": [], "after_commands": []},
        }
        return zip_path, manifest, included

    def test_only_changed_packages_ship_and_removed_ones_are_deleted(self):
        zip_path, manifest, included = self.package()

        self.assertIn("vendor/acme/foo/src/Thing.php", included)
        self.assertIn("vendor/composer/installed.json", included)
        self.assertIn("vendor/autoload.php", included)
        self.assertFalse(any(path.startswith("vendor/acme/bar/") for path in included))
        self.assertEqual(manifest["replace_directories"], ["vendor/acme/foo", "vendor/composer", "vendor/acme/gone"])
        self.assertEqual(vendor_problems(self.client, zip_path, manifest), [])

        deploy_update(self.client, zip_path, manifest)

        self.assertIn("1.1.0 new", (self.client / "vendor" / "acme" / "foo" / "src" / "Thing.php").read_text(encoding="utf-8"))
        self.assertIn("1.0.0 same", (self.client / "vendor" / "acme" / "bar" / "src" / "Thing.php").read_text(encoding="utf-8"))
        self.assertFalse((self.client / "vendor" / "acme" / "gone").exists())
        self.assertIn("v2", (self.client / "app" / "Model.php").read_text(encoding="utf-8"))
        installed = json.loads((self.client / "vendor" / "composer" / "installed.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(package["name"] for package in installed["packages"]), ["acme/bar", "acme/foo"])
        self.assertFalse(installed["dev"])

    def test_updater_refuses_when_an_unshipped_package_differs_on_the_client(self):
        zip_path, manifest, _ = self.package()
        installed_file = self.client / "vendor" / "composer" / "installed.json"
        installed = json.loads(installed_file.read_text(encoding="utf-8"))
        for package in installed["packages"]:
            if package["name"] == "acme/bar":
                package["version"] = "0.9.0"
        installed_file.write_text(json.dumps(installed), encoding="utf-8")
        before = (self.client / "app" / "Model.php").read_text(encoding="utf-8")

        with self.assertRaises(DeploymentError) as caught:
            deploy_update(self.client, zip_path, manifest)

        self.assertIn("acme/bar 1.0.0 (installed here: 0.9.0)", str(caught.exception))
        self.assertIn("nothing was changed", str(caught.exception))
        self.assertEqual((self.client / "app" / "Model.php").read_text(encoding="utf-8"), before)
        self.assertTrue((self.client / "vendor" / "acme" / "gone").is_dir())


if __name__ == "__main__":
    unittest.main()
