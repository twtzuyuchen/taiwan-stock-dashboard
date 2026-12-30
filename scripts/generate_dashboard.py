"""
generate_dashboard.py
======================
呈現層：把 analyze.py 算出的結構化結果，套入 HTML 樣板，產出視覺化儀表板。

用法：
    python generate_dashboard.py --config config/config.yaml --stock 2618
    python generate_dashboard.py --stock 2618 --demo   # 用示範資料產出（不需要網路）
"""
from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader

from analyze import analyze_stock

LIGHT_LABELS = {
    "green": "良好",
    "yellow": "留意",
    "red": "警示",
}


def light_pill_class(light: str) -> str:
    return light  # green / yellow / red 對應到 CSS class


def build_context(stock_id: str, stock_name: str, watch_cfg: dict, analysis: dict,
                   lookback_days: int, is_demo: bool) -> dict:
    inst = analysis["institutional_position"]
    chip = analysis["chip_cleanliness"]
    tech = analysis["technical"]
    fund = analysis["fundamental"]

    composite = analysis["composite_score"]
    composite_light = "green" if composite >= 70 else ("yellow" if composite >= 40 else "red")

    recommendation_text, recommendation_class = "建議布局", ""
    if composite < 40:
        recommendation_text, recommendation_class = "建議觀望", "avoid"
    elif composite < 70:
        recommendation_text, recommendation_class = "區間操作", "caution"

    unrealized = inst.get("unrealized_pct")
    if unrealized is None:
        unrealized_text, unrealized_class = "N/A", ""
    else:
        unrealized_text = f"{unrealized:+.2f}%"
        unrealized_class = "pos" if unrealized >= 0 else "neg"

    today = dt.date.today().isoformat()
    info_rows = [
        ("股價日期", today),
        ("融資日期", today),
        ("法人日期", today),
        ("籌碼分佈 CSV 日期", today),
        ("經營績效 CSV 日期", f"{today[:4]}/1Q" if False else today),
        ("SIGNAL_SUMMARY", dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")),
    ]

    lights = [
        {"name": "融資浮額清洗", "light": chip["light"], "status": LIGHT_LABELS[chip["light"]],
         "desc": "綜合近期融資餘額增減、融資使用率（是否接近追繳/斷頭風險）、大戶持股集中度趨勢三項，評估浮動籌碼是否洗清"},
        {"name": "籌碼集中度", "light": inst["light"], "status": LIGHT_LABELS[inst["light"]],
         "desc": "以近 N 個交易日三大法人買超天數佔比，衡量籌碼是否集中在主力（法人）買方"},
        {"name": "主力承接", "light": inst["light"], "status": LIGHT_LABELS[inst["light"]],
         "desc": "觀察三大法人近期買超力道是否轉強（近半段 vs 前半段買超力道比較），力道增強代表主力持續進場承接"},
        {"name": "技術趨勢", "light": tech["light"], "status": LIGHT_LABELS[tech["light"]],
         "desc": "以5日、20日、60日均線排列判斷多空：均線多頭排列為偏多，空頭排列為偏空，糾結交叉則為盤整"},
        {"name": "長期均線乖離", "light": "green" if tech.get("bias_safe", True) else "red",
         "status": "安全" if tech.get("bias_safe", True) else "偏離過大",
         "desc": "股價偏離60日均線的幅度，乖離率絕對值達20%以上視為偏離過大，追高或追空風險較高"},
        {"name": "基本面催化", "light": fund["light"], "status": LIGHT_LABELS[fund["light"]],
         "desc": "以最新月營收年增率為主要評分依據，並參考本益比河流位階（僅供參考、未計入評分），營收年增幅度越大分數越高"},
        {"name": "綜合風險", "light": composite_light, "status": LIGHT_LABELS[composite_light],
         "desc": "由籌碼乾淨度、主力布局、技術面、基本面四大構面依權重加總的綜合評分，反映整體風險等級"},
    ]

    signals = analysis.get("signals", {})
    ma_cross = signals.get("ma_cross", {})
    score_transition = signals.get("score_transition", {})
    cost_breach = signals.get("cost_breach", {})
    accumulation = signals.get("accumulation", {})
    triple_institution_buy = signals.get("triple_institution_buy", {})
    single_institution_streak = signals.get("single_institution_streak", {})
    short_term_entry = signals.get("short_term_entry", {})
    short_term_exit = signals.get("short_term_exit", {})
    swing_entry = signals.get("swing_entry", {})
    swing_exit = signals.get("swing_exit", {})

    def _signal_class(light):
        return light or "neutral"

    def _price_levels(sig):
        levels = []
        if sig.get("stop_loss_price") is not None:
            levels.append({"label": "停損參考價", "value": f"{sig['stop_loss_price']:.2f} 元"})
        if sig.get("take_profit_price") is not None:
            levels.append({"label": "第一停利參考價", "value": f"{sig['take_profit_price']:.2f} 元"})
        if sig.get("take_profit_price_2") is not None:
            levels.append({"label": "第二停利參考價", "value": f"{sig['take_profit_price_2']:.2f} 元"})
        if sig.get("risk_reward_ratio") is not None:
            levels.append({"label": "風險報酬比（第一停利）", "value": f"1 : {sig['risk_reward_ratio']:.2f}"})
        if sig.get("risk_reward_ratio_2") is not None:
            levels.append({"label": "風險報酬比（第二停利）", "value": f"1 : {sig['risk_reward_ratio_2']:.2f}"})
        return levels

    signal_cards = [
        {
            "name": "均線黃金／死亡交叉",
            "kind": "事件型",
            "text": ma_cross.get("text", "資料不足"),
            "light": _signal_class(ma_cross.get("light")),
            "active": ma_cross.get("signal") is not None,
        },
        {
            "name": "評分區間轉換",
            "kind": "事件型",
            "text": score_transition.get("text", "資料不足"),
            "light": _signal_class(score_transition.get("light")),
            "active": score_transition.get("signal") is not None,
        },
        {
            "name": "主力成本防守價",
            "kind": "狀態型",
            "text": cost_breach.get("text", "資料不足"),
            "light": _signal_class(cost_breach.get("light")),
            "active": cost_breach.get("breached") is True,
        },
        {
            "name": "主力建倉訊號",
            "kind": "狀態型",
            "text": accumulation.get("text", "資料不足"),
            "light": _signal_class(accumulation.get("light")),
            "active": accumulation.get("active") is True,
        },
        {
            "name": "三大法人同買",
            "kind": "狀態型",
            "text": triple_institution_buy.get("text", "資料不足"),
            "light": _signal_class(triple_institution_buy.get("light")),
            "active": triple_institution_buy.get("active") is True,
        },
        {
            "name": "單一法人連買",
            "kind": "狀態型",
            "text": single_institution_streak.get("text", "資料不足"),
            "light": _signal_class(single_institution_streak.get("light")),
            "active": single_institution_streak.get("active") is True,
        },
        {
            "name": "短線進場提醒（1-2週）",
            "kind": "狀態型",
            "text": short_term_entry.get("text", "資料不足"),
            "light": _signal_class(short_term_entry.get("light")),
            "active": short_term_entry.get("active") is True,
        },
        {
            "name": "短線出場提醒（1-2週）",
            "kind": "狀態型",
            "text": short_term_exit.get("text", "資料不足"),
            "light": _signal_class(short_term_exit.get("light")),
            "active": short_term_exit.get("active") is True,
            "price_levels": _price_levels(short_term_exit),
        },
        {
            "name": "波段進場提醒（1-2個月）",
            "kind": "狀態型",
            "text": swing_entry.get("text", "資料不足"),
            "light": _signal_class(swing_entry.get("light")),
            "active": swing_entry.get("active") is True,
        },
        {
            "name": "波段出場提醒（1-2個月）",
            "kind": "狀態型",
            "text": swing_exit.get("text", "資料不足"),
            "light": _signal_class(swing_exit.get("light")),
            "active": swing_exit.get("active") is True,
            "price_levels": _price_levels(swing_exit),
        },
    ]

    outlook = analysis.get("analyst_outlook", {"available": False})
    outlook_price_change = outlook.get("price_change", {})
    outlook_key_levels = outlook.get("key_levels", {})
    outlook_technical = outlook.get("technical_narrative", {})
    outlook_chip = outlook.get("chip_narrative", {})
    outlook_fund = outlook.get("fundamental_narrative", {})

    roce = analysis.get("capital_returns", {"available": False})

    # 籌碼結構追蹤卡（卡片7，原 Excel 總表欄位）：見 chip_tracking.py。
    # 缺資料欄位顯示「—」；維持率/成本為估算值，標籤上明示「(估)」。
    ct = analysis.get("chip_tracking", {"available": False})

    def _num(v, digits=2, suffix=""):
        return f"{v:,.{digits}f}{suffix}" if isinstance(v, (int, float)) else "—"

    def _signed(v, suffix=" 張"):
        return f"{v:+,}{suffix}" if isinstance(v, (int, float)) else "—"

    ct_rows = []
    if ct.get("available"):
        ct_rows = [
            ("資料日期（股價／融資／法人）",
             f"{ct.get('date') or '—'}／{ct.get('margin_date') or '—'}／{ct.get('inst_date') or '—'}"),
            ("收盤價", _num(ct.get("close"), 2, " 元")),
            ("5MA／20MA／60MA",
             f"{_num(ct.get('ma5'))}／{_num(ct.get('ma20'))}／{_num(ct.get('ma60'))} 元"),
            ("月線(20MA)乖離率", _num(ct.get("ma20_deviation_pct"), 1, "%")),
            ("均線格局", ct.get("ma_pattern") or "—"),
            ("當日成交量", _num(ct.get("volume_lots"), 0, " 張")),
            ("融資餘額（增減）",
             f"{_num(ct.get('margin_balance_lots'), 0, ' 張')}（{_signed(ct.get('margin_change_lots'))}）"),
            ("融券餘額／券資比",
             f"{_num(ct.get('short_balance_lots'), 0, ' 張')}／{_num(ct.get('short_margin_ratio_pct'), 1, '%')}"),
            ("融資成本(估)／維持率(估)",
             f"{_num(ct.get('margin_cost_est'))} 元／{_num(ct.get('maintenance_ratio_pct'), 1, '%')}"
             f"（成數 {int(ct.get('financing_ratio', 0.6) * 100)}%）"),
            ("外資／投信／自營商買賣超",
             f"{_signed(ct.get('foreign_net_lots'))}／{_signed(ct.get('trust_net_lots'))}"
             f"／{_signed(ct.get('dealer_net_lots'))}"),
            ("三大法人合計", _signed(ct.get("inst_net_lots"))),
            (f"法人成本(近{ct.get('cost_lookback_days', 20)}日估)", _num(ct.get("inst_cost"), 2, " 元")),
            (f"投信成本(近{ct.get('cost_lookback_days', 20)}日估)／乖離率",
             f"{_num(ct.get('trust_cost'))} 元／{_num(ct.get('trust_cost_deviation_pct'), 1, '%')}"),
            ("借券賣出餘額／當日借券賣出",
             f"{_num(ct.get('sbl_balance_lots'), 0, ' 張')}／{_num(ct.get('sbl_daily_lots'), 0, ' 張')}"),
            ("千張大戶持股比（週）",
             f"{_num(ct.get('big_holder_1000_pct'), 2, '%')}"
             + (f"（{ct['big_holder_date']}）" if ct.get("big_holder_date") else "")),
        ]

    tf = analysis.get("timeframe_alignment", {"available": False})
    eff = tech.get("efficiency", {"available": False})
    vol = tech.get("volatility", {"available": False})

    def _tf_label(block):
        if not block or block.get("direction") is None:
            return "—"
        note = f"（{block['note']}）" if block.get("note") else ""
        return f"{block['return_pct']:+.1f}%・{block['direction']}{note}"

    return dict(
        is_demo=is_demo,
        stock_id=stock_id,
        stock_name=stock_name,
        recommendation_text=recommendation_text,
        recommendation_class=recommendation_class,
        analysis_period=watch_cfg.get("analysis_period", "1-3個月"),
        risk_preference=watch_cfg.get("risk_preference", "積極"),
        holding=watch_cfg.get("holding", False),
        # 產業資訊：手動維護於 config.yaml watchlist 各檔股票的設定，非自動抓取（見 config.example.yaml 註解）
        sector=watch_cfg.get("sector", "尚未設定"),
        business_summary=watch_cfg.get("business_summary", "尚未設定，請於 config.yaml 該檔股票補上 business_summary 欄位"),
        us_relation=watch_cfg.get("us_relation", "尚未設定，請於 config.yaml 該檔股票補上 us_relation 欄位"),
        generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        info_rows=info_rows,
        composite_score=composite,
        composite_light=composite_light,
        risk_level=analysis["risk_level"],
        risk_light=composite_light,
        chip_score=chip["score"],
        chip_light=chip["light"],
        # 籌碼乾淨度細項（任一子項缺資料時為 None，樣板會顯示「—」）
        chip_momentum_score=chip.get("margin_momentum_score"),
        chip_utilization_score=chip.get("margin_utilization_score"),
        chip_holder_score=chip.get("holder_concentration_score"),
        inst_score=inst["score"],
        inst_light=inst["light"],
        trend_text=tech.get("trend", "N/A"),
        trend_light=tech["light"],
        pattern_text="良好" if composite >= 70 else "普通",
        pattern_light=composite_light,
        bias_text="安全" if tech.get("bias_safe", True) else "偏離過大",
        bias_light="green" if tech.get("bias_safe", True) else "red",
        fund_text=LIGHT_LABELS[fund["light"]],
        fund_light=fund["light"],
        inst_cost_text=(f"{inst['cost']:.2f} 元" if inst.get("cost") else "資料不足"),
        current_price_text=(f"{inst['current_price']:.2f} 元" if inst.get("current_price") else "N/A"),
        # 持有成本卡片（卡片5頂端）在瀏覽器端用 localStorage 記住使用者輸入，需要一個原始數字
        # （不是格式化字串）給 JavaScript 算浮盈虧用；沒有現價資料時傳 None，樣板會處理成 null
        current_price_raw=inst.get("current_price"),
        unrealized_text=unrealized_text,
        unrealized_class=unrealized_class,
        lookback_days=lookback_days,
        buy_days=inst.get("buy_days", 0),
        total_days=inst.get("total_days", lookback_days),
        lights=lights,
        scoring_limit_note="未觸發主力中期或基本面限制" if composite >= 50 else "評分受基本面／籌碼轉弱限制，建議降低部位",
        signal_cards=signal_cards,
        # 分析師關鍵價位與情境策略：完全由 analyze.py 的 compute_analyst_outlook() 自動計算
        # （見 scripts/analyst_outlook.py），不需要任何人工設定，所有追蹤股票都會顯示這張卡片；
        # 唯一的例外是「持有成本」——那是使用者自己的私人交易紀錄，程式無從得知，改成在網頁上
        # 讓使用者自行輸入，存在瀏覽器 localStorage（見樣板內嵌的 JavaScript），不會回傳到伺服器。
        ao_available=outlook.get("available", False),
        ao_reason=outlook.get("reason"),
        ao_price=outlook_price_change.get("price"),
        ao_change_pct=outlook_price_change.get("change_pct"),
        ao_support=outlook_key_levels.get("support"),
        ao_resistance=outlook_key_levels.get("resistance"),
        ao_range_days=outlook_key_levels.get("range_days"),
        ao_expected_range_low=outlook_key_levels.get("expected_range_low"),
        ao_expected_range_high=outlook_key_levels.get("expected_range_high"),
        ao_technical_available=outlook_technical.get("available", False),
        ao_technical_text=outlook_technical.get("text") or outlook_technical.get("reason"),
        ao_chip_available=outlook_chip.get("available", False),
        ao_chip_text=outlook_chip.get("text") or outlook_chip.get("reason"),
        ao_fund_available=outlook_fund.get("available", False),
        ao_fund_text=outlook_fund.get("text") or outlook_fund.get("reason"),
        ao_scenarios=outlook.get("scenarios", []),
        # 多時間尺度對齊（輔助判讀，不納入 composite_score，也沒有獨立燈號）：
        # 見 analyze.py 的 compute_timeframe_alignment()。
        tf_available=tf.get("available", False),
        tf_reason=tf.get("reason"),
        tf_short_text=_tf_label(tf.get("short")),
        tf_swing_text=_tf_label(tf.get("swing")),
        tf_mid_text=_tf_label(tf.get("mid")),
        tf_aligned=tf.get("aligned"),
        tf_conflicting=tf.get("conflicting"),
        tf_narrative=tf.get("narrative"),
        # 技術面效率指標＋ATR歷史波動度分位（輔助判讀，不納入 composite_score，也沒有獨立燈號）：
        # 見 analyze.py 的 _compute_trend_efficiency() / _compute_volatility_percentile()。
        eff_available=eff.get("available", False),
        eff_reason=eff.get("reason"),
        eff_text=eff.get("text"),
        eff_label=eff.get("label"),
        eff_ratio=eff.get("efficiency_ratio"),
        vol_available=vol.get("available", False),
        vol_reason=vol.get("reason"),
        vol_text=vol.get("text"),
        vol_label=vol.get("label"),
        vol_percentile=vol.get("percentile"),
        # 資本回報與獲利品質（卡片6）：ROCE 近5個完整會計年度趨勢，完全由 analyze.py 的
        # compute_roce_history() 自動計算（見 scripts/capital_returns.py），不需要任何人工設定。
        roce_available=roce.get("available", False),
        roce_reason=roce.get("reason"),
        roce_note=roce.get("note"),
        roce_years=roce.get("years", []),
        roce_avg=roce.get("avg_roce_pct"),
        roce_latest=roce.get("latest_roce_pct"),
        # 長期趨勢判讀（持續上升/下降、波動度）：見 capital_returns.py 的 _classify_trend()
        roce_trend=roce.get("trend", {"available": False}),
        # 是否高於隱含借款利率（資金成本的簡化代理，非完整WACC）
        roce_cost_of_capital_available=roce.get("cost_of_capital_available", False),
        roce_cost_of_capital_reason=roce.get("cost_of_capital_reason"),
        roce_cost_of_capital_narrative=roce.get("latest_cost_of_capital_narrative"),
        ct_available=ct.get("available", False),
        ct_reason=ct.get("reason"),
        ct_rows=ct_rows,
        ct_alerts=ct.get("alerts", []),
    )


def render(stock_id: str, config: dict, analysis: dict, template_dir: str,
           output_dir: str, is_demo: bool = False) -> Path:
    watch_cfg = next((w for w in config["watchlist"] if str(w["stock_id"]) == str(stock_id)),
                      {"name": stock_id, "analysis_period": "1-3個月", "risk_preference": "積極", "holding": False,
                       "sector": "尚未設定", "business_summary": "尚未設定", "us_relation": "尚未設定"})
    lookback_days = config.get("finmind", {}).get("lookback_trading_days", 10)

    ctx = build_context(stock_id, watch_cfg.get("name", stock_id), watch_cfg, analysis, lookback_days, is_demo)

    env = Environment(loader=FileSystemLoader(template_dir))
    template = env.get_template("dashboard_template.html")
    html = template.render(**ctx)

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    out_path = Path(output_dir) / f"{stock_id}_dashboard.html"
    out_path.write_text(html, encoding="utf-8")
    return out_path


def demo_analysis(stock_id: str) -> dict:
    """不需要網路的示範資料，數值參考截圖範例但標明為 demo。"""
    return {
        "stock_id": stock_id,
        "composite_score": 89,
        "risk_level": "低",
        "chip_cleanliness": {
            "score": 100, "light": "green",
            "margin_momentum_score": 100, "margin_change_pct": -12.4,
            "margin_utilization_score": 100, "margin_utilization_pct": 14.2,
            "holder_concentration_score": 100, "big_holder_pct": 46.8, "big_holder_pct_change": 1.6,
        },
        "institutional_position": {
            "cost": 68.4, "current_price": 71.2, "unrealized_pct": 4.09,
            "buy_days": 7, "total_days": 10, "score": 92, "light": "green",
        },
        "technical": {
            "trend": "偏多", "bias_pct": 8.3, "bias_safe": True, "score": 65, "light": "yellow",
            "efficiency": {
                "available": True, "efficiency_ratio": 0.58, "window_days": 20,
                "label": "高效率趨勢",
                "text": "近20個交易日效率指標為0.58（淨漲跌幅佔總波動路徑的比例），數值偏高代表走勢方向清楚、來回雜訊相對少，屬於較乾淨的趨勢走勢。",
            },
            "volatility": {
                "available": True, "atr": 2.35, "percentile": 72.0, "sample_size": 240,
                "label": "波動度中性",
                "text": "目前ATR處於近240個交易日自身歷史分布的第72百分位，波動度水準大致落在自身歷史的中段，無明顯異常放大或收斂。",
            },
        },
        "fundamental": {
            "revenue_yoy_pct": 18.4, "per_percentile": 42.0, "score": 78, "light": "green",
            "revenue_momentum": {
                "available": True,
                "latest_yoy_pct": 18.4,
                "recent_3m_avg_yoy_pct": 15.2,
                "prior_3m_avg_yoy_pct": 9.8,
                "acceleration_pct": 5.4,
                "positive_ratio_6m_pct": 100.0,
                "consecutive_positive_months": 8,
                "months_covered": 18,
                "label": "營收成長加速",
            },
        },
        "signals": {
            "ma_cross": {
                "signal": "golden_cross",
                "text": "黃金交叉：5日均線上穿20日均線，偏多訊號",
                "light": "green",
            },
            "score_transition": {
                "signal": "upgrade",
                "text": "評分轉強：由「區間」轉為「布局」",
                "light": "green",
            },
            "cost_breach": {
                "breached": False,
                "text": "現價仍在主力估算成本之上，尚未跌破防守價",
                "light": "green",
            },
            "accumulation": {
                "signal": "accumulating",
                "active": True,
                "text": "近20個交易日買超天數比例80%、買超力道加速、同期股價僅+6.3%，且出現2項價量型態佐證"
                         "（關鍵價位量增不漲、盤整期量縮至極致），符合主力悄悄建倉型態",
                "light": "green",
                "buy_ratio_pct": 80.0,
                "price_change_pct": 6.3,
                "sample_days": 20,
                "pattern_evidence_confirmed": ["關鍵價位量增不漲", "盤整期量縮至極致"],
                "pattern_evidence_available_count": 3,
            },
            "triple_institution_buy": {
                "signal": "triple_institution_buy",
                "active": True,
                "text": "近20個交易日中，外資／投信／自營商三大法人同步淨買超達4天（就在最近一個交易日），籌碼面看法一致度高",
                "light": "green",
                "triple_buy_days": 4,
                "sample_days": 20,
            },
            "single_institution_streak": {
                "signal": "single_institution_streak",
                "active": True,
                "text": "投信連續6個交易日淨買超，且近20日買超天數比例達75.0%、大戶持股比例近期上升1.2個百分點，佐證買超具延續性",
                "light": "green",
                "leading_category": "投信",
                "leading_streak_days": 6,
                "streaks": {"外資": 2, "投信": 6, "自營商": 0},
            },
            "short_term_entry": {
                "signal": "short_term_entry",
                "active": True,
                "horizon": "短線（約1-2週）",
                "text": "現價貼近近10個交易日低點（68.20元），且2026-08-10於低檔出現槌子線（長下影線），"
                         "今日價量關係為價漲量增（量能達均量165%），符合短線（約1-2週）進場參考條件",
                "light": "green",
                "reference_low": 68.2,
                "pattern_date": "2026-08-10",
                "pattern_name": "槌子線（長下影線）",
            },
            "short_term_exit": {
                "signal": None,
                "active": False,
                "horizon": "短線（約1-2週）",
                "text": "停損參考價 69.30 元（現價-1.2倍ATR）、第一停利參考價 73.60 元（現價+2.0倍ATR，風險報酬比約1:2.26）、"
                         "第二停利參考價 76.48 元（現價+3.2倍ATR，風險報酬比約1:3.80）；目前無技術反轉警訊",
                "light": "green",
                "stop_loss_price": 69.3,
                "take_profit_price": 73.6,
                "take_profit_price_2": 76.48,
                "risk_reward_ratio": 2.26,
                "risk_reward_ratio_2": 3.80,
            },
            "swing_entry": {
                "signal": None,
                "active": False,
                "horizon": "波段（約1-2個月）",
                "text": "尚未觸發波段進場訊號：現價71.20元未拉回至近20個交易日低點68.20元附近（需落在73.66元以下）",
                "light": None,
            },
            "swing_exit": {
                "signal": "swing_exit_warning",
                "active": True,
                "horizon": "波段（約1-2個月）",
                "text": "停損參考價 65.80 元（現價-2.0倍ATR）、第一停利參考價 82.10 元（現價+3.5倍ATR，風險報酬比約1:2.02）、"
                         "第二停利參考價 90.60 元（現價+5.0倍ATR，風險報酬比約1:3.59）；"
                         "技術反轉警訊：2026-08-11 於近高點出現流星線（長上影線），建議留意獲利了結或執行停損",
                "light": "red",
                "stop_loss_price": 65.8,
                "take_profit_price": 82.1,
                "take_profit_price_2": 90.6,
                "risk_reward_ratio": 2.02,
                "risk_reward_ratio_2": 3.59,
            },
        },
        "analyst_outlook": {
            "available": True,
            "reason": None,
            "price_change": {"available": True, "price": 71.2, "change_pct": 0.85},
            "key_levels": {
                "available": True, "current_price": 71.2, "resistance": 74.5, "support": 68.2,
                "range_days": 20, "ma5": 70.8, "ma20": 69.5, "ma60": 66.4,
                "atr": 1.6, "atr_days": 14, "expected_range_low": 69.6, "expected_range_high": 72.8,
            },
            "technical_narrative": {
                "available": True,
                "text": "技術趨勢判定為「偏多」，距60日均線乖離+7.2%（屬安全範圍）。近20個交易日高低點區間為 "
                        "68.2 - 74.5 元，5日均線70.8元、20日均線69.5元，60日均線66.4元。近5日均量為前20日均量的118%，量能持平。",
            },
            "chip_narrative": {
                "available": True,
                "text": "近20個交易日三大法人買超天數14天；估算主力成本約68.40元；融資餘額近期減少8.2%；"
                        "融資使用率22.5%；大戶持股比例46.8%，較上次上升1.60個百分點。",
            },
            "fundamental_narrative": {
                "available": True,
                "text": "營收動能判讀：營收成長加速。最新月營收年增率+18.4%；近3個月平均年增率+15.2%；"
                        "近3個月平均年增率較前3個月加快5.4個百分點，成長動能在加速；連續8個月正年增；近6個月正年增比例100%。",
            },
            "scenarios": [
                {
                    "name": "情境A：區間整理", "tone": "neutral",
                    "pattern": "現價 71.2 元，介於近20日支撐 68.2 元與壓力 74.5 元之間",
                    "stats_available": True,
                    "stats_text": "ATR（近14日真實波動幅度均值）估算今日可能波動區間為 69.6 - 72.8 元（此為區間整理假設下的參考範圍，非歷史事件統計）",
                },
                {
                    "name": "情境B：站穩突破壓力", "tone": "good",
                    "pattern": "收盤價站穩突破 74.87 元（近20日壓力 × 0.5% 緩衝）",
                    "stats_available": True,
                    "stats_text": "近60日內共11次同類事件，事件發生後5個交易日平均報酬+2.34%、中位數+1.85%、"
                                   "方向延續比例64%（次一關鍵壓力位約 79.30 元，近60日高點）",
                },
                {
                    "name": "情境C：站穩跌破支撐", "tone": "bad",
                    "pattern": "收盤價站穩跌破 67.86 元（近20日支撐 × 0.5% 緩衝）",
                    "stats_available": False,
                    "stats_text": "歷史上符合條件的站穩突破事件只有 5 次，少於門檻 8 次，樣本太少不具參考意義"
                                   "（次一關鍵支撐位約 61.20 元，近60日低點）",
                },
            ],
        },
        "capital_returns": {
            "available": True,
            "reason": None,
            "note": None,
            "years": [
                {"year": 2021, "ebit": 587_400_000, "capital_employed": 2_010_000_000, "roce_pct": 29.22,
                 "implied_borrowing_rate_pct": 2.15, "value_creating": True},
                {"year": 2022, "ebit": 649_200_000, "capital_employed": 2_240_000_000, "roce_pct": 28.98,
                 "implied_borrowing_rate_pct": 2.30, "value_creating": True},
                {"year": 2023, "ebit": 512_600_000, "capital_employed": 2_380_000_000, "roce_pct": 21.54,
                 "implied_borrowing_rate_pct": 2.42, "value_creating": True},
                {"year": 2024, "ebit": 601_800_000, "capital_employed": 2_510_000_000, "roce_pct": 23.97,
                 "implied_borrowing_rate_pct": 2.55, "value_creating": True},
                {"year": 2025, "ebit": 668_900_000, "capital_employed": 2_690_000_000, "roce_pct": 24.87,
                 "implied_borrowing_rate_pct": 2.68, "value_creating": True},
            ],
            "avg_roce_pct": 25.72,
            "latest_roce_pct": 24.87,
            "trend": {
                "available": True,
                "direction": "大致上升",
                "std_pct": 3.11,
                "cv_pct": 12.1,
                "volatility_high": False,
                "narrative": "近5年ROCE呈「大致上升」趨勢，且年度間波動度穩定（變動係數約12.1%），代表資金配置效率隨時間優化",
            },
            "cost_of_capital_available": True,
            "cost_of_capital_reason": None,
            "latest_cost_of_capital_narrative": "最新年度（2025）ROCE 24.87% 高於估算的隱含借款利率 2.68%，顯示這一年資本運用的報酬有覆蓋借款成本並創造超額價值"
                                                 "（此處僅以借款成本近似資金成本，未納入股東權益的機會成本，不是完整的加權平均資金成本 WACC）",
        },
        "timeframe_alignment": {
            "available": True,
            "short": {"return_pct": 1.8, "direction": "盤整", "window_days": 5},
            "swing": {"return_pct": 6.4, "direction": "偏多", "window_days": [20, 40], "note": None},
            "mid": {"return_pct": 9.1, "direction": "偏多", "window_days": [60, 120], "note": None},
            "aligned": False,
            "conflicting": False,
            "narrative": "短線「盤整」、波段「偏多」、中期「偏多」尚未完全一致（其中至少一個時間尺度為盤整），走勢方向尚待更明確的確認訊號。",
        },
    }


def main():
    parser = argparse.ArgumentParser(description="產出視覺化儀表板 HTML")
    parser.add_argument("--config", default="config/config.yaml")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--cache-dir", default="output/cache")
    parser.add_argument("--state-dir", default="state")
    parser.add_argument("--template-dir", default="templates")
    parser.add_argument("--output-dir", default="output")
    parser.add_argument("--demo", action="store_true", help="使用示範資料，不需連網")
    args = parser.parse_args()

    with open(args.config, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if args.demo:
        analysis = demo_analysis(args.stock)
    else:
        analysis = analyze_stock(args.stock, config, args.cache_dir, args.state_dir)

    out_path = render(args.stock, config, analysis, args.template_dir, args.output_dir, is_demo=args.demo)
    print(f"儀表板已產出: {out_path}")


if __name__ == "__main__":
    main()
