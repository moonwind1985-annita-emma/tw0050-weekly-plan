#!/usr/bin/env python3
"""
Daily Auto-Calibrating Model & Next-Week Optimal Buy Point Generator for 0050.TW
Fetches official TWSE 0050 daily/intraday data + US TSM ADR & SOX index data,
evaluates out-of-sample model validity (V1 vs V2 vs V3), auto-calibrates rolling
parameters, and outputs data/latest.json for GitHub Pages.
"""

import datetime
import json
import math
import os
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

HEADERS = {
    "User-Agent": "Mozilla/5.0",
}

WEEKDAY_ZH = ["一", "二", "三", "四", "五", "六", "日"]

# Known TWSE market holidays (YYYY-MM-DD) for 2026 Q4 - 2027 Q1
TW_HOLIDAYS = {
    "2026-10-09", "2026-10-10", "2026-12-25",
    "2027-01-01",
    "2027-02-04", "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10",
}


def taipei_now() -> datetime.datetime:
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz)


def fetch_json(url: str, timeout: int = 12) -> Optional[dict]:
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception as exc:
        print(f"[WARN] fetch failed for {url}: {exc}")
        return None


def fetch_twse_month(year: int, month: int) -> List[dict]:
    yyyymmdd = f"{year:04d}{month:02d}01"
    url = f"https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date={yyyymmdd}&stockNo=0050&response=json"
    data = fetch_json(url)
    rows = []
    if not data or data.get("stat") != "OK":
        return rows
    for item in data.get("data", []):
        try:
            parts = item[0].strip().split("/")
            y = int(parts[0]) + 1911
            dt = f"{y:04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
            vol_shares = int(item[1].replace(",", ""))
            o = float(item[3].replace(",", ""))
            h = float(item[4].replace(",", ""))
            l = float(item[5].replace(",", ""))
            c = float(item[6].replace(",", ""))
            rows.append({
                "date": dt,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "vol_lots": round(vol_shares / 1000),
                "intraday": False,
            })
        except (ValueError, IndexError):
            continue
    return rows


def load_cache(cache_path: str) -> dict:
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_cache(cache_path: str, cache_obj: dict) -> None:
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(cache_obj, f, ensure_ascii=False, indent=2)


def fetch_yahoo_daily(symbol: str, range_str: str = "6mo", tz_offset_hours: int = -5, cached: Optional[Dict[str, dict]] = None) -> Dict[str, dict]:
    import time
    out: Dict[str, dict] = dict(cached or {})
    data = None
    for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{urllib.parse.quote(symbol)}?range={range_str}&interval=1d"
        data = fetch_json(url)
        if data and data.get("chart", {}).get("result"):
            break
        time.sleep(0.8)
    if not data:
        return out
    try:
        res = data["chart"]["result"][0]
        ts_list = res.get("timestamp", [])
        quote = res["indicators"]["quote"][0]
        opens = quote.get("open", [])
        highs = quote.get("high", [])
        lows = quote.get("low", [])
        closes = quote.get("close", [])
        vols = quote.get("volume", [])
        tz = datetime.timezone(datetime.timedelta(hours=tz_offset_hours))
        for idx, ts in enumerate(ts_list):
            c = closes[idx] if idx < len(closes) else None
            if c is None:
                continue
            dt = datetime.datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d")
            o = opens[idx] if idx < len(opens) and opens[idx] is not None else c
            h = highs[idx] if idx < len(highs) and highs[idx] is not None else c
            l = lows[idx] if idx < len(lows) and lows[idx] is not None else c
            v = vols[idx] if idx < len(vols) and vols[idx] is not None else 0
            out[dt] = {
                "date": dt,
                "open": round(float(o), 2),
                "high": round(float(h), 2),
                "low": round(float(l), 2),
                "close": round(float(c), 2),
                "vol_lots": round(float(v) / 1000),
                "intraday": False,
            }
    except (KeyError, IndexError, TypeError) as exc:
        print(f"[WARN] parse yahoo {symbol} failed: {exc}")
    return out


def fetch_twse_mis_live() -> Optional[dict]:
    url = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_0050.tw&json=1&delay=0"
    data = fetch_json(url, timeout=8)
    if not data or not data.get("msgArray"):
        return None
    msg = data["msgArray"][0]
    raw_d = msg.get("d", "")
    if len(raw_d) != 8:
        return None
    dt = f"{raw_d[0:4]}-{raw_d[4:6]}-{raw_d[6:8]}"
    # z can be '-' if no trade tick right at moment; fallback to best bid/ask midpoint or open
    z_str = msg.get("z", "-")
    o_str = msg.get("o", "-")
    h_str = msg.get("h", "-")
    l_str = msg.get("l", "-")
    v_str = msg.get("v", "0")
    price = None
    if z_str and z_str != "-":
        price = float(z_str)
    else:
        b = (msg.get("b") or "").split("_")[0]
        a = (msg.get("a") or "").split("_")[0]
        if b and a and b != "-" and a != "-":
            price = round((float(b) + float(a)) / 2, 2)
    if price is None or o_str == "-":
        return None
    return {
        "date": dt,
        "time": msg.get("t", ""),
        "open": round(float(o_str), 2),
        "high": round(float(h_str), 2) if h_str != "-" else price,
        "low": round(float(l_str), 2) if l_str != "-" else price,
        "close": round(price, 2),
        "vol_lots": int(v_str) if v_str.isdigit() else 0,
        "intraday": True,
    }


