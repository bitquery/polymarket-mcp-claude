#!/usr/bin/env python3
"""Check an AI agent's Polymarket answers against Polymarket's own data.

You ask Claude (or any MCP client) a question with the Bitquery MCP server connected.
This script fetches the same figure from Polymarket's public Data API v2, the one its
site reads, and prints it in the same shape so you can compare the two. It needs no
key and no Bitquery token: Python 3.9+ and the standard library only.

  python verify.py volume     --condition 0x...                 # 24h taker volume of one market
  python verify.py odds       --token 5540...  --days 14        # daily price points of one outcome
  python verify.py holders    --condition 0x...                 # largest holders, gross and netted
  python verify.py trader     --wallet 0x...  [--condition 0x...]  # profile card, volume, one position
  python verify.py resolution --question 0x... [0x...]          # resolution state, disputes
  python verify.py settlement --condition 0x...                 # resolution, payouts, shares left
  python verify.py scorecard                                    # our run of 16 Dec 2026, offline

Each command takes a few seconds, except `volume` on a busy market, which pages through
every trade of the window: about 10 seconds per 5,000 trades.

The comparisons that matter are built in, because each of them made a correct answer
look wrong in our run (see README):
  - volume: Polymarket's trade feed counts each fill once, on the side that took liquidity.
    Ask the agent for taker volume (order_side "taker") to compare like with like.
  - odds: a daily point on Polymarket is the price at the START of that day. An OHLC
    "Close" is the END. Compare a day's point with the Open of the same day.
  - holders: Polymarket's holder list nets each wallet's Yes against its No. The MCP
    reports gross balances. `holders` prints both.
  - settlement: a negative-risk payout is recorded twice, once for the holder in pUSD and
    once for the adapter in wrapped collateral (WCOL). Count it once.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://data-api.polymarket.com/v2"
# Polymarket's API answers 403 to Python's default User-Agent.
HEADERS = {"User-Agent": "polymarket-mcp-verify/1.0"}
T0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - T0:4.1f}s] {msg}", file=sys.stderr, flush=True)


def get(path: str, **params) -> dict:
    url = f"{API}/{path}?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                log(f"  Polymarket answered {e.code}; retrying in {2 * (attempt + 1)} s")
                time.sleep(2 * (attempt + 1))
                continue
            raise SystemExit(f"Polymarket answered {e.code} for {url}: {e.read()[:300]!r}")
        except urllib.error.URLError as e:
            if attempt < 3:
                log(f"  network error ({e.reason}); retrying in {2 * (attempt + 1)} s")
                time.sleep(2 * (attempt + 1))
                continue
            raise
    raise SystemExit(f"gave up on {url}")


def utc(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_time(s: str) -> int:
    s = s.strip().replace("T", " ").replace("Z", "")
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


# ------------------------------------------------------------------ volume
def volume(condition: str, start: int, end: int) -> dict:
    """Sum of size x price over the market's fills in [start, end], each fill once (taker side)."""
    log(f"[1/1] Paging Polymarket's trades for {condition[:12]}…, newest first, back to {utc(start)} UTC")
    usd = 0.0
    n = pages = 0
    cursor = None
    while True:
        # The cursor alone drops the market filter and pages into the global feed: send both.
        d = get("trades", condition=condition, limit=1000 if cursor is None else None, cursor=cursor)
        pages += 1
        rows = d.get("data") or []
        done = not rows
        for t in rows:
            ts = int(t["timestamp"])
            if ts < start:
                done = True
                break
            if ts > end or t["condition_id"].lower() != condition.lower():
                continue
            usd += float(t["size"]) * float(t["price"])
            n += 1
        if pages % 5 == 0:
            log(f"  {pages} pages read, {n:,} fills in the window so far")
        cursor = (d.get("pagination") or {}).get("next_cursor")
        if done or not cursor:
            break
    return {"condition": condition, "start": utc(start), "end": utc(end), "fills": n, "volume_usd": round(usd, 2)}


