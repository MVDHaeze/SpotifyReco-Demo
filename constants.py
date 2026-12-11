from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "db.duckdb"
DATA_DIR = BASE_DIR / "data"

TRACKS_TABLE = "tracks"
PLAYLIST_TABLE = "playlists"

SEARCH_COLS = ["track_name", "artist_name", "album_name"]
SEP = " - "

PLAYLIST_NAME_COL = "stripped_name" 
FEATURE_MAP = {
    "danceability": "avg_danceability",
    "energy": "avg_energy",
    "valence": "avg_valence",
}
N_RECO = 10