def load_0050_history(now_tw: datetime.datetime, cached_tw: Optional[Dict[str, dict]] = None) -> Dict[str, dict]:
    tw_map: Dict[str, dict] = dict(cached_tw or {})
    # Remove any prior intraday bar so official close overwrites cleanly
    for k in list(tw_map.keys()):
        if tw_map[k].get("intraday"):
            del tw_map[k]

    # Fetch trailing 5 months from TWSE
    y, m = now_tw.year, now_tw.month
    months: List[Tuple[int, int]] = []
    for _ in range(5):
        months.append((y, m))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    for yy, mm in reversed(months):
        for r in fetch_twse_month(yy, mm):
            tw_map[r["date"]] = r

    # Fill any gaps from Yahoo Finance 0050.TW only if TWSE returned < 40 days
    if len(tw_map) < 40:
        yf_tw = fetch_yahoo_daily("0050.TW", range_str="6mo", tz_offset_hours=8)
        for dt, r in yf_tw.items():
            if dt not in tw_map:
                tw_map[dt] = r

    # Check live intraday/today quote from TWSE MIS if not yet in official after-trading table
    live = fetch_twse_mis_live()
    if live and live["date"] not in tw_map:
        is_open = (now_tw.strftime("%Y-%m-%d") == live["date"]) and (now_tw.hour < 13 or (now_tw.hour == 13 and now_tw.minute < 35))
        live["intraday"] = is_open
        tw_map[live["date"]] = live

    return tw_map


def compute_return_map(bar_map: Dict[str, dict]) -> Dict[str, float]:
    dts = sorted(bar_map.keys())
    out: Dict[str, float] = {}
    for i in range(1, len(dts)):
        prev_c = bar_map[dts[i - 1]]["close"]
        curr_c = bar_map[dts[i]]["close"]
        if prev_c > 0:
            out[dts[i]] = (curr_c - prev_c) / prev_c
    return out


def overnight_us_returns(d_prev_iso: str, d_curr_iso: str, tsm_r: Dict[str, float], sox_r: Dict[str, float]) -> Tuple[float, float]:
    """Compound US daily returns for US dates in [d_prev, d_curr - 1 day]."""
    cur = datetime.date.fromisoformat(d_prev_iso)
    end = datetime.date.fromisoformat(d_curr_iso)
    ut, us = 0.0, 0.0
    while cur < end:
        s = cur.isoformat()
        if s in tsm_r:
            ut = (1.0 + ut) * (1.0 + tsm_r[s]) - 1.0
        if s in sox_r:
            us = (1.0 + us) * (1.0 + sox_r[s]) - 1.0
        cur += datetime.timedelta(days=1)
    return ut, us


def next_trading_days(last_date_iso: str, count: int) -> List[str]:
    cur = datetime.date.fromisoformat(last_date_iso)
    out: List[str] = []
    while len(out) < count:
        cur += datetime.timedelta(days=1)
        if cur.weekday() >= 5:
            continue
        iso = cur.isoformat()
        if iso in TW_HOLIDAYS:
            continue
        out.append(iso)
    return out


def short_md(iso_date: str) -> str:
    parts = iso_date.split("-")
    return f"{parts[1]}/{parts[2]}"


def weekday_label(iso_date: str) -> str:
    return WEEKDAY_ZH[datetime.date.fromisoformat(iso_date).weekday()]


def is_third_wednesday(d: datetime.date) -> bool:
    return d.weekday() == 2 and 15 <= d.day <= 21


def is_quarterly_ftse_friday(d: datetime.date) -> bool:
    return d.month in (3, 6, 9, 12) and d.weekday() == 4 and 15 <= d.day <= 21