# ------------------------------------------------------------------ odds
def odds(token: str, days: int) -> list[dict]:
    log(f"[1/1] Reading {days} daily points for token {token[:12]}…")
    start = int((datetime.now(timezone.utc) - timedelta(days=days)).replace(hour=0, minute=0, second=0,
                                                                               microsecond=0).timestamp())
    d = get("prices-history", token_id=token, start=start, bucket_seconds=86400)
    rows = [{"day": utc(p["timestamp"])[:10], "price": p["price"]} for p in d.get("data") or []]
    return rows


# ------------------------------------------------------------------ holders
def holders(condition: str, limit: int) -> dict:
    log("[1/2] Reading Polymarket's holder list as its site shows it (each wallet's Yes netted against its No)")
    net = get("holders", condition=condition, limit=limit).get("data") or []
    log("[2/2] Reading the same list with gross balances per side (include_pnl=true)")
    gross = get("holders", condition=condition, limit=100, include_pnl="true").get("data") or []
    out = {}
    for side, label in ((net, "netted"), (gross, "gross")):
        for tok in side:
            rows = [{"wallet": h["proxy_wallet"], "shares": round(float(h["amount"]), 6),
                     "name": h.get("name") or h.get("pseudonym") or ""} for h in tok["holders"]]
            rows.sort(key=lambda r: -r["shares"])
            out.setdefault(tok["token_id"], {})[label] = rows[:limit]
    return out


# ------------------------------------------------------------------ trader
def trader(wallet: str, condition: str | None) -> dict:
    log("[1/3] Reading the wallet's profile card (markets traded, all-time profit)")
    stats = get("user-stats", user=wallet).get("data")
    log("[2/3] Reading its lifetime volume")
    vol = get("user-volume", user=wallet).get("data")
    pos = None
    if condition:
        log("[3/3] Reading its position in the market")
        pos = get("positions", user=wallet, condition=condition).get("data")
    else:
        log("[3/3] No --condition given: skipping the position")
    pnl = (stats or {}).get("all_time_pnl") or {}
    return {
        "markets_traded": (stats or {}).get("trades"),
        "joined": utc(int(stats["join_date"])) if stats and stats.get("join_date") else None,
        "fills": (vol or {}).get("trade_count"),
        "volume_usd": (vol or {}).get("volume_usdc"),
        "shares_traded": (vol or {}).get("volume"),
        "realized_pnl_usd": pnl.get("realized_pnl"),
        "fees_paid_usd": pnl.get("fees_paid"),
        "position": pos,
    }


# ------------------------------------------------------------------ resolution / settlement
def resolution(questions: list[str]) -> list[dict]:
    out = []
    for i, q in enumerate(questions, 1):
        log(f"[{i}/{len(questions)}] Resolution state of {q[:12]}…")
        rows = get("resolutions", question_id=q).get("data") or []
        r = rows[0] if rows else {}
        out.append({"question_id": q, "status": r.get("status"), "was_disputed": r.get("was_disputed"),
                    "proposed": r.get("proposed_price"), "reproposed": r.get("reproposed_price"),
                    "price": r.get("price"), "last_tx": r.get("transaction_hash")})
    return out


def settlement(condition: str) -> dict:
    log("[1/2] Reading the market's resolution")
    res = (get("resolutions", condition=condition).get("data") or [{}])[0]
    log("[2/2] Reading open interest: the winning shares nobody has redeemed yet")
    oi = (get("oi", condition=condition).get("data") or [{}])[0]
    return {"status": res.get("status"), "payouts": res.get("payouts"), "resolved_at": res.get("resolved_at"),
            "was_disputed": res.get("was_disputed"), "open_interest": oi.get("value")}


