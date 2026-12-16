| Command | What it does |
|---|---|
| `python create_db.py` | Base tables + index (skipped if fresh) |
| `python create_db.py --force --compress` | Rebuild, then add zstd copies |
| `python create_db.py --skip-index` | Base tables only |