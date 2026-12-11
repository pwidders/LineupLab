import streamlit as st
from pathlib import Path
import sys
import hashlib
import pandas as pd
from io import BytesIO

ROOT_DIR = Path(__file__).resolve().parents[1]

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


from nfl.data_loader import (
    load_dk_salaries,
    merge_with_baselines,
    merge_with_dst_baselines,
)

from nfl.salary_store import (
    load_latest_salary_file,
    save_latest_salary_file,
    archive_salary_file,
)

from nfl.nflverse_loader import (
    get_recent_baselines,
    get_recent_dst_baselines,
)

from nfl.role_adjustments import apply_role_adjustments, select_qb_starters, add_workload_confidence

from nfl.projections import (
    add_ll_projections,
    add_optimizer_scores,
    add_strategy_projections,
)

from nfl.odds_loader import (
    load_nfl_odds,
    normalize_odds_teams,
    load_manual_test_odds,
)

from nfl.odds_store import (
    save_latest_odds,
    load_latest_odds,
    load_latest_odds_with_meta,
)

from nfl.game_environment import (
    build_game_environment,
    merge_odds_into_environment,
    add_game_script_score,
    build_dst_rb_pairings,
    merge_environment_into_players,
    build_qb_pass_catcher_stacks,
)

from nfl.optimizer import optimize_lineup, optimize_portfolio
from nfl.contest_review import render_nfl_contest_review
from nfl.performance_center import render_nfl_performance_center
from nfl.backtesting_lab import render_backtesting_lab
from nfl.forward_testing import render_forward_testing
from nfl.auth import (
    render_auth_gate,
    render_account_controls,
)

from nfl.final_lineup_store import (
    save_nfl_final_lineup,
    list_nfl_final_lineups,
)

from nfl.player_exclusion_store import (
    load_nfl_player_exclusions,
    save_nfl_player_exclusions,
)

def get_odds_window_from_players(players):
    """
    Derive the Odds API request window from the active DraftKings slate.
    Uses the dates embedded in the DK game_info column.
    """

    if players is None or players.empty or "game_info" not in players.columns:
        return None, None

    game_dates = (
        players["game_info"]
        .dropna()
        .astype(str)
        .str.extract(r"(\d{2}/\d{2}/\d{4})", expand=False)
    )

    game_dates = pd.to_datetime(
        game_dates,
        format="%m/%d/%Y",
        errors="coerce",
    ).dropna()

    if game_dates.empty:
        return None, None

    first_date = game_dates.min()
    last_date = game_dates.max()

    commence_time_from = first_date.strftime("%Y-%m-%dT00:00:00Z")

    # Include the full final slate date.
    commence_time_to = (
        last_date + pd.Timedelta(days=1)
    ).strftime("%Y-%m-%dT04:00:00Z")

    return commence_time_from, commence_time_to

st.set_page_config(
    page_title="LineupLab NFL",
    page_icon="🏈",
    layout="wide",
)

