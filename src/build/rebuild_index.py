"""One-off migration: shrink the index stored in MotherDuck.

* xt_indices / xt_indptr are re-stored zstd-compressed as "<name>.zst",
  chunk by chunk (same chunk numbers as the raw rows, each compressed independently).
* pt_* are not needed by the app any more (it transposes XTn locally).
  With --drop-old the old raw xt_* rows and the pt_* rows are deleted.

Usage (Windows PowerShell: $env:MOTHERDUCK_TOKEN="..."):
    export MOTHERDUCK_TOKEN=...
    python rebuild_index.py             # step 1: add compressed copies (safe)
    python rebuild_index.py --drop-old  # step 2: remove superseded rows
Needs: pip install zstandard duckdb
"""

import argparse
import os
import random
import sys
import time

import duckdb
import zstandard

from src.constants import *

RETRIES = 6


def retry(fn):
    for i in range(RETRIES):
        try:
            return fn()
        except duckdb.Error as e:
            if i == RETRIES - 1:
                raise
            wait = 1.0 * 2**i + random.random()
            print(f"  ! {str(e)[:120]} -> retry in {wait:.0f}s", flush=True)
            time.sleep(wait)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", type=int, default=10, help="zstd level (1-22)")
    ap.add_argument("--keep-pt", action="store_true", help="also store pt_* compressed")
    ap.add_argument("--drop-old", action="store_true", help="delete superseded rows")
    args = ap.parse_args()

    token = os.environ.get("MOTHERDUCK_TOKEN")
    if not token:
        sys.exit("Set the MOTHERDUCK_TOKEN environment variable first.")

    con = duckdb.connect(f"md:spotify_demo?motherduck_token={token}")

    cols = [r[0] for r in con.execute(f"DESCRIBE {BLOB_TABLE}").fetchall()]
    print(f"{BLOB_TABLE} columns: {cols}")
    if not {"name", "chunk", "data"} <= set(cols):
        sys.exit(
            f"Expected columns name, chunk, data but found {cols}; adjust the script."
        )

    present = {
        r[0] for r in con.execute(f"SELECT DISTINCT name FROM {BLOB_TABLE}").fetchall()
    }
    print("blobs present:", sorted(present))
    todo = [n for n in ARRAYS if n in present and (args.keep_pt or n.startswith("xt_"))]
    if not todo:
        print("Nothing to compress (already migrated?).")

    cctx = zstandard.ZstdCompressor(level=args.level)
    dctx = zstandard.ZstdDecompressor()

    for name in todo:
        target = name + ZSTD_SUFFIX
        chunks = [
            r[0]
            for r in con.execute(
                f"SELECT chunk FROM {BLOB_TABLE} WHERE name = ? ORDER BY chunk", [name]
            ).fetchall()
        ]
        retry(lambda: con.execute(f"DELETE FROM {BLOB_TABLE} WHERE name = ?", [target]))

        raw_total = packed_total = 0
        for c in chunks:
            raw = retry(
                lambda: con.execute(
                    f"SELECT data FROM {BLOB_TABLE} WHERE name = ? AND chunk = ?",
                    [name, c],
                ).fetchone()[0]
            )
            packed = cctx.compress(raw)
            assert dctx.decompress(packed) == raw, f"verify failed: {name} chunk {c}"
            retry(
                lambda: con.execute(
                    f"INSERT INTO {BLOB_TABLE} (name, chunk, data) VALUES (?, ?, ?)",
                    [target, c, packed],
                )
            )
            raw_total += len(raw)
            packed_total += len(packed)
            print(
                f"  {name} chunk {c}: {len(raw)/1e6:.1f} -> {len(packed)/1e6:.1f} MB",
                flush=True,
            )
        print(f"{name}: {raw_total/1e6:.1f} MB -> {packed_total/1e6:.1f} MB")

    if args.drop_old:
        old = list(todo)
        if not args.keep_pt:
            old += [n for n in ARRAYS if n.startswith("pt_") and n in present]
        for n in old:
            # only delete a raw array if its compressed copy exists (or it's a pt_* array)
            if not n.startswith("pt_"):
                have = con.execute(
                    f"SELECT count(*) FROM {BLOB_TABLE} WHERE name = ?",
                    [n + ZSTD_SUFFIX],
                ).fetchone()[0]
                if not have:
                    print(f"skip deleting {n}: no compressed copy found")
                    continue
            retry(lambda: con.execute(f"DELETE FROM {BLOB_TABLE} WHERE name = ?", [n]))
            print("deleted:", n)


if __name__ == "__main__":
    main()
