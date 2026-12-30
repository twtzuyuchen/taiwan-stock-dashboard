"""
chip_tracking.py
================
籌碼結構追蹤（原 Excel「台股個股籌碼結構與均線位置追蹤」總表欄位的程式版）。

把原本每天手填 Excel 的欄位改由 FinMind 資料自動計算：
  收盤價 / 5-20-60MA / 月線乖離 / 均線格局 / 成交量
  融資餘額與增減 / 融券餘額 / 券資比 / 融資成本(估) / 融資維持率(估)
  三大法人買賣超(張) / 法人成本(近N日) / 投信成本(近N日) 與乖離
  借券賣出餘額 / 當日借券賣出 / 千張大戶持股比(週)

口徑說明（與 Excel 手填版的差異，頁面上也會標示）：
  - 融資成本／維持率是「加權平均成本法」估算值（同 finmind-stock-checker /
    margin-maintenance-ratio-screening 兩個 repo 的方法），不是券商公告值。
    融資成數一般股 60%、ETF 90%（Excel 手填版對 0050 也用 60%，兩者會不同）。
  - 法人／投信成本是近 cost_lookback_days 個交易日「買超日」以收盤價加權的
    估算成本；Excel 手填版是更長窗口的累計值，數字不會完全相同。
  - 借券欄位來自 FinMind TaiwanDailyShortSaleBalances；該資料集欄位命名若與
    預期不同或抓取失敗，欄位會是 None（頁面顯示「—」），不中斷流程。
  - 持有均價／張數／停損／目標價／盤後筆記屬私人紀錄，不進本模組、不進 repo；
    匯入 Excel 時也會刻意排除這些欄位。

警示訊號（門檻來自 Excel「補充指標說明與判讀邏輯」，可在 config
scoring.chip_tracking_detail 調整）：
  - 維持率(估) < 130% 斷頭風險；130–140% 逼近追繳線
  - 月線負乖離 <= -10% 且維持率偏低：技術性反彈／主力低接觀察
  - 券資比 > 20% 且站回月線且借券賣出餘額下降：軋空＋回補觀察
  - 收盤跌破投信成本 5% 以上：提防投信停損結帳賣壓
"""
from __future__ import annotations

import re

import pandas as pd

from signals import _daily_net_by_category

# Excel 子頁欄位順序（A=日期 ... AB=盤後筆記）。匯入時只取到 AA 成交量，
# AB 盤後觀察筆記與表頭的持有均價/張數/停損/目標價不匯入（私人紀錄）。
EXCEL_COLUMNS = [
    "date", "stock_id", "name", "close",
    "margin_cost", "maintenance_ratio_calc", "maintenance_ratio_broker",
    "margin_balance_lots", "margin_change_lots", "short_balance_lots",
    "short_margin_ratio",
    "foreign_net_lots", "trust_net_lots", "dealer_net_lots", "inst_net_lots",
    "inst_cost", "trust_cost",
    "sbl_balance_lots", "sbl_daily_lots", "big_holder_1000_pct",
    "trust_cost_deviation",
    "ma5", "ma20", "ma60", "ma20_deviation", "ma_pattern", "volume_lots",
]

_LEVEL_LOWER_BOUND_RE = re.compile(r"([\d,]+)")


