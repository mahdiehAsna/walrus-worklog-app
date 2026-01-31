#!/usr/bin/env python3
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
DATA_DIR = os.path.join(BASE_DIR, "worklog-data")
LOG_FILE = os.path.join(DATA_DIR, "logs.jsonl")

# Ensure data dir exists
os.makedirs(DATA_DIR, exist_ok=True)

# Ensure local bin is on PATH for walrus/sui
os.environ["PATH"] = "/Users/mahdieh/.local/bin:" + os.environ.get("PATH", "")

FILENAME_SAFE = re.compile(r"[^a-zA-Z0-9_-]+")


def _run(cmd, timeout=120):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout), None
    except subprocess.TimeoutExpired as exc:
        return None, exc


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(text):
    text = text.strip().lower()
    text = FILENAME_SAFE.sub("-", text)[:48].strip("-")
    return text or "worklog"


def _read_logs(limit=50):
    if not os.path.exists(LOG_FILE):
        return []
    items = []
    with open(LOG_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return items[-limit:][::-1]


def _write_log(entry):
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=True) + "\n")


def _parse_json_maybe(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _compute_blob_id(filepath):
    proc, exc = _run(["walrus", "blob-id", "--json", filepath])
    if proc is None or proc.returncode != 0:
        return None, (proc.stderr.strip() if proc else str(exc))
    payload = _parse_json_maybe(proc.stdout.strip())
    if isinstance(payload, dict):
        return payload.get("blob_id") or payload.get("blobId"), None
    return None, None


def _lookup_object_id(blob_id):
    proc, exc = _run(["walrus", "list-blobs", "--json"], timeout=180)
    if proc is None or proc.returncode != 0:
        return None, (proc.stderr.strip() if proc else str(exc))
    payload = _parse_json_maybe(proc.stdout.strip())
    items = []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("blobs") or payload.get("items") or []
    for item in items:
        if not isinstance(item, dict):
            continue
        bid = item.get("blob_id") or item.get("blobId")
        if bid == blob_id:
            return item.get("blob_object_id") or item.get("blobObjectId"), None
    return None, None


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path, content_type):
        try:
            with open(path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except FileNotFoundError:
            self.send_error(404, "Not found")

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/logs":
            self._send_json(200, {"items": _read_logs()})
            return
        if parsed.path == "/api/active-address":
            proc, exc = _run(["sui", "client", "active-address"])
            if proc is None:
                self._send_json(500, {"error": str(exc)})
                return
            if proc.returncode != 0:
                self._send_json(500, {"error": proc.stderr.strip() or "Failed to fetch address"})
                return
            self._send_json(200, {"address": proc.stdout.strip()})
            return

        # Static files
        if parsed.path == "/" or parsed.path == "":
            self._send_file(os.path.join(PUBLIC_DIR, "index.html"), "text/html; charset=utf-8")
            return
        if parsed.path == "/app.js":
            self._send_file(os.path.join(PUBLIC_DIR, "app.js"), "application/javascript")
            return
        if parsed.path == "/styles.css":
            self._send_file(os.path.join(PUBLIC_DIR, "styles.css"), "text/css; charset=utf-8")
            return

        self.send_error(404, "Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/store":
            self.send_error(404, "Not found")
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON"})
            return

        text = (body.get("text") or "").strip()
        title = (body.get("title") or "").strip()
        epochs = body.get("epochs") or 3

        if not text:
            self._send_json(400, {"error": "Text is required"})
            return

        try:
            epochs = int(epochs)
        except (ValueError, TypeError):
            self._send_json(400, {"error": "Epochs must be a number"})
            return
        if epochs <= 0:
            self._send_json(400, {"error": "Epochs must be > 0"})
            return

        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y%m%d-%H%M%S")
        slug = _safe_slug(title or text[:32])
        filename = f"{stamp}-{slug}.txt"
        filepath = os.path.join(DATA_DIR, filename)

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(text + "\n")

        # Store blob on Walrus
        proc, timeout_exc = _run(
            ["walrus", "store", "--epochs", str(epochs), "--json", filepath],
            timeout=300,
        )
        walrus_stdout = ""
        walrus_stderr = ""
        returncode = 1
        if proc is not None:
            walrus_stdout = proc.stdout.strip()
            walrus_stderr = proc.stderr.strip()
            returncode = proc.returncode
        elif timeout_exc is not None:
            walrus_stderr = f"Timed out after {timeout_exc.timeout}s waiting for walrus store"
            returncode = 124

        blob_id = None
        object_id = None
        payload = _parse_json_maybe(walrus_stdout) or _parse_json_maybe(walrus_stderr)
        if isinstance(payload, dict):
            blob_id = payload.get("blob_id") or payload.get("blobId")
            object_id = payload.get("blob_object_id") or payload.get("blobObjectId")

        entry = {
            "timestamp": _now_iso(),
            "title": title,
            "text": text,
            "file": filename,
            "epochs": epochs,
            "blob_id": blob_id,
            "blob_object_id": object_id,
            "walrus_stdout": walrus_stdout,
            "walrus_stderr": walrus_stderr,
            "walrus_status": returncode,
        }

        blob_id_err = None
        object_id_err = None
        if not blob_id:
            blob_id, blob_id_err = _compute_blob_id(filepath)
        if blob_id and not object_id:
            object_id, object_id_err = _lookup_object_id(blob_id)
        entry["blob_id"] = blob_id
        entry["blob_object_id"] = object_id
        entry["blob_id_err"] = blob_id_err
        entry["blob_object_id_err"] = object_id_err

        # Set metadata attributes if we have a blob object id
        attr_status = None
        attr_stdout = ""
        attr_stderr = ""
        if object_id:
            worklog_id = f"worklog-{stamp}"
            display_title = f"{worklog_id} {now.strftime('%Y-%m-%d')}"
            attr_proc, attr_timeout = _run(
                [
                    "walrus",
                    "set-blob-attribute",
                    object_id,
                    "--attr",
                    "title",
                    display_title,
                    "--attr",
                    "worklog_id",
                    worklog_id,
                    "--attr",
                    "date_utc",
                    now.strftime("%Y-%m-%d"),
                    "--attr",
                    "filename",
                    filename,
                ],
                timeout=120,
            )
            if attr_proc is not None:
                attr_status = attr_proc.returncode
                attr_stdout = attr_proc.stdout.strip()
                attr_stderr = attr_proc.stderr.strip()
            elif attr_timeout is not None:
                attr_status = 124
                attr_stderr = f"Timed out after {attr_timeout.timeout}s waiting for set-blob-attribute"

        entry["attr_status"] = attr_status
        entry["attr_stdout"] = attr_stdout
        entry["attr_stderr"] = attr_stderr
        entry["worklog_id"] = f"worklog-{stamp}"

        _write_log(entry)

        if returncode != 0:
            hint = None
            if "No object changes in transaction response" in walrus_stderr:
                hint = "Sui RPC may be behind; retry or switch to a different mainnet RPC endpoint."
            elif returncode == 124:
                hint = "Walrus store timed out; try again or check RPC connectivity."
            self._send_json(500, {"error": "Walrus store failed", "details": entry, "hint": hint})
            return

        self._send_json(200, {"ok": True, "entry": entry})


def main():
    host = "127.0.0.1"
    port = 4317
    server = HTTPServer((host, port), Handler)
    print(f"Worklog server running at http://{host}:{port}")
    print("Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
