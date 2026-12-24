#!/usr/bin/env python3
"""驗證儀表板產出完整性與資料新鮮度（P0 可靠性護欄）。

在 commit / 部署前執行，確保：
  1. docs/index.html 存在，且連結的個股頁與 config watchlist 完全一致；
  2. 每檔 watchlist 個股頁都存在、非空殼（大小下限）、含股票代號；
  3. 每檔個股頁的「股價日期」不是舊資料：以工作日計算落後天數，
     容忍週末與國定假日（預設最多落後 2 個工作日）。

大盤頁（market_overview.html）依原設計允許產出失敗而不中斷個股流程，
因此只警告、不擋部署。docs 內不在 watchlist 的舊個股頁（孤兒頁）
同樣只警告，列出來供人工清理。

用法：
    python scripts/validate_output.py --config config/config.yaml --docs docs
離開碼：0 = 通過（可有警告）；1 = 有錯誤，不應 commit / 部署。
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
PRICE_DATE_RE = re.compile(r"股價日期</td>\s*<td[^>]*>(\d{4}-\d{2}-\d{2})</td>")
INDEX_LINK_RE = re.compile(r'href="(\d+)_dashboard\.html"')
INDEX_UPDATED_RE = re.compile(r"更新時間：(\d{4}-\d{2}-\d{2})")


def business_day_lag(data_date: dt.date, today: dt.date) -> int:
    """data_date 落後 today 幾個工作日（週一至週五）。

    例：週五的資料在週六/週日/週一檢查，落後分別為 0/0/1；
    週一為假日、週二收盤前檢查，週五資料落後 2（週一+週二），
    仍在預設容忍值內。data_date 在未來回傳負值。
    """
    if data_date >= today:
        return 0 if data_date == today else -1
    lag = 0
    d = data_date
    while d < today:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            lag += 1
    return lag


def load_watchlist_ids(config_path: Path) -> list[str]:
    """從 config 讀 watchlist 股票代號；無 PyYAML 時退回文字解析。"""
    text = config_path.read_text(encoding="utf-8")
    try:
        import yaml

        cfg = yaml.safe_load(text) or {}
        ids = [str(w["stock_id"]) for w in cfg.get("watchlist", [])]
        if ids:
            return ids
    except Exception:
        pass
    return re.findall(r'-\s*stock_id:\s*"?(\d+)"?', text)


def parse_price_date(html: str) -> dt.date | None:
    m = PRICE_DATE_RE.search(html)
    if not m:
        return None
    try:
        return dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def validate(
    docs_dir: Path,
    expected_ids: list[str],
    today: dt.date,
    max_business_day_lag: int = 2,
    min_page_bytes: int = 5000,
) -> tuple[list[str], list[str]]:
    """回傳 (errors, warnings)。errors 非空代表不應部署。"""
    errors: list[str] = []
    warnings: list[str] = []

    if not expected_ids:
        errors.append("config watchlist 為空，無法驗證預期頁數")
        return errors, warnings

    index = docs_dir / "index.html"
    if not index.exists():
        errors.append("docs/index.html 不存在")
    else:
        html = index.read_text(encoding="utf-8", errors="ignore")
        if index.stat().st_size < 500:
            errors.append(f"docs/index.html 過小（{index.stat().st_size} bytes），疑似空產出")
        linked = INDEX_LINK_RE.findall(html)
        missing_links = [s for s in expected_ids if s not in linked]
        extra_links = [s for s in linked if s not in expected_ids]
        if missing_links:
            errors.append(f"index.html 未連結 watchlist 個股頁：{', '.join(missing_links)}")
        if extra_links:
            errors.append(f"index.html 連結了非 watchlist 個股頁：{', '.join(extra_links)}")
        m = INDEX_UPDATED_RE.search(html)
        if not m:
            errors.append("index.html 找不到更新時間")
        else:
            updated = dt.date.fromisoformat(m.group(1))
            lag = business_day_lag(updated, today)
            if lag < 0:
                errors.append(f"index.html 更新時間在未來：{updated}")
            elif lag > max_business_day_lag:
                errors.append(
                    f"index.html 更新時間過舊：{updated}（落後 {lag} 個工作日，"
                    f"上限 {max_business_day_lag}）"
                )

    for stock_id in expected_ids:
        page = docs_dir / f"{stock_id}_dashboard.html"
        if not page.exists():
            errors.append(f"{stock_id} 個股頁不存在：{page.name}")
            continue
        size = page.stat().st_size
        if size < min_page_bytes:
            errors.append(f"{stock_id} 個股頁過小（{size} bytes < {min_page_bytes}），疑似空殼")
            continue
        html = page.read_text(encoding="utf-8", errors="ignore")
        if stock_id not in html:
            errors.append(f"{stock_id} 個股頁內容不含股票代號")
        price_date = parse_price_date(html)
        if price_date is None:
            errors.append(f"{stock_id} 個股頁找不到「股價日期」欄位")
            continue
        lag = business_day_lag(price_date, today)
        if lag < 0:
            errors.append(f"{stock_id} 股價日期在未來：{price_date}")
        elif lag > max_business_day_lag:
            errors.append(
                f"{stock_id} 股價日期過舊：{price_date}（落後 {lag} 個工作日，"
                f"上限 {max_business_day_lag}）"
            )

    # 大盤頁：原設計允許失敗略過，只警告
    market = docs_dir / "market_overview.html"
    if not market.exists():
        warnings.append("market_overview.html 不存在（大盤頁產出失敗時屬預期行為）")
    else:
        dates = [dt.date.fromisoformat(d) for d in DATE_RE.findall(
            market.read_text(encoding="utf-8", errors="ignore"))]
        past = [d for d in dates if d <= today]
        if past and business_day_lag(max(past), today) > max_business_day_lag:
            warnings.append(f"market_overview.html 資料日期偏舊：{max(past)}")

    # 孤兒頁：docs 內不在 watchlist 的舊個股頁，只警告供人工清理
    orphans = sorted(
        p.name for p in docs_dir.glob("*_dashboard.html")
        if p.name.removesuffix("_dashboard.html") not in expected_ids
    )
    if orphans:
        warnings.append(
            f"docs 內有 {len(orphans)} 個不在 watchlist 的舊個股頁（仍會被部署，"
            f"建議人工清理）：{', '.join(orphans[:10])}"
            + (" …" if len(orphans) > 10 else "")
        )

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="驗證儀表板產出完整性與新鮮度")
    parser.add_argument("--config", default="config/config.yaml")
    parser.add_argument("--docs", default="docs")
    parser.add_argument("--today", default=None,
                        help="檢查基準日 YYYY-MM-DD（預設台北時間今日，測試用）")
    parser.add_argument("--max-business-day-lag", type=int, default=2)
    parser.add_argument("--min-page-bytes", type=int, default=5000)
    args = parser.parse_args()

    if args.today:
        today = dt.date.fromisoformat(args.today)
    else:
        try:
            from zoneinfo import ZoneInfo

            today = dt.datetime.now(ZoneInfo("Asia/Taipei")).date()
        except Exception:
            today = dt.date.today()

    expected_ids = load_watchlist_ids(Path(args.config))
    errors, warnings = validate(
        Path(args.docs), expected_ids, today,
        max_business_day_lag=args.max_business_day_lag,
        min_page_bytes=args.min_page_bytes,
    )
    for w in warnings:
        print(f"⚠ {w}")
    if errors:
        for e in errors:
            print(f"✗ {e}")
        print(f"驗證失敗：{len(errors)} 個錯誤（watchlist {len(expected_ids)} 檔，基準日 {today}）")
        return 1
    print(f"✓ 驗證通過：watchlist {len(expected_ids)} 檔個股頁齊全、資料日期在容忍範圍內（基準日 {today}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