def run_pipeline() -> dict:
    import time
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cache_path = os.path.join(repo_root, "data", "market_cache.json")
    cache_obj = load_cache(cache_path)

    now_tw = taipei_now()
    tw_map = load_0050_history(now_tw, cache_obj.get("tw0050"))
    rows = [tw_map[d] for d in sorted(tw_map.keys())]
    if len(rows) < 25:
        raise RuntimeError(f"Insufficient 0050 history rows: {len(rows)}")

    tsm_bars = fetch_yahoo_daily("TSM", range_str="6mo", tz_offset_hours=-5, cached=cache_obj.get("tsm"))
    time.sleep(0.5)
    sox_bars = fetch_yahoo_daily("^SOX", range_str="6mo", tz_offset_hours=-5, cached=cache_obj.get("sox"))
    save_cache(cache_path, {"tw0050": tw_map, "tsm": tsm_bars, "sox": sox_bars})

    tsm_r = compute_return_map(tsm_bars)
    sox_r = compute_return_map(sox_bars)

    # Align overnight US returns for each TW trading day
    for i, r in enumerate(rows):
        if i == 0:
            r["us_tsm"] = 0.0
            r["us_sox"] = 0.0
        else:
            ut, us = overnight_us_returns(rows[i - 1]["date"], r["date"], tsm_r, sox_r)
            r["us_tsm"] = ut
            r["us_sox"] = us

    closes = [r["close"] for r in rows]
    lows = [r["low"] for r in rows]

    # --- Model Backtests (strictly 1-step out-of-sample) ---
    v1_preds = [closes[0]]
    v2_preds = [closes[0]]
    v3_preds = [closes[0]]
    v4_preds = [closes[0]]
    v4_bands: List[Tuple[float, float]] = [(closes[0], closes[0])]
    rolling_beta_v3 = 0.50
    rolling_beta = 0.55
    rolling_gamma = 0.55
    q_dip_now = 0.011

    for i in range(1, len(rows)):
        prev = closes[i - 1]
        # V1: Simple momentum
        slope = (closes[i - 1] - closes[max(0, i - 3)]) / max(1, min(2, i))
        v1_preds.append(round(prev + 0.55 * slope, 2))

        # V2: TW-only mean reversion + anti-whipsaw
        win10 = closes[max(0, i - 10):i]
        ma10 = sum(win10) / len(win10)
        prev_ret = (closes[i - 1] - closes[i - 2]) / closes[i - 2] if i >= 2 else 0.0
        mom2 = 0.15 * prev_ret if abs(prev_ret) < 0.03 else -0.18 * prev_ret
        v2_preds.append(round(prev * (1.0 + mom2) + 0.22 * (ma10 - prev), 2))

        # V3: Naive overnight TSM/SOX rolling OLS beta (without time-zone catch-up deduction)
        us_comp = 0.65 * rows[i]["us_tsm"] + 0.35 * rows[i]["us_sox"]
        if i >= 8:
            num3, den3 = 0.0, 0.0
            for j in range(max(1, i - 20), i):
                tw_j = (closes[j] - closes[j - 1]) / closes[j - 1]
                us_j = 0.65 * rows[j]["us_tsm"] + 0.35 * rows[j]["us_sox"]
                num3 += tw_j * us_j
                den3 += us_j * us_j
            rolling_beta_v3 = max(0.30, min(0.85, num3 / (den3 + 1e-6))) if den3 > 1e-5 else 0.50
        reversion = 0.14 * (ma10 - prev)
        damping3 = -0.12 * prev_ret if abs(prev_ret) > 0.03 else 0.0
        p3 = round(prev * (1.0 + rolling_beta_v3 * us_comp + damping3) + reversion, 2)
        v3_preds.append(p3)

        # V4: Auto-L1 Time-Zone Catch-Up Deduction + Upside Gap-Fade Damping + ATR Quantile Buy-Zone
        if i >= 12:
            best_g, best_b, best_loss = 0.55, 0.55, 1e9
            for g_cand in (0.30, 0.45, 0.55, 0.65):
                num4, den4 = 0.0, 0.0
                for j in range(max(2, i - 22), i):
                    tw_j = (closes[j] - closes[j - 1]) / closes[j - 1]
                    pr_j = (closes[j - 1] - closes[j - 2]) / closes[j - 2]
                    u_j = 0.65 * (rows[j]["us_tsm"] - g_cand * pr_j) + 0.35 * (rows[j]["us_sox"] - 0.5 * g_cand * pr_j)
                    num4 += tw_j * u_j
                    den4 += u_j * u_j
                b_cand = max(0.30, min(0.85, num4 / (den4 + 1e-6))) if den4 > 1e-5 else 0.55
                loss = 0.0
                for j in range(max(2, i - 18), i):
                    ma10_j = sum(closes[max(0, j - 10):j]) / len(closes[max(0, j - 10):j])
                    pr_j = (closes[j - 1] - closes[j - 2]) / closes[j - 2]
                    u_j = 0.65 * (rows[j]["us_tsm"] - g_cand * pr_j) + 0.35 * (rows[j]["us_sox"] - 0.5 * g_cand * pr_j)
                    if u_j > 0.03:
                        u_j = 0.03 + 0.50 * (u_j - 0.03)
                    p_j = closes[j - 1] * (1.0 + b_cand * u_j) + 0.14 * (ma10_j - closes[j - 1])
                    loss += abs(closes[j] - p_j)
                if loss < best_loss:
                    best_loss, best_g, best_b = loss, g_cand, b_cand
            rolling_gamma, rolling_beta = best_g, best_b

        u_net = 0.65 * (rows[i]["us_tsm"] - rolling_gamma * prev_ret) + 0.35 * (rows[i]["us_sox"] - 0.5 * rolling_gamma * prev_ret)
        if u_net > 0.03:
            u_net = 0.03 + 0.50 * (u_net - 0.03)
        p4 = round(prev * (1.0 + rolling_beta * u_net) + reversion, 2)
        v4_preds.append(p4)

        if i >= 8:
            dips = sorted([(closes[k] - lows[k]) / closes[k] for k in range(max(0, i - 15), i)])
            q_dip_now = max(0.006, min(0.024, dips[int(0.60 * len(dips))]))

        # Rolling 15-day residual MAE for adaptive confidence band
        if i >= 6:
            res_rets = [
                abs(closes[k] - v4_preds[k]) / closes[k]
                for k in range(max(1, i - 15), i)
            ]
            avg_abs_err = sum(res_rets) / len(res_rets)
            band_pct = max(0.018, min(0.055, 1.55 * avg_abs_err))
        else:
            band_pct = 0.025
        v4_bands.append((round(p4 * (1.0 - band_pct), 2), round(p4 * (1.0 + band_pct), 2)))

    # --- Evaluate Validity Metrics over trailing 25 trading days ---
    eval_len = min(25, len(rows) - 3)
    eval_indices = list(range(len(rows) - eval_len, len(rows)))

    def calc_metrics(preds: List[float]) -> Tuple[float, float]:
        ae = [abs(closes[i] - preds[i]) for i in eval_indices]
        pe = [abs(closes[i] - preds[i]) / closes[i] * 100.0 for i in eval_indices]
        return round(sum(ae) / len(ae), 2), round(sum(pe) / len(pe), 2)

    v1_mae, v1_mape = calc_metrics(v1_preds)
    v2_mae, v2_mape = calc_metrics(v2_preds)
    v3_mae, v3_mape = calc_metrics(v3_preds)
    v4_mae, v4_mape = calc_metrics(v4_preds)

    band_hits = sum(
        1 for i in eval_indices
        if v4_bands[i][0] <= rows[i]["high"] and rows[i]["low"] <= v4_bands[i][1]
    )
    close_band_hits = sum(
        1 for i in eval_indices
        if v4_bands[i][0] <= closes[i] <= v4_bands[i][1]
    )
    band_hit_rate = round(band_hits / len(eval_indices) * 100)
    close_hit_rate = round(close_band_hits / len(eval_indices) * 100)
    improvement_vs_v1 = round((1.0 - v4_mae / max(0.01, v1_mae)) * 100, 1)
    improvement_vs_v3 = round((1.0 - v4_mae / max(0.01, v3_mae)) * 100, 1)

    # Recent 20D volatility
    daily_rets = [(closes[i] - closes[i - 1]) / closes[i - 1] for i in range(max(1, len(closes) - 20), len(closes))]
    mean_r = sum(daily_rets) / len(daily_rets)
    daily_vol = math.sqrt(sum((x - mean_r) ** 2 for x in daily_rets) / max(1, len(daily_rets) - 1))

    if v4_mape <= 3.0:
        validity_status = "valid"
        validity_label = "V4模型有效・自動校正正常"
    elif v4_mape <= 4.5:
        validity_status = "elevated"
        validity_label = "高波動期・區間已自動放寬"
    else:
        validity_status = "caution"
        validity_label = "劇烈震盪・建議分批保守掛單"

    # --- Forward 25-Trading-Day (1 Month) Trajectory ---
    last_row = rows[-1]
    last_date = last_row["date"]
    last_close = last_row["close"]
    last_ret = (closes[-1] - closes[-2]) / closes[-2]
    ma10_now = sum(closes[-10:]) / 10.0
    ma20_now = sum(closes[-20:]) / 20.0
    vol20_now = sum(r["vol_lots"] for r in rows[-20:]) / 20.0
    vol_ratio = last_row["vol_lots"] / max(1.0, vol20_now)

    fut_dates = next_trading_days(last_date, 25)

    # Net unpriced overnight US innovation for step 1 (deducting Taipei catch-up)
    pending_us_tsm, pending_us_sox = overnight_us_returns(last_date, fut_dates[0], tsm_r, sox_r)
    pending_us_raw = 0.65 * pending_us_tsm + 0.35 * pending_us_sox
    pending_us_comp = (
        0.65 * (pending_us_tsm - rolling_gamma * last_ret)
        + 0.35 * (pending_us_sox - 0.5 * rolling_gamma * last_ret)
        if abs(pending_us_raw) > 1e-6 else 0.0
    )
    if pending_us_comp > 0.03:
        pending_us_comp = 0.03 + 0.50 * (pending_us_comp - 0.03)

    recent_big_drop = last_ret <= -0.035
    support_close_20d = min(closes[-20:])
    support_low_20d = min(r["low"] for r in rows[-20:])
    bias_ma20 = (last_close - ma20_now) / ma20_now

    p = last_close
    eq_anchor = 0.45 * last_close + 0.30 * ma10_now + 0.25 * ma20_now

    fut_series = []
    for step_idx, f_iso in enumerate(fut_dates, start=1):
        f_date = datetime.date.fromisoformat(f_iso)
        wd = f_date.weekday()  # 0=Mon .. 4=Fri
        eq_anchor = eq_anchor * (1.0 + 0.00045)

        if step_idx == 1 and abs(pending_us_raw) > 1e-6:
            p = p * (1.0 + rolling_beta * pending_us_comp) + 0.10 * (eq_anchor - p)
            intraday_dip_bias = max(q_dip_now, 0.014 if pending_us_comp < 0 else 0.010)
        elif step_idx == 1 and recent_big_drop:
            p = p * (1.0 - 0.0035)
            intraday_dip_bias = max(q_dip_now, 0.016)
        elif step_idx == 2 and recent_big_drop:
            p = p + 0.14 * (eq_anchor - p)
            intraday_dip_bias = max(q_dip_now, 0.012)
        else:
            wd_micro = -0.0018 if wd == 4 else (0.0012 if wd == 2 else (-0.0006 if wd == 0 else 0.0))
            if is_quarterly_ftse_friday(f_date):
                wd_micro -= 0.0015
            p = p + 0.13 * (eq_anchor - p) + p * wd_micro
            intraday_dip_bias = q_dip_now * (1.08 if wd in (0, 4) else 0.95)

        exp_low_zone = round(p * (1.0 - intraday_dip_bias), 2)
        band = round(p * min(0.105, max(0.016, 0.52 * daily_vol) * math.sqrt(step_idx)), 2)

        tag_events = []
        if step_idx == 1 and pending_us_comp >= 0.01:
            tag_events.append("美股反彈勿追早盤")
        elif step_idx == 1 and (recent_big_drop or pending_us_comp <= -0.01):
            tag_events.append("融資餘震測底")
        if is_third_wednesday(f_date):
            tag_events.append("台指期月結算")
        if is_quarterly_ftse_friday(f_date):
            tag_events.append("0050換股盤後生效")

        fut_series.append({
            "iso": f_iso,
            "d": short_md(f_iso),
            "w": WEEKDAY_ZH[wd],
            "a": None,
            "v1": None,
            "v2": None,
            "v3_old": None,
            "v3": round(p, 2),
            "v4": round(p, 2),
            "buy_zone_low": exp_low_zone,
            "lo": round(p - band, 2),
            "hi": round(p + band, 2),
            "events": tag_events,
            "f": True,
        })

    # --- Group future days by ISO calendar week ---
    last_dt_obj = datetime.date.fromisoformat(last_date)
    last_iso_year, last_iso_week, _ = last_dt_obj.isocalendar()

    weeks_map: Dict[Tuple[int, int], List[dict]] = {}
    for item in fut_series:
        iy, iw, _ = datetime.date.fromisoformat(item["iso"]).isocalendar()
        weeks_map.setdefault((iy, iw), []).append(item)

    sorted_week_keys = sorted(weeks_map.keys())
    first_wk = sorted_week_keys[0]
    if first_wk == (last_iso_year, last_iso_week) and len(weeks_map[first_wk]) < 2 and len(sorted_week_keys) > 1:
        start_wk_idx = 1
        week_title = "本週／下一週預測最佳購買點"
    elif first_wk != (last_iso_year, last_iso_week):
        start_wk_idx = 0
        week_title = "本週預測最佳購買點" if now_tw.date() >= datetime.date.fromisoformat(weeks_map[first_wk][0]["iso"]) - datetime.timedelta(days=1) else "下一週預測最佳購買點"
    else:
        start_wk_idx = 0
        week_title = "本週剩餘＆最新預測買點"

    target_wk_key = sorted_week_keys[start_wk_idx]
    backup_wk_key = sorted_week_keys[min(len(sorted_week_keys) - 1, start_wk_idx + 1)]

    target_week_days = weeks_map[target_wk_key]
    ranked_days = sorted(target_week_days, key=lambda x: (x["v3"] + x["buy_zone_low"]) / 2.0)
    best_day = ranked_days[0]
    second_day = ranked_days[1] if len(ranked_days) > 1 else ranked_days[0]
    fallback_day = weeks_map[backup_wk_key][0]

    if recent_big_drop and pending_us_comp >= 0.01 and best_day["iso"] == target_week_days[0]["iso"]:
        buy_reason = (
            f"上週五急殺{abs(last_ret)*100:.1f}%收{last_close:.2f}後，美股費半強彈{pending_us_sox*100:+.1f}%(TSM{pending_us_tsm*100:+.1f}%)將帶動週一開高；"
            f"切勿追9點開盤，建議{best_day['d']}(週{best_day['w']})中午壓回 {best_day['buy_zone_low']:.2f}～{best_day['v3']:.2f} 元先買一點試單(約0.5張)。"
        )
        short_card_note = (
            f"美股強彈勿追早盤！{best_day['d']}中午回{best_day['buy_zone_low']:.1f}~{best_day['v3']:.1f}先買半張試單，未買到{fallback_day['d']}補。"
        )[:50]
    elif recent_big_drop and best_day["iso"] == target_week_days[0]["iso"]:
        buy_reason = (
            f"爆量急殺{abs(last_ret)*100:.1f}%收{last_close:.2f}，經驗上隔日({best_day['d']}週{best_day['w']})早盤至中午消化融資餘震最易見短底；"
            f"建議中午鎖定 {best_day['buy_zone_low']:.2f}～{best_day['v3']:.2f} 元先買一點試單。"
        )
        short_card_note = (
            f"急跌後隔日({best_day['d']}週{best_day['w']})中午最易測底，目標{best_day['buy_zone_low']:.1f}~{best_day['v3']:.1f}元；沒買到改{fallback_day['d']}週一補。"
        )[:50]
    else:
        ev_txt = f"（{best_day['events'][0]}）" if best_day["events"] else ""
        buy_reason = (
            f"模型推估該週低點落在 {best_day['d']}(週{best_day['w']}){ev_txt}，預測中軸 {best_day['v3']:.2f} 元；"
            f"建議中午 12:00 鎖定 {best_day['buy_zone_low']:.2f}～{best_day['v3']:.2f} 元區間分批承接。"
        )
        short_card_note = (
            f"預測低點在{best_day['d']}(週{best_day['w']})中午，目標{best_day['buy_zone_low']:.1f}~{best_day['v3']:.1f}元；未成交則{fallback_day['d']}週一補買。"
        )[:50]

    # --- Build 4-Week Volatility & Tactical Pacing Plan ---
    four_week_keys = sorted_week_keys[start_wk_idx:start_wk_idx + 4]
    high_vol_regime = daily_vol >= 0.025
    deep_pullback = bias_ma20 <= -0.04
    overheated = bias_ma20 >= 0.045

    if deep_pullback and high_vol_regime:
        month_regime_title = "急跌高波動築底期：分 4 週『先試單 → 守穩加碼 → 觀察 → 留彈看財報』"
        month_regime_summary = (
            f"目前 0050 ({last_close:.2f}元) 低於月線({ma20_now:.1f}元)達 {abs(bias_ma20)*100:.1f}%，且日波動率高達 {daily_vol*100:.1f}%。"
            f"一次買滿怕二次測底、完全空手怕V轉踏空；最佳策略是把未來一個月預算拆成『25% → 35% → 10%(觀察) → 30%』四步走。"
        )
        wk_templates = [
            {
                "action": "先買一點試單",
                "tone": "primary",
                "share_pct": 25,
                "lot_hint": "約 0.5 張（不追早盤跳高）",
                "rule": f"位階已處低檔區，先在預測低點買基本試單倉；若盤中急殺回測前低 {support_close_20d:.1f}～{support_close_20d+1.3:.1f} 元可多撿一點，開高衝過 {round(last_close*1.03, 1)} 元則不追。",
            },
            {
                "action": "確認守穩再買主力",
                "tone": "ok",
                "share_pct": 35,
                "lot_hint": "約 1 張（打第二隻腳確認）",
                "rule": f"觀察第 1 週震盪後是否穩守前低支撐 {support_close_20d:.1f} 元；若有守住且波動收斂，於該週低點補齊核心部位（若跌破 {support_low_20d:.1f} 元則暫停改觀察）。",
            },
            {
                "action": "繼續觀察・不追反彈",
                "tone": "warn",
                "share_pct": 10,
                "lot_hint": "0 張觀望（急跌才撿）",
                "rule": f"股價反彈接近月線反壓（{ma20_now-1.5:.1f}～{ma20_now:.1f} 元）且遇假期量縮時多看少動，抱緊前兩週部位看戲；除非非理性急跌回 {last_close:.1f} 元以下才出手。",
            },
            {
                "action": "留子彈看營收與法說",
                "tone": "soft",
                "share_pct": 30,
                "lot_hint": "約 0.5～1 張（關鍵表態倉）",
                "rule": f"保留 3 成子彈等月初營收與台積電法說前風向明朗：若外資歸隊帶量站回月線 {ma20_now:.1f} 元順勢補齊；若法說前壓回洗盤正好逢低撿便宜。",
            },
        ]
    elif overheated:
        month_regime_title = "高檔正乖離過熱期：分 4 週『先觀察 → 等回檔買 → 小額續扣 → 留彈防震』"
        month_regime_summary = (
            f"目前 0050 ({last_close:.2f}元) 高於月線({ma20_now:.1f}元)達 {bias_ma20*100:.1f}%，短線追高風險偏大，建議前兩週先觀察等拉回再分批進場。"
        )
        wk_templates = [
            {"action": "繼續觀察・暫緩追高", "tone": "warn", "share_pct": 10, "lot_hint": "觀望或極小額零股", "rule": "短線乖離偏大，本週先觀察是否回測 10 日線，不急著追高買整張。"},
            {"action": "回檔分批買一點", "tone": "primary", "share_pct": 30, "lot_hint": "約 0.5～1 張", "rule": "若有拉回消化獲利賣壓，於該週預測低點中午分批建立基本部位。"},
            {"action": "紀律常態買進", "tone": "ok", "share_pct": 30, "lot_hint": "約 0.5～1 張", "rule": "確認月線支撐有守後，依週內預測低點維持常態節奏買進。"},
            {"action": "留子彈看財報風向", "tone": "soft", "share_pct": 30, "lot_hint": "約 0.5～1 張", "rule": "保留最後 3 成彈性資金，待重要營收／法說事件前後逢低布局。"},
        ]
    else:
        month_regime_title = "常態區間震盪期：分 4 週『均速分批・逢低微加碼』"
        month_regime_summary = (
            f"目前 0050 ({last_close:.2f}元) 與月線({ma20_now:.1f}元)乖離適中({bias_ma20*100:+.1f}%)，適合每週依模型預測低點穩定買進 25% 預算。"
        )
        wk_templates = [
            {"action": "本週常態買一點", "tone": "primary", "share_pct": 25, "lot_hint": "約 0.5～1 張", "rule": "於本週預測最佳買點中午掛單承接，沒買到則隔週一補買。"},
            {"action": "下週逢低分批買", "tone": "ok", "share_pct": 25, "lot_hint": "約 0.5～1 張", "rule": "維持每週固定節奏，若遇國際事件拉回可微幅加碼。"},
            {"action": "區間上緣觀察／下緣買", "tone": "warn", "share_pct": 25, "lot_hint": "0.5 張或觀察", "rule": "若彈至區間上緣先小買或觀察，壓回中軸以下再買足。"},
            {"action": "留子彈看月初數據", "tone": "soft", "share_pct": 25, "lot_hint": "約 0.5～1 張", "rule": "配合月初營收與總經數據公布，逢低完成整月配置。"},
        ]

    def detect_week_catalysts(w_days: List[dict], idx: int) -> str:
        isos = [d["iso"] for d in w_days]
        first_d = datetime.date.fromisoformat(isos[0])
        last_d = datetime.date.fromisoformat(isos[-1])
        notes = []
        if idx == 0 and abs(pending_us_comp) >= 0.01:
            notes.append(f"美股費半{pending_us_sox*100:+.1f}%連動")
        if any(is_third_wednesday(datetime.date.fromisoformat(x)) for x in isos):
            notes.append("台指期結算")
        if any(is_quarterly_ftse_friday(datetime.date.fromisoformat(x)) for x in isos):
            notes.append("0050季換股生效")
        if first_d.month == 12 and 13 <= first_d.day <= 18:
            notes.append("美AI財報(甲骨文/美光)＋超級央行週")
        if first_d.month == 12 and 20 <= first_d.day <= 25:
            notes.append("外資耶誕休假量縮・內資作帳")
        if first_d.month == 12 and first_d.day >= 26:
            notes.append("跨年封關量縮・法人結帳觀望")
        if last_d.month == 1 and last_d.day <= 12:
            notes.append("外資歸隊＋12月營收＆台積電1月法說前夕")
        elif last_d.month in (4, 7, 10) and 5 <= last_d.day <= 16:
            notes.append("月營收公布＆台積電季法說前夕")
        if not notes:
            notes.append(f"共 {len(w_days)} 個交易日・留意美股費半與月線乖離")
        return "、".join(notes)

    four_weeks_list = []
    wk_labels = ["第 1 週（本週）", "第 2 週（下週）", "第 3 週", "第 4 週"]
    for idx, wk_key in enumerate(four_week_keys):
        w_days = weeks_map[wk_key]
        if not w_days:
            continue
        tpl = wk_templates[min(idx, len(wk_templates) - 1)]
        w_ranked = sorted(w_days, key=lambda x: (x["v3"] + x["buy_zone_low"]) / 2.0)
        w_best = w_ranked[0]
        mids = [x["v3"] for x in w_days]
        los = [x["lo"] for x in w_days]
        his = [x["hi"] for x in w_days]
        four_weeks_list.append({
            "week_num": idx + 1,
            "week_label": wk_labels[idx] if idx < len(wk_labels) else f"第 {idx+1} 週",
            "date_range": f"{w_days[0]['d']} ～ {w_days[-1]['d']}",
            "trading_days": len(w_days),
            "action": tpl["action"],
            "tone": tpl["tone"],
            "share_pct": tpl["share_pct"],
            "lot_hint": tpl["lot_hint"],
            "best_day_md": w_best["d"],
            "best_day_wd": w_best["w"],
            "best_day_zone": f"{w_best['buy_zone_low']:.1f}～{w_best['v3']:.1f}",
            "mid_range": f"{min(mids):.1f} ～ {max(mids):.1f}",
            "vol_band": f"{min(los):.1f} ～ {max(his):.1f}",
            "catalysts": detect_week_catalysts(w_days, idx),
            "rule": tpl["rule"],
        })

    # --- Assemble History Slice (last 25 trading days) ---
    hist_start = max(0, len(rows) - 25)
    hist_series = []
    for i in range(hist_start, len(rows)):
        r = rows[i]
        prev_c = closes[i - 1] if i > 0 else r["close"]
        chg_pct = round((r["close"] - prev_c) / prev_c * 100.0, 2) if i > 0 else 0.0
        hist_series.append({
            "iso": r["date"],
            "d": short_md(r["date"]),
            "w": weekday_label(r["date"]),
            "a": r["close"],
            "open": r["open"],
            "high": r["high"],
            "low": r["low"],
            "vol_lots": r["vol_lots"],
            "chg_pct": chg_pct,
            "us_tsm_pct": round(r["us_tsm"] * 100.0, 2),
            "us_sox_pct": round(r["us_sox"] * 100.0, 2),
            "v1": v1_preds[i],
            "v2": v2_preds[i],
            "v3_old": v3_preds[i],
            "v3": v4_preds[i],
            "v4": v4_preds[i],
            "lo": v4_bands[i][0],
            "hi": v4_bands[i][1],
            "err_v3": round(r["close"] - v4_preds[i], 2),
            "err_v3_old": round(r["close"] - v3_preds[i], 2),
            "intraday": r.get("intraday", False),
            "f": False,
        })

    latest_us_tsm_date = sorted(tsm_bars.keys())[-1] if tsm_bars else ""
    latest_us_sox_date = sorted(sox_bars.keys())[-1] if sox_bars else ""

    payload = {
        "meta": {
            "model_version": "V4.0",
            "updated_at": now_tw.strftime("%Y/%m/%d %H:%M"),
            "timezone": "Asia/Taipei (UTC+8)",
            "latest_tw_date": last_date,
            "latest_tw_md": short_md(last_date),
            "latest_tw_wd": weekday_label(last_date),
            "latest_close": last_close,
            "latest_chg_pct": hist_series[-1]["chg_pct"],
            "latest_vol_lots": last_row["vol_lots"],
            "is_intraday": last_row.get("intraday", False),
            "ma10": round(ma10_now, 2),
            "ma20": round(ma20_now, 2),
            "bias_ma20_pct": round(bias_ma20 * 100.0, 2),
            "support_20d": round(support_close_20d, 2),
            "vol_ratio": round(vol_ratio, 2),
            "latest_us_date": latest_us_tsm_date or latest_us_sox_date,
            "latest_us_tsm_pct": round(tsm_r.get(latest_us_tsm_date, 0.0) * 100.0, 2) if latest_us_tsm_date else 0.0,
            "latest_us_sox_pct": round(sox_r.get(latest_us_sox_date, 0.0) * 100.0, 2) if latest_us_sox_date else 0.0,
        },
        "next_buy_plan": {
            "title": week_title,
            "week_range": f"{target_week_days[0]['d']}(週{target_week_days[0]['w']}) ～ {target_week_days[-1]['d']}(週{target_week_days[-1]['w']})",
            "best_date_iso": best_day["iso"],
            "best_md": best_day["d"],
            "best_wd": best_day["w"],
            "best_time": "12:00 ～ 12:30",
            "pred_mid": best_day["v3"],
            "target_zone_low": best_day["buy_zone_low"],
            "target_zone_high": best_day["v3"],
            "second_md": second_day["d"],
            "second_wd": second_day["w"],
            "second_mid": second_day["v3"],
            "fallback_date_iso": fallback_day["iso"],
            "fallback_md": fallback_day["d"],
            "fallback_wd": fallback_day["w"],
            "fallback_time": "12:00",
            "reason": buy_reason,
            "short_note_50": short_card_note,
            "week_days": [
                {
                    "iso": d["iso"],
                    "d": d["d"],
                    "w": d["w"],
                    "mid": d["v3"],
                    "zone_low": d["buy_zone_low"],
                    "lo": d["lo"],
                    "hi": d["hi"],
                    "events": d["events"],
                    "is_best": d["iso"] == best_day["iso"],
                    "is_second": d["iso"] == second_day["iso"] and d["iso"] != best_day["iso"],
                }
                for d in target_week_days
            ],
        },
        "four_week_plan": {
            "regime_title": month_regime_title,
            "regime_summary": month_regime_summary,
            "weeks": four_weeks_list,
        },
        "validity": {
            "eval_days": len(eval_indices),
            "status": validity_status,
            "status_label": validity_label,
            "v1_mae": v1_mae,
            "v1_mape": v1_mape,
            "v2_mae": v2_mae,
            "v2_mape": v2_mape,
            "v3_old_mae": v3_mae,
            "v3_old_mape": v3_mape,
            "v3_mae": v4_mae,
            "v3_mape": v4_mape,
            "v4_mae": v4_mae,
            "v4_mape": v4_mape,
            "improvement_vs_v1_pct": improvement_vs_v1,
            "improvement_vs_v3_pct": improvement_vs_v3,
            "band_hit_rate_pct": band_hit_rate,
            "close_hit_rate_pct": close_hit_rate,
            "calibrated_us_beta": round(rolling_beta, 3),
            "calibrated_catchup_gamma": round(rolling_gamma, 2),
            "calibrated_dip_pct": round(q_dip_now * 100.0, 2),
            "daily_vol_pct": round(daily_vol * 100.0, 2),
        },
        "hist": hist_series,
        "fut": fut_series,
    }
    return payload


