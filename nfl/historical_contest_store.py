
import re
import hashlib
from io import BytesIO

import pandas as pd

from nfl.salary_store import get_supabase_client


CONTEST_BUCKET = "nfl-contests"
CONTEST_ARCHIVE_PREFIX = "nfl_contest_archive"

STANDINGS_COLUMNS = [
    "Rank",
    "EntryId",
    "EntryName",
    "TimeRemaining",
    "Points",
    "Lineup",
]

PLAYER_COLUMNS = [
    "Player",
    "Roster Position",
    "%Drafted",
    "FPTS",
]


def extract_contest_id(filename):
    """Extract the DraftKings contest ID."""

    match = re.search(
        r"contest-standings-(\d+)",
        filename,
        re.IGNORECASE,
    )

    if not match:
        raise ValueError(
            f"Cannot identify contest ID: {filename}"
        )

    return match.group(1)


def parse_contest_csv(file_bytes):
    """Separate contest standings and player results."""

    df = pd.read_csv(
        BytesIO(file_bytes),
        encoding="utf-8-sig",
        dtype={"EntryId": str},
    )

    required = STANDINGS_COLUMNS + PLAYER_COLUMNS

    missing = [
        col for col in required
        if col not in df.columns
    ]

    if missing:
        raise ValueError(
            f"Missing required columns: {missing}"
        )

    standings = df[STANDINGS_COLUMNS].copy()
    standings = standings.dropna(
        subset=["EntryId"]
    )

    standings["Rank"] = pd.to_numeric(
        standings["Rank"],
        errors="coerce",
    )

    standings["Points"] = pd.to_numeric(
        standings["Points"],
        errors="coerce",
    )

    players = df[PLAYER_COLUMNS].copy()
    players = players.dropna(
        subset=["Player"]
    )

    players["FPTS"] = pd.to_numeric(
        players["FPTS"],
        errors="coerce",
    )

    players["ownership_pct"] = pd.to_numeric(
        players["%Drafted"]
        .astype(str)
        .str.replace("%", "", regex=False),
        errors="coerce",
    )

    if standings.empty or players.empty:
        raise ValueError(
            "Contest file contains no usable results."
        )

    if standings["EntryId"].duplicated().any():
        raise ValueError(
            "Duplicate entry IDs found."
        )

    remaining = pd.to_numeric(
        standings["TimeRemaining"],
        errors="coerce",
    )

    if remaining.isna().any() or remaining.ne(0).any():
        raise ValueError(
            "Contest results are not finalized."
        )

    return standings, players


def archive_contest_file(file_bytes, filename):
    """Archive one contest without overwriting it."""

    contest_id = extract_contest_id(filename)

    standings, players = parse_contest_csv(
        file_bytes
    )

    archive_path = (
        f"{CONTEST_ARCHIVE_PREFIX}/"
        f"{contest_id}.csv"
    )

    file_hash = hashlib.sha256(
        file_bytes
    ).hexdigest()

    supabase = get_supabase_client()
    bucket = supabase.storage.from_(CONTEST_BUCKET)

    existing = bucket.list(
        CONTEST_ARCHIVE_PREFIX,
        {
            "limit": 100,
            "search": f"{contest_id}.csv",
        },
    )

    exists = any(
        item.get("name") == f"{contest_id}.csv"
        for item in existing
    )

    if exists:
        old_bytes = bucket.download(
            archive_path
        )

        old_hash = hashlib.sha256(
            old_bytes
        ).hexdigest()

        status = (
            "duplicate"
            if old_hash == file_hash
            else "conflict"
        )

    else:
        bucket.upload(
            path=archive_path,
            file=file_bytes,
            file_options={
                "content-type": "text/csv",
                "upsert": "false",
            },
        )

        status = "imported"

    return {
        "contest_id": contest_id,
        "status": status,
        "entries": len(standings),
        "player_records": len(players),
        "unique_players": players["Player"].nunique(),
        "path": archive_path,
    }


def list_archived_contests():
    """List all archived contest files."""

    supabase = get_supabase_client()
    bucket = supabase.storage.from_(CONTEST_BUCKET)

    results = []
    offset = 0
    limit = 100

    while True:

        files = bucket.list(
            CONTEST_ARCHIVE_PREFIX,
            {
                "limit": limit,
                "offset": offset,
                "sortBy": {
                    "column": "name",
                    "order": "asc",
                },
            },
        )

        results.extend(
            item["name"]
            for item in files
            if re.fullmatch(
                r"\d+\.csv",
                item.get("name", ""),
            )
        )

        if len(files) < limit:
            break

        offset += limit

    return results


def load_archived_contest(contest_id):
    """Retrieve and parse an archived contest."""

    contest_id = str(contest_id)

    if not contest_id.isdigit():
        raise ValueError("Invalid contest ID.")

    archive_path = (
        f"{CONTEST_ARCHIVE_PREFIX}/"
        f"{contest_id}.csv"
    )

    supabase = get_supabase_client()

    file_bytes = supabase.storage.from_(
        CONTEST_BUCKET
    ).download(archive_path)

    return parse_contest_csv(file_bytes)
