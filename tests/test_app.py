"""실행: python -m unittest"""

import contextlib
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from budget_app.cli import main
from budget_app.formatter import display_width, table

HEADER = "date,type,category,amount,memo,tags\n"


class AppTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "data"

    def run_app(self, *argv, answers=()):
        """(종료 코드, stdout, stderr)를 돌려준다."""
        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            patch("builtins.input", side_effect=[*answers, EOFError]),
        ):
            try:
                code = main(["-data-dir", str(self.data), *argv])
            except SystemExit as stop:
                code = stop.code
        self.assertNotIn("Traceback", err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def add(self, date="2026-01-05", type="expense", category="food", amount="1000", memo="", tags=""):
        code, out, _ = self.run_app("add", answers=[date, type, category, amount, memo, tags])
        self.assertEqual(code, 0)
        return re.search(r"ID: (\w+)", out)[1]

    def tx_file(self):
        return (self.data / "transactions.jsonl").read_bytes()

    def test_add_reasks_until_valid(self):
        answers = ["2026-02-30", "20260105", "2026-01-05", "x", "expense", "none", "food", "0", "-5", "4500", "간식", "a, b"]
        code, out, _ = self.run_app("add", answers=answers)
        self.assertEqual(code, 0)
        self.assertEqual(out.count("힌트"), 6)
        self.assertIn("4,500", self.run_app("list")[1])

    def test_interrupted_add_saves_nothing(self):
        self.assertEqual(self.run_app("add", answers=["2026-01-05"])[0], 1)
        self.assertEqual(self.tx_file(), b"")

    def test_list_is_newest_first_and_limited(self):
        ids = [self.add(date=d) for d in ("2026-01-01", "2026-03-01", "2026-02-01", "2026-03-01")]
        out = self.run_app("list", "-limit", "3")[1]
        self.assertEqual(re.findall("|".join(ids), out), [ids[3], ids[1], ids[2]])
        self.assertEqual(self.run_app("list", "--limit", "0")[0], 1)

    def test_search_combines_conditions(self):
        old = self.add(date="2026-01-01", memo="Lunch 김밥", tags="회사")
        new = self.add(date="2026-01-31", memo="lunch", tags="회사")
        self.add(date="2026-02-01", memo="lunch", tags="회사")
        self.add(date="2026-01-15", memo="lunch", tags="회사원")
        out = self.run_app(
            "search", "-from", "2026-01-01", "--to", "2026-01-31", "-category", "food",
            "-type", "expense", "-q", "LUNCH", "-tag", "회사",
        )[1]
        self.assertIn("총 2건", out)
        self.assertLess(out.index(new), out.index(old))
        self.assertEqual(self.run_app("search", "-from", "2026-02-01", "-to", "2026-01-01")[0], 1)

    def test_update_and_delete(self):
        keep, target = self.add(memo="keep"), self.add(memo="old", tags="x")
        self.assertEqual(self.run_app("update", "--id", target, "--amount", "4500", "--memo", "")[0], 0)
        out = self.run_app("list")[1]
        self.assertIn("4,500", out)
        self.assertNotIn("old", out)
        self.assertEqual(self.run_app("delete", "--id", target)[0], 0)
        out = self.run_app("list")[1]
        self.assertIn(keep, out)
        self.assertNotIn(target, out)

    def test_failed_change_keeps_file(self):
        tx_id = self.add()
        before = self.tx_file()
        for argv in (
            ["update", "--id", "nope", "--amount", "1"],
            ["update", "--id", tx_id],
            ["update", "--id", tx_id, "--amount", "-1"],
            ["delete", "--id", "nope"],
        ):
            code, _, err = self.run_app(*argv)
            self.assertEqual(code, 1)
            self.assertIn("힌트", err)
        with patch("budget_app.repository.os.replace", side_effect=PermissionError(13, "locked", "f")):
            self.assertEqual(self.run_app("delete", "--id", tx_id)[0], 1)
        self.assertEqual(self.tx_file(), before)
        self.assertEqual(list(self.data.glob("*.tmp")), [])

    def test_summary_and_budget(self):
        self.assertIn("데이터 없음", self.run_app("summary", "--month", "2026-01")[1])
        self.add(type="income", category="salary", amount="5000")
        self.add(amount="1000")
        self.add(amount="1000")
        self.add(category="rent", amount="3000")
        self.add(date="2026-02-01", amount="9999")
        self.run_app("budget", "set", "--month", "2026-01", "--amount", "10000")
        out = self.run_app("summary", "-month", "2026-01", "-top", "1")[1]
        for text in ("총수입: 5,000", "총지출: 5,000", "잔액: 0", "50.0%", "rent"):
            self.assertIn(text, out)
        self.assertNotIn("food", out)
        self.assertNotIn("경고", out)
        self.run_app("budget", "set", "--month", "2026-01", "--amount", "4000")
        out = self.run_app("summary", "--month", "2026-01")[1]
        self.assertIn("125.0%", out)
        self.assertIn("1,000원 초과", out)
        self.assertEqual(self.run_app("budget", "list")[1].count("2026-01"), 1)

    def test_category_rules(self):
        self.assertEqual(self.run_app("category", "add", "취미")[0], 0)
        self.assertEqual(self.run_app("category", "add", "취미")[0], 1)
        self.add(category="취미")
        self.assertEqual(self.run_app("category", "remove", "취미")[0], 1)
        self.assertEqual(self.run_app("category", "remove", "other")[0], 0)
        self.assertNotIn("other", self.run_app("category", "list")[1])
        self.run_app("recurring", "add", answers=["expense", "rent", "1", "", "", "1", "2026-01"])
        self.assertEqual(self.run_app("category", "remove", "rent")[0], 1)

    def test_csv_round_trip_and_bad_rows(self):
        source = self.root / "in.csv"
        source.write_text(
            HEADER + '2026-01-02,expense,food,3000,"김밥, 라면","a,b"\n'
            "2026-13-01,expense,food,1,,\n2026-01-03,expense,food,1,m,a,b\n2026-01-04,expense,none,1,,\n",
            encoding="utf-8-sig",
        )
        code, out, err = self.run_app("import", "--from", str(source))
        self.assertEqual(code, 1)
        self.assertIn("성공 1건, 실패 3건", out)
        for line in ("3행", "4행", "5행"):
            self.assertIn(line, err)
        target = self.root / "out.csv"
        self.assertEqual(self.run_app("export", "--out", str(target))[0], 1)
        self.assertEqual(self.run_app("export", "--out", str(target), "--month", "2026-01")[0], 0)
        self.assertEqual(
            target.read_text(encoding="utf-8").splitlines(),
            [HEADER.strip(), '2026-01-02,expense,food,3000,"김밥, 라면","a,b"'],
        )

    def test_bad_files_do_not_change_data(self):
        self.add()
        before = self.tx_file()
        source = self.root / "bad.csv"
        source.write_bytes((HEADER + "2026-01-02,expense,food,1,한글,\n").encode("cp949"))
        self.assertEqual(self.run_app("import", "--from", str(source))[0], 1)
        source.write_text("date,type\n", encoding="utf-8")
        self.assertEqual(self.run_app("import", "--from", str(source))[0], 1)
        self.assertEqual(self.run_app("import", "--from", str(self.root / "none.csv"))[0], 1)
        store = str(self.data / "transactions.jsonl")
        self.assertEqual(self.run_app("export", "--out", store, "--month", "2026-01")[0], 1)
        self.assertEqual(self.tx_file(), before)

    def test_corrupted_store_reports_line(self):
        self.add()
        with (self.data / "transactions.jsonl").open("a") as file:
            file.write("{broken\n")
        code, _, err = self.run_app("list")
        self.assertEqual(code, 1)
        self.assertIn("2번째 줄", err)

    def test_recurring_applies_once_per_month(self):
        self.run_app("recurring", "add", answers=["expense", "rent", "500000", "월세", "집", "31", "2026-02"])
        self.assertIn("시작월", self.run_app("recurring", "apply", "--month", "2026-01")[1])
        self.assertIn("생성됨", self.run_app("recurring", "apply", "--month", "2026-02")[1])
        self.assertIn("이미 생성됨", self.run_app("recurring", "apply", "--month", "2026-02")[1])
        self.assertIn("총 1건", self.run_app("search", "-from", "2026-02-28", "-to", "2026-02-28")[1])
        rule_id = re.search(r"^(\w{12})", self.run_app("recurring", "list")[1], re.M)[1]
        self.assertEqual(self.run_app("recurring", "remove", "--id", rule_id)[0], 0)
        self.assertEqual(self.run_app("recurring", "remove", "--id", rule_id)[0], 1)

    def test_backup_copies_all_files(self):
        self.add()
        self.assertEqual(self.run_app("backup")[0], 0)
        files = sorted(path.name for path in (self.root / "backups").iterdir())
        self.assertEqual([name.split("_")[0] for name in files], ["budgets", "categories", "recurring", "transactions"])
        self.assertTrue(all(re.fullmatch(r"\w+_\d{8}_\d{6}\.jsonl", name) for name in files))

    def test_help_and_usage_errors(self):
        for argv in (["-help"], ["add", "--help"], ["budget", "set", "-help"]):
            self.assertEqual(self.run_app(*argv)[0], 0)
        self.assertEqual(self.run_app("summary")[0], 2)
        self.assertIn("[로그] list", self.run_app("list", "-verbose")[2])

    def test_table_aligns_korean(self):
        lines = table(["이름", "금액"], [["가나다", "1"], ["ab", "1,000"]], right=["금액"]).splitlines()
        self.assertEqual(len({display_width(line) for line in lines}), 1)


if __name__ == "__main__":
    unittest.main()
