
import streamlit as st
from io import BytesIO

from nfl.data_loader import load_dk_salaries
from nfl.salary_store import (
    BUCKET,
    ARCHIVE_PREFIX,
    get_supabase_client,
    archive_salary_file,
    load_archived_salary_file,
)
import pandas as pd

from nfl.historical_contest_store import (
    archive_contest_file,
    list_archived_contests,
    load_archived_contest,
)


def render_contest_archive():

    st.markdown("### Historical Contest Archive")

    st.caption(
        "Import finalized DraftKings contest results "
        "for historical scoring and field analysis."
    )

    contest_files = st.file_uploader(
        "Upload contest standings CSVs",
        type=["csv"],
        accept_multiple_files=True,
        key="bt_contest_upload",
    )

    if contest_files:
        st.info(
            f"{len(contest_files)} contest files selected."
        )

    if st.button(
        "Import All Contests",
        key="bt_import_contests",
        disabled=not contest_files,
    ):

        results = []
        progress = st.progress(0)
        status = st.empty()

        for i, uploaded_file in enumerate(contest_files):

            status.text(
                f"Processing {uploaded_file.name}..."
            )

            try:
                result = archive_contest_file(
                    file_bytes=uploaded_file.getvalue(),
                    filename=uploaded_file.name,
                )

                results.append(result)

            except Exception as exc:

                results.append({
                    "filename": uploaded_file.name,
                    "status": "error",
                    "error": str(exc),
                })

            progress.progress(
                (i + 1) / len(contest_files)
            )

        status.empty()

        st.session_state["bt_contest_import_results"] = (
            results
        )

    results = st.session_state.get(
        "bt_contest_import_results", []
    )

    if results:

        imported = sum(
            r["status"] == "imported" for r in results
        )

        duplicates = sum(
            r["status"] == "duplicate" for r in results
        )

        conflicts = sum(
            r["status"] == "conflict" for r in results
        )

        errors = sum(
            r["status"] == "error" for r in results
        )

        c1, c2, c3, c4 = st.columns(4)

        c1.metric("Imported", imported)
        c2.metric("Duplicates", duplicates)
        c3.metric("Conflicts", conflicts)
        c4.metric("Errors", errors)

        st.dataframe(
            pd.DataFrame(results),
            hide_index=True,
            width="stretch",
        )


def render_contest_library():

    st.markdown("### Historical Contest Library")

    try:
        archived_files = list_archived_contests()

        st.metric(
            "Archived Contests",
            len(archived_files),
        )

        if not archived_files:
            st.info("No archived contests found.")
            return

        contest_ids = [
            filename.replace(".csv", "")
            for filename in archived_files
        ]

        selected_id = st.selectbox(
            "Select Archived Contest",
            contest_ids,
            key="bt_selected_contest",
        )

        if st.button(
            "Load Archived Contest",
            key="bt_load_contest",
        ):

            standings, players = load_archived_contest(
                selected_id
            )

            st.session_state["bt_loaded_contest"] = {
                "contest_id": selected_id,
                "standings": standings,
                "players": players,
            }

        loaded = st.session_state.get(
            "bt_loaded_contest"
        )

        if not loaded:
            return

        if loaded["contest_id"] != selected_id:
            return

        standings = loaded["standings"]
        players = loaded["players"]

        st.success(
            f"Loaded contest {selected_id}."
        )

        scores = standings["Points"].dropna()

        c1, c2, c3 = st.columns(3)

        c1.metric(
            "Contest Entries",
            f"{len(standings):,}",
        )

        c2.metric(
            "Unique Players",
            players["Player"].nunique(),
        )

        c3.metric(
            "Winning Score",
            f"{scores.max():.2f}",
        )

        st.markdown("#### Field Scoring Benchmarks")

        benchmarks = pd.DataFrame({
            "Benchmark": [
                "Top 1%",
                "Top 10%",
                "Top 20%",
                "Top 40%",
                "Median",
            ],
            "DK Points": [
                scores.quantile(0.99),
                scores.quantile(0.90),
                scores.quantile(0.80),
                scores.quantile(0.60),
                scores.quantile(0.50),
            ],
        })

        benchmarks["DK Points"] = (
            benchmarks["DK Points"].round(2)
        )

        st.dataframe(
            benchmarks,
            hide_index=True,
            width="stretch",
        )

        st.caption(
            "Score percentiles are estimates, "
            "not verified contest payout thresholds."
        )

        st.markdown("#### Field Score Distribution")

        st.bar_chart(
            scores.round(-1)
            .value_counts()
            .sort_index()
        )

        with st.expander("Player Results & Ownership"):

            st.dataframe(
                players.sort_values(
                    "FPTS",
                    ascending=False,
                ),
                hide_index=True,
                width="stretch",
            )

        with st.expander("Full Contest Standings"):

            st.dataframe(
                standings.drop(
                    columns=["EntryName", "EntryId"],
                    errors="ignore",
                ).sort_values("Rank"),
                hide_index=True,
                width="stretch",
            )

    except Exception as exc:

        st.error(
            f"Contest library error: {exc}"
        )

