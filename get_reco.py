# recommender.py
from dataclasses import dataclass

from timer import timer
import numpy as np
import polars as pl
import streamlit as st
from scipy import sparse
from sklearn.preprocessing import normalize
from pyarrow import fetch

from db_main import _connection, TRACKS_TABLE   # your existing helpers

MIN_PLAYLISTS_PER_TRACK = 30


@dataclass
class Recommender:
    XT: sparse.csr_matrix        # track x playlist (binary)
    XTn: sparse.csr_matrix       # row-normalised (for cosine)
    meta: pl.DataFrame           # t_idx, track_uri, track_name, artist_name, n_playlists
    t_index: dict                # track_uri -> t_idx
    @timer
    def find_track(self, text, n=10):
        return (self.meta
                .filter(pl.col("track_name").str.to_lowercase()
                        .str.contains(text.lower(), literal=True))
                .sort("n_playlists", descending=True)
                .select("track_uri", "track_name", "artist_name", "n_playlists")
                .head(n))
    @timer
    def similar_tracks(self, track_uri, k=10):
        if track_uri not in self.t_index:
            raise KeyError(f"{track_uri} not in index (fewer than "
                           f"{MIN_PLAYLISTS_PER_TRACK} playlists?)")
        i = self.t_index[track_uri]
        sims = (self.XTn @ self.XTn[i].T).toarray().ravel()
        sims[i] = -1
        k = min(k, len(sims) - 1)
        top = np.argpartition(-sims, k)[:k]
        top = top[np.argsort(-sims[top])]
        shared = (self.XT[top] @ self.XT[i].T).toarray().ravel().astype(int)

        m = self.meta[top]
        return pl.DataFrame({
            "track_uri": m["track_uri"],
            "track_name": m["track_name"],
            "artist_name": m["artist_name"],
            "n_playlists": m["n_playlists"],
            "playlists_communes": shared,
            "similarite": np.clip(sims[top], 0, 1).round(3),
        })

def _pl(cur, sql):
    return pl.read_database(query=sql, connection=cur)

@timer
@st.cache_resource(show_spinner="Building recommendation index…")
def get_recommender() -> Recommender:
    cur = _connection().cursor()

    # Heavy lifting (unnest, dedupe, filter, ranking) done inside DuckDB
    links = _pl(cur, f"""
        WITH links AS (
            SELECT DISTINCT track_uri, UNNEST(playlist_id) AS playlist_id
            FROM {TRACKS_TABLE}
        ),
        kept AS (
            SELECT * FROM links
            QUALIFY count(*) OVER (PARTITION BY track_uri) >= {int(MIN_PLAYLISTS_PER_TRACK)}
        )
        SELECT track_uri,
            (dense_rank() OVER (ORDER BY track_uri) - 1)::INTEGER AS t_idx,
            (dense_rank() OVER (ORDER BY playlist_id) - 1)::INTEGER AS p_idx
        FROM kept
    """)

    n_t = int(links["t_idx"].max()) + 1
    n_p = int(links["p_idx"].max()) + 1
    XT = sparse.csr_matrix(
        (np.ones(links.height, np.float32),
         (links["t_idx"].to_numpy(), links["p_idx"].to_numpy())),
        shape=(n_t, n_p),
    )
    XTn = normalize(XT)

    names = _pl(cur, f"SELECT track_uri, track_name, artist_name FROM {TRACKS_TABLE}") \
                .unique("track_uri")
    meta = (links.select("track_uri", "t_idx").unique().sort("t_idx")
                 .join(names, on="track_uri", how="left")
                 .sort("t_idx")
                 .with_columns(pl.Series("n_playlists",
                                         np.asarray(XT.sum(axis=1)).ravel().astype(int))))

    t_index = dict(zip(meta["track_uri"].to_list(), range(n_t)))
    return Recommender(XT, XTn, meta, t_index)