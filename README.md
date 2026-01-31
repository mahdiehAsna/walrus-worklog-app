# Walrus Worklog App

Tiny local web app to store proof‑of‑worklog entries on Walrus mainnet.

## What it does
- Runs a small local UI at `http://127.0.0.1:4317`
- Stores each entry as a Walrus blob
- Writes a local log to `worklog-data/logs.jsonl`
- Sets metadata attributes on the blob (title, worklog_id, date_utc, filename)

## Prereqs
- macOS (Apple Silicon)
- `sui`, `walrus`, `site-builder` installed via `suiup`
- Sui wallet funded with SUI/WAL

## Run
```bash
python3 /Users/mahdieh/Desktop/walrus/worklog-app/server.py
```
Open:
```
http://127.0.0.1:4317
```

## Notes
- Mainnet fees apply.
- If you see RPC sync errors, retry or switch to another mainnet RPC.

## Structure
- `server.py` — local HTTP server + Walrus CLI calls
- `public/` — UI (HTML/CSS/JS)
- `worklog-data/` — local logs + stored text files (gitignored)
