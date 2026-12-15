from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "db.duckdb"
DATA_DIR = BASE_DIR / "data"

TRACKS_TABLE = "tracks"
PLAYLIST_TABLE = "playlists"

SEARCH_COLS = ["track_name", "artist_name", "album_name"]
SEP = " - "

PLAYLIST_NAME_COL = "stripped_name"
N_RECO = 10
MIN_PLAYLISTS_PER_TRACK = 10

CACHE_DIR = Path(__file__).resolve().parent / ".cache"
XT_FILE = CACHE_DIR / "XT.npz"
META_FILE = CACHE_DIR / "meta.parquet"
INFO_FILE = CACHE_DIR / "info.json"

BLOB_TABLE = "index_blobs"
META_TABLE = "index_meta"
INFO_TABLE = "index_info"
ARRAYS = ("xt_indices", "xt_indptr", "pt_indices", "pt_indptr")
CHUNK_BYTES = 32 * 1024 * 1024
