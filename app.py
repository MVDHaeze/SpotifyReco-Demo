import streamlit as st
from src.constants import DEFAULT_RECS, MAX_RECS, MIN_QUERY_LEN, SEARCH_RESULTS
from src.components.recommender import cached_recs, cached_search, get_recommender
from src.components.spotify_export import (
    export_playlist,
    handle_callback,
    is_authorized,
    is_configured,
    login_url,
)

handle_callback()  # finishes the Spotify login (and restores the selection) after the redirect

rec = get_recommender()  # cached singleton: meta only at boot, index in background
seeds = st.session_state.setdefault("seeds", {})
st.session_state.setdefault("run_seeds", None)  # seed set used for the last click

if msg := st.session_state.pop("spotify_error", None):
    st.error(msg)


def add(uri, label):
    seeds[uri] = label


def remove(uri):
    seeds.pop(uri, None)
    st.session_state.added_uris.discard(uri)  # keep the ✅/⬜ toggle in sync


def run():
    st.session_state["run_seeds"] = tuple(sorted(seeds))


q = st.text_input("Search and add tracks", help=f"min. {MIN_QUERY_LEN} characters")

if "added_uris" not in st.session_state:
    st.session_state.added_uris = set()


def toggle(uri, label):
    if uri in st.session_state.added_uris:
        remove(uri)
    else:
        add(uri, label)
        st.session_state.added_uris.add(uri)


if len(q.strip()) >= MIN_QUERY_LEN:
    for r in cached_search(q.strip(), SEARCH_RESULTS).to_dicts():
        uri = r["track_uri"]
        label = f"{r['track_name']} · {r['artist_name']} · {r['album_name']}"
        added = uri in st.session_state.added_uris

        st.button(
            f"{'✅' if added else '⬜'} {label}",
            key=f"add_{uri}",
            on_click=toggle,
            args=(uri, label),
            type="secondary",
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
            f"· {top['album_name']} (score {top['score']:.2f})",
        )
    st.dataframe(recs.head(k).drop("track_uri"), hide_index=True)

    # ---- Spotify export (inside the results block: needs recs and k) ----
    st.divider()

    uris = recs.head(k)["track_uri"].to_list()
    if not is_configured():
        st.info("Spotify export is not configured (missing SPOTIFY_* secrets).")
    elif not is_authorized():
        st.link_button(
            "Log in with Spotify to export",
            login_url(
                {
                    "seeds": dict(seeds),
                    "added_uris": set(st.session_state.added_uris),
                    "run_seeds": run_seeds,
                }
            ),
            type="primary",
        )
        st.caption("Opens Spotify; you come back here with your selection restored.")

    elif st.button("Export to Spotify", type="primary", disabled=not uris):
        name = st.text_input("Playlist name", value="My recommendations")
        with st.spinner("Creating playlist..."):
            try:
                url = export_playlist(name, uris)
                st.success(f"Exported {len(uris)} tracks.")
                st.link_button("Open in Spotify", url)
            except Exception as e:
                st.error(f"Export failed: {e}")
