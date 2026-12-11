from pathlib import Path

import polars as pl
import streamlit as st
from rapidfuzz import fuzz, process, utils
from streamlit_searchbox import st_searchbox

st.set_page_config(page_title="Search & Recommend", layout="centered")

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR.parent / "data" / "final" / "tracks_unique.parquet"
SEARCH_COLS = ["track_name", "artist_name", "album_name"]
SEP = " - "
MIN_CHARS = 2  # don't search on 0-1 characters
MIN_SCORE = 60  # drop weak matches early (big speedup, also better results)
DEBOUNCE_MS = 250  # wait for a typing pause before running the search


def make_label(item: dict) -> str:
    """Display/search text for one track, e.g. 'Track - Artist - Album'."""
    return SEP.join(str(item[c]) for c in SEARCH_COLS if item.get(c))


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
@st.cache_resource  # cache_resource: no copy of the big list on every rerun
def get_search_index() -> list[str]:
    """One searchable string per row, in parquet row order."""
    label = pl.concat_str(SEARCH_COLS, separator=SEP, ignore_nulls=True).alias("label")
    return pl.scan_parquet(DATA_PATH).select(label).collect()["label"].to_list()


@st.cache_data
def get_track(row_idx: int) -> dict:
    """Fetch ALL columns of one row (lazy scan + slice, so only that row is read)."""
    return pl.scan_parquet(DATA_PATH).slice(row_idx, 1).collect().row(0, named=True)


labels = get_search_index()


# ---------------------------------------------------------------------------
# Called on every keystroke by the search box
# ---------------------------------------------------------------------------
@st.cache_data(
    max_entries=512, show_spinner=False
)  # repeated/backspaced queries are instant
def _top_matches(query: str) -> list[tuple[str, int]]:
    matches = process.extract(
        query,
        labels,
        scorer=fuzz.partial_ratio,  # ~5x faster than WRatio, good for partial typing
        processor=utils.default_process,  # case/punctuation-insensitive
        score_cutoff=MIN_SCORE,
        limit=10,
    )  # -> list of (text, score, index)
    return [(text, idx) for text, _score, idx in matches]


def search_fn(searchterm: str) -> list[tuple[str, int]]:
    """Top 10 closest matches as (label shown, row position returned)."""
    query = searchterm.strip()
    if len(query) < MIN_CHARS:
        return []
    return _top_matches(query)


# ---------------------------------------------------------------------------
# Your recommendation function: replace the body with your real logic
# ---------------------------------------------------------------------------
@st.cache_data
def get_reco(item: dict) -> list[str]:
    """Receives the selected track (all columns) as a dict, returns a list of strings."""
    own = make_label(item)
    # Dummy logic: the 6 most similar entries
    matches = process.extract(
        own,
        labels,
        scorer=fuzz.WRatio,
        processor=utils.default_process,
        limit=7,
    )
    return [text for text, _score, _idx in matches if text != own][:6]


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
st.title("Search & Recommend")

selected_idx = st_searchbox(
    search_fn,
    placeholder="Search by track, artist or album...",
    label="Search",
    key="searchbox",
    clear_on_submit=False,
    debounce=DEBOUNCE_MS,
)

if selected_idx is not None:
    selected_item = get_track(selected_idx)

    st.divider()
    st.subheader(f"Recommendations for: {make_label(selected_item)}")

    recos = get_reco(selected_item)

    # Key includes the row position, so the multiselect resets on a new selection
    chosen = st.multiselect(
        "Pick the ones you want",
        options=recos,
        key=f"reco_{selected_idx}",
    )

    if chosen:
        st.success(f"You selected {len(chosen)}: {', '.join(chosen)}")
