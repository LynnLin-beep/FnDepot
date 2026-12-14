import json
import sys
import tarfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from netmeter import __version__  # noqa: E402

FPK = ROOT / "netmeter" / "fpk" / ("netmeter-%s.fpk" % __version__)


class PackagingTests(unittest.TestCase):
    @unittest.skipUnless(FPK.exists(), "尚未构建 netmeter/fpk/netmeter-%s.fpk" % __version__)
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
                "config/privilege",
                "config/resource",
                "wizard",
            ):
                self.assertIn(required, names)
            manifest = {}
            for line in tar.extractfile("manifest").read().decode("utf-8").splitlines():
                if "=" in line:
                    key, _, value = line.partition("=")
                    manifest[key.strip()] = value.strip()
            self.assertEqual(manifest["appname"], "netmeter")
            self.assertEqual(manifest["platform"], "all")
            self.assertEqual(manifest["source"], "thirdparty")
            self.assertEqual(manifest["desktop_applaunchname"], "netmeter.main")
            self.assertIn("wizard_port", manifest["service_port"])

    @unittest.skipUnless(FPK.exists(), "尚未构建 netmeter/fpk/netmeter-%s.fpk" % __version__)
    def test_app_tgz(self):
        with tarfile.open(FPK, "r:gz") as tar:
            data = tar.extractfile("app.tgz").read()
        import io

        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as app:
            names = set(app.getnames())
            self.assertIn("server/netmeter/__main__.py", names)
            self.assertIn("server/netmeter/web.py", names)
            self.assertIn("server/netmeter/static/index.html", names)
            self.assertIn("ui/config", names)
            ui = json.loads(app.extractfile("ui/config").read().decode("utf-8"))
            entry = ui[".url"]["netmeter.main"]
            self.assertEqual(entry["gatewayPrefix"], "/app/netmeter")
            self.assertEqual(entry["gatewaySocket"], "app.sock")
            self.assertEqual(entry["url"], "/app/netmeter")


if __name__ == "__main__":
    unittest.main()
