from pathlib import Path

BLOB_TABLE = "index_blobs"
META_TABLE = "index_meta"
INFO_TABLE = "index_info"
ARRAYS = ("xt_indices", "xt_indptr", "pt_indices", "pt_indptr")
CHUNK_BYTES = 32 * 1024 * 1024  # raw (uncompressed) bytes per chunk

# Blobs compressed with zstd are stored under "<array name>.zst"
ZSTD_SUFFIX = ".zst"
FETCH_WORKERS = 4  # parallel array downloads, one query each (max 4 arrays)
FETCH_RETRIES = (
    5  # retries (exponential backoff) on RESOURCE_EXHAUSTED / transient errors
)

# local on-disk copy of the decoded index (makes restarts near-instant)
CACHE_DIR = Path(__file__).resolve().parent / ".cache"

# only the columns the app needs (keeps the boot download small)
META_COLS = ("track_uri", "track_name", "artist_name", "album_name", "n_playlists")

MIN_QUERY_LEN = 3
SEARCH_RESULTS = 10
MAX_RECS = 500
DEFAULT_RECS = 50
