from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import numpy as np
import polars as pl
import requests
import streamlit as st
from scipy import sparse
from sklearn.preprocessing import normalize
from db_main import _connection
from index_build import build_and_save, index_is_fresh
from db_main import load_index
from scripts.timer import timer


@timer
@dataclass
class Recommender:
    XT: sparse.csr_matrix
    meta: pl.DataFrame
    XTn: sparse.csr_matrix = field(init=False)
    PT: sparse.csr_matrix = field(init=False)
    freq: np.ndarray = field(init=False)
    pop_order: np.ndarray = field(init=False)
    t_index: dict = field(init=False)
    search_df: pl.DataFrame = field(init=False)

    def __post_init__(self):
        self.XTn = normalize(self.XT, norm="l2", axis=1, copy=True)
        self.PT = self.XTn.T.tocsr()
        self.freq = self.meta["n_playlists"].to_numpy().astype(np.int64)
        self.pop_order = np.lexsort((np.arange(len(self.freq)), -self.freq))
        self.t_index = dict(
            zip(self.meta["track_uri"].to_list(), range(self.meta.height))
        )
        self.search_df = self.meta.sort("n_playlists", descending=True)

    @property
    def n_tracks(self) -> int:
        return self.XT.shape[0]

    def find_track(self, text: str, n: int = 10) -> pl.DataFrame:
        needle = text.lower().strip()
        return (
            self.search_df.filter(pl.col("name_lc").str.contains(needle, literal=True))
            .select(
                "track_uri", "track_name", "artist_name", "album_name", "n_playlists"
            )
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


@timer
@st.cache_resource(show_spinner="Loading recommendation index…")
def get_recommender() -> Recommender:
    con = _connection().cursor()
    XT, meta = load_index()
    recos = Recommender(XT, meta)
    return recos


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
