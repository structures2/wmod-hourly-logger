#!/usr/bin/env python3
"""Public Kalshi hourly weather-index logger. Stdlib only, no secrets, no orders.

Designed for a public GitHub Actions workflow that starts early and waits for
the T-10/T-5/T-2/T-1/T+0 slots (and a short separate T-30 run). Do not turn
this into a 24/7 loop on hosted runners.
"""
from __future__ import annotations

import json, os, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
UA = "wmod-research/hourly-logger (paper research; public data; no orders)"
DATA = Path(__file__).resolve().parent / "data"
CITIES = (
    {"label": "NYC", "slug": "nyc", "series": "KXTEMPNYCHS"},
    {"label": "CHI", "slug": "chicago", "series": "KXTEMPCHIHS"},
    {"label": "MIA", "slug": "miami", "series": "KXTEMPMIAH"},
    {"label": "LAX", "slug": "la-coastal", "series": "KXTEMPLAXHS"},
)
SETTLE_OFFSETS = (10, 5, 2, 1, 0)  # minutes before the upcoming UTC hour
T30_OFFSET = 30


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def next_hour(now: datetime) -> datetime:
    floored = now.replace(minute=0, second=0, microsecond=0)
    if now >= floored:
        return floored + timedelta(hours=1)
    return floored


def fnum(x):
    if x in (None, ""):
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def get(url: str, tries: int = 4) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504) or e.code == 403:
                time.sleep(2 * (i + 1))
                continue
            raise
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last


def compact_point(payload: dict) -> dict | None:
    ts = payload.get("timeseries") or []
    if not ts:
        return None
    with_v = [p for p in ts if p.get("v") is not None]
    p = (with_v or ts)[-1]
    stations = []
    for s in p.get("stations") or []:
        stations.append({
            "id": s.get("station_id"),
            "temp_f": s.get("temp_f"),
            "source": s.get("source"),
            "code": s.get("code"),
            "received_at_ms": s.get("received_at_ms"),
        })
    return {
        "t_ms": p.get("t"),
        "v": p.get("v"),
        "status": p.get("status"),
        "contributors": p.get("contributors"),
        "stations": stations,
    }


def compact_market(m: dict) -> dict:
    return {
        "ticker": m.get("ticker"),
        "event_ticker": m.get("event_ticker"),
        "strike": m.get("floor_strike"),
        "yes_bid": fnum(m.get("yes_bid_dollars")),
        "yes_ask": fnum(m.get("yes_ask_dollars")),
        "last": fnum(m.get("last_price_dollars")),
        "yes_bid_size": fnum(m.get("yes_bid_size_fp")),
        "yes_ask_size": fnum(m.get("yes_ask_size_fp")),
        "volume": fnum(m.get("volume_fp")),
        "oi": fnum(m.get("open_interest_fp")),
        "close_time": m.get("close_time"),
        "status": m.get("status"),
    }


def markets_for_hour(series: str, hour: datetime) -> list[dict]:
    url = (
        f"{KALSHI}/markets?series_ticker={urllib.parse.quote(series)}"
        f"&status=open&limit=200"
    )
    data = get(url)
    want = hour.strftime("%Y-%m-%dT%H:00:00Z")
    # also accept a close a few seconds off the hour
    out = []
    for m in data.get("markets") or []:
        ct = (m.get("close_time") or "")[:19]
        if ct.startswith(hour.strftime("%Y-%m-%dT%H:")):
            out.append(compact_market(m))
        elif (m.get("close_time") or "").startswith(want[:13]):
            out.append(compact_market(m))
    if not out:
        # keep whatever is open so we still have a ladder if close_time shifts
        out = [compact_market(m) for m in (data.get("markets") or [])]
        for row in out:
            row["close_mismatch"] = True
    out.sort(key=lambda r: (r.get("strike") is None, r.get("strike") or 0))
    return out


def snapshot(hour: datetime, slot: str) -> dict:
    now = utcnow()
    row = {
        "logged_utc": now.isoformat(),
        "settle_hour_utc": hour.strftime("%Y-%m-%dT%H:00:00Z"),
        "slot": slot,
        "minutes_to_hour": round((hour - now).total_seconds() / 60.0, 3),
        "cities": {},
        "errors": [],
    }
    for c in CITIES:
        try:
            idx = get(
                f"{KALSHI}/live_data/weather/{c['slug']}?last_sec=600&detailed=true"
            )
            time.sleep(1.0)
            mkts = markets_for_hour(c["series"], hour)
            time.sleep(1.0)
            point = compact_point(idx)
            row["cities"][c["label"]] = {
                "index_city": idx.get("city") or c["slug"],
                "config_version": idx.get("config_version"),
                "units": idx.get("units"),
                "n_points": len(idx.get("timeseries") or []),
                "index": point,
                "markets": mkts,
            }
        except Exception as e:
            msg = str(e)
            if isinstance(e, urllib.error.HTTPError):
                msg = f"HTTP {e.code} {c['slug']}/{c['series']}"
            row["errors"].append({"city": c["label"], "error": msg})
    return row


