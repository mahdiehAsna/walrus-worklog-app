# Sealboard

A tiny Linear‑lite ticket board backed by Walrus mainnet. Create tickets, update status, and keep immutable history with a fast, optimistic UI.

## What it does
- Local web UI at `http://127.0.0.1:4317`
- Tickets with title, description, status, tags, priority
- Immutable history: each update writes a new Walrus blob
- Optimistic UI: tickets appear instantly and sync in the background
- Local index at `worklog-data/tickets.json`
- History log at `worklog-data/tickets-history.jsonl`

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
- If you see RPC sync errors, the UI will show `queued/syncing/confirmed/failed` as Walrus catches up.

## Structure
- `server.py` — local HTTP server + Walrus CLI calls + background sync worker
- `public/` — UI (HTML/CSS/JS)
- `worklog-data/` — local logs + stored ticket blobs (gitignored)
