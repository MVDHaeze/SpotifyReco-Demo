import hashlib
import random
import shutil
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from functools import cached_property

import duckdb
import numpy as np
import polars as pl
import requests
import streamlit as st
from rapidfuzz import fuzz, process
from scipy import sparse

from constants import *


@st.cache_resource
def _connection() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(
        f"md:spotify_demo?motherduck_token={st.secrets['MOTHERDUCK_TOKEN']}"
    )


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def _retry(fn):
    """Retry transient MotherDuck errors (e.g. RESOURCE_EXHAUSTED) with backoff."""
    for i in range(FETCH_RETRIES):
        try:
            return fn()
        except duckdb.Error:
            if i == FETCH_RETRIES - 1:
                raise
            time.sleep(0.5 * 2**i + random.random() * 0.25)


def load_meta(con) -> pl.DataFrame:
    """Small table, needed for search -> loaded synchronously at boot."""
    cols = ", ".join(META_COLS)
    meta = _retry(
        lambda: con.cursor().sql(f"SELECT {cols} FROM {META_TABLE} ORDER BY t_idx").pl()
    )
    return meta.with_columns(
        pl.concat_str(
            ["track_name", "artist_name", "album_name"],
            separator=" ",
            ignore_nulls=True,
        )
        .fill_null("")
        .str.to_lowercase()
        .alias("name_lc")
    )


def _fingerprint(con, n_t: int, n_p: int) -> tuple[str, set[str]]:
    """Cheap id of the stored index. Only touches the `name` column (no blob scan)."""
    rows = _retry(
        lambda: con.cursor()
        .execute(f"SELECT name, count(*) FROM {BLOB_TABLE} GROUP BY name ORDER BY name")
        .fetchall()
    )
    key = hashlib.md5(repr((n_t, n_p, rows)).encode()).hexdigest()[:16]
    return key, {r[0] for r in rows}


def _decode(buf: bytes, compressed: bool) -> np.ndarray:
    if compressed:
        import zstandard  # only needed for compressed indexes

        buf = zstandard.ZstdDecompressor().decompress(buf)
    return np.frombuffer(buf, dtype=np.int32)


def _download(con, present: set[str]) -> dict[str, np.ndarray]:
    """One query per array (at most 4 in total), arrays fetched in parallel."""
    wanted = {}  # logical name -> (stored name, is_compressed)
    for logical in ARRAYS:
        if logical + ZSTD_SUFFIX in present:
            wanted[logical] = (logical + ZSTD_SUFFIX, True)
        elif logical in present:
            wanted[logical] = (logical, False)
    for need in ("xt_indices", "xt_indptr"):
        if need not in wanted:
            raise RuntimeError(f"index blob '{need}' not found in {BLOB_TABLE}")

    def fetch_array(item) -> tuple[str, np.ndarray]:
        logical, (stored, compressed) = item
        rows = _retry(
            lambda: con.cursor()
            .execute(
                f"SELECT data FROM {BLOB_TABLE} WHERE name = ? ORDER BY chunk",
                [stored],
            )
            .fetchall()
        )
        parts = [_decode(r[0], compressed) for r in rows]
        return logical, parts[0] if len(parts) == 1 else np.concatenate(parts)

    with ThreadPoolExecutor(max_workers=min(FETCH_WORKERS, len(wanted))) as ex:
        return dict(ex.map(fetch_array, wanted.items()))


def _assemble(arrays: dict[str, np.ndarray], n_t: int, n_p: int):
    xt_ptr = arrays["xt_indptr"]
    nnz = np.diff(xt_ptr)
    inv = (1.0 / np.sqrt(np.maximum(nnz, 1))).astype(np.float32)

    XTn = sparse.csr_matrix(
        (np.repeat(inv, nnz), arrays["xt_indices"], xt_ptr), shape=(n_t, n_p)
    )
    if "pt_indices" in arrays and "pt_indptr" in arrays:
        pt_idx = arrays["pt_indices"]
        PT = sparse.csr_matrix(
            (inv[pt_idx], pt_idx, arrays["pt_indptr"]), shape=(n_p, n_t)
        )
    else:  # PT is just XTn transposed: no need to store/download it
        PT = XTn.T.tocsr()
    return XTn, PT


def _load_cache(path: Path) -> dict[str, np.ndarray] | None:
    if not path.is_dir():
        return None
    try:
        return {n: np.load(path / f"{n}.npy", mmap_mode="r") for n in ARRAYS}
    except (OSError, ValueError):
        return None


