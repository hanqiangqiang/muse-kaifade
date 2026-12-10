"""Tests for build_fudai_xlsx.py output path (P0 fix 2026-12-08).

The old script hard-coded /home/hatch/workspace/your_files/抖音福袋记录.xlsx.
The new default is project-relative (next to this script), with a
--output argument and a DOUYIN_FUDAI_XLSX_OUTPUT env var override.
"""

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import build_fudai_xlsx as xlsx

FAKE_ROWS = [
    {
        "when": datetime(2026, 12, 7, 8, 1, 24),
        "room": "王一楠",
        "product": "iPhone 17",
        "bag": "超级福袋",
        "participated": "是",
        "result": "未中奖",
        "opening": "08:06:30",
        "notes": "开奖 08:06:30",
    },
    {
        "when": datetime(2026, 12, 7, 9, 12, 0),
        "room": "秦磊",
        "product": "iPhone 18",
        "bag": "超级福袋",
        "participated": "否",
        "result": "未参与（一键评论失灵）",
        "opening": "09:20:16",
        "notes": "一键评论确认失败 3 次",
    },
]


class ResolveOutputPathTests(unittest.TestCase):
    def test_default_is_project_relative_not_hardcoded(self):
        out = xlsx.resolve_output_path(env={})
        self.assertEqual(out, Path(xlsx.__file__).resolve().parent / "抖音福袋记录.xlsx")
        self.assertNotIn("your_files", str(out))
        self.assertNotIn("/home/hatch/workspace/your_files", str(out))

    def test_cli_arg_overrides_everything(self):
        with mock.patch.dict(os.environ, {"DOUYIN_FUDAI_XLSX_OUTPUT": "/tmp/env.xlsx"}):
            self.assertEqual(
                xlsx.resolve_output_path("/tmp/cli.xlsx"), Path("/tmp/cli.xlsx")
            )

    def test_env_var_overrides_default(self):
        with mock.patch.dict(os.environ, {"DOUYIN_FUDAI_XLSX_OUTPUT": "/tmp/env.xlsx"}):
            self.assertEqual(xlsx.resolve_output_path(), Path("/tmp/env.xlsx"))

    def test_env_var_empty_means_default(self):
        with mock.patch.dict(os.environ, {"DOUYIN_FUDAI_XLSX_OUTPUT": ""}):
            self.assertEqual(
                xlsx.resolve_output_path(), xlsx.DEFAULT_OUT
            )


class BuildTests(unittest.TestCase):
    def test_build_writes_to_given_path_and_loads(self):
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "sub" / "out.xlsx"
            out = xlsx.build(output_path=target, ledger_rows=FAKE_ROWS)
            self.assertEqual(out, target)
            self.assertTrue(target.exists())
            wb = load_workbook(target)
            self.assertIn("汇总", wb.sheetnames)
            self.assertIn("全部", wb.sheetnames)
            ws = wb["全部"]
            self.assertEqual(ws.max_row, 3)  # header + 2 rows
            # Newest first: 秦磊 09:12, then 王一楠 08:01.
            self.assertEqual(ws.cell(row=2, column=2).value, "秦磊")
            self.assertEqual(ws.cell(row=3, column=2).value, "王一楠")

    def test_main_cli_output_arg(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cli.xlsx"
            with mock.patch.object(
                xlsx, "load_ledger_rows", return_value=FAKE_ROWS
            ):
                rc = xlsx.main(["--output", str(target)])
            self.assertEqual(rc, 0)
            self.assertTrue(target.exists())

    def test_default_output_does_not_point_at_your_files(self):
        # Regression: the old absolute path must not reappear anywhere
        # in the module's resolution logic.
        import inspect

        src = inspect.getsource(xlsx)
        self.assertNotIn("your_files", src)
        self.assertNotEqual(
            xlsx.resolve_output_path(env={}),
            Path("/home/hatch/workspace/your_files/抖音福袋记录.xlsx"),
        )


if __name__ == "__main__":
    unittest.main()
