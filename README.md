Rebuilding the database on motherduck with `create_db.py`

| Argument | Type | Default | What it does |
|---|---|---|---|
| `--force` | flag | off | Rebuild index even if fresh |
| `--skip-index` | flag | off | Only create base tables |
| `--compress` | flag | off | Add zstd copies of `xt_*` |
| `--keep-pt` | flag | off | Compress `pt_*` too |
| `--drop-old` | flag | off | Delete raw rows after compress |
| `--level` | int | `10` | zstd level (1-22) |
| `--legacy-xt` | flag | off | Also upload meta + COO XT |