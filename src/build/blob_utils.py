from scipy import sparse
from src.constants import *


def sorted_csr(M) -> sparse.csr_matrix:
    M = M.tocsr()
    M.sort_indices()
    return M


def put_chunk(con, name: str, chunk: int, data: bytes) -> None:
    con.execute(
        f"INSERT INTO {BLOB_TABLE} (name, chunk, data) VALUES (?, ?, ?)",
        [name, chunk, data],
    )


def delete_blob(con, name: str) -> None:
    con.execute(f"DELETE FROM {BLOB_TABLE} WHERE name = ?", [name])


def chunk_numbers(con, name: str) -> list:
    return [
        r[0]
        for r in con.execute(
            f"SELECT chunk FROM {BLOB_TABLE} WHERE name = ? ORDER BY chunk", [name]
        ).fetchall()
    ]


def get_chunk(con, name: str, chunk: int) -> bytes:
    return con.execute(
        f"SELECT data FROM {BLOB_TABLE} WHERE name = ? AND chunk = ?", [name, chunk]
    ).fetchone()[0]


def get_blob_bytes(con, name: str) -> bytes:
    rows = con.execute(
        f"SELECT data FROM {BLOB_TABLE} WHERE name = ? ORDER BY chunk", [name]
    ).fetchall()
    return b"".join(r[0] for r in rows)
