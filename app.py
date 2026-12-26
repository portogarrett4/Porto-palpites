import html
import os
import re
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
GEMINI_MODEL = get_secret("GEMINI_MODEL", "gemini-2.5-flash")

st.title("🎯 Porto-palpites")
st.caption("Market Edge • Star-Weighted Upset Watch • B2B Fatigue • Mobile Cards")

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

# Tier weights so franchise absences (e.g., Luka) matter way more than bench depth.
STAR_WEIGHTS = {
    # NBA Franchise / MVP tier
    "luka doncic": 3.0,
    "nikola jokic": 3.0,
    "shai gilgeous-alexander": 3.0,
    "giannis antetokounmpo": 3.0,
    "jayson tatum": 3.0,
    "victor wembanyama": 3.0,
    "anthony edwards": 2.6,
    "kevin durant": 2.6,
    "lebron james": 2.5,
    "stephen curry": 2.6,
    "joel embiid": 2.8,
    "donovan mitchell": 2.3,
    "jalen brunson": 2.4,
    "anthony davis": 2.5,
    "tyrese haliburton": 2.2,
    "trae young": 2.2,
    "lamelo ball": 2.2,
    "paolo banchero": 2.2,
    "ja morant": 2.3,
    "zion williamson": 2.2,
    "devin booker": 2.3,
    "kyrie irving": 2.2,
    "damian lillard": 2.2,
    "jaylen brown": 2.3,
    "cade cunningham": 2.2,
    # NFL key starters
    "patrick mahomes": 3.0,
    "josh allen": 3.0,
    "lamar jackson": 3.0,
    "joe burrow": 2.8,
    "jalen hurts": 2.6,
    "micah parsons": 2.2,
    "tj watt": 2.2,
    "christian mccaffrey": 2.4,
}


def norm_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def star_weight_for(player_name: str) -> float:
    n = norm_name(player_name)
    if n in STAR_WEIGHTS:
        return STAR_WEIGHTS[n]
    for k, w in STAR_WEIGHTS.items():
        if k in n:
            return w
    return 0.75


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


def score_injuries(items: list[dict]) -> tuple[float, list[str]]:
    impact = 0.0
    highlights: list[str] = []
    for item in items:
        status = item.get("status", "")
        mult = 1.0 if status == "Out" else (0.7 if status == "Doubtful" else 0.25)
        w = star_weight_for(item.get("name", ""))
        impact += w * mult
        if status in {"Out", "Doubtful"} and (w >= 2.0 or len(highlights) < 2):
            highlights.append(f"{item['name']} ({status})")
    return round(impact, 2), highlights[:3]


def team_matches(team_a: str, team_b: str) -> bool:
    a, b = norm_name(team_a), norm_name(team_b)
    if not a or not b:
        return False
    return a == b or a in b or b in a


@st.cache_data(ttl=900, show_spinner=False)
def fetch_injuries_and_b2b(espn_path: str) -> tuple[list[dict], list[str], bool]:
    injury_teams: list[dict] = []
    b2b_teams: list[str] = []
    has_data = False

    try:
        inj_res = requests.get(
            f"
