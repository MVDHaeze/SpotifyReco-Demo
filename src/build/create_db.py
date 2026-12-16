import os
import argparse
from pathlib import Path
import duckdb
import numpy as np
import pandas as pd
from dotenv import load_dotenv
from scipy.sparse import csr_matrix
from src.constants import *
from src.build.index_build import build_and_publish_index
from src.build.index_compress import compress_index


def connect():
    load_dotenv(".env")
    auth = os.getenv("MOTHERDUCK_TOKEN")
    if not auth:
        raise SystemExit("Set MOTHERDUCK_TOKEN (env var or .env file).")
    return duckdb.connect(f"md:?motherduck_token={auth}")


def create_database(con, db_name=DB_NAME):
    con.execute(f"CREATE DATABASE IF NOT EXISTS {db_name}")


def load_parquet_tables(con, data_dir, db_name=DB_NAME):
    for file in Path(data_dir).glob("*parquet"):
        table = file.stem.split(".")[0]
        con.execute(f"""
            CREATE TABLE IF NOT EXISTS {db_name}.main.{table} AS
            SELECT * FROM read_parquet('{file.as_posix()}');
        """)


def load_meta(con, meta_path, db_name=DB_NAME):
    con.execute(f"""
        CREATE TABLE IF NOT EXISTS {db_name}.main.meta AS
        SELECT * FROM read_parquet('{Path(meta_path).as_posix()}');
    """)


def read_xt(npz_path) -> csr_matrix:
    d = np.load(npz_path)
    return csr_matrix((d["data"], d["indices"], d["indptr"]), shape=d["shape"])


def load_xt(con, X: csr_matrix, db_name=DB_NAME):
    coo = X.tocoo()
    df = pd.DataFrame({"i": coo.row, "j": coo.col, "v": coo.data})
    con.register("df", df)
    con.execute(f"CREATE OR REPLACE TABLE {db_name}.main.XT AS SELECT * FROM df")
    con.unregister("df")


def load_xt_shape(con, X: csr_matrix, db_name=DB_NAME):
    con.execute(
        f"""
        CREATE OR REPLACE TABLE {db_name}.main.XT_shape AS
        SELECT ? AS n_rows, ? AS n_cols
        """,
        [int(X.shape[0]), int(X.shape[1])],
    )


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="rebuild index even if fresh")
    ap.add_argument("--skip-index", action="store_true", help="only create base tables")
    ap.add_argument("--compress", action="store_true", help="add zstd copies of xt_*")
    ap.add_argument("--keep-pt", action="store_true", help="compress pt_* too")
    ap.add_argument(
        "--drop-old", action="store_true", help="delete raw rows after compress"
    )
    ap.add_argument("--level", type=int, default=10, help="zstd level (1-22)")
    ap.add_argument(
        "--legacy-xt", action="store_true", help="also upload meta + COO XT"
    )
    return ap.parse_args()


def main():
    args = parse_args()
    con = connect()
    create_database(con)
    load_parquet_tables(con, DATA_DIR)
    if args.legacy_xt:
        load_meta(con, META_FILE)
        X = read_xt(XT_FILE)
        load_xt(con, X)
        load_xt_shape(con, X)
    if not args.skip_index:
        build_and_publish_index(con, con, args.force)
    if args.compress:
        compress_index(con, args.level, args.keep_pt, args.drop_old)
    con.close()


if __name__ == "__main__":
    main()
