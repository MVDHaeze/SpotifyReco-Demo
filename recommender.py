import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property
from rapidfuzz import fuzz, process
import numpy as np
import polars as pl
import requests
import streamlit as st
from scipy import sparse
import duckdb
from constants import *


@st.cache_resource
def _connection() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(
        f"md:spotify_demo?motherduck_token={st.secrets['MOTHERDUCK_TOKEN']}"
    )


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


@dataclass
class Recommender:
    XTn: sparse.csr_matrix  # L2-normalised track x playlist
    PT: sparse.csr_matrix  # XTn transposed (playlist x track)
    meta: pl.DataFrame
    freq: np.ndarray = field(init=False)
    pop_order: np.ndarray = field(init=False)
    search_df: pl.DataFrame = field(init=False)

    def __post_init__(self):
        self.freq = self.meta["n_playlists"].to_numpy().astype(np.int64)
        self.pop_order = np.lexsort((np.arange(len(self.freq)), -self.freq))
        self.search_df = self.meta.sort("n_playlists", descending=True)

    @cached_property
    def t_index(self) -> dict:
        # built on first use, not at startup
        return dict(zip(self.meta["track_uri"].to_list(), range(self.meta.height)))

    @cached_property
    def _names(self) -> list[str]:
        # same order as search_df; built on first fuzzy search only
        return self.search_df["name_lc"].to_list()

    def find_track(self, text: str, n: int = 10) -> pl.DataFrame:
        needle = text.lower().strip()
        cols = ("track_uri", "track_name", "artist_name", "album_name", "n_playlists")

        hits = (
            self.search_df.filter(pl.col("name_lc").str.contains(needle, literal=True))
            .select(*cols)
            .head(n)
        )
        if hits.height >= n:
            return hits

        # typo-tolerant fallback
        fuzzy = process.extract(
            needle, self._names, scorer=fuzz.partial_ratio, limit=n, score_cutoff=70
        )
        if not fuzzy:
            return hits
        fuzzy_df = self.search_df[[idx for _, _, idx in fuzzy]].select(*cols)
        return (
            pl.concat([hits, fuzzy_df])
            .unique(subset="track_uri", maintain_order=True)
            .head(n)
        )

    def seed_indices(self, seed_uris) -> np.ndarray:
        """Distinct seeds that exist in the catalogue (unknown URIs are ignored)."""
        return np.array(
            [self.t_index[u] for u in dict.fromkeys(seed_uris) if u in self.t_index],
            dtype=np.int64,
        )

    def _scores(self, seeds: np.ndarray) -> np.ndarray:
        scores = np.zeros(self.n_tracks, dtype=np.float32)
        if seeds.size:
            w = sparse.csr_matrix(
                (
                    np.full(seeds.size, 1.0 / seeds.size, np.float32),
                    (np.zeros(seeds.size, np.int64), seeds),
                ),
                shape=(1, self.n_tracks),
            )
            profile = w @ self.XTn
            res = (profile @ self.PT).tocsr()
            scores[res.indices] = res.data
            np.clip(scores, 0, 1, out=scores)
        return scores

    def rank(self, seeds: np.ndarray, k: int = 500):
        """Ranked catalogue indices and scores; never returns a seed."""
        seeds = np.unique(seeds)
        k = min(k, self.n_tracks - seeds.size)
        if k <= 0:
            return np.empty(0, np.int64), np.empty(0, np.float32)
        scores = self._scores(seeds)
        scores[seeds] = -1

        positive = np.flatnonzero(scores > 0)
        if positive.size > k:
            s = scores[positive]
            thr = np.partition(s, s.size - k)[s.size - k]
            positive = positive[s >= thr]
        order = np.lexsort((positive, -self.freq[positive], -scores[positive]))
        selected = positive[order][:k]

        if selected.size < k:
            allowed = scores[self.pop_order] == 0
            selected = np.concatenate(
                (selected, self.pop_order[allowed][: k - selected.size])
            )
        return selected, scores[selected]

    def recommend(self, seed_uris, k: int = 500) -> pl.DataFrame:
        idx, scores = self.rank(self.seed_indices(seed_uris), k)
        m = self.meta[idx] if idx.size else self.meta.clear()
        return pl.DataFrame(
            {
                "Rank": np.arange(1, idx.size + 1),
                "track_uri": m["track_uri"],
                "track_name": m["track_name"],
                "artist_name": m["artist_name"],
                "album_name": m["album_name"],
                "n_playlists": m["n_playlists"],
                "score": scores.round(4),
            }
        )


def get_recommender() -> Recommender:
    t0 = time.perf_counter()
    XTn, PT, meta = load_index(_connection())
    t1 = time.perf_counter()
    rec = Recommender(XTn, PT, meta)
    print(
        f"index download+wrap {t1 - t0:.1f}s, Recommender init {time.perf_counter() - t1:.1f}s"
    )
    return rec


@st.cache_data(max_entries=256, show_spinner=False)
def cached_search(text: str, n: int = 20) -> pl.DataFrame:
    return get_recommender().find_track(text, n)


@st.cache_data(max_entries=512, show_spinner=False)
def cached_recs(seed_uris: tuple, k: int = 500) -> pl.DataFrame:
    return get_recommender().recommend(seed_uris, k)


@st.cache_data(ttl=24 * 3600, max_entries=2000, show_spinner=False)
def fetch_image(url: str) -> bytes | None:
    try:
        r = requests.get(url, timeout=5)
        r.raise_for_status()
        return r.content
    except requests.RequestException:
        return None


def fetch_images(urls: list[str]) -> list[bytes | None]:
    """Download several images concurrently (each one is also cached)."""
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(fetch_image, urls))
