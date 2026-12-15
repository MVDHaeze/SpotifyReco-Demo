import streamlit as st
from recommender import get_recommender, cached_search, cached_recs

get_recommender()
seeds = st.session_state.setdefault("seeds", {})


def add(uri, label):
    seeds[uri] = label


def remove(uri):
    seeds.pop(uri, None)


q = st.text_input("Search and add tracks", help="min. 3 characters")
if len(q.strip()) >= 3:
    for r in cached_search(q, 10).to_dicts():
        label = f"{r['track_name']} · {r['artist_name']} · {r['album_name']}"
        st.button(
            f"➕ {label}",
            key=f"add_{r['track_uri']}",
            on_click=add,
            args=(r["track_uri"], label),
        )

for uri, label in list(seeds.items()):
    st.button(f"✖ {label}", key=f"rm_{uri}", on_click=remove, args=(uri,))

if seeds:
    k = st.slider("Recommendations", 10, 500, 50)
    recs = cached_recs(tuple(sorted(seeds)), k)
    st.dataframe(recs.drop("track_uri"), hide_index=True)