def _save_cache(path: Path, arrays: dict[str, np.ndarray]) -> None:
    try:
        tmp = path.with_name(path.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        for n, a in arrays.items():
            np.save(tmp / f"{n}.npy", a)
        for old in path.parent.glob("idx_*"):  # drop stale versions
            if old not in (path, tmp):
                shutil.rmtree(old, ignore_errors=True)
        shutil.rmtree(path, ignore_errors=True)
        tmp.rename(path)
    except OSError:
        pass  # cache is best-effort (read-only disk etc.)


def load_matrices(con, meta: pl.DataFrame):
    """Heavy part (sparse index). Runs ONCE in a background thread.

    Order of attempts: local disk cache -> parallel chunk download.
    Returns (XTn, PT, t_index).
    """
    n_t, n_p = _retry(
        lambda: con.cursor()
        .execute(f"SELECT n_tracks, n_playlists FROM {INFO_TABLE} LIMIT 1")
        .fetchall()[0]
    )
    key, present = _fingerprint(con, n_t, n_p)
    path = CACHE_DIR / f"idx_{key}"

    arrays = _load_cache(path)
    if arrays is not None:
        XTn, PT = _assemble(arrays, n_t, n_p)
    else:
        arrays = _download(con, present)
        XTn, PT = _assemble(arrays, n_t, n_p)
        to_save = {
            "xt_indices": XTn.indices,
            "xt_indptr": XTn.indptr,
            "pt_indices": PT.indices,
            "pt_indptr": PT.indptr,
        }
        to_save = {k: v.astype(np.int32, copy=False) for k, v in to_save.items()}
        threading.Thread(target=_save_cache, args=(path, to_save), daemon=True).start()

    t_index = dict(zip(meta["track_uri"].to_list(), range(meta.height)))
    return XTn, PT, t_index


# --------------------------------------------------------------------------- #
# Recommender
# --------------------------------------------------------------------------- #
@dataclass
class Recommender:
    meta: pl.DataFrame
    index: Future  # resolves to (XTn, PT, t_index)
    freq: np.ndarray = field(init=False)
    pop_order: np.ndarray = field(init=False)
    search_df: pl.DataFrame = field(init=False)

    def __post_init__(self):
        self.freq = self.meta["n_playlists"].to_numpy().astype(np.int64)
        self.pop_order = np.lexsort((np.arange(len(self.freq)), -self.freq))
        self.search_df = self.meta.sort("n_playlists", descending=True)

    @property
    def n_tracks(self) -> int:
        return self.meta.height

    @property
    def ready(self) -> bool:
        return self.index.done()

    @property
    def XTn(self) -> sparse.csr_matrix:
        return self.index.result()[0]

    @property
    def PT(self) -> sparse.csr_matrix:
        return self.index.result()[1]

    @property
    def t_index(self) -> dict:
        return self.index.result()[2]

    @cached_property
    def _names(self) -> list[str]:
        return self.search_df["name_lc"].to_list()

    # ---- search (needs only meta, so available right at boot) ------------- #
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

        fuzzy = process.extract(
            needle,
            self._names,
            scorer=fuzz.partial_ratio,
            limit=n,
            score_cutoff=70,
            workers=-1,
        )
        if not fuzzy:
            return hits
        fuzzy_df = self.search_df[[idx for _, _, idx in fuzzy]].select(*cols)
        return (
            pl.concat([hits, fuzzy_df])
            .unique(subset="track_uri", maintain_order=True)
            .head(n)
        )

    # ---- recommendations (need the sparse index) --------------------------- #
    def seed_indices(self, seed_uris) -> np.ndarray:
        t_index = self.t_index
        return np.array(
            [t_index[u] for u in dict.fromkeys(seed_uris) if u in t_index],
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

        if selected.size < k:  # pad with globally popular tracks
            allowed = scores[self.pop_order] == 0
            selected = np.concatenate(
                (selected, self.pop_order[allowed][: k - selected.size])
            )
        return selected, np.maximum(scores[selected], 0)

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


# --------------------------------------------------------------------------- #
# Singleton: built ONCE per server process, shared by all reruns/sessions
# --------------------------------------------------------------------------- #
_LOADER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="index-loader")


@st.cache_resource(show_spinner="Starting up…")
def get_recommender() -> Recommender:
    t0 = time.perf_counter()
    con = _connection()
    meta = load_meta(con)  # small -> search is usable immediately
    # heavy sparse index loads in the background while the UI is already served
    index = _LOADER.submit(load_matrices, con, meta)
    rec = Recommender(meta, index)
    print(f"boot (meta only) {time.perf_counter() - t0:.1f}s")

    def _log(f):
        if not f.exception():
            print(f"index ready {time.perf_counter() - t0:.1f}s after boot start")

    index.add_done_callback(_log)
    return rec


@st.cache_data(max_entries=256, show_spinner=False)
def cached_search(text: str, n: int = 10) -> pl.DataFrame:
    return get_recommender().find_track(text, n)


@st.cache_data(max_entries=512, show_spinner=False)
def cached_recs(seed_uris: tuple) -> pl.DataFrame:
    """Always computes the max list once; callers slice with .head(k)."""
    return get_recommender().recommend(seed_uris, MAX_RECS)


@st.cache_data(ttl=24 * 3600, max_entries=2000, show_spinner=False)
def fetch_image(url: str) -> bytes | None:
    try:
        r = requests.get(url, timeout=5)
        r.raise_for_status()
        return r.content
    except requests.RequestException:
        return None


def fetch_images(urls: list[str]) -> list[bytes | None]:
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(fetch_image, urls))
