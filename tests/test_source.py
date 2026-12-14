import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from netmeter import __version__  # noqa: E402

from source_lib import fpk_digest, read_fpk_manifest, validate_source  # noqa: E402


class FnDepotSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = json.loads((ROOT / "fnpack.json").read_text(encoding="utf-8"))
        self.app = self.source["apps"]["netmeter"]
        self.release = self.app["releases"][__version__]
        self.package = self.release["packages"]["all"]

    def test_layout(self):
        for rel in (
            "fnpack.json",
            "netmeter/README.md",
            "netmeter/ICON.PNG",
            "netmeter/ICON_256.PNG",
            "netmeter/fpk/netmeter-%s.fpk" % __version__,
        ):
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_index_fields(self):
        self.assertEqual(self.source["schema_version"], "2")
        self.assertTrue(self.source["source_info"]["name"])
        self.assertTrue(self.source["source_info"]["author"])
        self.assertEqual(self.app["platform"], ["all"])
        self.assertEqual(self.app["categories"], ["系统工具"])
        self.assertEqual(self.app["run_as"], "package")
        self.assertEqual(self.app["install_type"], "")
        self.assertFalse(self.app["is_docker"])
        self.assertEqual(self.app["service_port"], "18473")
        self.assertTrue(self.app["icon_url"].startswith("./netmeter/"))
        self.assertTrue(self.app["readme_url"].startswith("./netmeter/"))

    def test_package_metadata(self):
        fpk = ROOT / self.package["download_url"].lstrip("./")
        self.assertTrue(fpk.is_file())
        digest = fpk_digest(fpk)
        self.assertEqual(self.package["sha256"], digest["sha256"])
        self.assertEqual(self.package["size"], digest["size"])
        self.assertGreater(self.package["size"], 0)

    def test_manifest_matches_index(self):
        fpk = ROOT / self.package["download_url"].lstrip("./")
        manifest = read_fpk_manifest(fpk)
        self.assertEqual(manifest["appname"], "netmeter")
        self.assertEqual(manifest["version"], __version__)
        self.assertEqual(manifest["platform"], "all")
        self.assertEqual(manifest["service_port"], "${wizard_port}")
        self.assertEqual(manifest["desktop_applaunchname"], "netmeter.main")

    def test_validate_source(self):
        errors, warnings = validate_source(ROOT)
        self.assertEqual(errors, [])
        self.assertTrue(all(isinstance(w, str) for w in warnings))


if __name__ == "__main__":
    unittest.main()