def _f(value):
    """轉 float，失敗或 NaN 回 None。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(v) else v


def _round(value, digits=2):
    return round(value, digits) if value is not None else None


# ---------------------------------------------------------------------------
# Excel 匯入（歷史種子）
# ---------------------------------------------------------------------------

def parse_chip_excel(path: str) -> dict:
    """解析籌碼追蹤 Excel，回傳 {stock_id: [逐日 dict, ...]}。

    只收「更新到全表最新日期」的個股：子頁最後一列日期落後全表最新日期者
    （例如停更的個股）整檔排除。總表與說明頁不解析，逐日資料以子頁為準。
    需要 openpyxl。
    """
    import datetime as dt

    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    per_stock: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    latest_overall = None

    for ws in wb.worksheets:
        if ws.title in ("總表",) or "說明" in ws.title:
            continue
        rows = []
        # 子頁第 5 列是欄位表頭、第 6 列起是逐日資料；日期格式過濾會擋掉表頭列
        for raw in ws.iter_rows(min_row=6, max_col=len(EXCEL_COLUMNS), values_only=True):
            date_val = raw[0]
            if isinstance(date_val, (dt.datetime, dt.date)):
                date_str = date_val.strftime("%Y-%m-%d")
            elif isinstance(date_val, str) and re.match(r"\d{4}-\d{2}-\d{2}", date_val):
                date_str = date_val[:10]
            else:
                continue
            row = dict(zip(EXCEL_COLUMNS, raw))
            row["date"] = date_str
            row["stock_id"] = str(row["stock_id"]).strip() if row["stock_id"] is not None else ""
            if not row["stock_id"]:
                continue
            rows.append(row)
            if latest_overall is None or date_str > latest_overall:
                latest_overall = date_str
        if rows:
            sid = rows[-1]["stock_id"]
            per_stock[sid] = rows
            names[sid] = str(rows[-1].get("name") or sid)

    kept, dropped = {}, []
    for sid, rows in per_stock.items():
        if rows[-1]["date"] == latest_overall:
            kept[sid] = rows
        else:
            dropped.append({"stock_id": sid, "name": names[sid],
                            "last_date": rows[-1]["date"]})
    return {"latest_date": latest_overall, "stocks": kept,
            "names": {sid: names[sid] for sid in kept}, "dropped": dropped}


# ---------------------------------------------------------------------------
# 每日自動計算
# ---------------------------------------------------------------------------

def estimate_margin_cost(margin_df: pd.DataFrame, price_df: pd.DataFrame):
    """加權平均成本法回推融資成本（同 finmind-stock-checker.compute_est_cost）。

    回傳 (融資餘額張數, 估計融資成本, 日期)；無法估計時成本為 None。
    margin_df 欄位需含 date / MarginPurchaseTodayBalance / MarginPurchaseBuy（張）。
    """
    if margin_df is None or margin_df.empty or price_df is None or price_df.empty:
        return None, None, None
    price_by_date = {
        str(d)[:10]: _f(c)
        for d, c in zip(price_df["date"], price_df["close"])
    }
    df = margin_df.sort_values("date")
    cost_prev = None
    last_balance = None
    last_date = None
    for _, row in df.iterrows():
        date_str = str(row["date"])[:10]
        close = price_by_date.get(date_str)
        balance = _f(row.get("MarginPurchaseTodayBalance"))
        buy = _f(row.get("MarginPurchaseBuy")) or 0.0
        if close is None or balance is None:
            continue
        last_balance, last_date = balance, date_str
        if balance <= 0:
            cost_prev = None
            continue
        if cost_prev is None or buy >= balance:
            cost_prev = close  # 種子值：假設既有部位以當日收盤價買進
        else:
            cost_prev = (cost_prev * (balance - buy) + close * buy) / balance
    return last_balance, cost_prev, last_date


def _category_cost(price_df: pd.DataFrame, pivot: pd.DataFrame,
                   category: str | None, lookback_days: int):
    """近 N 個交易日「買超日」以收盤價加權的估算成本；category=None 為三大法人合計。"""
    if price_df is None or price_df.empty or pivot is None or pivot.empty:
        return None
    price = price_df.sort_values("date").tail(lookback_days)
    close_by_date = {str(d)[:10]: _f(c) for d, c in zip(price["date"], price["close"])}
    total_shares = 0.0
    total_amount = 0.0
    for date_str, close in close_by_date.items():
        if close is None or date_str not in pivot.index:
            continue
        if category is None:
            net = sum(_f(pivot.loc[date_str, c]) or 0.0
                      for c in ("外資", "投信", "自營商") if c in pivot.columns)
        elif category in pivot.columns:
            net = _f(pivot.loc[date_str, category]) or 0.0
        else:
            return None
        if net > 0:
            total_shares += net
            total_amount += net * close
    if total_shares <= 0:
        return None
    return total_amount / total_shares


def _sbl_latest(sbl_df: pd.DataFrame):
    """從 TaiwanDailyShortSaleBalances 取借券賣出餘額與當日借券賣出（張）。

    欄位命名以包含 SBL 的欄位為準做防禦式比對：餘額找 SBL+CurrentDayBalance，
    當日賣出找 SBL+ShortSales（排除 Balance/Quota/Returns）。找不到就回 None，
    並回傳實際欄位名供除錯。回傳 (balance, daily, prev_balance, date, columns)。
    """
    if sbl_df is None or sbl_df.empty:
        return None, None, None, None, []
    cols = [str(c) for c in sbl_df.columns]

    def find(*must, exclude=()):
        for c in cols:
            lc = c.lower()
            if all(m.lower() in lc for m in must) and not any(e.lower() in lc for e in exclude):
                return c
        return None

    bal_col = find("sbl", "currentdaybalance") or find("sbl", "balance", exclude=("previous",))
    prev_col = find("sbl", "previousdaybalance")
    daily_col = find("sbl", "shortsales", exclude=("balance", "quota", "return"))
    df = sbl_df.sort_values("date") if "date" in sbl_df.columns else sbl_df
    latest = df.iloc[-1]
    prev_balance = _f(latest[prev_col]) if prev_col else None
    if prev_balance is None and bal_col and len(df) >= 2:
        prev_balance = _f(df.iloc[-2][bal_col])
    return (
        _f(latest[bal_col]) if bal_col else None,
        _f(latest[daily_col]) if daily_col else None,
        prev_balance,
        str(latest["date"])[:10] if "date" in sbl_df.columns else None,
        cols,
    )


def _big_holder_1000_pct(shareholding_df: pd.DataFrame):
    """千張大戶（持股 >= 1,000,000 股）合計持股比（%），取最新一週。"""
    if shareholding_df is None or shareholding_df.empty:
        return None, None
    required = {"date", "HoldingSharesLevel", "percent"}
    if not required.issubset(shareholding_df.columns):
        return None, None
    df = shareholding_df.copy()

    def lower_bound(level) -> int:
        m = _LEVEL_LOWER_BOUND_RE.search(str(level))
        return int(m.group(1).replace(",", "")) if m else -1

    df["_lb"] = df["HoldingSharesLevel"].apply(lower_bound)
    big = df[df["_lb"] >= 1_000_000]
    if big.empty:
        return None, None
    by_date = big.groupby("date")["percent"].sum().sort_index()
    return round(float(by_date.iloc[-1]), 2), str(by_date.index[-1])[:10]


def _ma_pattern(close, ma5, ma20, ma60) -> str:
    if None in (close, ma5, ma20, ma60):
        return "資料不足"
    if ma5 > ma20 > ma60:
        return "多頭排列(5>20>60)"
    if ma5 < ma20 < ma60:
        return "空頭排列(5<20<60)"
    if close >= ma20:
        return "站上月線轉強"
    return "跌破月線整理"


def compute_chip_tracking(stock_id: str, price_df, margin_df, inst_df,
                          shareholding_df, sbl_df, detail_config: dict | None = None) -> dict:
    """計算單檔最新一日的籌碼追蹤欄位與警示訊號。缺資料的欄位為 None。"""
    cfg = detail_config or {}
    cost_lookback = int(cfg.get("cost_lookback_days", 20))
    etf_ids = {str(x) for x in cfg.get("etf_ids", ["0050"])}
    financing_ratio = float(cfg.get("etf_financing_ratio", 0.9)) \
        if str(stock_id) in etf_ids else float(cfg.get("financing_ratio", 0.6))

    result: dict = {"available": False, "stock_id": str(stock_id),
                    "financing_ratio": financing_ratio, "alerts": []}
    if price_df is None or price_df.empty or "close" not in price_df.columns:
        result["reason"] = "股價資料不足"
        return result

    price = price_df.sort_values("date")
    close_series = price["close"].astype(float)
    close = _f(close_series.iloc[-1])
    ma5 = _f(close_series.rolling(5).mean().iloc[-1]) if len(price) >= 5 else None
    ma20 = _f(close_series.rolling(20).mean().iloc[-1]) if len(price) >= 20 else None
    ma60 = _f(close_series.rolling(60).mean().iloc[-1]) if len(price) >= 60 else None
    volume_lots = None
    if "Trading_Volume" in price.columns:
        v = _f(price["Trading_Volume"].iloc[-1])
        volume_lots = round(v / 1000) if v is not None else None  # 股 -> 張

    # 融資融券
    margin_balance = margin_change = short_balance = None
    margin_date = None
    if margin_df is not None and not margin_df.empty:
        m = margin_df.sort_values("date")
        latest_m = m.iloc[-1]
        margin_date = str(latest_m["date"])[:10]
        margin_balance = _f(latest_m.get("MarginPurchaseTodayBalance"))
        short_balance = _f(latest_m.get("ShortSaleTodayBalance"))
        if len(m) >= 2 and margin_balance is not None:
            prev = _f(m.iloc[-2].get("MarginPurchaseTodayBalance"))
            margin_change = margin_balance - prev if prev is not None else None
    _, margin_cost, _ = estimate_margin_cost(margin_df, price_df)
    maintenance_pct = None
    if close and margin_cost:
        maintenance_pct = close / (margin_cost * financing_ratio) * 100
    short_margin_ratio_pct = None
    if short_balance is not None and margin_balance:
        short_margin_ratio_pct = short_balance / margin_balance * 100

    # 三大法人（股 -> 張）
    pivot = _daily_net_by_category(inst_df) if inst_df is not None else pd.DataFrame()
    inst_date = None
    nets: dict[str, float | None] = {"外資": None, "投信": None, "自營商": None}
    if not pivot.empty:
        inst_date = str(pivot.index[-1])[:10]
        for cat in nets:
            if cat in pivot.columns:
                v = _f(pivot[cat].iloc[-1])
                nets[cat] = round(v / 1000) if v is not None else None
    inst_net = sum(v for v in nets.values() if v is not None) \
        if any(v is not None for v in nets.values()) else None
    inst_cost = _category_cost(price_df, pivot, None, cost_lookback)
    trust_cost = _category_cost(price_df, pivot, "投信", cost_lookback)
    trust_dev_pct = (close - trust_cost) / trust_cost * 100 \
        if close and trust_cost else None

    sbl_balance, sbl_daily, sbl_prev, sbl_date, _ = _sbl_latest(sbl_df)
    big_pct, big_date = _big_holder_1000_pct(shareholding_df)
    ma20_dev_pct = (close - ma20) / ma20 * 100 if close and ma20 else None

    result.update({
        "available": True,
        "date": str(price["date"].iloc[-1])[:10],
        "margin_date": margin_date, "inst_date": inst_date,
        "sbl_date": sbl_date, "big_holder_date": big_date,
        "close": _round(close), "ma5": _round(ma5), "ma20": _round(ma20),
        "ma60": _round(ma60), "ma20_deviation_pct": _round(ma20_dev_pct),
        "ma_pattern": _ma_pattern(close, ma5, ma20, ma60),
        "volume_lots": volume_lots,
        "margin_balance_lots": _round(margin_balance, 0),
        "margin_change_lots": _round(margin_change, 0),
        "short_balance_lots": _round(short_balance, 0),
        "short_margin_ratio_pct": _round(short_margin_ratio_pct),
        "margin_cost_est": _round(margin_cost),
        "maintenance_ratio_pct": _round(maintenance_pct, 1),
        "foreign_net_lots": nets["外資"], "trust_net_lots": nets["投信"],
        "dealer_net_lots": nets["自營商"], "inst_net_lots": inst_net,
        "inst_cost": _round(inst_cost), "trust_cost": _round(trust_cost),
        "trust_cost_deviation_pct": _round(trust_dev_pct, 1),
        "cost_lookback_days": cost_lookback,
        "sbl_balance_lots": _round(sbl_balance, 0),
        "sbl_daily_lots": _round(sbl_daily, 0),
        "big_holder_1000_pct": big_pct,
    })

    # 警示訊號（門檻見模組 docstring；config 可調）
    alerts = []
    danger = float(cfg.get("maintenance_danger_pct", 130))
    warn = float(cfg.get("maintenance_warn_pct", 140))
    if maintenance_pct is not None and maintenance_pct < danger:
        alerts.append({"level": "red",
                       "text": f"融資維持率(估) {maintenance_pct:.1f}% 低於 {danger:.0f}% 追繳線，斷頭賣壓風險高"})
    elif maintenance_pct is not None and maintenance_pct < warn:
        alerts.append({"level": "yellow",
                       "text": f"融資維持率(估) {maintenance_pct:.1f}% 逼近 {danger:.0f}% 追繳線"})
    dev_threshold = float(cfg.get("ma20_negative_deviation_pct", -10))
    if (ma20_dev_pct is not None and ma20_dev_pct <= dev_threshold
            and maintenance_pct is not None and maintenance_pct < warn):
        alerts.append({"level": "yellow",
                       "text": f"月線負乖離 {ma20_dev_pct:.1f}% 且維持率偏低，留意技術性反彈／主力低接"})
    squeeze_ratio = float(cfg.get("short_squeeze_ratio_pct", 20))
    if (short_margin_ratio_pct is not None and short_margin_ratio_pct > squeeze_ratio
            and close and ma20 and close >= ma20
            and sbl_balance is not None and sbl_prev is not None
            and sbl_balance < sbl_prev):
        alerts.append({"level": "green",
                       "text": f"券資比 {short_margin_ratio_pct:.1f}% 偏高、站回月線且借券賣出回補，留意軋空加速"})
    trust_breach = float(cfg.get("trust_cost_breach_pct", -5))
    if trust_dev_pct is not None and trust_dev_pct <= trust_breach:
        alerts.append({"level": "red",
                       "text": f"收盤低於投信成本(近{cost_lookback}日估) {abs(trust_dev_pct):.1f}%，提防投信停損結帳賣壓"})
    result["alerts"] = alerts
    return result
