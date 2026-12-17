# 🎵  Spotify Recommendations Demo - Streamlit App

Live demo is available [here](https://spotifyreco-demo-h600.streamlit.app/)

## 🎯  App Goal

A small web app that generate song recommendations from a small selection of tracks: pick a few track, get a sorted list of recommendations, and export the top-*k* results as a playlist on your Spotify account (between 10 and 500).  
It is a follow-up/extension from [a course project I did in december 2026](https://github.com/anaHue/Info_H600_Project). This repo focuses more on serving it interactively: fast lookups from a cloud database and a simple UI with Spotify login and playlist export.  
Main challenge was to get something performing relatively fast on the 2.2m tracks available for selection and the computation needed for the recommendation. 

## 🖥️  Tech stack

- **[Streamlit](https://streamlit.io/)**: UI and hosting (Streamlit Community Cloud)
- **[DuckDB](https://duckdb.org/) / [MotherDuck](https://motherduck.com/)**: storage and querying of the precomputed track data
- **Parquet**: [source](https://github.com/anaHue/Info_H600_Project/tree/main/data/final) format for the data loaded into the database
- **Polars**: dataframe handling for recommendations
- **Spotify Web API (OAuth)**: user login and playlist creation

## 🔧 Setup

1. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

2. Create a `.env` file (local) or Streamlit secrets (deployed):

   ```env
   MOTHERDUCK_TOKEN=...
   SPOTIFY_CLIENT_ID=...
   SPOTIFY_CLIENT_SECRET=...
   SPOTIFY_REDIRECT_URI=...
   ```

3. Run the app:

   ```bash
   streamlit run app.py
   ```

If the `SPOTIFY_*` secrets are missing, the app still works but the export section shows a "not configured" message.

## 🎶 Spotify export

Exporting a playlist requires logging in with Spotify. The login button only appears when the secrets are configured, and the playlist name field only appears once you are authorized. Your seeds and added tracks are stored before the redirect and restored when you come back from Spotify.

## 🔂  Motherduck and DuckDB

Rebuilding the database on motherduck with `create_db.py` + token in .env
Parquet files come from [a previous repo I worked on](https://github.com/anaHue/Info_H600_Project/tree/main/data/final)

| Argument | Type | Default | What it does |
|---|---|---|---|
| `--force` | flag | off | Rebuild index even if fresh |
| `--skip-index` | flag | off | Only create base tables |
| `--compress` | flag | off | Add zstd copies of `xt_*` |
| `--keep-pt` | flag | off | Compress `pt_*` too |
| `--drop-old` | flag | off | Delete raw rows after compress |
| `--level` | int | `10` | zstd level (1-22) |
| `--legacy-xt` | flag | off | Also upload meta + COO XT |

Example:

```bash
python create_db.py --compress --level 15
```