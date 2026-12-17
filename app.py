import streamlit as st
from src.constants import DEFAULT_RECS_N, MAX_RECS_N, MIN_QUERY_LEN, SEARCH_RESULTS_N
from src.components.recommender import cached_recs, cached_search, get_recommender
from src.components.spotify_export import (
    export_playlist,
    handle_callback,
    is_authorized,
    is_configured,
    login_url,
)
from src.utils.helpers import toggle, remove, run

handle_callback()
rec = get_recommender()
seeds = st.session_state.setdefault("seeds", {})
st.session_state.setdefault("run_seeds", None)

if msg := st.session_state.pop("spotify_error", None):
    st.error(msg)

search_query = st.text_input(
    "Search and add tracks", help=f"min. {MIN_QUERY_LEN} characters"
)

if "added_uris" not in st.session_state:
    st.session_state.added_uris = set()


if len(search_query.strip()) >= MIN_QUERY_LEN:
    for r in cached_search(search_query.strip(), SEARCH_RESULTS_N).to_dicts():
        uri = r["track_uri"]
        label = f"{r['track_name']} · {r['artist_name']} · {r['album_name']}"
        added = uri in st.session_state.added_uris

        st.button(
            f"{'✅' if added else '⬜'} {label}",
            key=f"add_{uri}",
            on_click=toggle,
            args=(seeds, uri, label),
            type="secondary",
        )

if seeds:
    st.subheader("Selected tracks")
    for uri, label in list(seeds.items()):
        st.button(
            f"✖ {label}",
            key=f"rm_{uri}",
            on_click=remove,
            args=(
                seeds,
                uri,
            ),
        )

    st.button("Get recommendations", type="primary", on_click=run, args=(seeds,))

run_seeds = st.session_state["run_seeds"]
if run_seeds is not None and seeds:
    if run_seeds != tuple(sorted(seeds)):
        st.info("Selection changed — click **Get recommendations** to refresh.")
    N = st.slider("Recommendations", 10, MAX_RECS_N, DEFAULT_RECS_N)

    with st.spinner("Loading index…" if not rec.ready else "Computing…"):
        recs = cached_recs(run_seeds)

    if recs.height:
        top = recs.row(0, named=True)
        st.success(
            f"Top recommendation: **{top['track_name']}** · {top['artist_name']} "
            f"· {top['album_name']} (score {top['score']:.2f})",
        )
    st.dataframe(recs.head(N).drop("track_uri"), hide_index=True)

    st.divider()

    uris = recs.head(N)["track_uri"].to_list()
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
        st.caption(
            "Opens Spotify to identify yourself, you come back here after it is done"
        )

    elif st.button("Export to Spotify", type="primary", disabled=not uris):
        name = st.text_input("Playlist name", value="My recommendations")
        with st.spinner("Creating playlist..."):
            try:
                url = export_playlist(name, uris)
                st.success(f"Exported {len(uris)} tracks.")
                st.link_button("Open in Spotify", url)
            except Exception as e:
                st.error(f"Export failed: {e}")
