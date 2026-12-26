import html
import os
import re
from datetime import datetime, timedelta, timezone

import requests
import streamlit as st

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

STAR_WEIGHTS = {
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
            f"https://site.api.espn.com/apis/site/v2/sports/{espn_path}/injuries",
            timeout=10,
        )
        if inj_res.ok:
            has_data = True
            for team in inj_res.json().get("injuries", []):
                t_name = team.get("displayName", "")
                entries = []
                for item in team.get("injuries", []):
                    status = item.get("status", "")
                    if status in {"Out", "Doubtful", "Questionable"}:
                        entries.append(
                            {
                                "name": item.get("athlete", {}).get("displayName", "Unknown"),
                                "status": status,
                            }
                        )
                if entries:
                    injury_teams.append({"team": t_name, "items": entries[:10]})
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
                            b2b_teams.append(team_name)
    except Exception:
        pass

    return injury_teams, b2b_teams, has_data


def lookup_team_injuries(injury_teams: list[dict], team_name: str) -> list[dict]:
    for row in injury_teams:
        if team_matches(row["team"], team_name):
            return row["items"]
    return []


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
    away_impact: float,
    away_hi: list[str],
    home_impact: float,
    home_hi: list[str],
    b2b_teams: list[str],
    has_espn_data: bool,
) -> str:
    parts: list[str] = []
    is_away_pick = team_matches(pick_team, away)
    opp_hi = home_hi if is_away_pick else away_hi
    opp_impact = home_impact if is_away_pick else away_impact
    own_hi = away_hi if is_away_pick else home_hi
    own_impact = away_impact if is_away_pick else home_impact

    if opp_hi and opp_impact >= 1.5:
        parts.append(f"Fade opp stars: {', '.join(opp_hi)}")
    elif opp_hi:
        parts.append(f"Opp out: {', '.join(opp_hi)}")

    if own_hi and own_impact >= 2.0:
        parts.append(f"RISK own star: {', '.join(own_hi)}")

    opp_name = home if is_away_pick else away
    if any(team_matches(t, opp_name) for t in b2b_teams):
        parts.append("Opp on B2B")
    elif any(team_matches(t, pick_team) for t in b2b_teams):
        parts.append("Pick on B2B")

    if book == sharp_book and book_odds == sharp_odds:
        parts.append(f"{sharp_book} {sharp_odds}")
    else:
        parts.append(f"{book} {book_odds} vs {sharp_book} {sharp_odds} ({edge_pct:+.2f}% EV)")

    if isinstance(point, (int, float)) and point > 0:
        parts.append(f"+{point:g} dog")
    if total_pts not in (None, "", "N/A"):
        parts.append(f"O/U {total_pts}")
    if not has_espn_data and not b2b_teams:
        parts.append("no ESPN injury feed")

    return " • ".join(parts[:4])


