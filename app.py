import streamlit as st
from rapidfuzz import fuzz, process, utils
from streamlit_searchbox import st_searchbox
from constants import DB_PATH, DATA_DIR
import duckdb
from get_reco import get_recommender
from timer import timer

import db_main as db

st.set_page_config(page_title="Search & Recommend", layout="centered")
 
labels, rowids = db.get_search_index()

@timer
@st.cache_data(max_entries=512, show_spinner=True)  # repeated queries are instant
def _get_top_matches(query: str) -> list[tuple[str, int]]:
    MIN_SCORE = 70 
    matches = process.extract(
        query,
        labels,
        scorer=fuzz.partial_ratio,        # fast and good for partial typing
        processor=utils.default_process,  # case/punctuation-insensitive
        score_cutoff=MIN_SCORE,
        limit=10,
    )  # -> list of (text, score, index)
    return [(text, rowids[idx]) for text, _score, idx in matches]

@timer
def search_terms(searchterm: str) -> list[tuple[str, int]]:
    """Top 10 closest matches as (label shown, rowid returned)."""
    query = searchterm.strip()
    MIN_CHARS = 3     
    if len(query) < MIN_CHARS:
        return []
    return _get_top_matches(query)


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
st.title("Search & Recommend")

selected_rowid = st_searchbox(
    search_terms,
    placeholder="Search by track, artist or album...",
    label="Search",
    key="searchbox",
    clear_on_submit=True,
)

if selected_rowid is not None:
    selected_item = db.get_track(selected_rowid)

    st.divider()
    st.subheader(f"Recommendations for: {db.make_label(selected_item)}")

    rec = get_recommender()

    query = st.text_input("Search a track")
    if query:
        results = rec.find_track(query, n=20)
        if results.is_empty():
            st.info("No track found (or it's in too few playlists).")
        else:
            rows = results.to_dicts()
            chosen = st.selectbox(
                "Pick a track", rows,
                format_func=lambda r: f"{r['track_name']} · {r['artist_name']} ({r['n_playlists']} playlists)",
            )
            k = st.slider("Number of recommendations", 5, 30, 10)
            recs = rec.similar_tracks(chosen["track_uri"], k=k)
            st.dataframe(recs.drop("track_uri"), hide_index=True)
            # get_img(recs)  # if it works with this DataFrame