import os
from datetime import datetime, timedelta, timezone

import requests
import streamlit as st
from google import genai
from google.genai import types

st.set_page_config(
    page_title="Porto-palpites",
    page_icon="🎯",
    layout="wide",
)


def get_secret(key: str, default: str = "") -> str:
    try:
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return os.getenv(key, default)


ODDS_API_KEY = get_secret("ODDS_API_KEY")
GEMINI_API_KEY = get_secret("GEMINI_API_KEY")
FAMILY_PIN = get_secret("FAMILY_PIN", "210")

st.title("🎯 Porto-palpites")
st.caption("Market Edge • Out/Doubtful Star Flags • Back-to-Back Fatigue • Full Slate + Top 5")

if "unlocked" not in st.session_state:
    st.session_state.unlocked = False

if not st.session_state.unlocked:
    with st.form("pin_gate"):
        pin_input = st.text_input("Porto Family Passcode", type="password")
        if st.form_submit_button("Unlock Board", type="primary"):
            if pin_input == FAMILY_PIN:
                st.session_state.unlocked = True
                st.rerun()
            else:
                st.error("Invalid passcode.")
    st.stop()

if not ODDS_API_KEY or not GEMINI_API_KEY:
    st.error(
        "Missing API keys in Streamlit Secrets. Add `ODDS_API_KEY` and "
        "`GEMINI_API_KEY` (and optional `FAMILY_PIN`), then reboot the app."
    )
    st.stop()

SPORTS = {
    "NBA": ("basketball_nba", "basketball/nba"),
    "NFL": ("americanfootball_nfl", "football/nfl"),
    "NCAAB": ("basketball_ncaab", "basketball/mens-college-basketball"),
    "NCAAF": ("americanfootball_ncaaf", "football/college-football"),
    "NHL": ("icehockey_nhl", "hockey/nhl"),
    "MLB": ("baseball_mlb", "baseball/mlb"),
}

SHARP_BOOKS = ["pinnacle", "circasports", "lowvig", "betonlineag"]
PLAYABLE_BOOKS = ["bovada", "draftkings", "fanduel", "betmgm"]


def american_to_decimal(odds: float) -> float:
    return (odds / 100.0) + 1.0 if odds > 0 else (100.0 / abs(odds)) + 1.0


def american_to_prob(odds: float) -> float:
    return 100.0 / (odds + 100.0) if odds > 0 else abs(odds) / (abs(odds) + 100.0)


def no_vig_probs(odds_a: float, odds_b: float) -> tuple[float, float]:
    pa, pb = american_to_prob(odds_a), american_to_prob(odds_b)
    total = pa + pb
    return (0.5, 0.5) if total <= 0 else (pa / total, pb / total)


def format_odds(odds: float | int | None) -> str:
    if odds is None:
        return "N/A"
    val = int(round(float(odds)))
    return f"+{val}" if val > 0 else str(val)


@st.cache_data(ttl=900, show_spinner=False)
def fetch_injuries_and_b2b(espn_path: str) -> tuple[dict[str, list[str]], set[str]]:
    injuries_by_team: dict[str, list[str]] = {}
    b2b_teams: set[str] = set()

    try:
        inj_res = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/{espn_path}/injuries",
            timeout=10,
        )
        if inj_res.ok:
            for team in inj_res.json().get("injuries", []):
                t_name = team.get("displayName", "")
                flagged = [
                    f"{item.get('athlete', {}).get('displayName', 'Unknown')} ({item.get('status', '')})"
                    for item in team.get("injuries", [])
                    if item.get("status", "") in {"Out", "Doubtful", "Questionable"}
                ]
                if flagged:
                    injuries_by_team[t_name] = flagged[:6]
    except Exception:
        pass

    try:
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y%m%d")
        sb_res = requests.get(
            f"https://site.api.espn.com/apis/site/v2/sports/{espn_path}/scoreboard",
            params={"dates": yesterday},
            timeout=10,
        )
        if sb_res.ok:
            for ev in sb_res.json().get("events", []):
                for comp in ev.get("competitions", []):
                    for c in comp.get("competitors", []):
                        team_name = c.get("team", {}).get("displayName", "")
                        if team_name:
                            b2b_teams.add(team_name)
    except Exception:
        pass

    return injuries_by_team, b2b_teams


