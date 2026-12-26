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
    sharp_book: str,
    away: str,
    home: str,
    away_inj: list[str],
    home_inj: list[str],
    b2b_teams: list[str],
) -> str:
    reasons: list[str] = []
    if edge_pct > 0.25:
        reasons.append(f"{book} beats {sharp_book} no-vig by {edge_pct:+.2f}%")
    elif point is not None and point > 0:
        reasons.append(f"gets +{point:g} cushion as a dog")
    else:
        reasons.append(f"matched against {sharp_book} baseline (no major price gap)")

    pick_lower = pick_team.lower()
    opp_inj = home_inj if away.lower() in pick_lower else away_inj
    own_inj = away_inj if away.lower() in pick_lower else home_inj

    opp_out = [x for x in opp_inj if "(Out)" in x or "(Doubtful)" in x]
    own_out = [x for x in own_inj if "(Out)" in x or "(Doubtful)" in x]
    if opp_out:
        reasons.append(f"opponent missing {len(opp_out)} key")
    if own_out:
        reasons.append(f"watch own Out/Doubtful ({len(own_out)})")

    if b2b_teams:
        opp_b2b =