def append_row(row: dict) -> Path:
    DATA.mkdir(parents=True, exist_ok=True)
    day = (row.get("settle_hour_utc") or utcnow().strftime("%Y-%m-%d"))[:10]
    path = DATA / f"{day}.jsonl"
    with path.open("a") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")
    return path


def wait_until(target: datetime, slack: float = 0.4) -> None:
    while True:
        left = (target - utcnow()).total_seconds()
        if left <= slack:
            return
        time.sleep(0.25 if left < 2 else min(left - slack, 5.0))


def infer_mode(argv: list[str]) -> str:
    if "--once" in argv or "--t30" in argv or "--settle" in argv:
        if "--once" in argv:
            return "once"
        return "t30" if "--t30" in argv else "settle"
    mode = (os.environ.get("MODE") or "").strip().lower()
    if mode in ("t30", "settle", "once"):
        return mode
    sched = (os.environ.get("SCHEDULE") or "").strip()
    if sched == "22 * * * *":
        return "t30"
    if sched == "50 * * * *":
        return "settle"
    minute = utcnow().minute
    if 15 <= minute <= 35:
        return "t30"
    return "settle"


def run_t30() -> int:
    now = utcnow()
    hour = next_hour(now)
    target = hour - timedelta(minutes=T30_OFFSET)
    # If we are early, wait for T-30. If we are late, snapshot immediately.
    if now < target:
        print(f"waiting until {target.isoformat()} for T-30 of {hour.isoformat()}", flush=True)
        wait_until(target)
    row = snapshot(next_hour(utcnow() - timedelta(seconds=2)), "T-30")
    path = append_row(row)
    print(json.dumps({"wrote": str(path), "slot": row["slot"], "minutes_to_hour": row["minutes_to_hour"], "errors": row["errors"]}), flush=True)
    return 0


def run_settle() -> int:
    now = utcnow()
    hour = next_hour(now)
    # If we already passed the hour by more than 30s, still log one late row
    # against this hour (do not wait for the next one).
    if now >= hour:
        hour = now.replace(minute=0, second=0, microsecond=0)
    missed = []
    n = 0
    for off in SETTLE_OFFSETS:
        target = hour - timedelta(minutes=off)
        now = utcnow()
        slot = f"T-{off}" if off else "T+0"
        if now > target + timedelta(seconds=20):
            missed.append(slot)
            print(f"missed {slot} (target {target.isoformat()})", flush=True)
            continue
        if now < target:
            print(f"waiting until {target.isoformat()} for {slot}", flush=True)
            wait_until(target)
        row = snapshot(hour, slot)
        if missed and n == 0:
            row["missed_slots"] = missed
        path = append_row(row)
        n += 1
        print(json.dumps({"wrote": str(path), "slot": row["slot"], "minutes_to_hour": row["minutes_to_hour"], "errors": row["errors"]}), flush=True)
    if n == 0:
        row = snapshot(hour, "late")
        row["missed_slots"] = missed or [f"T-{o}" if o else "T+0" for o in SETTLE_OFFSETS]
        path = append_row(row)
        print(json.dumps({"wrote": str(path), "slot": "late", "minutes_to_hour": row["minutes_to_hour"], "errors": row["errors"]}), flush=True)
    return 0


def run_once() -> int:
    now = utcnow()
    hour = next_hour(now)
    # If we are in the first half of the hour, the relevant settle is this hour
    # only when we are past :30? No: before the hour we log the upcoming hour.
    slot = f"T-{int(round(max((hour - now).total_seconds() / 60.0, 0)))}"
    row = snapshot(hour, slot)
    path = append_row(row)
    print(json.dumps({"wrote": str(path), "slot": row["slot"], "minutes_to_hour": row["minutes_to_hour"], "errors": row["errors"], "cities": list(row["cities"])} , indent=2), flush=True)
    return 0 if not row["errors"] else 1


def main(argv: list[str]) -> int:
    mode = infer_mode(argv)
    print(f"mode={mode} now={utcnow().isoformat()}", flush=True)
    if mode == "once":
        return run_once()
    if mode == "t30":
        return run_t30()
    return run_settle()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
