from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
import unittest
from pathlib import Path

DEV = Path(__file__).resolve().parent.parent
REPO = DEV.parent
sys.path.insert(0, str(DEV / "src"))

from dailycost import __version__  # noqa: E402

FPK = REPO / "dailycost" / "fpk" / ("dailycost-%s.fpk" % __version__)


def read_manifest(tar: tarfile.TarFile) -> dict:
    manifest = {}
    for line in tar.extractfile("manifest").read().decode("utf-8").splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            manifest[key.strip()] = value.strip()
    return manifest


class PackagingTests(unittest.TestCase):
    @unittest.skipUnless(FPK.exists(), "尚未构建 dailycost/fpk/dailycost-%s.fpk" % __version__)
    def test_fpk_structure(self):
        with tarfile.open(FPK, "r:gz") as tar:
            names = set(tar.getnames())
            for required in (
                "app.tgz",
                "manifest",
                "ICON.PNG",
                "ICON_256.PNG",
                "cmd/main",
                "cmd/install_init",
                "cmd/install_callback",
                "cmd/upgrade_init",
                "cmd/upgrade_callback",
                "cmd/uninstall_init",
                "config/privilege",
                "config/resource",
                "wizard",
            ):
                self.assertIn(required, names)

    @unittest.skipUnless(FPK.exists(), "尚未构建 dailycost/fpk/dailycost-%s.fpk" % __version__)
    def test_manifest(self):
        with tarfile.open(FPK, "r:gz") as tar:
            manifest = read_manifest(tar)
        self.assertEqual(manifest["appname"], "dailycost")
        self.assertEqual(manifest["version"], __version__)
        self.assertEqual(manifest["display_name"], "日摊")
        self.assertEqual(manifest["platform"], "all")
        self.assertEqual(manifest["source"], "thirdparty")
        self.assertEqual(manifest["service_port"], "8897")
        self.assertEqual(manifest["desktop_applaunchname"], "dailycost.main")
        self.assertEqual(manifest["ctl_stop"], "true")
        self.assertGreaterEqual(len(manifest["desc"]), 20)

    @unittest.skipUnless(FPK.exists(), "尚未构建 dailycost/fpk/dailycost-%s.fpk" % __version__)
    def test_app_payload(self):
        with tarfile.open(FPK, "r:gz") as tar:
            data = tar.extractfile("app.tgz").read()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as app:
            names = set(app.getnames())
            for required in (
                "server/dailycost/__init__.py",
                "server/dailycost/__main__.py",
                "server/dailycost/calc.py",
                "server/dailycost/store.py",
                "server/dailycost/web.py",
                "server/dailycost/cli.py",
                "server/dailycost/static/index.html",
                "server/dailycost/static/app.js",
                "server/dailycost/static/calc.js",
                "server/dailycost/static/style.css",
                "ui/config",
                "ui/images/icon_64.png",
                "ui/images/icon_256.png",
            ):
                self.assertIn(required, names)
            config = json.loads(app.extractfile("ui/config").read().decode("utf-8"))
            entry = config[".url"]["dailycost.main"]
            self.assertEqual(entry["port"], "8897")
            self.assertEqual(entry["type"], "iframe")
            self.assertTrue(entry["allUsers"])
            self.assertEqual(entry["title"], "日摊")

    @unittest.skipUnless(FPK.exists(), "尚未构建 dailycost/fpk/dailycost-%s.fpk" % __version__)
    def test_lifecycle_scripts_are_executable(self):
        with tarfile.open(FPK, "r:gz") as tar:
            for name in ("cmd/main", "cmd/install_init", "cmd/install_callback", "cmd/uninstall_init"):
                member = tar.getmember(name)
                self.assertTrue(member.mode & 0o111, name)
            main = tar.extractfile("cmd/main").read().decode("utf-8")
            self.assertIn("dailycost", main)
            self.assertIn("TRIM_PKGVAR", main)
            self.assertIn("--data-dir", main)
            self.assertIn("health", main)

    @unittest.skipUnless(FPK.exists(), "尚未构建 dailycost/fpk/dailycost-%s.fpk" % __version__)
    def test_source_index_matches_fpk(self):
        index = json.loads((REPO / "fnpack.json").read_text(encoding="utf-8"))
        release = index["apps"]["dailycost"]["releases"][__version__]
        package = release["packages"]["all"]
        self.assertEqual(package["size"], FPK.stat().st_size)
        digest = hashlib.sha256(FPK.read_bytes()).hexdigest()
        self.assertEqual(package["sha256"], digest)
        target = (REPO / package["download_url"].replace("./", "")).resolve()
        self.assertEqual(target, FPK.resolve())
        self.assertEqual(index["apps"]["dailycost"]["service_port"], "8897")
        self.assertTrue((REPO / index["apps"]["dailycost"]["icon_url"].replace("./", "")).exists())
        self.assertTrue((REPO / index["apps"]["dailycost"]["readme_url"].replace("./", "")).exists())

    @unittest.skipUnless(FPK.exists(), "尚未构建 dailycost/fpk/dailycost-%s.fpk" % __version__)
    def test_icons_are_expected_sizes(self):
        import struct

        with tarfile.open(FPK, "r:gz") as tar:
            for name, size in (("ICON.PNG", 64), ("ICON_256.PNG", 256)):
                data = tar.extractfile(name).read()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                width, height = struct.unpack(">II", data[16:24])
                self.assertEqual((width, height), (size, size))


if __name__ == "__main__":
    unittest.main()
