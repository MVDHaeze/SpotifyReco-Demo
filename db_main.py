import duckdb
import streamlit as st
from constants import *
from create_db import create_db
from index_build import _q
from scipy import sparse

# @st.cache_resource
# def _connection() -> duckdb.DuckDBPyConnection:
#     if not DB_PATH.exists():
#         create_db(DB_PATH, DATA_DIR)
#     return duckdb.connect(str(DB_PATH), read_only=True)


@st.cache_resource
def _connection() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(
        f"md:spotify_demo?motherduck_token={st.secrets['MOTHERDUCK_TOKEN']}"
    )


@st.cache_resource
def load_index():
    con = _connection()

    n_rows, n_cols = (
        con.sql("SELECT n_rows, n_cols FROM XT_shape").limit(1).fetchall()[0]
    )

    a = con.sql("SELECT i, j, v FROM XT").fetchnumpy()

    X = sparse.csr_matrix((a["v"], (a["i"], a["j"])), shape=(n_rows, n_cols))

    meta = con.sql("FROM meta").pl()

    return X, meta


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