def render_historical_quality():
    from nfl.historical_lineup_matcher import run_reconciliation

    st.markdown("### Historical Data Quality")
    st.caption("Read-only reconciliation of your signed-in account. No pregame timestamps are assumed.")
    recover = st.checkbox("Recover missing rosters from archived contests", value=True, key="bt_recover_rosters")
    if st.button("Run Historical Reconciliation", key="bt_run_reconciliation"):
        st.session_state.pop("bt_reconciliation", None)
        try:
            with st.spinner("Checking historical lineups and archived entries..."):
                st.session_state["bt_reconciliation"] = run_reconciliation(recover)
        except Exception as exc:
            st.error(f"Reconciliation failed: {exc}")
    result = st.session_state.get("bt_reconciliation")
    if result is None:
        return
    if result.empty:
        st.info("No contest history found for this account.")
        return
    counts = result["match"].value_counts()
    cols = st.columns(4)
    for col, label in zip(cols, ["Exact", "Equivalent", "Secondary", "Unmatched"]):
        col.metric(label, int(counts.get(label, 0)))
    st.caption(f"Total entries: {len(result)} | Conflicts or mismatches: {int(counts.get('Roster conflict', 0) + counts.get('Actual roster mismatch', 0))} | Archived rosters recovered: {int(result['actual_source'].eq('Archived entry').sum())}")
    st.warning("Roster matches are candidates only. Pregame projection timing is not verified; do not use these records as validated backtest inputs yet.")
    st.dataframe(result, hide_index=True, width="stretch")
    st.download_button("Download Reconciliation CSV", result.to_csv(index=False), "nfl_reconciliation.csv", "text/csv", key="bt_download_reconciliation")


def render_historical_scoring():
    from nfl.historical_scoring import run_scoring, summarize, FIELDS
    from nfl.auth import get_current_user_id
    st.markdown("### Historical Projection & Scoring")
    st.warning("Exploratory audit only: saved projection timing is unverified. Selected rosters are not the full player pool.")
    user = get_current_user_id()
    if st.button("Run Historical Scoring", key="bt_run_scoring"):
        st.session_state.pop("bt_scoring", None)
        try:
            with st.spinner("Auditing saved projections..."):
                st.session_state["bt_scoring"] = (user, run_scoring())
        except Exception as exc:
            st.error(f"Scoring failed: {exc}")
    result = st.session_state.get("bt_scoring")
    if not result or not user or result[0] != user:
        return
    players, lineups, excluded = result[1]
    cols = st.columns(3)
    cols[0].metric("Unique date/roster samples", len(lineups))
    cols[1].metric("Included contest entries", int(lineups["entries"].sum()) if not lineups.empty else 0)
    cols[2].metric("Excluded entries", len(excluded))
    if not players.empty:
        field = st.selectbox("Projection field", FIELDS, key="bt_scoring_field")
        st.caption("Positive bias = overprojection. MAE = average absolute error. Player observations are lineup-weighted; repeated players across distinct lineups remain represented.")
        st.markdown("#### Position accuracy")
        st.dataframe(summarize(players, field, "position"), hide_index=True, width="stretch")
        st.markdown("#### Lineup accuracy")
        st.dataframe(summarize(lineups, field), hide_index=True, width="stretch")
        st.markdown("#### Salary bands")
        bands = players.copy()
        bands["salary_band"] = pd.cut(bands.salary, [0,3999,5999,7999,100000], labels=["Under $4k","$4k–$5,999","$6k–$7,999","$8k+"])
        st.dataframe(summarize(bands, field, "salary_band"), hide_index=True, width="stretch")
        st.markdown("#### Projection field comparison — common complete lineup sample")
        common = lineups.dropna(subset=list(FIELDS))
        tables = [summarize(common, k).assign(projection=k) for k in FIELDS] if not common.empty else []
        if tables:
            st.dataframe(pd.concat(tables, ignore_index=True).drop(columns="group"), hide_index=True, width="stretch")
        st.download_button("Download Player Scoring CSV", players.to_csv(index=False), "nfl_historical_player_scoring.csv", "text/csv", key="bt_player_scoring_csv")
        st.download_button("Download Lineup Scoring CSV", lineups.to_csv(index=False), "nfl_historical_lineup_scoring.csv", "text/csv", key="bt_lineup_scoring_csv")
    with st.expander("Excluded entries"):
        st.dataframe(excluded, hide_index=True, width="stretch")
        st.download_button("Download Exclusions CSV", excluded.to_csv(index=False), "nfl_scoring_exclusions.csv", "text/csv", key="bt_scoring_exclusions_csv")


