import os
from datetime import datetime, timedelta, timezone

import anthropic
import requests
import streamlit as st

# ==========================================
# 1. PAGE CONFIG & FAMILY ACCESS GATE
# ==========================================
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
ANTHROPIC_API_KEY = get_secret("ANTHROPIC_API_KEY")
FAMILY_PIN = get_secret("FAMILY_PIN", "210")

st.title("🎯 Porto-palpites")
st.caption("Market Edge • Out/Doubtful Star Flags • Back-to-Back Fatigue • Full Slate + Top 5")

if "unlocked" not in st.session_state:
    st.session_state.unlocked = False

if not st.session_state.unlocked:
    with st.form("pin_gate"):
        pin_input = st.text_input("Porto Family Passcode", type="password")
        submitted = st.form_submit_button("Unlock Board", type="primary")
        if submitted:
            if pin_input == FAMILY_PIN:
                st.session_state.unlocked = True
                st.rerun()
            else:
                st.error("Invalid passcode.")
    st.stop()

if not ODDS_API_KEY or not ANTHROPIC_API_KEY:
    st.error(
        "Missing API keys in Streamlit Secrets. Add `ODDS_API_KEY` and "
        "`ANTHROPIC_API_KEY` (and optional `FAMILY_PIN`), then reboot the app."
    )
    st.stop()

# ==========================================
# 2. SPORTS, BOOKS & MATH HELPERS
# ==========================================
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
    if total <= 0:
        return 0.5, 0.5
    return pa / total, pb / total


def format_odds(odds: float | int | None) -> str:
    if odds is None:
        return "N/A"
    val = int(round(float(odds)))
    return f"+{val}" if val > 0 else str(val)


# ==========================================
# 3. DATA FETCHERS (CACHED 15 MIN)
# ==========================================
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
                flagged = []
                for item in team.get("injuries", []):
                    status = item.get("status", "")
                    if status in {"Out", "Doubtful", "Questionable"}:
                        name = item.get("athlete", {}).get("displayName", "Unknown")
                        flagged.append(f"{name} ({status})")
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
                    (m for m
