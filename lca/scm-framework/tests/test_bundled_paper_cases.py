"""The Figure 4 runner must work with a single download and no background database."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "examples" / "paper_cases"


class BundledPaperCases(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def run_case(self, case, output, *extra):
        return subprocess.run(
            [sys.executable, "-B", "-S", str(PACKAGE / "run_case.py"), str(case),
             "--output", str(output), *extra],
            cwd=self.tmp, capture_output=True, text=True, timeout=30)

    def test_all_eight_use_the_bundled_sources_from_another_directory(self):
        cases = sorted(PACKAGE.glob("[A-Z]*.json"))
        self.assertEqual(len(cases), 8)
        checks = exchanges = 0
        for case in cases:
            with self.subTest(case=case.stem):
                out = self.tmp / case.name
                result = self.run_case(case, out)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(out.read_bytes())
                version = report["code_version"]
                self.assertEqual(Path(version["framework"]), ROOT)
                self.assertEqual(report["case_id"], case.stem)
                self.assertEqual(report["lcia"]["status"], "not_calculated")
                self.assertEqual(report["validation"]["status"], "passed")
                self.assertEqual("paper_model_sha256" in version, case.stem in ("BOFS-AQU", "CSS-PWC"))
                rows = report["validation"]["checks"]
                checks += len(rows)
                exchanges += sum(row["check"].startswith("exchange.") for row in rows)
        self.assertEqual((checks, exchanges), (414, 72))

    def test_mismatched_case_or_framework_is_rejected_before_output(self):
        case = PACKAGE / "CDW-MA.json"
        changed = self.tmp / case.name
        changed.write_bytes(case.read_bytes() + b"\n")
        out = self.tmp / "report.json"
        self.assertIn("Case hash mismatch", self.run_case(changed, out).stderr)
        self.assertFalse(out.exists())
        shutil.copytree(ROOT / "src", self.tmp / "src", ignore=shutil.ignore_patterns(
            "__pycache__", "preparation_inventory.json"))
        (self.tmp / "src" / "boundary.py").write_text("# Changed source\n", encoding="utf-8")
        result = self.run_case(case, out, "--framework", str(self.tmp))
        self.assertIn("Source hash mismatch", result.stderr)
        self.assertFalse(out.exists())
