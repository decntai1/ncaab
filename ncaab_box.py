"""Player box scores from ESPN's public feed, one CSV per US Eastern date: box/<date>.csv

    python ncaab_box.py --from 2026-11-02 --out box            # missing days + the last 3 days again
    python ncaab_box.py --date 2026-12-11 --out box            # one day

Scrape only (no pricing). Used to grade vegas.hu player props ("Játékos multi") and to fit player numbers.
Columns: date,event,away,home,periods,team,abbr,player,pid,starter,dnp,min,pts,reb,oreb,dreb,ast,stl,blk,to,pf,
         fgm,fga,tpm,tpa,ftm,fta,box_ok
  periods  number of periods played (2 = no overtime)
  abbr     ESPN team abbreviation: the board writes players as 'Name (ABBR)'
  box_ok   1 when the players' points add up to the team's final score, else 0 (graded with care, never guessed)
A day is written whole or not at all, so a run cut short by --budget-min simply resumes on the next run.
"""
import argparse, csv, json, os, sys, time, urllib.request
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"
COLS = ["date", "event", "away", "home", "periods", "team", "abbr", "player", "pid", "starter", "dnp", "min", "pts",
        "reb", "oreb", "dreb", "ast", "stl", "blk", "to", "pf", "fgm", "fga", "tpm", "tpa", "ftm", "fta", "box_ok"]
# ESPN names a column by 'keys' (long) or 'labels'/'names' (short); both are mapped
ONE = {"minutes": "min", "MIN": "min", "points": "pts", "PTS": "pts", "rebounds": "reb", "REB": "reb",
       "offensiveRebounds": "oreb", "OREB": "oreb", "defensiveRebounds": "dreb", "DREB": "dreb",
       "assists": "ast", "AST": "ast", "steals": "stl", "STL": "stl", "blocks": "blk", "BLK": "blk",
       "turnovers": "to", "TO": "to", "fouls": "pf", "PF": "pf"}
TWO = {"fieldGoalsMade-fieldGoalsAttempted": ("fgm", "fga"), "FG": ("fgm", "fga"),
       "threePointFieldGoalsMade-threePointFieldGoalsAttempted": ("tpm", "tpa"), "3PT": ("tpm", "tpa"),
       "freeThrowsMade-freeThrowsAttempted": ("ftm", "fta"), "FT": ("ftm", "fta")}


def get(url: str) -> dict:
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=60).read())
        except Exception:
            if i == 2:
                raise
            time.sleep(2 + 3 * i)


def num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def aliases() -> dict:
    p = Path(__file__).with_name("results_aliases.csv")
    if not p.exists():
        return {}
    with open(p, encoding="utf-8") as f:
        return {r[0]: r[1] for r in csv.reader(f) if len(r) >= 2 and r[0] != "espn"}


def game_rows(ev: dict, day: str, al: dict) -> list[dict]:
    c = ev["competitions"][0]
    t = {x.get("homeAway"): x for x in c.get("competitors", [])}
    nm = lambda x: al.get(x["team"]["displayName"], x["team"]["displayName"])
    final = {x["team"]["id"]: num(x.get("score")) for x in t.values()}
    periods = len(t["home"].get("linescores", []))
    js = get(f"{BASE}/summary?event={ev['id']}")
    rows = []
    for side in (js.get("boxscore") or {}).get("players") or []:
        tm = side.get("team", {})
        team_rows = []
        for st in side.get("statistics") or []:
            hdr = st.get("keys") or st.get("labels") or st.get("names") or []
            for a in st.get("athletes") or []:
                ath = a.get("athlete") or {}
                r = {"date": day, "event": ev["id"], "away": nm(t["away"]), "home": nm(t["home"]), "periods": periods,
                     "team": al.get(tm.get("displayName", ""), tm.get("displayName", "")), "abbr": tm.get("abbreviation", ""),
                     "player": ath.get("displayName", ""), "pid": ath.get("id", ""), "starter": int(bool(a.get("starter"))),
                     "dnp": int(bool(a.get("didNotPlay")) or not a.get("stats"))}
                for h, v in zip(hdr, a.get("stats") or []):
                    if h in ONE:
                        r[ONE[h]] = num(v)
                    elif h in TWO and "-" in str(v):
                        m, x = str(v).split("-", 1)
                        r[TWO[h][0]], r[TWO[h][1]] = num(m), num(x)
                team_rows.append(r)
        pts = sum(r.get("pts") or 0 for r in team_rows)
        ok = int(bool(team_rows) and pts == final.get(tm.get("id")))
        for r in team_rows:
            r["box_ok"] = ok
        rows += team_rows
    return rows


def fetch_day(day: str, out: Path, al: dict) -> tuple[int, int, int]:
    sb = get(f"{BASE}/scoreboard?dates={day.replace('-', '')}&groups=50&limit=500")
    rows, games, bad = [], 0, 0
    for ev in sb.get("events", []):
        c = ev["competitions"][0]
        if not c.get("status", {}).get("type", {}).get("completed"):
            continue
        if {x.get("homeAway") for x in c.get("competitors", [])} != {"home", "away"}:
            continue
        try:
            g = game_rows(ev, day, al)
        except Exception as e:
            print(f"  {day} event {ev.get('id')}: {type(e).__name__}", file=sys.stderr)
            g = []
        games += 1
        bad += int(not g or not all(r["box_ok"] for r in g))
        rows += g
        time.sleep(0.2)
    if games and not rows:
        raise RuntimeError(f"{day}: {games} games but no players parsed - ESPN layout changed?")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, out)
    return games, len(rows), bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="first", default="2026-11-02")
    ap.add_argument("--date")
    ap.add_argument("--out", default="box")
    ap.add_argument("--refetch-days", type=int, default=3)
    ap.add_argument("--budget-min", type=float, default=45, help="stop starting new days after this many minutes")
    a = ap.parse_args()
    al, out, t0 = aliases(), Path(a.out), time.time()
    today = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=-5))).date()   # US Eastern, close enough
    days = [Date.fromisoformat(a.date)] if a.date else \
        [Date.fromisoformat(a.first) + timedelta(d) for d in range((today - Date.fromisoformat(a.first)).days)]
    done = failed = 0
    for d in days:
        f = out / f"{d}.csv"
        if not a.date and f.exists() and f.stat().st_size > 0 and (today - d).days > a.refetch_days:
            continue
        if (time.time() - t0) / 60 > a.budget_min:
            print(f"budget of {a.budget_min} min used; the rest next run")
            break
        try:
            g, n, bad = fetch_day(str(d), f, al)
            done += 1
            print(f"{f}: {g} games, {n} player lines, {bad} games whose box does not add up")
        except Exception as e:
            failed += 1
            print(f"could not fetch box scores for {d}: {e}", file=sys.stderr)
    print(f"box scores: {done} days written, {failed} failed")
    sys.exit(1 if failed and not done else 0)


if __name__ == "__main__":
    main()
