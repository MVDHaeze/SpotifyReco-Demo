import json
import time
from pathlib import Path
import numpy as np
import polars as pl
from scipy import sparse
from constants import *

def _pl(con, sql: str) -> pl.DataFrame:
    rel = con.execute(sql)
    fetch = getattr(rel, "fetch_arrow_table", None) or rel.to_arrow_table
    return pl.from_arrow(fetch())


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _fingerprint(con) -> dict:
    n_rows = con.execute(f"SELECT count(*) FROM {_q(TRACKS_TABLE)}").fetchone()[0]
    return {"min_playlists": MIN_PLAYLISTS_PER_TRACK, "n_rows": int(n_rows)}


def index_is_fresh(con) -> bool:
    """True if the saved index matches the current table and settings.

    Uses a content fingerprint, not file mtimes, so it survives a git checkout.
    """
    if not (XT_FILE.exists() and META_FILE.exists() and INFO_FILE.exists()):
        return False
    try:
        return json.loads(INFO_FILE.read_text()) == _fingerprint(con)
    except (OSError, ValueError):
        return False


def build_index(con):
    """Binary track x playlist matrix XT (csr) and track metadata."""
    t0 = time.perf_counter()
    links = _pl(con, f"""
        SELECT track_uri, playlist_id
        FROM (
            SELECT DISTINCT track_uri, pid AS playlist_id
            FROM (SELECT track_uri, UNNEST(playlist_id) AS pid FROM {_q(TRACKS_TABLE)})
        )
        QUALIFY count(*) OVER (PARTITION BY track_uri) >= {int(MIN_PLAYLISTS_PER_TRACK)}
    """)

    tracks = links.select("track_uri").unique(maintain_order=True).with_row_index("t_idx")
    playlists = links.select("playlist_id").unique(maintain_order=True).with_row_index("p_idx")
    links = links.join(tracks, on="track_uri").join(playlists, on="playlist_id")

    n_t, n_p = tracks.height, playlists.height
    XT = sparse.csr_matrix(
        (np.ones(links.height, np.float32),
         (links["t_idx"].to_numpy(), links["p_idx"].to_numpy())),
        shape=(n_t, n_p),
    )

    names = _pl(con, f"""
        SELECT DISTINCT ON (track_uri) track_uri, track_name, artist_name, album_name
        FROM {_q(TRACKS_TABLE)}
    """)

    meta = (
        tracks.join(names, on="track_uri", how="left")
        .sort("t_idx")
        .with_columns(
            pl.Series("n_playlists", XT.getnnz(axis=1).astype(np.int32)),
            pl.concat_str(["track_name", "artist_name","album_name"], separator=" ", ignore_nulls=True)
              .fill_null("").str.to_lowercase().alias("name_lc"),
        )
    )
    print(f"Index built in {time.perf_counter() - t0:.1f}s: {n_t:,} tracks, {n_p:,} playlists")
    return XT, meta


def save_index(XT, meta, fingerprint: dict):
    CACHE_DIR.mkdir(exist_ok=True)
    sparse.save_npz(XT_FILE, XT)
    meta.write_parquet(META_FILE)
    INFO_FILE.write_text(json.dumps(fingerprint))


def build_and_save(con):
    XT, meta = build_index(con)
    save_index(XT, meta, _fingerprint(con))


def load_index():
    return sparse.load_npz(XT_FILE).tocsr(), pl.read_parquet(META_FILE)