@st.cache_data(ttl=900, show_spinner=False)
def scan_selected_leagues(
    selected_labels: tuple[str, ...],
    api_key: str,
) -> tuple[list[dict], list[str]]:
    books_param = ",".join(dict.fromkeys(SHARP_BOOKS + PLAYABLE_BOOKS))
    board: list[dict] = []
    warnings: list[str] = []

    for label in selected_labels:
        odds_sport, espn_path = SPORTS[label]
        injuries, b2b_teams = fetch_injuries_and_b2b(espn_path)

        try:
            res = requests.get(
                f"https://api.the-odds-api.com/v4/sports/{odds_sport}/odds/",
                params={
                    "apiKey": api_key,
                    "bookmakers": books_param,
                    "markets": "spreads,totals",
                    "oddsFormat": "american",
                },
                timeout=15,
            )
        except Exception as exc:
            warnings.append(f"{label}: request failed ({exc})")
            continue

        if res.status_code != 200:
            warnings.append(f"{label}: Odds API returned {res.status_code}")
            continue

        for g in res.json():
            home = g.get("home_team", "Home")
            away = g.get("away_team", "Away")
            books = {b["key"]: b for b in g.get("bookmakers", [])}

            sharp = next((books[k] for k in SHARP_BOOKS if k in books), None)
            if not sharp:
                sharp = next(iter(books.values()), None)
            if not sharp:
                continue

            s_spread = next(
                (m for m in sharp.get("markets", []) if m.get("key") == "spreads"),
                None,
            )
            s_total = next(
                (m for m in sharp.get("markets", []) if m.get("key") == "totals"),
                None,
            )
            if not s_spread or len(s_spread.get("outcomes", [])) < 2:
                continue

            o1, o2 = s_spread["outcomes"][0], s_spread["outcomes"][1]
            p1, p2 = no_vig_probs(o1["price"], o2["price"])
            sharp_map = {
                (o1["name"], o1.get("point")): (p1, o1["price"]),
                (o2["name"], o2.get("point")): (p2, o2["price"]),
            }

            best_edge = -999.0
            best_play = None

            for pk in PLAYABLE_BOOKS:
                if pk not in books:
                    continue
                pm = next(
                    (m for m in books[pk].get("markets", []) if m.get("key") == "spreads"),
                    None,
                )
                if not pm:
                    continue
                for out in pm.get("outcomes", []):
                    key = (out["name"], out.get("point"))
                    if key not in sharp_map:
                        continue
                    true_p, s_odds = sharp_map[key]
                    edge_pct = round(
                        ((true_p * (american_to_decimal(out["price"]) - 1.0)) - (1.0 - true_p)) * 100.0,
                        2,
                    )
                    if edge_pct > best_edge:
                        best_edge = edge_pct
                        best_play = {
                            "pick": f"{out['name']} {out.get('point', '')}".strip(),
                            "book": pk,
                            "book_odds": format_odds(out["price"]),
                            "sharp_book": sharp["key"],
                            "sharp_odds": format_odds(s_odds),
                            "true_win_prob": f"{round(true_p * 100, 1)}%",
                            "market_edge_pct": edge_pct,
                        }

            if not best_play:
                best_play = {
                    "pick": f"{o1['name']} {o1.get('point', '')}".strip(),
                    "book": sharp["key"],
                    "book_odds": format_odds(o1["price"]),
                    "sharp_book": sharp["key"],
                    "sharp_odds": format_odds(o1["price"]),
                    "true_win_prob": f"{round(p1 * 100, 1)}%",
                    "market_edge_pct": 0.0,
                }

            total_pts = (
                s_total["outcomes"][0].get("point")
                if s_total and s_total.get("outcomes")
                else "N/A"
            )
            fatigue = [t for t in (away, home) if t in b2b_teams]

            board.append(
                {
                    "league": label,
                    "matchup": f"{away} @ {home}",
                    "start_utc": g.get("commence_time", ""),
                    "total": total_pts,
                    "best_angle": best_play,
                    "away_injuries": injuries.get
