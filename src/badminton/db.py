"""DuckDB helpers: initialize the schema and open connections."""

from __future__ import annotations

from pathlib import Path
from contextlib import contextmanager

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_SQL = REPO_ROOT / "schema" / "schema.sql"
DEFAULT_DB = REPO_ROOT / "data" / "db" / "badminton.duckdb"


def connect(db_path: Path | str = DEFAULT_DB, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Open the DB. Readers (dashboard) should pass read_only=True so multiple viewers
    share the file; writers (detect/import) take a brief exclusive lock only at write time."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(db_path), read_only=read_only)


def init_db(db_path: Path | str = DEFAULT_DB) -> Path:
    """Create all tables from schema/schema.sql (idempotent)."""
    con = connect(db_path)
    con.execute(SCHEMA_SQL.read_text())
    con.close()
    return Path(db_path)


@contextmanager
def transaction(db_path: Path | str = DEFAULT_DB):
    """Commit a replacement atomically; failures leave the previous rows intact."""
    con = connect(db_path)
    try:
        con.execute("BEGIN TRANSACTION")
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def ensure_match(con: duckdb.DuckDBPyConnection, match_id: str) -> None:
    """Create the parent `matches` row that tracks and shuttle reference. Label import makes
    it for labeled matches; an unlabeled match gets it from its first pipeline write."""
    from . import config

    if con.execute("SELECT 1 FROM matches WHERE match_id=?", [match_id]).fetchone():
        return
    m = config.get_match(match_id)
    con.execute(
        "INSERT INTO matches (match_id, discipline, tournament, match_date, video_url, fps, "
        "camera_view, homography, source) VALUES (?,?,?,?,?,?,'broadcast',?,'pipeline')",
        [match_id, m.get("discipline"), m.get("tournament"),
         str(m["match_date"]) if m.get("match_date") else None,
         m.get("video_url"), m.get("fps"), m.get("homography")])