def pick_daily_upset(slate: list[dict], max_spread: float = 10.5) -> dict | None:
    best = None
    best_score = -999.0

    for g in slate:
        away, home = g["matchup"].split(" @ ", 1)
        b2b = g["b2b_teams"]

        for team, opp, own_imp, own_hi, opp_imp, opp_hi in (
            (away, home, g["away_impact"], g["away_hi"], g["home_impact"], g["home_hi"]),
            (home, away, g["home_impact"], g["home_hi"], g["away_impact"], g["away_hi"]),
        ):
            cand = None
            for key in ("dog_angle", "best_angle"):
                a = g.get(key)
                if a and a.get("is_dog") and team_matches(a.get("team", ""), team):
                    cand = a
                    break
            if not cand:
                continue

            pt = cand.get("point")
            if not isinstance(pt, (int, float)) or pt < 1.5 or pt > max_spread:
                continue
            if cand["market_edge_pct"] < -3.0 and opp_imp < 2.0:
                continue

            opp_b2b = 1.0 if any(team_matches(t, opp) for t in b2b) else 0.0
            own_b2b = 1.0 if any(team_matches(t, team) for t in b2b) else 0.0

            score = (
                cand["market_edge_pct"] * 1.3
                + opp_imp * 1.6
                - own_imp * 1.5
                + opp_b2b * 1.2
                - own_b2b * 1.2
            )

            reasons: list[str] = []
            if opp_hi:
                reasons.append(f"{opp} missing {', '.join(opp_hi)}")
            if opp_b2b:
                reasons.append(f"{opp} on B2B")
            if own_hi:
                reasons.append(f"watch {team}: {', '.join(own_hi)}")
            reasons.append(f"{cand['book']} {cand['book_odds']} ({cand['market_edge_pct']:+.2f}% EV)")

            if score > best_score:
                best_score = score
                best = {
                    "league": g["league"],
                    "matchup": g["matchup"],
                    "pick": cand["pick"],
                    "book": f"{cand['book']} {cand['book_odds']}",
                    "score": round(score, 2),
                    "why": " • ".join(reasons[:3]),
                }

    return best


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
        injury_teams, b2b_teams, has_espn_data = fetch_injuries_and_b2b(espn_path)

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

            sharp = next((books[k] for k in SHARP_BOOKS if k in books), None) or next(
                iter(books.values()), None
            )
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

            total_pts = (
                s_total["outcomes"][0].get("point")
                if s_total and s_total.get("outcomes")
                else "N/A"
            )

            away_inj_raw = lookup_team_injuries(injury_teams, away)
            home_inj_raw = lookup_team_injuries(injury_teams, home)
            away_impact, away_hi = score_injuries(away_inj_raw)
            home_impact, home_hi = score_injuries(home_inj_raw)

            fatigue = [
                t
                for t in b2b_teams
                if team_matches(t, away) or team_matches(t, home)
            ]

            o1, o2 = s_spread["outcomes"][0], s_spread["outcomes"][1]
            p1, p2 = no_vig_probs(o1["price"], o2["price"])
            sharp_map = {
                (o1["name"], o1.get("point")): (p1, o1["price"]),
                (o2["name"], o2.get("point")): (p2, o2["price"]),
            }

            candidates: list[dict] = []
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
                    pt = out.get("point")
                    is_dog = isinstance(pt, (int, float)) and pt > 0
                    is_away = team_matches(out["name"], away)
                    opp_impact = home_impact if is_away else away_impact
                    own_impact = away_impact if is_away else home_impact
                    opp_name = home if is_away else away
                    opp_b2b = any(team_matches(t, opp_name) for t in fatigue)

                    contrarian_score = (
                        edge_pct
                        + (1.0 if is_dog else 0.0)
                        + (opp_impact * 1.35)
                        - (own_impact * 1.25)
                        + (0.8 if opp_b2b else 0.0)
                    )
                    book_odds_str = format_odds(out["price"])
                    sharp_odds_str = format_odds(s_odds)

                    candidates.append(
                        {
                            "pick": f"{out['name']} {pt if pt is not None else ''}".strip(),
                            "team": out["name"],
                            "point": pt,
                            "is_dog": is_dog,
                            "book": pk,
                            "book_odds": book_odds_str,
                            "sharp_book": sharp["key"],
                            "sharp_odds": sharp_odds_str,
                            "true_win_prob": f"{round(true_p * 100, 1)}%",
                            "market_edge_pct": edge_pct,
                            "contrarian_score": round(contrarian_score, 2),
                            "why": build_local_why(
                                out["name"],
                                pt if isinstance(pt, (int, float)) else None,
                                edge_pct,
                                pk,
                                book_odds_str,
                                sharp["key"],
                                sharp_odds_str,
                                total_pts,
                                away,
                                home,
                                away_impact,
                                away_hi,
                                home_impact,
                                home_hi,
                                fatigue,
                                has_espn_data,
                            ),
                        }
                    )

            if candidates:
                best_edge_play = max(candidates, key=lambda x: x["market_edge_pct"])
                dog_candidates = [c for c in candidates if c["is_dog"]]
                best_dog_play = (
                    max(dog_candidates, key=lambda x: x["contrarian_score"])
                    if dog_candidates
                    else best_edge_play
                )
            else:
                pt = o1.get("point")
                odds_str = format_odds(o1["price"])
                fallback_play = {
                    "pick": f"{o1['name']} {pt if pt is not None else ''}".strip(),
                    "team": o1["name"],
                    "point": pt,
                    "is_dog": isinstance(pt, (int, float)) and pt > 0,
                    "book": sharp["key"],
                    "book_odds": odds_str,
                    "sharp_book": sharp["key"],
                    "sharp_odds": odds_str,
                    "true_win_prob": f"{round(p1 * 100, 1)}%",
                    "market_edge_pct": 0.0,
                    "contrarian_score": 0.0,
                    "why": build_local_why(
                        o1["name"],
                        pt if isinstance(pt, (int, float)) else None,
                        0.0,
                        sharp["key"],
                        odds_str,
                        sharp["key"],
                        odds_str,
                        total_pts,
                        away,
                        home,
                        away_impact,
                        away_hi,
                        home_impact,
                        home_hi,
                        fatigue,
                        has_espn_data,
                    ),
                }
                best_edge_play = fallback_play
                best_dog_play = fallback_play

            board.append(
                {
                    "league": label,
                    "matchup": f"{away} @ {home}",
                    "total": total_pts,
                    "best_angle": best_edge_play,
                    "dog_angle": best_dog_play,
                    "away_impact": away_impact,
                    "away_hi": away_hi,
                    "home_impact": home_impact,
                    "home_hi": home_hi,
                    "b2b_teams": list(dict.fromkeys(fatigue)),
                }
            )

    return board, warnings


