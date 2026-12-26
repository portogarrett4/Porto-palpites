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
        opp_b2b = [t for t in b2b_teams if t.lower() not in pick_lower]
        if opp_b2b:
            reasons.append("opponent on B2B")
        elif any(t.lower() in pick_lower for t in b2b_teams):
            reasons.append("pick is on B2B")

    return " • ".join(reasons[:3])


def pick_daily_upset(slate: list[dict], max_spread: float = 12.5) -> dict | None:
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

            opp_b2b = 1.0 if opp in b2b else 0.0
            own_b2b = 1.0 if team in b2b else 0.0
            score = (
                cand["market_edge_pct"] * 1.4
                + (opp_out * 1.35)
                - (own_out * 1.0)
                + (opp_b2b * 1.15)
                - (own_b2b * 1.15)
            )

            reasons: list[str] = []
            if opp_out:
                reasons.append(f"{opp} has {opp_out} Out/Doubtful")
            if opp_b2b:
                reasons.append(f"{opp} on B2B")
            if cand["market_edge_pct"] > 0:
                reasons.append(f"{cand['book']} edge {cand['market_edge_pct']:+.2f}%")
            if own_out:
                reasons.append(f"watch {team} injuries ({own_out})")
            if not reasons:
                reasons.append(f"live +{pt:g} dog vs {cand['sharp_book']}")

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

            away_inj = injuries.get(away, [])
            home_inj = injuries.get(home, [])
            fatigue = [t for t in (away, home) if t in b2b_teams]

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
                    opp_b2b = any(t.lower() not in out["name"].lower() for t in fatigue)
                    contrarian_score = edge_pct + (1.1 if is_dog else 0.0) + (0.6 if opp_b2b else 0.0)

                    candidates.append(
                        {
                            "pick": f"{out['name']} {pt if pt is not None else ''}".strip(),
                            "team": out["name"],
                            "point": pt,
                            "is_dog": is_dog,
                            "book": pk,
                            "book_odds": format_odds(out["price"]),
                            "sharp_book": sharp["key"],
                            "sharp_odds": format_odds(s_odds),
                            "true_win_prob": f"{round(true_p * 100, 1)}%",
                            "market_edge_pct": edge_pct,
                            "contrarian_score": round(contrarian_score, 2),
                            "why": build_local_why(
                                out["name"],
                                pt if isinstance(pt, (int, float)) else None,
                                edge_pct,
                                pk,
                                sharp["key"],
                                away,
                                home,
                                away_inj,
                                home_inj,
                                fatigue,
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
                fallback_play = {
                    "pick": f"{o1['name']} {pt if pt is not None else ''}".strip(),
                    "team": o1["name"],
                    "point": pt,
                    "is_dog": isinstance(pt, (int, float)) and pt > 0,
                    "book": sharp["key"],
                    "book_odds": format_odds(o1["price"]),
                    "sharp_book": sharp["key"],
                    "sharp_odds": format_odds(o1["price"]),
                    "true_win_prob": f"{round(p1 * 100, 1)}%",
                    "market_edge_pct": 0.0,
                    "contrarian_score": 0.0,
                    "why": build_local_why(
                        o1["name"],
                        pt if isinstance(pt, (int, float)) else None,
                        0.0,
                        sharp["key"],
                        sharp["key"],
                        away,
                        home,
                        away_inj,
                        home_inj,
                        fatigue,
                    ),
                }
                best_edge_play = fallback_play
                best_dog_play = fallback_play

            total_pts = (
                s_total["outcomes"][0].get("point")
                if s_total and s_total.get("outcomes")
                else "N/A"
            )

            board.append(
                {
                    "league": label,
                    "matchup": f"{away} @ {home}",
                    "start_utc": g.get("commence_time", ""),
                    "total": total_pts,
                    "best_angle": best_edge_play,
                    "dog_angle": best_dog_play,
                    "away_injuries": away_inj,
                    "home_injuries": home_inj,
                    "b2b_teams": fatigue,
                }
            )

    return board, warnings


def generate_ai_breakdown(board_data: list[dict], view_mode: str, api_key: str) -> str:
    client = genai.Client(api_key=api_key)

    if view_mode == "All Games (Full Breakdown)":
        scope = (
            "Write a deep dive for the TOP 5 PLAYS first, plus one Daily Upset Watch call, "
            "then write a concise 2-sentence breakdown for EVERY SINGLE REMAINING GAME."
        )
    else:
        scope = (
            "Write a deep dive for the TOP 5 PLAYS and one Daily Upset Watch call only. "
            "Do not repeat the full slate table."
        )

    prompt = (
        "You are Porto-palpites, a sharp sports handicapping partner.\n"
        "STRICT RULES:\n"
        "- Never mention money, dollars, bankrolls, units, or bet sizing.\n"
        "- Weigh (1) market edge vs. sharp no-vig line, (2) Out/Doubtful star injuries, "
        "and (3) Back-to-Back (B2B) fatigue.\n"
        f"- {scope}\n\n"
        f"SLATE DATA:\n{board_data}"
    )

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.1),
    )
    return response.text or "No breakdown returned."


top_a, top_b, top_c = st.columns([2.2, 1.4, 0.8])
with top_a:
    chosen_leagues = st.multiselect(
        "Leagues",
        options=list(SPORTS.keys()),
        default=["NBA", "NFL", "NCAAB"],
    )
with top_b:
    angle_mode = st.radio(
        "Board Angle",
        ["Contrarian / Dogs + Fatigue", "Market Edge (Chalk + Value)"],
    )
    view_mode = st.radio(
        "AI Depth",
        ["Top 5 Deep Dive", "All Games (Full Breakdown)"],
    )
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
        with st.spinner("Scanning sharp lines, injuries, and B2B spots..."):
            slate, warnings = scan_selected_leagues(tuple(chosen_leagues), ODDS_API_KEY)
        for w in warnings:
            st.warning(w)

        if not slate:
            st.info("No active spreads returned for the selected leagues right now.")
        else:
            report = ""
            ai_error = ""
            if GEMINI_API_KEY:
                try:
                    with st.spinner("Generating partner breakdown..."):
                        report = generate_ai_breakdown(slate, view_mode, GEMINI_API_KEY)
                except Exception as exc:
                    ai_error = str(exc)

            st.session_state["last_scan"] = {
                "slate": slate,
                "report": report,
                "ai_error": ai_error,
                "mode": view_mode,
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
        with st.container(border=True):
            c1, c2 = st.columns([2.5, 1])
            with c1:
                st.markdown(f"**#{idx + 1} • {game['league']} — {angle['pick']}**")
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
            inj_list = (g["away_injuries"] + g["home_injuries"])[:2]
            inj_txt = f" • Inj: {', '.join(inj_list)}" if inj_list else ""
            with st.container(border=True):
                st.markdown(f"**{g['league']}: {angle['pick']}** ({angle['market_edge_pct']:+.2f}%)")
                st.caption(
                    f"{g['matchup']} • Total {g['total']} • "
                    f"{angle['book']} {angle['book_odds']}{b2b_txt}{inj_txt}"
                )
                st.write(angle["why"])
    else:
        rows_html = []
        for g in ranked_slate:
            angle = g["dog_angle"] if use_dogs else g["best_angle"]
            b2b_cell = ", ".join(g["b2b_teams"]) if g["b2b_teams"] else "-"
            rows_html.append(
                "<tr>"
                f"<td>{html.escape(str(g['league']))}</td>"
                f"<td>{html.escape(str(g['matchup']))}</td>"
                f"<td>{html.escape(str(angle['pick']))}</td>"
                f"<td>{html.escape(str(angle['book']))} {html.escape(str(angle['book_odds']))}</td>"
                f"<td>{angle['market_edge_pct']:+.2f}%</td>"
                f"<td>{html.escape(str(g['total']))}</td>"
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
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Total</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>B2B</th>"
            "<th style='text-align:left;padding:8px;border-bottom:1px solid #444;'>Why</th>"
            "</tr></thead><tbody>"
            + "".join(rows_html)
            + "</tbody></table></div>"
        )
        st.markdown(html_table, unsafe_allow_html=True)

    st.subheader("Partner Breakdown")
    if scan.get("ai_error"):
        st.warning(
            "AI breakdown skipped due to Gemini `AQ.` auth rejection (`401 ACCESS_TOKEN_TYPE_UNSUPPORTED`). "
            "Daily Upset Watch, Top 5 cards, Why notes, and Contrarian/Dog mode are running locally."
        )
    elif scan.get("report"):
        st.markdown(scan["report"])

    with st.expander("Raw JSON Payload"):
        st.json(ranked_slate)
