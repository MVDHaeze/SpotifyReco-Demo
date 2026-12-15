from concurrent.futures import ThreadPoolExecutor
import numpy as np
import polars as pl
from scipy import sparse
from scripts.constants import *


# --------------------------------------------------------------------------- #
# publish (run offline)
# --------------------------------------------------------------------------- #
def _put(con, name: str, arr: np.ndarray) -> None:
    raw = np.ascontiguousarray(arr, dtype=np.int32).tobytes()
    for n, start in enumerate(range(0, len(raw), CHUNK_BYTES)):
        con.execute(
            f"INSERT INTO {BLOB_TABLE} VALUES (?, ?, ?)",
            [name, n, raw[start : start + CHUNK_BYTES]],
        )


def publish_index(con, XT: sparse.csr_matrix, meta: pl.DataFrame, fingerprint: dict):
    """Write XT (binary track x playlist CSR) and its metadata to `con`.

    Runs in one transaction, so a running app never sees a half-written index.
    """
    XT = XT.tocsr()
    XT.sort_indices()
    if XT.nnz and not np.all(XT.data == 1):
        raise ValueError("XT must be binary (all stored values == 1)")
    if XT.nnz >= 2**31 - 1:
        raise ValueError("nnz does not fit in int32")
    PT = XT.T.tocsr()
    PT.sort_indices()

    meta_out = meta.select(
        "track_uri", "track_name", "artist_name", "album_name", "n_playlists"
    ).with_row_index("t_idx")

    info = pl.DataFrame(
        {
            "n_tracks": [XT.shape[0]],
            "n_playlists": [XT.shape[1]],
            "min_playlists": [fingerprint["min_playlists"]],
            "n_rows": [fingerprint["n_rows"]],
        }
    )

    con.execute("BEGIN")
    try:
        con.execute(f"DROP TABLE IF EXISTS {BLOB_TABLE}")
        con.execute(
            f"CREATE TABLE {BLOB_TABLE} (name VARCHAR, chunk INTEGER, data BLOB)"
        )
        _put(con, "xt_indices", XT.indices)
        _put(con, "xt_indptr", XT.indptr)
        _put(con, "pt_indices", PT.indices)
        _put(con, "pt_indptr", PT.indptr)

        con.register("_meta_df", meta_out.to_arrow())
        con.execute(f"CREATE OR REPLACE TABLE {META_TABLE} AS SELECT * FROM _meta_df")
        con.unregister("_meta_df")

        con.register("_info_df", info.to_arrow())
        con.execute(f"CREATE OR REPLACE TABLE {INFO_TABLE} AS SELECT * FROM _info_df")
        con.unregister("_info_df")
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def stored_fingerprint(con) -> dict | None:
    try:
        rows = con.execute(
            f"SELECT min_playlists, n_rows FROM {INFO_TABLE} LIMIT 1"
        ).fetchall()
    except Exception:  # table does not exist yet
        return None
    row = rows[0] if rows else None
    return {"min_playlists": int(row[0]), "n_rows": int(row[1])} if row else None


# --------------------------------------------------------------------------- #
# load (used by the app)
# --------------------------------------------------------------------------- #
def load_index(con) -> tuple[sparse.csr_matrix, sparse.csr_matrix, pl.DataFrame]:
    """Return (XTn, PT, meta).

    XTn: L2-normalised track x playlist CSR matrix
    PT : transpose of XTn as CSR (playlist x track)
    meta: one row per track, in row order of XTn, with a `name_lc` search column
    """
    n_t, n_p = con.execute(
        f"SELECT n_tracks, n_playlists FROM {INFO_TABLE} LIMIT 1"
    ).fetchall()[0]

    def fetch(name: str) -> np.ndarray:
        cur = con.cursor()  # one cursor per thread
        rows = cur.execute(
            f"SELECT data FROM {BLOB_TABLE} WHERE name = ? ORDER BY chunk", [name]
        ).fetchall()
        return np.frombuffer(b"".join(r[0] for r in rows), dtype=np.int32)

    def fetch_meta() -> pl.DataFrame:
        return (
            con.cursor()
            .sql(f"SELECT * EXCLUDE (t_idx) FROM {META_TABLE} ORDER BY t_idx")
            .pl()
        )

    with ThreadPoolExecutor(max_workers=5) as ex:
        meta_future = ex.submit(fetch_meta)
        arrays = dict(zip(ARRAYS, ex.map(fetch, ARRAYS)))
        meta = meta_future.result()

    xt_ptr = arrays["xt_indptr"]
    nnz = np.diff(xt_ptr)
    inv = (1.0 / np.sqrt(np.maximum(nnz, 1))).astype(np.float32)

    XTn = sparse.csr_matrix(
        (np.repeat(inv, nnz), arrays["xt_indices"], xt_ptr), shape=(n_t, n_p)
    )
    pt_idx = arrays["pt_indices"]
    PT = sparse.csr_matrix((inv[pt_idx], pt_idx, arrays["pt_indptr"]), shape=(n_p, n_t))

    meta = meta.with_columns(
        pl.concat_str(
            ["track_name", "artist_name", "album_name"],
            separator=" ",
            ignore_nulls=True,
        )
        .fill_null("")
        .str.to_lowercase()
        .alias("name_lc")
    )
    return XTn, PT, meta