def generate_ai_breakdown(board_data: list[dict], view_mode: str, api_key: str) -> str:
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            "You are Porto-palpites, a sharp sports handicapping partner. "
                            "No dollar amounts, units, or bet sizing. Focus on star injuries, "
                            "B2B fatigue, and line value.\n"
                            f"Mode: {view_mode}\nData: {board_data[:12]}"
                        )
                    }
                ]
            }
        ],
        "generationConfig": {"temperature": 0.1},
    }
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={api_key}"
    )
    resp = requests.post(url, json=payload, timeout=25)
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    return "".join(p.get("text", "") for p in parts)


top_a, top_b, top_c = st.columns([2.2, 1.4, 0.8])
with top_a:
    chosen_leagues = st.multiselect(
        "Leagues",
        options=list(SPORTS.keys()),
        default=["NBA", "NFL", "NCAAB"],
    )
    skip_gemini = st.checkbox("Skip Gemini (Local Math Only)", value=True)
with top_b:
    angle_mode = st.radio(
        "Board Angle",
        ["Contrarian / Dogs + Stars", "Market Edge (Chalk + Value)"],
    )
    view_mode = st.radio("AI Depth", ["Top 5 Deep Dive", "All Games (Full Breakdown)"])
with top_c:
    st.write("")
    if st.button("Clear Cache"):
        st.cache_data.clear()
        st.session_state.pop("last_scan", None)
        st.rerun()

if st.button("Run Porto-palpites Scan", type="primary"):
    if not chosen_leagues:
        st.warning("Select at least one league.")
    else:
        with st.spinner("Scanning sharp lines, star injuries, and B2B spots..."):
            slate, warnings = scan_selected_leagues(tuple(chosen_leagues), ODDS_API_KEY)
        for w in warnings:
            st.warning(w)

        report = ""
        ai_error = ""
        if slate and not skip_gemini and GEMINI_API_KEY:
            try:
                report = generate_ai_breakdown(slate, view_mode, GEMINI_API_KEY)
            except Exception as exc:
                ai_error = str(exc)

        st.session_state["last_scan"] = {
            "slate": slate,
            "report": report,
            "ai_error": ai_error,
            "skipped_ai": skip_gemini,
            "ran_at": datetime.now().strftime("%I:%M %p"),
        }

