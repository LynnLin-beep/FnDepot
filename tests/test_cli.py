import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class CliTests(unittest.TestCase):
    def run_cli(self, *args, data_dir):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        env["NETMETER_DATA_DIR"] = data_dir
        return subprocess.run(
            [sys.executable, "-m", "netmeter", "--data-dir", data_dir] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=60,
        )

    def test_doctor_and_demo_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_cli("doctor", data_dir=tmp)
            self.assertEqual(result.returncode, 0, result.stdout.decode("utf-8", "replace"))
            self.assertIn("环境自检", result.stdout.decode("utf-8", "replace"))

            seeded = self.run_cli("demo", "--iface", "eth0", "--days", "3", data_dir=tmp)
            self.assertEqual(seeded.returncode, 0, seeded.stdout.decode("utf-8", "replace"))
            self.assertIn("已生成演示数据", seeded.stdout.decode("utf-8", "replace"))

            again = self.run_cli("demo", "--iface", "eth0", "--days", "3", data_dir=tmp)
            self.assertEqual(again.returncode, 1)
            self.assertIn("演示数据已存在", again.stdout.decode("utf-8", "replace"))

            report = self.run_cli("report", "--iface", "eth0", "--days", "3", data_dir=tmp)
            self.assertEqual(report.returncode, 0, report.stdout.decode("utf-8", "replace"))
            text = report.stdout.decode("utf-8", "replace")
            self.assertIn("PCDN 风险", text)
            self.assertIn("上行", text)

            export = self.run_cli("export", "--iface", "eth0", "--granularity", "day", data_dir=tmp)
            self.assertEqual(export.returncode, 0)
            self.assertIn("day,iface,download_bytes", export.stdout.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
