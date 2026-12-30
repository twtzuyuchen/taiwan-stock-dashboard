#!/usr/bin/env python3
"""
import_chip_excel.py
====================
把手填的籌碼追蹤 Excel（總表＋每檔子頁逐日列）匯入為歷史種子資料
data/chip_history.json，作為程式自動計算的對照基準。

規則：
  - 只收更新到全表最新日期的個股；停更個股整檔排除並列出。
  - 不匯入私人欄位：持有均價／持有張數／防守停損線／第一波目標價／盤後觀察筆記。
  - 比率欄位維持 Excel 原始小數（例如維持率 1.374 = 137.4%），不做單位轉換，
    避免與原始檔對照時產生誤差；判讀時自行乘 100。

用法：
    python scripts/import_chip_excel.py --xlsx 12-30_FINAL.xlsx \
        --out data/chip_history.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from chip_tracking import parse_chip_excel


def main() -> None:
    parser = argparse.ArgumentParser(description="匯入籌碼追蹤 Excel 為歷史種子 JSON")
    parser.add_argument("--xlsx", required=True, help="Excel 檔案路徑")
    parser.add_argument("--out", default="data/chip_history.json")
    args = parser.parse_args()

    parsed = parse_chip_excel(args.xlsx)
    payload = {
        "source": Path(args.xlsx).name,
        "imported_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "latest_date": parsed["latest_date"],
        "note": "比率欄位為 Excel 原始小數（1.374=137.4%）；私人欄位（持有/停損/目標/筆記）未匯入",
        "names": parsed["names"],
        "dropped_stale": parsed["dropped"],
        "stocks": parsed["stocks"],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    total_rows = sum(len(v) for v in parsed["stocks"].values())
    print(f"最新日期 {parsed['latest_date']}：收錄 {len(parsed['stocks'])} 檔、"
          f"共 {total_rows} 列 -> {out}")
    for d in parsed["dropped"]:
        print(f"  排除停更：{d['stock_id']} {d['name']}（最後更新 {d['last_date']}）")


if __name__ == "__main__":
    main()