scan = st.session_state.get("last_scan")
if scan:
    use_dogs = angle_mode.startswith("Contrarian")
    ranked_slate = sorted(
        scan["slate"],
        key=lambda g: (
            g["dog_angle"]["contrarian_score"]
            if use_dogs
            else g["best_angle"]["market_edge_pct"]
        ),
        reverse=True,
    )

    st.caption(f"Last scan: {scan['ran_at']} • {len(ranked_slate)} games loaded")

    upset = pick_daily_upset(ranked_slate)
    if upset:
        st.subheader("Daily Upset Watch")
        with st.container(border=True):
            u1, u2 = st.columns([2.6, 1])
            with u1:
                st.markdown(f"**{upset['league']} — {upset['pick']}**")
                st.caption(f"{upset['matchup']}  |  {upset['book']}")
                st.write(f"Why: {upset['why']}")
            with u2:
                st.metric("Upset Score", f"{upset['score']:+.2f}")

    st.subheader("Top 5 Board")
    for idx, game in enumerate(ranked_slate[:5]):
        angle = game["dog_angle"] if use_dogs else game["best_angle"]
        tag = " • Low Value" if angle["market_edge_pct"] < -2.5 else ""
        with st.container(border=True):
            c1, c2 = st.columns([2.5, 1])
            with c1:
                st.markdown(f"**#{idx + 1} • {game['league']} — {angle['pick']}**{tag}")
                st.caption(
                    f"{game['matchup']}  |  {angle['book']} {angle['book_odds']} "
                    f"(vs {angle['sharp_book']} {angle['sharp_odds']})"
                )
                st.write(f"Why: {angle['why']}")
            with c2:
                st.metric("Edge", f"{angle['market_edge_pct']:+.2f}%")

    display_style = st.radio(
        "Slate View",
        ["Mobile Cards (No Scroll)", "Table (Desktop)"],
        horizontal=True,
    )

    st.subheader("All Games on the Slate")
    if display_style.startswith("Mobile"):
        for g in ranked_slate:
            angle = g["dog_angle"] if use_dogs else g["best_angle"]
            b2b_txt = f" • B2B: {', '.join(g['b2b_teams'])}" if g["b2b_teams"] else ""
            star_txt = ""
            if g["away_hi"] or g["home_hi"]:
                star_txt = f" • Stars: {' / '.join(g['away_hi'] + g['home_hi'])}"
            with st.container(border=True):
                st.markdown(f"**{g['league']}: {angle['pick']}** ({angle['market_edge_pct']:+.2f}%)")
                st.caption(f"{g['matchup']} • O/U {g['total']}{b2b_txt}{star_txt}")
                st.write(angle["why"])
    else:
        rows_html = []
        for g in ranked_slate:
            angle = g["dog_angle"] if use_dogs else g["best_angle"]
            b2b_cell = ", ".join(g["b2b_teams"]) if g["b2b_teams"] else "-"
            star_cell = " / ".join(g["away_hi"] + g["home_hi"]) or "-"
            rows_html.append(
                "<tr>"
                f"<td>{html.escape(str(g['league']))}</td>"
                f"<td>{html.escape(str(g['matchup']))}</td>"
                f"<td>{html.escape(str(angle['pick']))}</td>"
                f"<td>{html.escape(str(angle['book']))} {html.escape(str(angle['book_odds']))}</td>"
                f"<td>{angle['market_edge_pct']:+.2f}%</td>"
                f"<td>{html.escape(star_cell)}</td>"
                f"<td>{html.escape(b2b_cell)}</td>"
                f"<td>{html.escape(str(angle['why']))}</td>"
                "</tr>"
            )
        html_table = (
            "<div style='overflow-x:auto;-webkit-overflow-scrolling:touch;'>"
            "<table style='width:100%;border-collapse:collapse;font-size:0.9rem;'>"
            "<thead><tr>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>League</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Matchup</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Lean</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Book</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Edge</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Stars</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>B2B</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Why</th>"
            "</tr></thead><tbody>"
            + "".join(rows_html)
            + "</tbody></table></div>"
        )
        st.markdown(html_table, unsafe_allow_html=True)

    st.subheader("Partner Breakdown")
    if scan.get("skipped_ai"):
        st.info("Local Math Only (Gemini skipped). Star-weighted Upset Watch and cards are live.")
    elif scan.get("ai_error"):
        st.warning("Gemini AI offline (401 auth on `AQ.` key) — using local star & line math.")
    elif scan.get("report"):
        st.markdown(scan["report"])

    with st.expander("Raw JSON Payload"):
        st.json(ranked_slate)