# -----------------------------
# LineupLab NFL visual theme
# -----------------------------
st.markdown(
    """
    <style>
    :root {
        --ll-bg: #07111f;
        --ll-panel: #0d1a2a;
        --ll-panel-2: #122235;
        --ll-border: #23384f;
        --ll-green: #76d400;
        --ll-green-2: #9be329;
        --ll-text: #f5f7fa;
        --ll-muted: #9eabb9;
    }

    .stApp {
        background:
            radial-gradient(circle at top right, rgba(118,212,0,0.06), transparent 28%),
            linear-gradient(180deg, #07111f 0%, #091522 100%);
        color: var(--ll-text);
    }

    [data-testid="stHeader"] {
        background: rgba(7,17,31,0.88);
        backdrop-filter: blur(8px);
    }

    [data-testid="stToolbar"] {
        right: 1rem;
    }

    .block-container {
        max-width: 1550px;
        padding-top: 1.4rem;
        padding-bottom: 3rem;
    }

    h1, h2, h3, h4 {
        color: var(--ll-text) !important;
        letter-spacing: -0.01em;
    }

    p, label, .stCaption {
        color: var(--ll-muted);
    }

    [data-testid="stMetric"] {
        background: linear-gradient(180deg, rgba(18,34,53,.96), rgba(13,26,42,.96));
        border: 1px solid var(--ll-border);
        border-radius: 12px;
        padding: 0.85rem 1rem;
        box-shadow: 0 8px 24px rgba(0,0,0,.15);
    }

    [data-testid="stMetricLabel"] {
        color: var(--ll-muted);
    }

    [data-testid="stMetricValue"] {
        color: var(--ll-text);
    }

    div[data-testid="stDataFrame"] {
        border: 1px solid var(--ll-border);
        border-radius: 12px;
        overflow: hidden;
        background: var(--ll-panel);
    }

    .stSelectbox > div > div,
    .stNumberInput > div > div,
    .stMultiSelect > div > div,
    .stFileUploader section {
        background: var(--ll-panel-2);
        border-color: var(--ll-border);
        border-radius: 9px;
    }

    .stButton > button {
        border-radius: 8px;
        border: 1px solid #75d300;
        background: linear-gradient(180deg, #5daf00, #3f8500);
        color: white;
        font-weight: 700;
        min-height: 2.7rem;
        box-shadow: 0 4px 14px rgba(118,212,0,.16);
    }

    .stButton > button:hover {
        border-color: #a3ef38;
        background: linear-gradient(180deg, #6bc400, #4d9800);
        color: white;
    }

    div[data-testid="stAlert"] {
        border-radius: 10px;
        border: 1px solid var(--ll-border);
    }

    hr {
        border-color: var(--ll-border) !important;
    }

    .ll-hero {
        padding: 0.4rem 0 0.9rem 0;
        border-bottom: 1px solid var(--ll-border);
        margin-bottom: 1.6rem;
    }

    .ll-kicker {
        color: var(--ll-muted);
        font-size: 0.82rem;
        letter-spacing: 0.16em;
        text-transform: uppercase;
        margin-top: -0.2rem;
    }

    .ll-section-rule {
        height: 3px;
        width: 56px;
        background: linear-gradient(90deg, var(--ll-green), transparent);
        margin: -0.25rem 0 0.9rem 0;
        border-radius: 999px;
    }

    .ll-ready {
        border: 1px solid rgba(118,212,0,.35);
        background: rgba(118,212,0,.07);
        border-radius: 10px;
        padding: .75rem 1rem;
        color: #dfffb3;
        margin-top: .75rem;
    }
        /* =========================================================
    LINEUPLAB NFL — INPUT / DROPDOWN READABILITY
    ========================================================= */

    /* Selectbox / dropdown selected value */
    div[data-baseweb="select"] > div {
        background-color: #12263a !important;
        border-color: #29445f !important;
        color: #f5f7fa !important;
    }

    div[data-baseweb="select"] span {
        color: #f5f7fa !important;
        -webkit-text-fill-color: #f5f7fa !important;
    }

    /* Dropdown arrow */
    div[data-baseweb="select"] svg {
        fill: #76d600 !important;
        color: #76d600 !important;
    }

    /* Number inputs */
    div[data-testid="stNumberInput"] input {
        background-color: #12263a !important;
        color: #f5f7fa !important;
        -webkit-text-fill-color: #f5f7fa !important;
        opacity: 1 !important;
    }

    /* +/- controls */
    div[data-testid="stNumberInput"] button {
        background-color: #12263a !important;
        color: #76d600 !important;
    }

    div[data-testid="stNumberInput"] button svg {
        fill: #76d600 !important;
    }

    /* Multiselect text */
    div[data-baseweb="select"] input {
        color: #f5f7fa !important;
        -webkit-text-fill-color: #f5f7fa !important;
    }

    /* Placeholder text */
    div[data-baseweb="select"] input::placeholder {
        color: #aebdca !important;
        opacity: 1 !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

logo_path = ROOT_DIR / "assets" / "lineuplab_nfl_logo.png"

st.markdown('<div class="ll-hero">', unsafe_allow_html=True)
if logo_path.exists():
    st.image(str(logo_path), width=500)
else:
    st.markdown("## 🏈 LineupLab NFL")
st.markdown(
    '<div class="ll-kicker">NFL DFS Projection & Portfolio Lab</div></div>',
    unsafe_allow_html=True,
)


# -----------------------------
# Account Gate
# -----------------------------

if not render_auth_gate():
    st.stop()

render_account_controls()


# -----------------------------
# Workflow Navigation
# -----------------------------

tab_slate, tab_projections, tab_build, tab_results, tab_performance, tab_backtesting = st.tabs(
    [
        "🏈 Slate",
        "🎯 Projections",
        "🧪 Build Lineups",
        "🏁 Results",
        "📊 Performance",
        "🔬 Backtesting",
    ]
)

with tab_slate:
    st.subheader("DraftKings Player Pool")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)

    uploaded_file = st.file_uploader(
        "Upload DraftKings NFL salary CSV",
        type=["csv"],
    )

    # Save every manually uploaded DK salary file to Supabase so the same
    # slate is available from another device/session.
    if uploaded_file is not None:
        file_bytes = uploaded_file.getvalue()
        st.session_state["active_nfl_salary_bytes"] = file_bytes
        st.session_state["active_nfl_salary_name"] = uploaded_file.name

        try:
            save_latest_salary_file(
                file_bytes=file_bytes,
                filename=uploaded_file.name,
            )
            st.caption("☁️ DraftKings salary sheet saved for cross-device use.")
        except Exception as exc:
            st.warning(f"Could not save salary sheet to cloud: {exc}")

    
    # Historical salary archive
    if uploaded_file is not None:
        with st.expander("📦 Historical Salary Archive"):
            archive_cols = st.columns(3)

            with archive_cols[0]:
                archive_season = st.number_input(
                    "NFL Season",
                    min_value=2020,
                    max_value=2100,
                    value=2026,
                    step=1,
                    key="archive_salary_season",
                )

            with archive_cols[1]:
                archive_week = st.number_input(
                    "NFL Week",
                    min_value=1,
                    max_value=18,
                    value=13,
                    step=1,
                    key="archive_salary_week",
                )

            with archive_cols[2]:
                archive_slate = st.selectbox(
                    "Slate Type",
                    [
                        "Main",
                        "Afternoon",
                        "Early",
                        "Thursday",
                        "Sunday Night",
                        "Monday Night",
                        "Other",
                    ],
                    key="archive_salary_slate",
                )

            if st.button(
                "Archive Salary Sheet",
                key="archive_nfl_salary_button",
            ):
                try:
                    archive_path = archive_salary_file(
                        file_bytes=uploaded_file.getvalue(),
                        season=archive_season,
                        week=archive_week,
                        slate_type=archive_slate,
                    )

                    st.success("Salary sheet archived successfully.")
                    st.code(archive_path)

                except Exception as exc:
                    st.error(f"Archive failed: {exc}")


    # If this browser/session has no upload, restore the latest cloud-saved file.
    if uploaded_file is None and "active_nfl_salary_bytes" not in st.session_state:
        try:
            saved_bytes, saved_name = load_latest_salary_file()
            st.session_state["active_nfl_salary_bytes"] = saved_bytes
            st.session_state["active_nfl_salary_name"] = saved_name
        except Exception:
            pass

    # Convert the persisted bytes back into a file-like object expected by
    # the existing DraftKings loader.
    if uploaded_file is None and "active_nfl_salary_bytes" in st.session_state:
        uploaded_file = BytesIO(st.session_state["active_nfl_salary_bytes"])
        uploaded_file.name = st.session_state.get(
            "active_nfl_salary_name",
            "latest_nfl_dk_salaries.csv",
        )
        st.info(
            f"📲 Loaded saved DraftKings salary sheet: "
            f"{uploaded_file.name}"
        )

    if uploaded_file is None:
        st.info("Upload a DraftKings NFL salary CSV to begin.")
        st.stop()

    try:
        players = load_dk_salaries(uploaded_file)

        # Remove unavailable players before any projections, rankings,
        # stacks, or optimizer logic are built.
        if "status" in players.columns:
            normalized_status = (
                players["status"]
                .fillna("")
                .astype(str)
                .str.strip()
                .str.upper()
            )

            unavailable_statuses = {"OUT", "O", "IR", "D"}
            unavailable_mask = normalized_status.isin(unavailable_statuses)
            unavailable_count = int(unavailable_mask.sum())

            players = players.loc[~unavailable_mask].copy()

            if unavailable_count:
                st.caption(
                    f"🚫 Removed {unavailable_count} unavailable player(s) "
                    f"(OUT / IR / Doubtful) from the active slate."
                )

        with st.spinner("Loading recent NFL player baselines..."):
            baselines = get_recent_baselines([2025, 2026])

        players = merge_with_baselines(players, baselines)

        # Week 1 / early-season 2026 role-transition layer
        st.subheader("QB Starter Review")
        st.caption("Automatic selections are estimates from salary and recent workload, not live depth charts. Review before building. Uncertain teams are excluded until approved.")
        auto_starters = select_qb_starters(players)
        qb_overrides = {}
        slate_key = hashlib.sha256(uploaded_file.getvalue()).hexdigest()[:16]
        with st.expander("Review / override team starters", expanded=True):
            for team, group in players[players["position"].eq("QB")].groupby("team"):
                group = group.sort_values("salary", ascending=False)
                labels = {str(r.dk_id): f"{r.player} (${r.salary:,.0f})" for r in group.itertuples()}
                auto_id = auto_starters.get(team)
                auto_label = labels.get(auto_id, "No approved QB — review needed")
                choice = st.selectbox(
                    team, ["__auto__", "__none__"] + list(labels),
                    format_func=lambda v, labels=labels, auto_label=auto_label: (
                        f"Auto: {auto_label}" if v == "__auto__" else
                        "Exclude all QBs" if v == "__none__" else labels[v]),
                    key=f"qb_review_{slate_key}_{team}",
                )
                if choice != "__auto__":
                    qb_overrides[team] = None if choice == "__none__" else choice
        players = apply_role_adjustments(players, qb_overrides)
        players = add_workload_confidence(players)
        with st.expander("Skill-position workload review / Cash approvals"):
            st.caption("Small or stale samples are restricted in Cash. Approval requires independent role verification and does not remove projection penalties.")
            review = players.loc[players["manual_role_review"]].copy()
            labels = {str(r.dk_id): f"{r.player} ({r.team}, {r.position}, ${r.salary:,.0f})" for r in review.itertuples()}
            approved = st.multiselect("Approve verified roles for Cash", list(labels), format_func=lambda v: labels[v], key=f"skill_review_{slate_key}")
            st.dataframe(review[["player", "team", "position", "current_season_games", "baseline_games", "workload_confidence", "sample_size_risk"]], hide_index=True, use_container_width=True)
        players = add_workload_confidence(players, approved)
        qb_review = players[players["position"].eq("QB") & players["optimizer_eligible"].eq(True)]
        st.dataframe(qb_review[["team", "player", "salary", "role_source"]], hide_index=True, use_container_width=True)
        unresolved = sorted(set(auto_starters) - set(qb_review["team"]))
        if unresolved:
            st.warning("No approved QB: " + ", ".join(unresolved))
        with st.spinner("Loading recent NFL defense baselines..."):
            dst_baselines = get_recent_dst_baselines([2025])

        players = merge_with_dst_baselines(
            players,
            dst_baselines,
        )
        # Projection is calculated after Vegas/game environment is merged.

    except Exception as e:
        st.error(f"Could not load DraftKings salaries: {e}")
        st.stop()

    st.success(f"Loaded {len(players)} NFL players.")

    # -----------------------------
    # Slate summary
    # -----------------------------

    col1, col2, col3, col4, col5 = st.columns(5)

    col1.metric("QB", len(players[players["position"] == "QB"]))
    col2.metric("RB", len(players[players["position"] == "RB"]))
    col3.metric("WR", len(players[players["position"] == "WR"]))
    col4.metric("TE", len(players[players["position"] == "TE"]))
    col5.metric("DST", len(players[players["position"] == "DST"]))

    st.divider()

    game_environment = build_game_environment(players)

    odds = None
    odds_source = None
    odds_refreshed_at = None

    st.subheader("Vegas Odds")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)

    st.caption(
        "LineupLab uses the most recently saved Vegas snapshot by default. "
        "The Odds API is called only when you click Refresh Vegas Odds."
    )

    refresh_odds = st.button(
        "🔄 Refresh Vegas Odds",
        key="refresh_nfl_vegas_odds",
        help=(
            "Makes one live Odds API request for the configured NFL slate, "
            "then saves that snapshot for reuse across reruns and devices."
        ),
    )

    if refresh_odds:
        with st.spinner("Refreshing NFL Vegas lines..."):
            try:
                commence_time_from, commence_time_to = get_odds_window_from_players(
                    players
                )

                if not commence_time_from or not commence_time_to:
                    raise ValueError(
                        "Could not determine the NFL slate date range from the DraftKings salary file."
                    )

                fresh_odds = load_nfl_odds(
                    st.secrets["ODDS_API_KEY"],
                    commence_time_from,
                    commence_time_to,
                )

                fresh_odds = normalize_odds_teams(fresh_odds)

                if fresh_odds is None or fresh_odds.empty:
                    st.warning(
                        "The Odds API returned no games. "
                        "Keeping the previously saved snapshot."
                    )
                else:
                    save_latest_odds(fresh_odds)
                    odds = fresh_odds
                    odds_source = "fresh"

                    try:
                        _, odds_refreshed_at = load_latest_odds_with_meta()
                    except Exception:
                        odds_refreshed_at = None

                    st.success(
                        "🟢 Vegas odds refreshed and saved. "
                        "No additional API calls will occur until you "
                        "press Refresh Vegas Odds again."
                    )

            except Exception as exc:
                st.error(
                    "Could not refresh Vegas odds. "
                    f"The saved snapshot will be used instead. ({exc})"
                )

    # Normal Streamlit reruns only read the saved snapshot.
    if odds is None or odds.empty:
        try:
            odds, odds_refreshed_at = load_latest_odds_with_meta()

            if odds is not None and not odds.empty:
                odds_source = "saved"

        except Exception:
            odds = None

    # Development fallback only when no saved snapshot exists.
    if odds is None or odds.empty:
        odds = load_manual_test_odds()

        if odds is not None and not odds.empty:
            odds_source = "manual"
        else:
            odds = None
            odds_source = None

    if odds_source in {"fresh", "saved"}:
        if odds_refreshed_at:
            try:
                refreshed_dt = pd.to_datetime(
                    odds_refreshed_at,
                    utc=True,
                ).tz_convert("America/Los_Angeles")

                refreshed_label = refreshed_dt.strftime(
                    "%b %d, %Y • %I:%M %p PT"
                )
            except Exception:
                refreshed_label = str(odds_refreshed_at)

            st.info(
                f"🟡 Using saved Vegas snapshot • Last refreshed: "
                f"**{refreshed_label}**"
            )
        else:
            st.info(
                "🟡 Using saved Vegas snapshot. "
                "Refresh timestamp is unavailable for this legacy snapshot."
            )

    elif odds_source == "manual":
        st.info(
            "🧪 No saved Vegas snapshot found — using manually entered "
            "Week 1 test lines."
        )

    else:
        st.warning(
            "🔴 No Vegas odds are currently available. "
            "LineupLab will continue without Vegas adjustments."
        )

    if odds is not None and not odds.empty:
        game_environment = merge_odds_into_environment(
            game_environment,
            odds,
        )

    game_environment = add_game_script_score(
        game_environment
    )

    players = merge_environment_into_players(
        players,
        game_environment,
    )

    players = add_ll_projections(players)
    players = add_optimizer_scores(players)
    players = add_strategy_projections(players)

    st.subheader("Game Environment")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)

    st.dataframe(
        game_environment,
        use_container_width=True,
        hide_index=True,
    )

    st.subheader("DST / RB Pairings")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)

    pairings = build_dst_rb_pairings(
        players,
        game_environment,
    )

    pairing_display = pairings[
        [
            "player_dst",
            "player_rb",
            "team",
            "spread_dst",
            "team_implied_total_dst",
            "opponent_implied_total_dst",
            "ll_projection_dst",
            "ll_projection_rb",
            "game_script_score_dst",
            "pair_score",
        ]
    ].head(20)

    st.dataframe(
        pairing_display,
        use_container_width=True,
        hide_index=True,
    )

    st.subheader("QB / Pass Catcher Stacks")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)

    stacks = build_qb_pass_catcher_stacks(players)

    stack_display = stacks[
        [
            "player_qb",
            "player_pc",
            "position_pc",
            "team",
            "game_total_qb",
            "team_implied_total_qb",
            "spread_qb",
            "ll_projection_qb",
            "ll_projection_pc",
            "game_script_score_qb",
            "stack_score",
        ]
    ].head(25)

    st.dataframe(
        stack_display,
        use_container_width=True,
        hide_index=True,
    )

    # --------------------------
    # Filters
    # --------------------------

    # -----------------------------
    # Optimizer Rankings
    # -----------------------------


with tab_projections:
    st.subheader("Optimizer Rankings")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)

    ranking_position = st.selectbox(
        "Ranking Position",
        ["QB", "RB", "WR", "TE", "DST"],
        index=1,
        help=(
            "Choose which position to rank using LineupLab's projection, value, "
            "floor, ceiling, Cash score, and GPP score."
        ),
    )

    ranking_cols = [
        "player",
        "position",
        "team",
        "opponent",
        "salary",
        "ll_projection",
        "ll_floor",
        "ll_ceiling",
        "ll_value",
        "cash_score",
        "gpp_score",
    ]

    ranking_display = (
        players[
            (players["position"] == ranking_position) & players["optimizer_eligible"].eq(True)
        ][ranking_cols]
        .sort_values(
            "cash_score",
            ascending=False,
        )
        .head(20)
    )

    st.dataframe(
        ranking_display,
        use_container_width=True,
        hide_index=True,
        column_config={
            "player": "Player",
            "position": "Pos",
            "team": "Team",
            "opponent": "Opp",

            "salary": st.column_config.NumberColumn(
                "Salary",
                format="$%d",
            ),

            "ll_projection": st.column_config.NumberColumn(
                "LL Proj",
                format="%.1f",
            ),

            "ll_floor": st.column_config.NumberColumn(
                "Floor",
                format="%.1f",
            ),

            "ll_ceiling": st.column_config.NumberColumn(
                "Ceiling",
                format="%.1f",
            ),

            "ll_value": st.column_config.NumberColumn(
                "Value",
                format="%.2f",
            ),

            "cash_score": st.column_config.NumberColumn(
                "Cash",
                format="%.1f",
            ),

            "gpp_score": st.column_config.NumberColumn(
                "GPP",
                format="%.1f",
            ),
        },
    )

    # -------------------------
    # Lineup Optimizer
    # -------------------------

    st.subheader("Player Pool")

    position_filter = st.multiselect(
        "Position",
        ["QB", "RB", "WR", "TE", "DST"],
        default=["QB", "RB", "WR", "TE", "DST"],
        help="Filter the player-pool table by position. This does not exclude players from the optimizer.",
    )

    filtered = players[
        players["position"].isin(position_filter)
    ].copy()

    st.dataframe(
        filtered,
        use_container_width=True,
        hide_index=True,
        column_config={
            "dk_id": None,
            "player": "Player",
            "position": "Pos",
            "team": "Team",
            "opponent": "Opp",
            "home_away": "H/A",
            "salary": st.column_config.NumberColumn(
                "Salary",
                format="$%d",
            ),
            "dk_avg_points": st.column_config.NumberColumn(
                "DK Avg",
                format="%.1f",
            ),
            "status": "Status",
            "game_info": "Game",
            "avg_carries": st.column_config.NumberColumn(
                "Carries/G",
                format="%.1f",
            ),
            "avg_targets": st.column_config.NumberColumn(
                "Targets/G",
                format="%.1f",
            ),
            "avg_fantasy_points_ppr": st.column_config.NumberColumn(
                "2025 PPR/G",
                format="%.1f",
            ),
            "ll_projection": st.column_config.NumberColumn(
                "LL Proj",
                format="%.1f",
            ),
            "ll_floor": st.column_config.NumberColumn(
                "Floor",
                format="%.1f",
            ),
            "ll_ceiling": st.column_config.NumberColumn(
                "Ceiling",
                format="%.1f",
            ),
            "ll_value": st.column_config.NumberColumn(
                "Value",
                format="%.2f",
            ),
            "cash_score": st.column_config.NumberColumn(
                "Cash",
                format="%.1f",
            ),

            "gpp_score": st.column_config.NumberColumn(
                "GPP",
                format="%.1f",
            ),
        },
    )
with tab_build:
    st.subheader("Lineup Optimizer")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)

    st.markdown("#### Player Exclusions")
    # Persist exclusions by the active DK slate date.
    exclusion_slate_dates = (
        players["game_info"]
        .dropna()
        .astype(str)
        .str.extract(r"(\d{2}/\d{2}/\d{4})", expand=False)
    )

    exclusion_slate_dates = pd.to_datetime(
        exclusion_slate_dates,
        format="%m/%d/%Y",
        errors="coerce",
    ).dropna()

    exclusion_slate_date = (
        exclusion_slate_dates.min().date().isoformat()
        if not exclusion_slate_dates.empty
        else None
    )

    exclusion_slate_name = "Main"

    exclusion_options = (
        players[
            ["dk_id", "player", "position", "team"]
        ]
        .drop_duplicates(subset=["dk_id"])
        .sort_values(["position", "player"])
    )

    exclusion_labels = {
        f'{row["player"]} ({row["position"]}, {row["team"]})': str(row["dk_id"])
        for _, row in exclusion_options.iterrows()
    }

    exclusion_state_key = (
        f"{exclusion_slate_date}|{exclusion_slate_name}"
        if exclusion_slate_date
        else None
    )

    loaded_state_key = st.session_state.get(
        "nfl_exclusions_loaded_slate"
    )

    # Load saved exclusions once whenever the active slate changes.
    if (
        exclusion_state_key
        and loaded_state_key != exclusion_state_key
    ):
        try:
            saved_excluded_ids = set(
                load_nfl_player_exclusions(
                    slate_date=exclusion_slate_date,
                    slate_name=exclusion_slate_name,
                )
            )

            saved_labels = [
                label
                for label, player_id in exclusion_labels.items()
                if player_id in saved_excluded_ids
            ]

            st.session_state["nfl_excluded_players"] = saved_labels
            st.session_state["nfl_exclusions_loaded_slate"] = (
                exclusion_state_key
            )

        except Exception as exc:
            st.warning(
                f"Could not load saved player exclusions: {exc}"
            )

    excluded_player_labels = st.multiselect(
        "Exclude Players",
        options=list(exclusion_labels.keys()),
        key="nfl_excluded_players",
        help=(
            "Selected players will be removed from the optimizer player pool "
            "and cannot appear in single or portfolio lineups. "
            "Exclusions are saved for this slate."
        ),
    )

    excluded_player_ids = {
        exclusion_labels[label]
        for label in excluded_player_labels
    }

    # Save only when the exclusion set actually changes.
    if exclusion_slate_date:
        saved_signature_key = (
            f"nfl_exclusions_signature_{exclusion_state_key}"
        )
        current_signature = tuple(
            sorted(excluded_player_ids)
        )

        previous_signature = st.session_state.get(
            saved_signature_key
        )

        if previous_signature != current_signature:
            try:
                save_nfl_player_exclusions(
                    excluded_player_ids=excluded_player_ids,
                    slate_date=exclusion_slate_date,
                    slate_name=exclusion_slate_name,
                )

                st.session_state[saved_signature_key] = (
                    current_signature
                )

            except Exception as exc:
                st.warning(
                    f"Could not save player exclusions: {exc}"
                )

    optimizer_players = players[
        ~players["dk_id"].astype(str).isin(excluded_player_ids)
    ].copy()

    if excluded_player_labels:
        st.caption(
            f"🚫 {len(excluded_player_labels)} player(s) excluded from optimization."
        )
    strategy = st.selectbox(
        "Strategy",
        ["Cash", "Hybrid", "GPP"],
        help=(
            "Controls how LineupLab evaluates players. Cash emphasizes floor and "
            "consistency, Hybrid balances safety and upside, and GPP emphasizes "
            "ceiling and tournament potential."
        ),
    )

    strategy_help = {
        "Cash": "Prioritizes stability, floor, and high-probability scoring for double-ups and cash games.",
        "Hybrid": "Balances cash-game safety with GPP upside — ideal for a lineup being entered in both a double-up and GPP.",
        "GPP": "Prioritizes ceiling, correlation, and tournament upside over pure consistency.",
    }

    st.caption(strategy_help[strategy])
    st.caption(
        "FLEX preference: LineupLab slightly favors RB/WR over a second TE, "
        "but will still use TE at FLEX when the projection edge is strong enough."
    )

    min_salary = st.number_input(
        "Minimum Salary",
        min_value=0,
        max_value=50000,
        value=49000,
        step=100,
        help=(
            "Minimum total salary the optimizer must spend. Lowering this gives "
            "LineupLab more flexibility and may uncover stronger value combinations."
        ),
    )

    require_qb_stack = False
    qb_stack_size = 1
    min_stack_partner_gpp_score = 0.0
    require_dst_rb = False

    if strategy in ["Hybrid", "GPP"]:

        require_qb_stack = st.checkbox(
            "Require QB + WR/TE stack",
            value=True,
            help=(
                "Requires the quarterback to be paired with at least one same-team "
                "WR or TE to capture correlated scoring."
            ),
        )

        qb_stack_size = st.selectbox(
            "Portfolio QB Stack Size",
            options=[1, 2],
            index=0,
            format_func=lambda value: (
                "QB + 1 pass catcher"
                if value == 1
                else "QB + 2 pass catchers"
            ),
            help=(
                "Choose whether each quarterback must be paired with one or two "
                "same-team WR/TE pass catchers."
            ),
            disabled=not require_qb_stack,
        )

        min_stack_partner_gpp_score = st.number_input(
            "Minimum Stack Partner GPP Score",
            min_value=0.0,
            max_value=100.0,
            value=80.0,
            step=1.0,
            help=(
                "Same-team WR/TE players used to satisfy the QB stack must meet "
                "at least this GPP score. Set to 0 to disable."
            ),
            disabled=not require_qb_stack,
        )

        require_dst_rb = st.checkbox(
            "Pair DST with same-team RB",
            value=(strategy == "GPP"),
            help=(
                "Pairs a defense with a running back from the same team, targeting "
                "favorable game scripts where the team leads and runs more. "
                "Defaults on for GPP and off for Hybrid."
            ),
        )

    if st.button("Build Lineup", type="primary", use_container_width=False):

        with st.spinner(
            f"Building {strategy} lineup..."
        ):

            lineup = optimize_lineup(
                optimizer_players,
                strategy=strategy,
                min_salary=min_salary,
                require_qb_stack=require_qb_stack,
                qb_stack_size=int(qb_stack_size),
                require_dst_rb=require_dst_rb,
                min_stack_partner_gpp_score=float(min_stack_partner_gpp_score),
            )

        if lineup is None:

            st.error(
                "No valid lineup found. Try lowering the minimum salary "
                "or relaxing correlation rules."
            )

        else:

            st.session_state["nfl_single_lineup"] = lineup.copy()
            st.session_state["nfl_single_lineup_strategy"] = strategy
            st.session_state["nfl_single_lineup_notice"] = (
                f"{strategy} lineup built!"
            )

    # Render the most recently built single lineup from session state.
    # This keeps the exact lineup visible when date/slot fields trigger reruns.
    single_lineup = st.session_state.get("nfl_single_lineup")
    single_strategy = st.session_state.get(
        "nfl_single_lineup_strategy",
        strategy,
    )

    single_notice = st.session_state.pop(
        "nfl_single_lineup_notice",
        None,
    )
    if single_notice:
        st.success(single_notice)

    if isinstance(single_lineup, pd.DataFrame) and not single_lineup.empty:

        lineup_display = single_lineup[
            [
                "slot",
                "player",
                "position",
                "team",
                "opponent",
                "salary",
                "ll_projection",
                "cash_projection",
                "gpp_projection",
                "cash_score",
                "gpp_score",
            ]
        ].copy()

        st.dataframe(
            lineup_display,
            width="stretch",
            hide_index=True,
        )

        col1, col2, col3, col4 = st.columns(4)

        total_salary = float(
            single_lineup.attrs.get(
                "total_salary",
                pd.to_numeric(
                    single_lineup["salary"],
                    errors="coerce",
                ).fillna(0).sum(),
            )
        )

        total_projection = float(
            single_lineup.attrs.get(
                "total_projection",
                pd.to_numeric(
                    single_lineup["ll_projection"],
                    errors="coerce",
                ).fillna(0).sum(),
            )
        )

        optimizer_score = float(
            single_lineup.attrs.get(
                "optimizer_score",
                0,
            )
        )

        col1.metric(
            "Salary",
            f"${total_salary:,.0f}",
        )

        col2.metric(
            "Projected Points",
            f"{total_projection:.1f}",
        )

        col3.metric(
            "Salary Remaining",
            f"${50000 - total_salary:,.0f}",
        )

        col4.metric(
            "Strategy Projection",
            f"{optimizer_score:.1f}",
        )

        st.markdown("#### Save This Lineup as Final")
        save_col1, save_col2, save_col3 = st.columns(3)

        with save_col1:
            build_final_date = st.date_input(
                "Slate Date",
                key="build_final_date",
            )

        with save_col2:
            build_final_slate = st.selectbox(
                "Slate Name",
                options=[
                    "Main",
                    "Afternoon",
                    "Primetime",
                    "Showdown",
                    "Other",
                ],
                key="build_final_slate",
            )

        with save_col3:
            build_final_slot = st.selectbox(
                "Final Lineup Slot",
                [
                    "Lineup 1",
                    "Lineup 2",
                    "Lineup 3",
                    "Lineup 4",
                    "Lineup 5",
                    "Cash",
                    "Cash 1",
                    "Cash 2",
                    "Cash 3",
                    "Cash 4",
                    "Cash 5",
                    "GPP 1",
                    "GPP 2",
                    "GPP 3",
                    "GPP 4",
                    "GPP 5",
                ],
                key="build_final_slot",
            )

        if st.button(
            "💾 Save This Lineup as Final",
            type="primary",
            key="save_build_final_lineup",
        ):
            try:
                saved_record = save_nfl_final_lineup(
                    lineup=single_lineup,
                    slate_date=build_final_date.isoformat(),
                    slate_name=build_final_slate,
                    lineup_slot=build_final_slot,
                    strategy=single_strategy,
                )

                st.success(
                    f"🏁 Saved {build_final_slot} — "
                    f"{saved_record.get('lineup_id', '')}"
                )

            except Exception as exc:
                st.error(
                    f"Could not save NFL Final Lineup: {exc}"
                )


    # -------------------------
    # 5-Lineup Portfolio Builder
    # -------------------------

    st.subheader("5-Lineup Portfolio Builder")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)
    st.caption(
        "Build five related lineups while controlling overlap, exposure, and stacking."
    )

    portfolio_strategy = st.selectbox(
        "Portfolio Strategy",
        ["Cash", "Hybrid", "GPP"],
        index=1,
        key="portfolio_strategy",
        help=(
            "Controls how all five portfolio lineups are optimized. Cash emphasizes "
            "stability, Hybrid balances safety and upside, and GPP emphasizes ceiling "
            "and tournament potential."
        ),
    )

    portfolio_strategy_help = {
        "Cash": (
            "Five stability-first lineups designed around floor, consistency, "
            "and high-probability scoring."
        ),
        "Hybrid": (
            "Five balanced lineups designed to pull double duty in both double-ups "
            "and small-field GPPs."
        ),
        "GPP": (
            "Five tournament-focused lineups emphasizing ceiling, correlation, "
            "and differentiated upside."
        ),
    }

    st.caption(portfolio_strategy_help[portfolio_strategy])

    portfolio_col1, portfolio_col2, portfolio_col3 = st.columns(3)

    with portfolio_col1:
        portfolio_min_salary = st.number_input(
            "Portfolio Minimum Salary",
            min_value=0,
            max_value=50000,
            value=49000,
            step=100,
            key="portfolio_min_salary",
            help=(
                "Minimum total salary each portfolio lineup must spend. Lowering "
                "this gives the optimizer more flexibility and can create more diversity."
            ),
        )

    with portfolio_col2:
        portfolio_max_overlap = st.number_input(
            "Max Shared Players",
            min_value=0,
            max_value=8,
            value=6,
            step=1,
            key="portfolio_max_overlap",
            help=(
                "Maximum number of players any two portfolio lineups may share. "
                "Lower values create more diversity; higher values preserve more of "
                "your strongest core."
            ),
        )

    with portfolio_col3:
        portfolio_max_qb_exposure = st.number_input(
            "Max QB Exposure",
            min_value=1,
            max_value=5,
            value=3,
            step=1,
            key="portfolio_max_qb_exposure",
            help=(
                "Maximum number of the five portfolio lineups that may use the same "
                "quarterback. A value of 3 caps a QB at 60% portfolio exposure."
            ),
        )

    st.markdown("#### Automatic Exposure Control")

    use_auto_exposure_tiers = st.checkbox(
        "Use automatic player exposure caps",
        value=True,
        key="portfolio_auto_exposure",
        help=(
            "Automatically caps players at 60% exposure across a five-lineup "
            "portfolio. Use a manual exposure override if you deliberately want "
            "higher exposure to a player."
        ),
    )

    if use_auto_exposure_tiers:
        st.caption(
            "Balanced portfolio: players are automatically capped at 60% "
            "(3 of 5 lineups). Manual exposure overrides supersede this cap."
        )

    # Retained for compatibility with the current optimizer function signature.
    max_auto_core_players = 0

    st.markdown("#### Player Exposure Overrides")
    st.caption(
        "Optional: 100% = 5 lineups, 80% = 4, 60% = 3, "
        "40% = 2, 20% = 1, 0% = exclude."
    )

    exposure_candidates = (
        players[players["position"].isin(["QB", "RB", "WR", "TE", "DST"])]
        [["dk_id", "player", "position", "team"]]
        .drop_duplicates(subset=["dk_id"])
        .sort_values(["position", "player"])
    )
    exposure_options = {
        f'{r["player"]} ({r["position"]}, {r["team"]})': str(r["dk_id"])
        for _, r in exposure_candidates.iterrows()
    }
    selected_exposure_players = st.multiselect(
        "Players to cap",
        list(exposure_options.keys()),
        key="portfolio_exposure_players",
        help=(
            "Manually control exposure for specific players. After selecting a player, "
            "choose 100% = 5 lineups, 80% = 4, 60% = 3, "
            "40% = 2, 20% = 1, or 0% = exclude."
        ),
    )
    player_exposure_limits = {}
    for label in selected_exposure_players:
        pct = st.selectbox(
            label,
            [100, 80, 60, 40, 20, 0],
            index=2,
            format_func=lambda x: f"{x}%",
            key=f"exposure_{exposure_options[label]}"
        )

        player_exposure_limits[exposure_options[label]] = {
            100: 5,
            80: 4,
            60: 3,
            40: 2,
            20: 1,
            0: 0,
        }[pct]

    # Separate widget state per strategy prevents a GPP stacking choice from
    # silently carrying over when switching to Cash (and vice versa).
    portfolio_qb_stack = st.checkbox(
        "Require QB + WR/TE stack in every portfolio lineup",
        value=(portfolio_strategy != "Cash"),
        key=f"portfolio_qb_stack_{portfolio_strategy}",
        help=(
            "Requires every portfolio QB to be paired with at least one same-team "
            "WR or TE so the lineup captures correlated passing-game scoring."
        ),
    )

    portfolio_qb_stack_size = st.selectbox(
        "Portfolio QB Stack Size",
        options=[1, 2],
        index=0,
        format_func=lambda value: (
            "QB + 1 pass catcher"
            if value == 1
            else "QB + 2 pass catchers"
        ),
        key="portfolio_qb_stack_size",
        help="Minimum number of same-team WR/TE players required with each portfolio QB.",
        disabled=not portfolio_qb_stack,
    )

    portfolio_min_stack_partner_gpp_score = st.number_input(
        "Minimum Stack Partner GPP Score",
        min_value=0.0,
        max_value=100.0,
        value=80.0,
        step=1.0,
        key="portfolio_min_stack_partner_gpp_score",
        help=(
            "WR/TE players used to satisfy a portfolio QB stack must meet this "
            "minimum GPP score. Set to 0 to disable."
        ),
        disabled=not portfolio_qb_stack,
    )

    portfolio_diversify_qb_stacks = st.checkbox(
        "Diversify repeated QB stacks",
        value=True,
        key="portfolio_diversify_qb_stacks",
        help=(
            "If the same QB appears in multiple portfolio lineups, "
            "require at least one of his stacked WR/TE pass catchers to change."
        ),
        disabled=not portfolio_qb_stack,
    )

    portfolio_dst_rb = st.checkbox(
        "Pair DST with same-team RB in every portfolio lineup",
        value=(portfolio_strategy == "GPP"),
        key=f"portfolio_dst_rb_{portfolio_strategy}",
        help=(
            "Requires each defense to be paired with a running back from the same team. "
            "This targets positive game-script correlation. Defaults on for GPP and "
            "off for Cash/Hybrid."
        ),
    )

    st.markdown(
        '<div class="ll-ready">Ready to optimize — review the portfolio controls, then build your five-lineup set.</div>',
        unsafe_allow_html=True,
    )

    if st.button(
        "Build 5-Lineup Portfolio",
        type="primary",
    ):

        with st.spinner(f"Building 5-lineup {portfolio_strategy} portfolio..."):

            portfolio = optimize_portfolio(
                optimizer_players,
                num_lineups=5,
                strategy=portfolio_strategy,
                min_salary=portfolio_min_salary,
                require_qb_stack=portfolio_qb_stack,
                qb_stack_size=int(portfolio_qb_stack_size),
                require_dst_rb=portfolio_dst_rb,
                max_overlap=int(portfolio_max_overlap),
                max_qb_exposure=int(portfolio_max_qb_exposure),
                player_exposure_limits=player_exposure_limits,
                use_auto_exposure_tiers=use_auto_exposure_tiers,
                max_auto_core_players=int(max_auto_core_players),
                diversify_qb_stacks=portfolio_diversify_qb_stacks,
                min_stack_partner_gpp_score=float(
                    portfolio_min_stack_partner_gpp_score
                ),
            )

        if not portfolio:
            st.error(
                "No valid portfolio could be built. Try lowering the minimum "
                "salary or increasing Max Shared Players."
            )

        else:
            st.session_state["nfl_portfolio"] = [
                lineup.copy() for lineup in portfolio
            ]
            st.session_state["nfl_portfolio_strategy"] = portfolio_strategy
            st.session_state["nfl_portfolio_notice"] = (
                f"{len(portfolio)}-lineup {portfolio_strategy} portfolio built!"
            )

    # Render the latest portfolio from session state so save controls
    # survive reruns caused by date/slot changes.
    saved_portfolio = st.session_state.get("nfl_portfolio", [])
    saved_portfolio_strategy = st.session_state.get(
        "nfl_portfolio_strategy",
        portfolio_strategy,
    )

    portfolio_notice = st.session_state.pop(
        "nfl_portfolio_notice",
        None,
    )
    if portfolio_notice:
        st.success(portfolio_notice)

    if isinstance(saved_portfolio, list) and saved_portfolio:

        portfolio_ids = []

        for lineup_number, portfolio_lineup in enumerate(
            saved_portfolio,
            start=1,
        ):

            if not isinstance(portfolio_lineup, pd.DataFrame):
                continue

            st.markdown(f"### Lineup {lineup_number}")

            portfolio_display = portfolio_lineup[
                [
                    "slot",
                    "player",
                    "position",
                    "team",
                    "opponent",
                    "salary",
                    "ll_projection",
                    "gpp_projection",
                    "gpp_score",
                ]
            ].copy()

            st.dataframe(
                portfolio_display,
                width="stretch",
                hide_index=True,
            )

            metric1, metric2, metric3, metric4 = st.columns(4)

            p_salary = float(
                portfolio_lineup.attrs.get(
                    "total_salary",
                    pd.to_numeric(
                        portfolio_lineup["salary"],
                        errors="coerce",
                    ).fillna(0).sum(),
                )
            )

            p_projection = float(
                portfolio_lineup.attrs.get(
                    "total_projection",
                    pd.to_numeric(
                        portfolio_lineup["ll_projection"],
                        errors="coerce",
                    ).fillna(0).sum(),
                )
            )

            p_optimizer = float(
                portfolio_lineup.attrs.get(
                    "optimizer_score",
                    0,
                )
            )

            metric1.metric(
                "Salary",
                f"${p_salary:,.0f}",
            )
            metric2.metric(
                "Projected Points",
                f"{p_projection:.1f}",
            )
            metric3.metric(
                "Salary Remaining",
                f"${50000 - p_salary:,.0f}",
            )
            metric4.metric(
                f"{saved_portfolio_strategy} Strategy Projection",
                f"{p_optimizer:.1f}",
            )

            save_p1, save_p2, save_p3 = st.columns(3)

            with save_p1:
                portfolio_final_date = st.date_input(
                    "Slate Date",
                    key=f"portfolio_final_date_{lineup_number}",
                )

            with save_p2:
                portfolio_final_slate = st.selectbox(
                    "Slate Name",
                    options=[
                        "Main",
                        "Afternoon",
                        "Primetime",
                        "Showdown",
                        "Other",
                    ],
                    key=f"portfolio_final_slate_{lineup_number}",
                )

            with save_p3:
                portfolio_final_slot = st.selectbox(
                    "Final Lineup Slot",
                    [
                        "Lineup 1",
                        "Lineup 2",
                        "Lineup 3",
                        "Lineup 4",
                        "Lineup 5",
                        "Cash",
                        "Cash 1",
                        "Cash 2",
                        "Cash 3",
                        "Cash 4",
                        "Cash 5",
                        "GPP 1",
                        "GPP 2",
                        "GPP 3",
                        "GPP 4",
                        "GPP 5",
                    ],
                    index=min(lineup_number - 1, 4),
                    key=f"portfolio_final_slot_{lineup_number}",
                )

            if st.button(
                f"💾 Save Lineup {lineup_number} as Final",
                key=f"save_portfolio_final_{lineup_number}",
            ):
                try:
                    saved_record = save_nfl_final_lineup(
                        lineup=portfolio_lineup,
                        slate_date=portfolio_final_date.isoformat(),
                        slate_name=portfolio_final_slate,
                        lineup_slot=portfolio_final_slot,
                        strategy=saved_portfolio_strategy,
                    )

                    st.success(
                        f"🏁 Saved {portfolio_final_slot} — "
                        f"{saved_record.get('lineup_id', '')}"
                    )

                except Exception as exc:
                    st.error(
                        f"Could not save NFL Final Lineup: {exc}"
                    )

            portfolio_ids.append(
                set(
                    portfolio_lineup["dk_id"]
                    .dropna()
                    .astype(str)
                )
            )

        if len(portfolio_ids) > 1:
            st.markdown("### Portfolio Overlap")

            overlap_rows = []

            for i in range(len(portfolio_ids)):
                for j in range(i + 1, len(portfolio_ids)):
                    overlap_rows.append(
                        {
                            "Lineups": f"{i + 1} vs {j + 1}",
                            "Shared Players": len(
                                portfolio_ids[i] & portfolio_ids[j]
                            ),
                        }
                    )

            st.dataframe(
                pd.DataFrame(overlap_rows),
                width="stretch",
                hide_index=True,
            )

        st.markdown("### QB Exposure")

        qb_exposure = {}

        for portfolio_lineup in saved_portfolio:
            if not isinstance(portfolio_lineup, pd.DataFrame):
                continue

            qb_rows = portfolio_lineup[
                portfolio_lineup["position"] == "QB"
            ]

            if qb_rows.empty:
                continue

            qb_name = qb_rows.iloc[0]["player"]
            qb_exposure[qb_name] = qb_exposure.get(qb_name, 0) + 1

        qb_exposure_rows = [
            {
                "QB": qb_name,
                "Lineups": count,
                "Exposure": f"{count / len(saved_portfolio):.0%}",
            }
            for qb_name, count in sorted(
                qb_exposure.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ]

        if qb_exposure_rows:
            st.dataframe(
                pd.DataFrame(qb_exposure_rows),
                width="stretch",
                hide_index=True,
            )

        st.markdown("### QB Stack Exposure")

        qb_stack_rows = []

        for lineup_number, portfolio_lineup in enumerate(
            saved_portfolio,
            start=1,
        ):
            if not isinstance(portfolio_lineup, pd.DataFrame):
                continue

            qb_rows = portfolio_lineup[
                portfolio_lineup["position"] == "QB"
            ]

            if qb_rows.empty:
                continue

            qb_row = qb_rows.iloc[0]
            qb_team = qb_row["team"]

            stack_rows = portfolio_lineup[
                (portfolio_lineup["team"] == qb_team)
                & (portfolio_lineup["position"].isin(["WR", "TE"]))
            ][["player", "gpp_score"]].copy()

            pass_catchers = stack_rows["player"].tolist()
            stack_scores = [
                f'{row["player"]}: {float(row["gpp_score"]):.1f}'
                for _, row in stack_rows.iterrows()
            ]

            qb_stack_rows.append(
                {
                    "Lineup": lineup_number,
                    "QB": qb_row["player"],
                    "Pass Catchers": " + ".join(pass_catchers),
                    "Stack Partner Scores": " | ".join(stack_scores),
                }
            )

        if qb_stack_rows:
            st.dataframe(
                pd.DataFrame(qb_stack_rows),
                width="stretch",
                hide_index=True,
            )

        st.markdown("### Portfolio Player Exposure")

        counts = {}

        for lineup in saved_portfolio:
            if not isinstance(lineup, pd.DataFrame):
                continue

            for _, row in lineup.iterrows():
                pid = str(row["dk_id"])

                counts.setdefault(
                    pid,
                    {
                        "Player": row["player"],
                        "Pos": row["position"],
                        "Team": row["team"],
                        "Lineups": 0,
                    },
                )

                counts[pid]["Lineups"] += 1

        first_lineup = saved_portfolio[0]

        effective_limits = first_lineup.attrs.get(
            "effective_exposure_limits",
            {},
        )
        manual_limits = first_lineup.attrs.get(
            "manual_exposure_limits",
            {},
        )
        auto_limits = first_lineup.attrs.get(
            "auto_exposure_limits",
            {},
        )
        auto_core_ids = first_lineup.attrs.get(
            "auto_core_ids",
            set(),
        )

        rows = []

        for pid, info in counts.items():
            cap = effective_limits.get(pid, len(saved_portfolio))

            if pid in manual_limits:
                cap_source = "Manual"
            elif pid in auto_core_ids:
                cap_source = "Auto Core"
            elif pid in auto_limits:
                cap_source = "Auto"
            else:
                cap_source = "Default"

            rows.append(
                {
                    **info,
                    "Exposure": f'{info["Lineups"]/len(saved_portfolio):.0%}',
                    "Cap": f"{cap/len(saved_portfolio):.0%}",
                    "Cap Source": cap_source,
                }
            )

        if rows:
            exposure_df = pd.DataFrame(rows).sort_values(
                ["Lineups", "Player"],
                ascending=[False, True],
            )

            st.dataframe(
                exposure_df,
                width="stretch",
                hide_index=True,
            )

    st.divider()

    # -------------------------
    # Final Lineups
    # -------------------------


with tab_results:
    st.subheader("🏁 NFL Final Lineups")
    st.markdown('<div class="ll-section-rule"></div>', unsafe_allow_html=True)
    st.caption(
        "Save the exact lineup you actually plan to enter. "
        "These records will become the source of truth for NFL Contest Review "
        "and Performance Center."
    )

    final_meta_col1, final_meta_col2 = st.columns(2)

    with final_meta_col1:
        nfl_final_slate_date = st.date_input(
            "Final Lineup Slate Date",
            key="nfl_final_slate_date",
        )

    with final_meta_col2:
        nfl_final_slate_name = st.selectbox(
            "Slate Name",
            options=[
                "Main",
                "Afternoon",
                "Primetime",
                "Showdown",
                "Other",
            ],
            key="nfl_final_slate_name",
        )

    available_final_sources = {}

    single_saved = st.session_state.get("nfl_single_lineup")
    if isinstance(single_saved, pd.DataFrame) and not single_saved.empty:
        single_strategy = st.session_state.get(
            "nfl_single_lineup_strategy",
            single_saved.attrs.get("strategy", "Unknown"),
        )
        available_final_sources[
            f"Single Build — {single_strategy}"
        ] = (
            single_saved,
            single_strategy,
        )

    portfolio_saved = st.session_state.get("nfl_portfolio", [])
    portfolio_strategy_saved = st.session_state.get(
        "nfl_portfolio_strategy",
        "Unknown",
    )

    if isinstance(portfolio_saved, list):
        for index, saved_lineup in enumerate(portfolio_saved, start=1):
            if isinstance(saved_lineup, pd.DataFrame) and not saved_lineup.empty:
                available_final_sources[
                    f"Portfolio Lineup {index} — {portfolio_strategy_saved}"
                ] = (
                    saved_lineup,
                    portfolio_strategy_saved,
                )

    if not available_final_sources:
        st.info(
            "Build a single lineup or 5-lineup portfolio first. "
            "The lineup(s) will then appear here for Final Lineup saving."
        )
    else:
        final_source_label = st.selectbox(
            "Lineup to Save",
            options=list(available_final_sources.keys()),
            key="nfl_final_source",
        )

        final_lineup, final_strategy = available_final_sources[
            final_source_label
        ]

        final_slot = st.selectbox(
            "Final Lineup Slot",
            options=[
                "Lineup 1",
                "Lineup 2",
                "Lineup 3",
                "Lineup 4",
                "Lineup 5",
                "Cash",
                "Cash 1",
                "Cash 2",
                "Cash 3",
                "Cash 4",
                "Cash 5",
                "GPP 1",
                "GPP 2",
                "GPP 3",
                "GPP 4",
                "GPP 5",
            ],
            key="nfl_final_slot",
            help=(
                "Each slot can hold one official lineup for the selected slate. "
                "Saving the same slot again overwrites that slot only."
            ),
        )

        final_preview_cols = [
            "slot",
            "player",
            "position",
            "team",
            "opponent",
            "salary",
            "ll_projection",
        ]

        st.dataframe(
            final_lineup[final_preview_cols],
            use_container_width=True,
            hide_index=True,
        )

        preview_col1, preview_col2, preview_col3 = st.columns(3)

        preview_salary = float(
            final_lineup.attrs.get(
                "total_salary",
                pd.to_numeric(
                    final_lineup["salary"],
                    errors="coerce",
                ).fillna(0).sum(),
            )
        )

        preview_projection = float(
            final_lineup.attrs.get(
                "total_projection",
                pd.to_numeric(
                    final_lineup["ll_projection"],
                    errors="coerce",
                ).fillna(0).sum(),
            )
        )

        preview_col1.metric(
            "Salary",
            f"${preview_salary:,.0f}",
        )
        preview_col2.metric(
            "Raw Projection",
            f"{preview_projection:.1f}",
        )
        preview_col3.metric(
            "Strategy",
            final_strategy,
        )

        if st.button(
            "💾 Save NFL Final Lineup",
            type="primary",
            key="save_nfl_final_lineup",
        ):
            try:
                saved_record = save_nfl_final_lineup(
                    lineup=final_lineup,
                    slate_date=nfl_final_slate_date.isoformat(),
                    slate_name=nfl_final_slate_name,
                    lineup_slot=final_slot,
                    strategy=final_strategy,
                )

                st.session_state[
                    "nfl_final_lineup_notice"
                ] = (
                    f"Saved {final_slot} — "
                    f"{saved_record.get('lineup_id', '')}"
                )
                st.rerun()

            except Exception as exc:
                st.error(
                    f"Could not save NFL Final Lineup: {exc}"
                )

    final_notice = st.session_state.pop(
        "nfl_final_lineup_notice",
        None,
    )

    if final_notice:
        st.success(f"🏁 {final_notice}")

    st.markdown("#### Saved NFL Final Lineups")

    try:
        saved_nfl_finals = list_nfl_final_lineups(
            slate_date=nfl_final_slate_date.isoformat(),
            slate_name=nfl_final_slate_name,
        )
    except Exception as exc:
        saved_nfl_finals = []
        st.caption(
            f"Saved Final Lineups are not available yet: {exc}"
        )

    if saved_nfl_finals:
        saved_final_df = pd.DataFrame(saved_nfl_finals)

        saved_display_cols = [
            col for col in [
                "lineup_slot",
                "strategy",
                "salary",
                "projected_score",
                "optimizer_score",
                "lineup_id",
                "updated_at",
            ]
            if col in saved_final_df.columns
        ]

        st.dataframe(
            saved_final_df[saved_display_cols],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption(
            "No NFL Final Lineups are saved for this slate yet."
        )

    st.divider()

    render_nfl_contest_review()

    st.divider()


with tab_performance:
    render_nfl_performance_center()

    st.divider()

with tab_backtesting:
    render_forward_testing(
        optimizer_players, uploaded_file.getvalue(),
        settings=dict(strategy=portfolio_strategy, min_salary=int(portfolio_min_salary),
                      max_overlap=int(portfolio_max_overlap), max_qb_exposure=int(portfolio_max_qb_exposure),
                      require_qb_stack=portfolio_qb_stack, qb_stack_size=int(portfolio_qb_stack_size),
                      require_dst_rb=portfolio_dst_rb, diversify_qb_stacks=portfolio_diversify_qb_stacks,
                      min_stack_partner_gpp_score=float(portfolio_min_stack_partner_gpp_score)),
        metadata=dict(odds_source=odds_source, odds_refreshed_at=str(odds_refreshed_at),
                      excluded_ids=sorted(excluded_player_ids), qb_overrides=qb_overrides,
                      cash_role_approvals=approved),
    )
    st.divider()
    render_backtesting_lab()