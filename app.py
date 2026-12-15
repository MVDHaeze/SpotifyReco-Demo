import streamlit as st

from constants import DEFAULT_RECS, MAX_RECS, MIN_QUERY_LEN, SEARCH_RESULTS
from recommender import cached_recs, cached_search, get_recommender

rec = get_recommender()  # cached singleton: meta only at boot, index in background
seeds = st.session_state.setdefault("seeds", {})
st.session_state.setdefault("run_seeds", None)  # seed set used for the last click


def add(uri, label):
    seeds[uri] = label


def remove(uri):
    seeds.pop(uri, None)


def run():
    st.session_state["run_seeds"] = tuple(sorted(seeds))


q = st.text_input("Search and add tracks", help=f"min. {MIN_QUERY_LEN} characters")

if "added_uris" not in st.session_state:
    st.session_state.added_uris = set()


def add_and_mark(uri, label):
    add(uri, label)  # your existing callback
    st.session_state.added_uris.add(uri)


if len(q.strip()) >= MIN_QUERY_LEN:
    for r in cached_search(q.strip(), SEARCH_RESULTS).to_dicts():
        uri = r["track_uri"]
        label = f"{r['track_name']} · {r['artist_name']} · {r['album_name']}"
        added = uri in st.session_state.added_uris

        st.button(
            f"{'✅' if added else '➕'} {label}",
            key=f"add_{uri}",
            on_click=add_and_mark,
            args=(uri, label),
            disabled=added,  # optional: prevents double-adding
        )

if seeds:
    st.subheader("Selected tracks")
    for uri, label in list(seeds.items()):
        st.button(f"✖ {label}", key=f"rm_{uri}", on_click=remove, args=(uri,))

    st.button("Get recommendations", type="primary", on_click=run)

run_seeds = st.session_state["run_seeds"]
if run_seeds is not None and seeds:
    if run_seeds != tuple(sorted(seeds)):
        st.info("Selection changed — click **Get recommendations** to refresh.")

    k = st.slider("Recommendations", 10, MAX_RECS, DEFAULT_RECS)

    # first click only: waits for the background index load (if still running)
    with st.spinner("Loading index…" if not rec.ready else "Computing…"):
        recs = cached_recs(run_seeds)  # computed once per seed set

    if recs.height:
        top = recs.row(0, named=True)
        st.success(
            f"Top recommendation: **{top['track_name']}** · {top['artist_name']} "
            f"· {top['album_name']} (score {top['score']:.2f})"
        )
    st.dataframe(recs.head(k).drop("track_uri"), hide_index=True)
