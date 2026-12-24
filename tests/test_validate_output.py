"""validate_output 離線單元測試（合成資料，不連網）。"""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from validate_output import business_day_lag, validate  # noqa: E402

# 2026-12-25 是週五，12-26/27 週末，12-28 週一
FRI = dt.date(2026, 12, 25)
SAT = dt.date(2026, 12, 26)
MON = dt.date(2026, 12, 28)
TUE = dt.date(2026, 12, 29)
WED = dt.date(2026, 12, 30)


def make_docs(root: Path, ids, price_date, index_date=None, pad=6000):
    root.mkdir(parents=True, exist_ok=True)
    links = "\n".join(f'<a href="{s}_dashboard.html">{s}</a>' for s in ids)
    (root / "index.html").write_text(
        f"<html>更新時間：{(index_date or price_date)} 19:00\n{links}\n"
        + "x" * 600 + "</html>", encoding="utf-8")
    for s in ids:
        (root / f"{s}_dashboard.html").write_text(
            f"<html>{s}<table><tr><td class=\"k\">股價日期</td>"
            f"<td class=\"v\">{price_date}</td></tr></table>"
            + "x" * pad + "</html>", encoding="utf-8")
    (root / "market_overview.html").write_text(
        f"<html>{price_date}</html>", encoding="utf-8")


class TestBusinessDayLag(unittest.TestCase):
    def test_weekend(self):
        self.assertEqual(business_day_lag(FRI, SAT), 0)
        self.assertEqual(business_day_lag(FRI, MON), 1)
        self.assertEqual(business_day_lag(FRI, TUE), 2)
        self.assertEqual(business_day_lag(FRI, WED), 3)

    def test_same_day_and_future(self):
        self.assertEqual(business_day_lag(FRI, FRI), 0)
        self.assertEqual(business_day_lag(MON, FRI), -1)


class TestValidate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.docs = Path(self.tmp.name) / "docs"

    def tearDown(self):
        self.tmp.cleanup()

    def test_pass_friday_data_checked_monday(self):
        make_docs(self.docs, ["2330", "1303"], FRI)
        errors, _ = validate(self.docs, ["2330", "1303"], MON)
        self.assertEqual(errors, [])

    def test_stale_data_fails(self):
        make_docs(self.docs, ["2330"], FRI)
        errors, _ = validate(self.docs, ["2330"], WED)
        self.assertTrue(any("過舊" in e for e in errors))

    def test_missing_page_fails(self):
        make_docs(self.docs, ["2330"], FRI)
        errors, _ = validate(self.docs, ["2330", "9999"], FRI)
        self.assertTrue(any("9999" in e for e in errors))

    def test_empty_page_fails(self):
        make_docs(self.docs, ["2330"], FRI, pad=10)
        errors, _ = validate(self.docs, ["2330"], FRI)
        self.assertTrue(any("過小" in e for e in errors))

    def test_index_missing_link_fails(self):
        make_docs(self.docs, ["2330"], FRI)
        errors, _ = validate(self.docs, ["2330", "1303"], FRI)
        self.assertTrue(any("未連結" in e for e in errors))

    def test_orphan_page_warns_only(self):
        make_docs(self.docs, ["2330"], FRI)
        (self.docs / "0050_dashboard.html").write_text("x" * 6000, encoding="utf-8")
        errors, warnings = validate(self.docs, ["2330"], FRI)
        self.assertEqual(errors, [])
        self.assertTrue(any("舊個股頁" in w for w in warnings))

    def test_future_price_date_fails(self):
        make_docs(self.docs, ["2330"], MON)
        errors, _ = validate(self.docs, ["2330"], FRI)
        self.assertTrue(any("未來" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
