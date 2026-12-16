from pathlib import Path

# STREAMLIT
SEARCH_COLS = ["track_name", "artist_name", "album_name"]
SEP = " - "
PLAYLIST_NAME_COL = "stripped_name"
MIN_PLAYLISTS_PER_TRACK = 10
META_COLS = ("track_uri", "track_name", "artist_name", "album_name", "n_playlists")
MIN_QUERY_LEN = 3
SEARCH_RESULTS = 10
MIN_RECO = 10
MAX_RECS = 500
DEFAULT_RECS = 50

# MOTHERDUCK
DB_NAME = "pipe_test"
TRACKS_TABLE = "tracks"
PLAYLIST_TABLE = "playlists"
BLOB_TABLE = "index_blobs"
META_TABLE = "index_meta"
INFO_TABLE = "index_info"
ARRAYS = ("xt_indices", "xt_indptr", "pt_indices", "pt_indptr")
CHUNK_BYTES = 32 * 1024 * 1024
ZSTD_SUFFIX = ".zst"
FETCH_WORKERS = 4
FETCH_RETRIES = 5

# BUILD
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "db.duckdb"
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = BASE_DIR / ".cache"
XT_FILE = CACHE_DIR / "XT.npz"
META_FILE = CACHE_DIR / "meta.parquet"
INFO_FILE = CACHE_DIR / "info.json"