def sync_index_html(index_path: str, payload: dict) -> None:
    if not os.path.exists(index_path):
        return
    start_tag = "/*__LATEST_DATA_START__*/"
    end_tag = "/*__LATEST_DATA_END__*/"
    with open(index_path, "r", encoding="utf-8") as f:
        html = f.read()
    s_idx = html.find(start_tag)
    e_idx = html.find(end_tag)
    if s_idx == -1 or e_idx == -1 or e_idx <= s_idx:
        return
    compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    replacement = f"{start_tag}\n    window.EMBEDDED_DATA = {compact};\n    "
    new_html = html[:s_idx] + replacement + html[e_idx:]
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(new_html)


def main() -> None:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(repo_root, "data")
    os.makedirs(out_dir, exist_ok=True)
    payload = run_pipeline()
    out_path = os.path.join(out_dir, "latest.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    sync_index_html(os.path.join(repo_root, "index.html"), payload)
    print(f"[OK] Wrote {out_path} & synced index.html")
    print("  Updated at:", payload["meta"]["updated_at"])
    print("  Latest 0050:", payload["meta"]["latest_tw_date"], payload["meta"]["latest_close"], f"({payload['meta']['latest_chg_pct']:+.2f}%)")
    print("  Best buy point:", payload["next_buy_plan"]["best_md"], f"週{payload['next_buy_plan']['best_wd']}",
          f"zone {payload['next_buy_plan']['target_zone_low']}~{payload['next_buy_plan']['target_zone_high']}",
          "| Fallback:", payload["next_buy_plan"]["fallback_md"], f"週{payload['next_buy_plan']['fallback_wd']}")
    print("  Validity V3 MAE:", payload["validity"]["v3_mae"], "MAPE:", payload["validity"]["v3_mape"], "%",
          "Band hit:", payload["validity"]["band_hit_rate_pct"], "%")


if __name__ == "__main__":
    main()
