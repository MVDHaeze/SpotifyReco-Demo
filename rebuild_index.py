"""One-off migration: shrink the index stored in MotherDuck.

* xt_indices / xt_indptr are re-stored zstd-compressed as "<name>.zst"
  (each chunk compressed independently, so the app decompresses in parallel)
* pt_* are not needed any more (the app transposes XTn locally); with
  --drop-old they are deleted, as are the old uncompressed xt_* rows.

Usage:
    MOTHERDUCK_TOKEN=... python rebuild_index.py            # add compressed copies
    MOTHERDUCK_TOKEN=... python rebuild_index.py --drop-old  # ...and remove old rows
Needs: pip install zstandard
"""

import argparse
import os
from concurrent.futures import ThreadPoolExecutor

import duckdb
import zstandard

from constants import *


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", type=int, default=12, help="zstd level (1-22)")
    ap.add_argument("--keep-pt", action="store_true", help="also store pt_* compressed")
    ap.add_argument("--drop-old", action="store_true", help="delete superseded rows")
    args = ap.parse_args()

    con = duckdb.connect(
        f"md:spotify_demo?motherduck_token={os.environ['MOTHERDUCK_TOKEN']}"
    )
    present = {
        r[0] for r in con.execute(f"SELECT DISTINCT name FROM {BLOB_TABLE}").fetchall()
    }
    todo = [n for n in ARRAYS if n in present and (args.keep_pt or n.startswith("xt_"))]

    def compress(piece: bytes) -> bytes:
        return zstandard.ZstdCompressor(level=args.level).compress(piece)

    for name in todo:
        rows = con.execute(
            f"SELECT data FROM {BLOB_TABLE} WHERE name = ? ORDER BY chunk", [name]
        ).fetchall()
        raw = b"".join(r[0] for r in rows)
        pieces = [raw[i : i + CHUNK_BYTES] for i in range(0, len(raw), CHUNK_BYTES)]
        with ThreadPoolExecutor() as ex:
            packed = list(ex.map(compress, pieces))

        dec = zstandard.ZstdDecompressor()
        assert (
            b"".join(dec.decompress(p) for p in packed) == raw
        ), f"verify failed: {name}"

        target = name + ZSTD_SUFFIX
        con.execute(f"DELETE FROM {BLOB_TABLE} WHERE name = ?", [target])
        con.executemany(
            f"INSERT INTO {BLOB_TABLE} (name, chunk, data) VALUES (?, ?, ?)",
            [(target, i, p) for i, p in enumerate(packed)],
        )
        print(f"{name}: {len(raw)/1e6:.1f} MB -> {sum(map(len, packed))/1e6:.1f} MB")

    if args.drop_old:
        old = list(todo)
        if not args.keep_pt:
            old += [n for n in ARRAYS if n.startswith("pt_")]
        for n in old:
            con.execute(f"DELETE FROM {BLOB_TABLE} WHERE name = ?", [n])
        print("deleted:", old)


if __name__ == "__main__":
    main()
