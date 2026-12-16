import argparse
import os
import random
import sys
import time

import duckdb
import zstandard

from src.constants import *
from src.build.blob_utils import put_chunk, delete_blob, chunk_numbers, get_chunk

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


def compress_index(con, level: int = 10, keep_pt: bool = False, drop_old: bool = False):
    """Store the xt_* (and optionally pt_*) blobs zstd-compressed in `con`."""
    args = argparse.Namespace(level=level, keep_pt=keep_pt, drop_old=drop_old)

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
        chunks = chunk_numbers(con, name)
        retry(lambda: delete_blob(con, target))

        raw_total = packed_total = 0
        for c in chunks:
            raw = retry(lambda: get_chunk(con, name, c))
            packed = cctx.compress(raw)
            assert dctx.decompress(packed) == raw, f"verify failed: {name} chunk {c}"
            retry(lambda: put_chunk(con, target, c, packed))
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
            retry(lambda: delete_blob(con, n))
            print("deleted:", n)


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
    compress_index(con, args.level, args.keep_pt, args.drop_old)


if __name__ == "__main__":
    main()
