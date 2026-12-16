import argparse
import time
import duckdb
import numpy as np
import polars as pl
from scipy import sparse
from sklearn.preprocessing import normalize
from src.constants import MIN_PLAYLISTS_PER_TRACK, TRACKS_TABLE
from src.build.index_store import load_index, publish_index, stored_fingerprint
from src.build.blob_utils import sorted_csr


def _pl(con, sql: str) -> pl.DataFrame:
    return con.sql(sql).pl()


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def fingerprint(con) -> dict:
    n_rows = con.execute(f"SELECT count(*) FROM {_q(TRACKS_TABLE)}").fetchall()[0][0]
    return {"min_playlists": int(MIN_PLAYLISTS_PER_TRACK), "n_rows": int(n_rows)}


def build_index(con):
    """Binary track x playlist matrix XT (csr) and track metadata."""
    t0 = time.perf_counter()
    links = _pl(
        con,
        f"""
        SELECT track_uri, playlist_id
        FROM (
            SELECT DISTINCT track_uri, pid AS playlist_id
            FROM (SELECT track_uri, UNNEST(playlist_id) AS pid FROM {_q(TRACKS_TABLE)})
        )
        QUALIFY count(*) OVER (PARTITION BY track_uri) >= {int(MIN_PLAYLISTS_PER_TRACK)}
    """,
    )

    tracks = (
        links.select("track_uri").unique(maintain_order=True).with_row_index("t_idx")
    )
    playlists = (
        links.select("playlist_id").unique(maintain_order=True).with_row_index("p_idx")
    )
    links = links.join(tracks, on="track_uri").join(playlists, on="playlist_id")

    n_t, n_p = tracks.height, playlists.height
    XT = sparse.csr_matrix(
        (
            np.ones(links.height, np.float32),
            (links["t_idx"].to_numpy(), links["p_idx"].to_numpy()),
        ),
        shape=(n_t, n_p),
    )

    names = _pl(
        con,
        f"""
        SELECT DISTINCT ON (track_uri) track_uri, track_name, artist_name, album_name
        FROM {_q(TRACKS_TABLE)}
    """,
    )

    meta = (
        tracks.join(names, on="track_uri", how="left")
        .sort("t_idx")
        .with_columns(pl.Series("n_playlists", XT.getnnz(axis=1).astype(np.int32)))
    )
    print(
        f"Built in {time.perf_counter() - t0:.1f}s: {n_t:,} tracks, {n_p:,} playlists, "
        f"{XT.nnz:,} links"
    )
    return XT, meta


def verify(con, XT: sparse.csr_matrix, meta: pl.DataFrame) -> None:
    """Load the published index back and compare it with a direct computation."""
    t0 = time.perf_counter()
    XTn, PT, meta2 = load_index(con)
    print(f"Load from target took {time.perf_counter() - t0:.1f}s")

    XT = sorted_csr(XT)
    ref = normalize(XT, norm="l2", axis=1, copy=True)
    ref_t = sorted_csr(ref.T)

    for name, got, want in (("XTn", XTn, ref), ("PT", PT, ref_t)):
        assert got.shape == want.shape, f"{name}: shape differs"
        assert np.array_equal(got.indptr, want.indptr), f"{name}: indptr differs"
        assert np.array_equal(got.indices, want.indices), f"{name}: indices differ"
        assert np.allclose(got.data, want.data, atol=1e-6), f"{name}: data differs"
    assert meta2["track_uri"].to_list() == meta["track_uri"].to_list(), "meta order"
    print("Verification OK")


def build_and_publish_index(src, tgt, force: bool = False) -> bool:
    """Build the index from `src` and publish it to `tgt`.

    Returns True if the index was (re)built, False if it was already up to date.
    """
    fp = fingerprint(src)
    if not force and stored_fingerprint(tgt) == fp:
        print("Index in target is already up to date (use --force to rebuild).")
        return False

    XT, meta = build_index(src)

    t0 = time.perf_counter()
    publish_index(tgt, XT, meta, fp)
    print(f"Published in {time.perf_counter() - t0:.1f}s")

    verify(tgt, XT, meta)
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--source", default="db.duckdb", help="database holding the tracks table"
    )
    ap.add_argument(
        "--target", default="md:spotify_demo", help="where the index is published"
    )
    ap.add_argument("--force", action="store_true", help="rebuild even if fresh")
    args = ap.parse_args()

    src_is_local = not args.source.startswith("md:")
    src = duckdb.connect(args.source, read_only=src_is_local)
    tgt = duckdb.connect(args.target)

    build_and_publish_index(src, tgt, args.force)


if __name__ == "__main__":
    main()