# ------------------------------------------------------------------ scorecard (offline)
def scorecard(folder: str) -> dict:
    """Recompute the checks of our run on 16 Dec 2026 from the saved answers in results/."""
    def load(name):
        with open(os.path.join(folder, name)) as fh:
            return json.load(fh)

    checks = []
    log("[1/6] Top markets: MCP taker volume against Polymarket's trade feed")
    top, pm = load("mcp-p1-top.json"), load("pm-p1-trades.json")["markets"]
    pm_by_cond = {v["condition"]: v for v in pm.values()}
    conds = {"Spurs vs. Cavaliers": "0xcfaa352a2fa15a51ba8f6cbe3b08d1ba5f520cec395b18c3836ca650cb60b303",
             "Nuggets vs. Trail Blazers": "0x6c4147a4e23b69b1e16b246950eb02a86d9fd5ae90fc7631b1f39768287d2517",
             "Limoges: Sara Sorribes Tormo vs Elsa Jacquemot": "0x01331861bc31f7fe7fd3a6915b2f3a3b73000000000000000000000000000000",
             "Kennesaw State vs. Tulsa": "0x01e3a72dc19ff1b09f2b84ce044cb3b906000000000000000000000000000000",
             "Nonthaburi 4: Thijs Boogaard vs Luca Castelnuovo": "0x01563bc93fda4acf6b66059599a8d18b33000000000000000000000000000000"}
    for title, qid, orders, maker_usd, _ in top["maker"]:
        p = pm_by_cond[conds[title]]
        taker_fills, taker_usd = top["taker"][title]
        checks.append({"prompt": 1, "item": title, "mcp": taker_usd, "polymarket": p["usd"],
                       "diff_pct": round((taker_usd - p["usd"]) / p["usd"] * 100, 3),
                       "naive_mcp": maker_usd, "naive_diff_pct": round((maker_usd - p["usd"]) / p["usd"] * 100, 1),
                       "ok": abs(taker_usd - p["usd"]) / p["usd"] < 0.005})

    log("[2/6] Odds history: daily points against the same moment in the MCP's candles")
    mcp = {r[4]: r for r in load("mcp-p2-lisnard-1d.json")["rows"]}   # Close, High, Low, Open, Time, ...
    pts = load("pm-prices-lisnard-1d.json")["data"]
    for i, p in enumerate(pts):
        day = utc(p["timestamp"])[:10]
        last = i == len(pts) - 1                      # the last point is the latest price, not a day start
        r = mcp[day]
        mine = r[0] if last else r[3]
        checks.append({"prompt": 2, "item": day, "mcp": mine, "polymarket": p["price"],
                       "diff_cents": round((mine - p["price"]) * 100, 2), "naive_mcp": r[0],
                       "naive_diff_cents": round((r[0] - p["price"]) * 100, 2), "ok": abs(mine - p["price"]) <= 0.01})

    log("[3/6] Largest holders: gross balances against Polymarket's netted and gross lists")
    m = load("mcp-p3-holders.json")["rows"]
    net = {h["proxy_wallet"].lower(): h["amount"] for t in load("pm-holders-lisnard.json")["data"]
           if t["token_id"].startswith("5540") for h in t["holders"]}
    gross = {h["proxy_wallet"].lower(): h["amount"] for t in load("pm-holders-lisnard-gross.json")["data"]
             if t["token_id"].startswith("5540") for h in t["holders"]}
    for w, bal, _ in m:
        checks.append({"prompt": 3, "item": w, "mcp": bal, "polymarket": gross.get(w), "naive_polymarket": net.get(w),
                       "ok": gross.get(w) is not None and abs(bal - gross[w]) < 0.001})

    log("[4/6] A trader's record: the lifetime card and one position")
    s, pos = load("mcp-p4-summary.json"), load("mcp-p4-position.json")
    st, vo = load("pm-user-stats.json")["data"], load("pm-user-volume.json")["data"]
    gp = [h for t in load("pm-holders-lisnard-gross.json")["data"] if t["token_id"].startswith("5540")
          for h in t["holders"] if h["proxy_wallet"].lower() == "0x5b6331e7ff0831a3fe2ed12004747db1a9c911a4"][0]
    for item, a, b in (("markets traded", s["Markets"], st["trades"]),
                       ("volume, USD", s["Volume_Usd"], vo["volume_usdc"]),
                       ("fills", s["Orders"], vo["trade_count"]),
                       ("shares held in the Lisnard market", pos["Shares_Held"], gp["amount"]),
                       ("profit on that position, USD", pos["Realized_Pnl_Usd"] + pos["Unrealized_Pnl_Usd"], gp["total_pnl"])):
        checks.append({"prompt": 4, "item": item, "mcp": a, "polymarket": b,
                       "diff_pct": round((a - b) / b * 100, 2), "ok": abs(a - b) / abs(b) < 0.02})

    log("[5/6] Disputes: each challenged market against Polymarket's resolution record")
    rows, res = load("mcp-p5-disputes.json")["rows"], load("pm-p5-resolutions.json")
    seen = set()
    for t, q, tx, title, status, outcome in rows:
        if q in seen:
            continue
        seen.add(q)
        r = res[q]
        checks.append({"prompt": 5, "item": title, "mcp": tx, "polymarket": r["transaction_hash"],
                       "reproposed": r.get("reproposed_price") is not None, "was_disputed_flag": r["was_disputed"],
                       "ok": r["transaction_hash"].lower() == tx.lower()})

    log("[6/6] Settlement: outcome, shares still unredeemed, and the largest holder")
    p6 = load("mcp-p6-settlement.json")
    res6, oi = load("pm-p6-resolution.json")["data"][0], load("pm-p6-oi.json")["data"][0]
    g6 = {h["proxy_wallet"].lower(): h["amount"] for t in load("pm-p6-holders-gross.json")["data"]
          if t["token_id"].startswith("524872") for h in t["holders"]}
    n6 = {h["proxy_wallet"].lower(): h["amount"] for t in load("pm-p6-holders.json")["data"]
          if t["token_id"].startswith("524872") for h in t["holders"]}
    top6 = p6["holders"]["rows"][0]
    checks += [
        {"prompt": 6, "item": "winning outcome", "mcp": p6["events"]["outcome"], "polymarket": res6["payouts"],
         "ok": p6["events"]["outcome"] == "Yes" and res6["payouts"][0] > 0 and res6["payouts"][1] == 0},
        {"prompt": 6, "item": "winning shares not yet redeemed", "mcp": p6["holders"]["supply_outstanding"],
         "polymarket": oi["value"], "ok": abs(p6["holders"]["supply_outstanding"] - oi["value"]) < 0.001},
        {"prompt": 6, "item": f"largest holder {top6[0]}", "mcp": top6[1], "polymarket": g6.get(top6[0]),
         "naive_polymarket": n6.get(top6[0]), "ok": g6.get(top6[0]) is not None and abs(top6[1] - g6[top6[0]]) < 0.001},
    ]
    summary = {}
    for c in checks:
        s_ = summary.setdefault(c["prompt"], {"checked": 0, "matched": 0})
        s_["checked"] += 1
        s_["matched"] += bool(c["ok"])
    return {"summary": summary, "checks": checks}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("volume", help="taker volume of one market over a window")
    v.add_argument("--condition", required=True)
    v.add_argument("--start", help="UTC, e.g. '2026-12-15 16:09:10'; default 24 hours before --end")
    v.add_argument("--end", help="UTC; default now")
    o = sub.add_parser("odds", help="daily price points of one outcome token")
    o.add_argument("--token", required=True)
    o.add_argument("--days", type=int, default=14)
    h = sub.add_parser("holders", help="largest holders of a market, gross and netted")
    h.add_argument("--condition", required=True)
    h.add_argument("--limit", type=int, default=10)
    t = sub.add_parser("trader", help="a wallet's profile card, volume and one position")
    t.add_argument("--wallet", required=True)
    t.add_argument("--condition")
    r = sub.add_parser("resolution", help="resolution and dispute state of one or more questions")
    r.add_argument("--question", nargs="+", required=True)
    s = sub.add_parser("settlement", help="resolution, payouts and unredeemed shares of a market")
    s.add_argument("--condition", required=True)
    c = sub.add_parser("scorecard", help="recompute our run of 16 Dec 2026 from results/, offline")
    c.add_argument("--results", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "results"))
    a = ap.parse_args()

    if a.cmd == "volume":
        end = parse_time(a.end) if a.end else int(time.time())
        start = parse_time(a.start) if a.start else end - 86400
        out = volume(a.condition, start, end)
    elif a.cmd == "odds":
        out = odds(a.token, a.days)
    elif a.cmd == "holders":
        out = holders(a.condition, a.limit)
    elif a.cmd == "trader":
        out = trader(a.wallet, a.condition)
    elif a.cmd == "resolution":
        out = resolution(a.question)
    elif a.cmd == "settlement":
        out = settlement(a.condition)
    else:
        out = scorecard(a.results)
        for p, x in sorted(out["summary"].items()):
            log(f"  prompt {p}: {x['matched']} of {x['checked']} figures match Polymarket")
    log("Done.")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
