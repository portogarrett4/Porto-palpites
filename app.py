import html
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
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return os.getenv(key, default).strip()


ODDS_API_KEY = get_secret("ODDS_API_KEY")
GEMINI_API_KEY = get_secret("GEMINI_API_KEY")
FAMILY_PIN = get_secret("FAMILY_PIN", "210")
GEMINI_MODEL = get_secret("GEMINI_MODEL", "gemini-3.5-flash-lite")

st.title("🎯 Porto-palpites")
st.caption("Market Edge • Daily Upset Watch • Out/Doubtful Star Flags • Back-to-Back Fatigue")

if "unlocked" not in st.session_state:
    st.session_state.unlocked = False

if not st.session_state.unlocked:
    with st.form("pin_gate"):
        pin_input = st.text_input("Porto Family Passcode", type="password")
        if st.form_submit_button("Unlock Board", type="primary"):
            if pin_input.strip() == FAMILY_PIN:
                st.session_state.unlocked = True
                st.rerun()
            else:
                st.error("Invalid passcode.")
    st.stop()

if not ODDS_API_KEY:
    st.error("Missing ODDS_API_KEY in Streamlit Secrets. Add it and reboot the app.")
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


def build_local_why(
    pick_team: str,
    point: float | None,
    edge_pct: float,
    book: str,
    book_odds: str,
    sharp_book: str,
    sharp_odds: str,
    total_pts: object,
    away: str,
    home: str,
    away_inj: list[str],
    home_inj: list[str],
    b2b_teams: list[str],
    has_espn_data: bool,
) -> str:
    parts: list[str] = []

    if book == sharp_book and book_odds == sharp_odds:
        parts.append(f"Sharp anchor ({sharp_book} {sharp_odds})")
    else:
        parts.append(f"{book} {book_odds} vs {sharp_book} {sharp_odds} ({edge_pct:+.2f}% EV)")

    if isinstance(point, (int, float)) and point > 0:
        parts.append(f"+{point:g} dog cushion")

    if total_pts not in (None, "", "N/A"):
        parts.append(f"O/U {total_pts}")

    pick_lower = pick_team.lower()
    opp_inj = home_inj if away.lower() in pick_lower else away_inj
    own_inj = away_inj if away.lower() in pick_lower else home_inj
    opp_out = [x for x in opp_inj if "(Out)" in x or "(Doubtful)" in x]
    own_out = [x for x in own_inj if "(Out)" in x or "(Doubtful)" in x]

    if opp_out:
        parts.append(f"opp Out/Doubtful: {len(opp_out)}")
    if own_out:
        parts.append(f"own Out/Doubtful: {len(own_out)}")

    if b2b_teams:
        opp_b2b = [t for t in b2b_teams if t.lower() not in pick_lower]
        own_b2b = [t for t in b2b_teams if t.lower() in pick_lower]
        if opp_b2b:
            parts.append("opp on B2B")
        if own_b2b:
            parts.append("pick on B2B")

    if not has_espn_data and not b2b_teams:
        parts.append("no ESPN injury/B2B flags")

    return " • ".join(parts[:4])


def pick_daily_upset(slate: list[dict], max_spread: float = 10.5) -> dict | None:
    best = None
    best_score = -999.0

    for g in slate:
        away, home = g["matchup"].split(" @ ", 1)
        away_out = sum(1 for x in g["away_injuries"] if "(Out)" in x or "(Doubtful)" in x)
        home_out = sum(1 for x in g["home_injuries"] if "(Out)" in x or "(Doubtful)" in x)
        b2b = set(g["b2b_teams"])

        for side, team, opp, opp_out, own_out in (
            ("away", away, home, home_out, away_out),
            ("home", home, away, away_out, home_out),
        ):
            cand = None
            for angle_key in ("dog_angle", "best_angle"):
                a = g.get(angle_key)
                if a and a.get("is_dog") and side in a.get("team", "").lower():
                    cand = a
                    break
            if not cand:
                continue

            pt = cand.get("point")
            if not isinstance(pt, (int, float)) or pt < 1.5 or pt > max_spread:
                continue
            if cand["market_edge_pct"] < -2.5:
                continue

            opp_b2b = 1.0 if opp in b2b else 0.0
            own_b2b = 1.0 if team in b2b else 0.0
            score = (
                cand["market_edge_pct"] * 1.5
                + (opp_out * 1.4)
                - (own_out * 1.1)
                + (opp_b2b * 1.2)
                - (own_b2b * 1.2)
            )

            reasons: list[str] = []
            if opp_out:
                reasons.append(f"{opp} has {opp_out} Out/Doubtful")
            if opp_b2b:
                reasons.append(f"{opp} on B2B")
            reasons.append(f"{cand['book']} {cand['book_odds']} vs {cand['sharp_book']} {cand['sharp_odds']}")
            if own_out:
                reasons.append(f"watch {team} injuries ({own_out})")

            if score > best_score:
                best_score = score
                best = {
                    "league": g["league"],
                    "matchup": g["matchup"],
                    "pick": cand["pick"],
                    "book": f"{cand['book']} {cand['book_odds']}",
                    "edge": cand["market_edge_pct"],
                    "score": round(score, 2),
                    "why": " • ".join(reasons[:3]),
                }

    return best


@st.cache_data(ttl=900, show_spinner=False)
def fetch_injuries_and_b2b(espn_path: str) -> tuple[dict[str, list[str]], set[str], bool]:
    injuries_by_team: dict[str, list[str]] = {}
    b2b_teams: set[str] = set()
    has_data = False

    try:
