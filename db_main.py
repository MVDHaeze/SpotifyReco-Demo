import duckdb
import streamlit as st
from constants import *
from create_db import create_db

def _q(name: str) -> str:
    """Quote an identifier."""
    return '"' + name.replace('"', '""') + '"'
 
 
@st.cache_resource
def _connection() -> duckdb.DuckDBPyConnection:
    if not DB_PATH.exists():
        create_db(DB_PATH, DATA_DIR)
    return duckdb.connect(str(DB_PATH), read_only=True)
 
 
def _query(sql: str, params: list | tuple = ()) -> tuple[list[str], list[tuple]]:
    """Run a query on a fresh cursor (connections aren't thread-safe, cursors are)."""
    cur = _connection().cursor()
    try:
        cur.execute(sql, list(params))
        return [d[0] for d in cur.description], cur.fetchall()
    finally:
        cur.close()
 
 
def make_label(item: dict) -> str:
    """Display text for one track, e.g. 'Track - Artist - Album'."""
    return SEP.join(str(item[c]) for c in SEARCH_COLS if item.get(c))
 
 
# ---------------------------------------------------------------------------
# Tracks
# ---------------------------------------------------------------------------
@st.cache_resource  # cache_resource: no copy of the big lists on every rerun
def get_search_index() -> tuple[list[str], list[int]]:
    """(labels, rowids): one searchable string per track, plus DuckDB's built-in rowid."""
    cols = ", ".join(_q(c) for c in SEARCH_COLS)
    sep = SEP.replace("'", "''")
    _, rows = _query(
        f"SELECT rowid, concat_ws('{sep}', {cols}) FROM {_q(TRACKS_TABLE)} ORDER BY rowid"
    )
    return [r[1] for r in rows], [r[0] for r in rows]
 
 
@st.cache_data
def get_track(rowid: int) -> dict:
    """All columns of one track."""
    cols, rows = _query(f"SELECT * FROM {_q(TRACKS_TABLE)} WHERE rowid = ?", [rowid])
    return dict(zip(cols, rows[0]))
 
 
# ---------------------------------------------------------------------------
# Recommendations: playlists whose average audio features are closest to the track's
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def _reco_from_features(features: tuple[tuple[str, float], ...]) -> list[str]:
    """features = ((playlist_column, track_value), ...) -> closest playlist names."""
    if not features:
        return []
    # Each feature is scaled by its spread across playlists so no single one dominates.
    terms = " + ".join(
        f"COALESCE(pow(({_q(col)} - ?) / NULLIF(stddev_pop({_q(col)}) OVER (), 0), 2), 0)"
        for col, _ in features
    )
    name = _q(PLAYLIST_NAME_COL)
    sql = f"""
        WITH scored AS (
            SELECT {name} AS name, sqrt({terms}) AS dist
            FROM {_q(PLAYLIST_TABLE)}
            WHERE {name} IS NOT NULL
        )
        SELECT name
        FROM scored
        WHERE dist IS NOT NULL
        GROUP BY name
        ORDER BY MIN(dist), name
        LIMIT {int(N_RECO)}
    """
    _, rows = _query(sql, [value for _, value in features])
    return [r[0] for r in rows]
 
 
def get_reco(item: dict) -> list[str]:
    """Receives the selected track (all columns) as a dict, returns a list of strings."""
    features = tuple(
        (playlist_col, float(item[track_col]))
        for track_col, playlist_col in FEATURE_MAP.items()
        if item.get(track_col) is not None
    )
    return _reco_from_features(features)