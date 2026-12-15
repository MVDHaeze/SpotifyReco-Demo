from pathlib import Path
import duckdb

def create_db(db_loc, data_dir):
    db_loc, data_dir = Path(db_loc), Path(data_dir)
    con = duckdb.connect(str(db_loc))
    for file in data_dir.glob("*parquet"):
        con.execute(f"""
            CREATE TABLE IF NOT EXISTS {file.stem.split('.')[0]} AS
            SELECT * FROM read_parquet('{file}');
        """)
    con.close()

if __name__ == "__main__":
    base = Path(__file__).parent
    create_db(base / "db.duckdb", base / "data")