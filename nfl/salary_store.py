import hashlib
import re
from datetime import datetime, timezone
import streamlit as st
from supabase import create_client

BUCKET = "projections"
LATEST_FILE = "latest_nfl_dk_salaries.csv"
LATEST_NAME_FILE = "latest_nfl_dk_salaries_name.txt"
ARCHIVE_PREFIX = "nfl_salary_archive"


def get_supabase_client():
    url = st.secrets["SUPABASE_URL"]
    key = st.secrets["SUPABASE_SERVICE_KEY"]
    return create_client(url, key)


def _upload_bytes(supabase, path, data, content_type):
    try:
        supabase.storage.from_(BUCKET).remove([path])
    except Exception:
        pass

    supabase.storage.from_(BUCKET).upload(
        path=path,
        file=data,
        file_options={
            "content-type": content_type,
            "upsert": "true",
        },
    )


def save_latest_salary_file(file_bytes, filename="DKSalaries.csv"):
    supabase = get_supabase_client()

    _upload_bytes(
        supabase,
        LATEST_FILE,
        file_bytes,
        "text/csv",
    )

    _upload_bytes(
        supabase,
        LATEST_NAME_FILE,
        filename.encode("utf-8"),
        "text/plain",
    )

    return LATEST_FILE


def load_latest_salary_file():
    supabase = get_supabase_client()

    file_bytes = supabase.storage.from_(BUCKET).download(
        LATEST_FILE
    )

    filename = "latest_nfl_dk_salaries.csv"

    try:
        name_bytes = supabase.storage.from_(BUCKET).download(
            LATEST_NAME_FILE
        )
        decoded = name_bytes.decode("utf-8").strip()
        if decoded:
            filename = decoded
    except Exception:
        pass

    return file_bytes, filename


def archive_salary_file(
    file_bytes,
    season,
    week,
    slate_type="Main",
):
    """Permanently archive a historical DK salary file."""

    season = int(season)
    week = int(week)

    if not 1 <= week <= 18:
        raise ValueError("Invalid regular-season week.")

    if not file_bytes:
        raise ValueError("Salary file is empty.")

    slate_slug = re.sub(
        r"[^a-z0-9_-]+",
        "_",
        str(slate_type).strip().lower(),
    ).strip("_")

    if not slate_slug:
        raise ValueError("Slate type is required.")

    file_hash = hashlib.sha256(
        file_bytes
    ).hexdigest()[:16]

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%dT%H%M%S%fZ")

    archive_path = (
        f"{ARCHIVE_PREFIX}/{season}/"
        f"week_{week:02d}/{slate_slug}/"
        f"{timestamp}_{file_hash}.csv"
    )

    supabase = get_supabase_client()

    supabase.storage.from_(BUCKET).upload(
        path=archive_path,
        file=file_bytes,
        file_options={
            "content-type": "text/csv",
            "upsert": "false",
        },
    )

    return archive_path


def load_archived_salary_file(archive_path):
    """Retrieve a previously archived salary file."""

    if not archive_path.startswith(
        f"{ARCHIVE_PREFIX}/"
    ):
        raise ValueError("Invalid archive path.")

    supabase = get_supabase_client()

    return supabase.storage.from_(BUCKET).download(
        archive_path
    )


def list_week_salary_archives(season, week):
    """List immutable CSV snapshots for a selected week, newest first."""
    prefix = f"{ARCHIVE_PREFIX}/{int(season)}/week_{int(week):02d}"
    bucket = get_supabase_client().storage.from_(BUCKET)
    def entries(path):
        offset = 0
        while True:
            page = bucket.list(path, {"limit": 100, "offset": offset, "sortBy": {"column": "name", "order": "asc"}})
            yield from page
            if len(page) < 100:
                break
            offset += len(page)
    result = []
    for folder in entries(prefix):
        slug = folder["name"]
        if not re.fullmatch(r"[a-z0-9_-]+", slug):
            continue
        for item in entries(f"{prefix}/{slug}"):
            name = item["name"]
            if re.fullmatch(r"\d{8}T\d{12}Z_[0-9a-f]{16}\.csv", name):
                result.append((slug, name, f"{prefix}/{slug}/{name}"))
    return sorted(result, key=lambda row: row[1], reverse=True)
