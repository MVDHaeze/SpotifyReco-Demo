import duckdb
from dotenv import load_dotenv
import os
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix

load_dotenv(".env")

con = duckdb.connect(f"md:?motherduck_token={os.getenv("MOTHERDUCK_TOKEN")}")
con.sql("CREATE DATABASE IF NOT EXISTS spotify_demo FROM 'db.duckdb'")

con.sql(
    "CREATE TABLE IF NOT EXISTS spotify_demo.main.meta AS FROM '.cache/meta.parquet'"
)


d = np.load(".cache/XT.npz")
X = csr_matrix((d["data"], d["indices"], d["indptr"]), shape=d["shape"])

coo = X.tocoo()

df = pd.DataFrame({"i": coo.row, "j": coo.col, "v": coo.data})

con.sql("CREATE OR REPLACE TABLE spotify_demo.main.XT AS FROM df")

con.sql(
    """
    CREATE OR REPLACE TABLE spotify_demo.main.XT_shape AS
    SELECT ? AS n_rows, ? AS n_cols
""",
    params=[X.shape[0], X.shape[1]],
)