def render_backtesting_lab():

    st.subheader("🔬 Backtesting Lab")
    st.caption(
        "Historical Projection & Scoring | v3.1.3"
    )

    st.info(
        "Import and review historical salary sheets "
        "without modifying your active NFL slate."
    )

    # ---------------------------------
    # Historical Salary Importer
    # ---------------------------------

    render_historical_quality()

    st.divider()

    render_historical_scoring()

    st.divider()

    render_contest_archive()

    st.divider()

    render_contest_library()

    st.divider()

    st.markdown("### Import Historical Salary Sheet")

    col1, col2, col3 = st.columns(3)

    with col1:
        season = st.number_input(
            "Season",
            min_value=2020,
            max_value=2100,
            value=2026,
            step=1,
            key="bt_season",
        )

    with col2:
        week = st.number_input(
            "Week",
            min_value=1,
            max_value=18,
            value=1,
            step=1,
            key="bt_week",
        )

    with col3:
        slate = st.selectbox(
            "Slate",
            [
                "Main",
                "Afternoon",
                "Early",
                "Thursday",
                "Sunday Night",
                "Monday Night",
                "Other",
            ],
            key="bt_slate",
        )

    historical_file = st.file_uploader(
        "Upload historical DKSalaries.csv",
        type=["csv"],
        key="bt_salary_upload",
    )

    if st.button(
        "Import to Historical Archive",
        key="bt_import_button",
        disabled=historical_file is None,
    ):
        try:
            file_bytes = historical_file.getvalue()

            players = load_dk_salaries(
                BytesIO(file_bytes)
            )

            if players.empty:
                raise ValueError(
                    "No valid players found."
                )

            archive_path = archive_salary_file(
                file_bytes=file_bytes,
                season=season,
                week=week,
                slate_type=slate,
            )

            st.success(
                f"Archived {len(players)} players."
            )

            st.code(archive_path)

        except Exception as exc:
            st.error(f"Import failed: {exc}")

    st.divider()

    # ---------------------------------
    # Historical Slate Library
    # ---------------------------------

    st.markdown("### Historical Slate Library")

    lib_col1, lib_col2, lib_col3 = st.columns(3)

    with lib_col1:
        lib_season = st.number_input(
            "Archive Season",
            min_value=2020,
            max_value=2100,
            value=2026,
            step=1,
            key="bt_lib_season",
        )

    with lib_col2:
        lib_week = st.number_input(
            "Archive Week",
            min_value=1,
            max_value=18,
            value=13,
            step=1,
            key="bt_lib_week",
        )

    with lib_col3:
        lib_slate = st.selectbox(
            "Archive Slate",
            [
                "Main",
                "Afternoon",
                "Early",
                "Thursday",
                "Sunday Night",
                "Monday Night",
                "Other",
            ],
            key="bt_lib_slate",
        )

    slate_slug = lib_slate.lower().replace(" ", "_")

    prefix = (
        f"{ARCHIVE_PREFIX}/{lib_season}/"
        f"week_{lib_week:02d}/{slate_slug}"
    )

    try:
        supabase = get_supabase_client()

        files = supabase.storage.from_(BUCKET).list(
            prefix,
            {
                "limit": 100,
                "sortBy": {
                    "column": "name",
                    "order": "desc",
                },
            },
        )

        archive_files = [
            item["name"]
            for item in files
            if item.get("name", "").endswith(".csv")
        ]

        st.metric(
            "Archived Salary Files",
            len(archive_files),
        )

        if not archive_files:
            st.info(
                "No archived salary files found "
                "for this slate."
            )
            return

        selected_file = st.selectbox(
            "Select Archived Salary File",
            archive_files,
            key="bt_selected_archive",
        )

        archive_path = (
            f"{prefix}/{selected_file}"
        )

        if st.button(
            "Load Archived Salary Sheet",
            key="bt_load_archive",
        ):
            file_bytes = load_archived_salary_file(
                archive_path
            )

            st.session_state["bt_loaded_archive"] = {
                "path": archive_path,
                "bytes": file_bytes,
            }

        loaded = st.session_state.get(
            "bt_loaded_archive"
        )

        if loaded and loaded["path"] == archive_path:

            file_bytes = loaded["bytes"]

            players = load_dk_salaries(
                BytesIO(file_bytes)
            )

            st.success(
                f"Loaded {len(players)} players "
                "from the historical archive."
            )

            st.dataframe(
                players,
                width="stretch",
                hide_index=True,
            )

            st.download_button(
                "Download Archived CSV",
                data=file_bytes,
                file_name=selected_file,
                mime="text/csv",
                key="bt_download_archive",
            )

    except Exception as exc:
        st.error(
            f"Archive library error: {exc}"
        )
