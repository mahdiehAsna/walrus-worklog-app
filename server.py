#!/usr/bin/env python3
import json
import os
import re
import subprocess
import uuid
import threading
import queue as queue_lib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
DATA_DIR = os.path.join(BASE_DIR, "worklog-data")
INDEX_FILE = os.path.join(DATA_DIR, "tickets.json")
HISTORY_FILE = os.path.join(DATA_DIR, "tickets-history.jsonl")

# Ensure data dir exists
os.makedirs(DATA_DIR, exist_ok=True)

# Ensure local bin is on PATH for walrus/sui
os.environ["PATH"] = "/Users/mahdieh/.local/bin:" + os.environ.get("PATH", "")

FILENAME_SAFE = re.compile(r"[^a-zA-Z0-9_-]+")
INDEX_LOCK = threading.Lock()
JOB_QUEUE = queue_lib.Queue()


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
    return text or "ticket"


def _read_index():
    if not os.path.exists(INDEX_FILE):
        return {"tickets": {}}
    with open(INDEX_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {"tickets": {}}


def _write_index(data):
    with open(INDEX_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=True, indent=2)


def _append_history(entry):
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=True) + "\n")


def _update_ticket(ticket_id, updater):
    with INDEX_LOCK:
        index = _read_index()
        ticket = index.get("tickets", {}).get(ticket_id)
        if ticket is None:
            return None
        updated = updater(ticket)
        index.setdefault("tickets", {})
        index["tickets"][ticket_id] = updated
        _write_index(index)
        return updated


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


def _store_ticket_blob(ticket, epochs):
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    slug = _safe_slug(ticket.get("title") or ticket.get("id"))
    filename = f"{stamp}-{slug}.json"
    filepath = os.path.join(DATA_DIR, filename)

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(ticket, f, ensure_ascii=True, indent=2)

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

    payload = _parse_json_maybe(walrus_stdout) or _parse_json_maybe(walrus_stderr)
    blob_id = None
    object_id = None
    if isinstance(payload, dict):
        blob_id = payload.get("blob_id") or payload.get("blobId")
        object_id = payload.get("blob_object_id") or payload.get("blobObjectId")

    blob_id_err = None
    object_id_err = None
    if not blob_id:
        blob_id, blob_id_err = _compute_blob_id(filepath)
    if blob_id and not object_id:
        object_id, object_id_err = _lookup_object_id(blob_id)

    attr_status = None
    attr_stdout = ""
    attr_stderr = ""
    if object_id:
        tags = ",".join(ticket.get("tags") or [])
        attr_proc, attr_timeout = _run(
            [
                "walrus",
                "set-blob-attribute",
                object_id,
                "--attr",
                "title",
                ticket.get("title") or "Untitled",
                "--attr",
                "ticket_id",
                ticket.get("id"),
                "--attr",
                "status",
                ticket.get("status"),
                "--attr",
                "priority",
                ticket.get("priority"),
                "--attr",
                "updated_at",
                ticket.get("updated_at"),
                "--attr",
                "tags",
                tags,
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

    return {
        "file": filename,
        "walrus_status": returncode,
        "walrus_stdout": walrus_stdout,
        "walrus_stderr": walrus_stderr,
        "blob_id": blob_id,
        "blob_object_id": object_id,
        "blob_id_err": blob_id_err,
        "blob_object_id_err": object_id_err,
        "attr_status": attr_status,
        "attr_stdout": attr_stdout,
        "attr_stderr": attr_stderr,
    }


def _worker_loop():
    while True:
        job = JOB_QUEUE.get()
        if job is None:
            break
        ticket_id = job.get("ticket_id")
        epochs = job.get("epochs", 3)
        action = job.get("action", "update")

        ticket = _update_ticket(
            ticket_id,
            lambda t: {**t, "sync_status": "syncing", "last_error": None},
        )
        if not ticket:
            JOB_QUEUE.task_done()
            continue

        store_result = _store_ticket_blob(ticket, epochs)
        now = _now_iso()

        def apply_result(t):
            t = dict(t)
            t["blob_id"] = store_result.get("blob_id")
            t["blob_object_id"] = store_result.get("blob_object_id")
            t.setdefault("versions", [])
            t["versions"].append(
                {
                    "timestamp": now,
                    "file": store_result.get("file"),
                    "blob_id": store_result.get("blob_id"),
                    "blob_object_id": store_result.get("blob_object_id"),
                }
            )
            if store_result.get("walrus_status") == 0:
                t["sync_status"] = "confirmed"
                t["last_error"] = None
            else:
                t["sync_status"] = "failed"
                t["last_error"] = store_result.get("walrus_stderr") or "walrus store failed"
            t["updated_at"] = now
            return t

        updated_ticket = _update_ticket(ticket_id, apply_result)

        history_entry = {
            "action": action,
            "timestamp": now,
            "ticket": updated_ticket,
            "store": store_result,
        }
        _append_history(history_entry)
        JOB_QUEUE.task_done()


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
        if parsed.path == "/api/tickets":
            index = _read_index()
            tickets = list(index.get("tickets", {}).values())
            tickets.sort(key=lambda t: t.get("updated_at", ""), reverse=True)
            self._send_json(200, {"items": tickets})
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
        if parsed.path != "/api/tickets":
            self.send_error(404, "Not found")
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON"})
            return

        title = (body.get("title") or "").strip()
        description = (body.get("description") or "").strip()
        status = (body.get("status") or "todo").strip()
        tags_raw = body.get("tags") or []
        priority = (body.get("priority") or "medium").strip()
        epochs = body.get("epochs") or 3

        if not title:
            self._send_json(400, {"error": "Title is required"})
            return
        if status not in ["todo", "in_progress", "done"]:
            self._send_json(400, {"error": "Invalid status"})
            return
        if priority not in ["low", "medium", "high"]:
            self._send_json(400, {"error": "Invalid priority"})
            return
        try:
            epochs = int(epochs)
        except (ValueError, TypeError):
            self._send_json(400, {"error": "Epochs must be a number"})
            return
        if epochs <= 0:
            self._send_json(400, {"error": "Epochs must be > 0"})
            return

        if isinstance(tags_raw, str):
            tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
        else:
            tags = [str(t).strip() for t in tags_raw if str(t).strip()]

        now = _now_iso()
        ticket_id = uuid.uuid4().hex[:10]
        ticket = {
            "id": ticket_id,
            "title": title,
            "description": description,
            "status": status,
            "tags": tags,
            "priority": priority,
            "created_at": now,
            "updated_at": now,
            "blob_id": None,
            "blob_object_id": None,
            "versions": [],
            "sync_status": "queued",
            "last_error": None,
        }

        with INDEX_LOCK:
            index = _read_index()
            index.setdefault("tickets", {})
            index["tickets"][ticket_id] = ticket
            _write_index(index)

        JOB_QUEUE.put({"action": "create", "ticket_id": ticket_id, "epochs": epochs})
        self._send_json(202, {"ok": True, "pending": True, "ticket": ticket})

    def do_PUT(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/tickets/"):
            self.send_error(404, "Not found")
            return

        ticket_id = parsed.path.rsplit("/", 1)[-1].strip()
        if not ticket_id:
            self._send_json(400, {"error": "Missing ticket id"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON"})
            return

        index = _read_index()
        ticket = index.get("tickets", {}).get(ticket_id)
        if not ticket:
            self._send_json(404, {"error": "Ticket not found"})
            return

        title = (body.get("title") or ticket.get("title") or "").strip()
        description = (body.get("description") or ticket.get("description") or "").strip()
        status = (body.get("status") or ticket.get("status") or "todo").strip()
        tags_raw = body.get("tags") if "tags" in body else ticket.get("tags")
        priority = (body.get("priority") or ticket.get("priority") or "medium").strip()
        epochs = body.get("epochs") or 3

        if not title:
            self._send_json(400, {"error": "Title is required"})
            return
        if status not in ["todo", "in_progress", "done"]:
            self._send_json(400, {"error": "Invalid status"})
            return
        if priority not in ["low", "medium", "high"]:
            self._send_json(400, {"error": "Invalid priority"})
            return
        try:
            epochs = int(epochs)
        except (ValueError, TypeError):
            self._send_json(400, {"error": "Epochs must be a number"})
            return
        if epochs <= 0:
            self._send_json(400, {"error": "Epochs must be > 0"})
            return

        if isinstance(tags_raw, str):
            tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
        else:
            tags = [str(t).strip() for t in (tags_raw or []) if str(t).strip()]

        now = _now_iso()
        ticket.update(
            {
                "title": title,
                "description": description,
                "status": status,
                "tags": tags,
                "priority": priority,
                "updated_at": now,
                "sync_status": "queued",
                "last_error": None,
            }
        )

        with INDEX_LOCK:
            index["tickets"][ticket_id] = ticket
            _write_index(index)

        JOB_QUEUE.put({"action": "update", "ticket_id": ticket_id, "epochs": epochs})
        self._send_json(202, {"ok": True, "pending": True, "ticket": ticket})


def main():
    host = "127.0.0.1"
    port = 4317
    worker = threading.Thread(target=_worker_loop, daemon=True)
    worker.start()
    server = HTTPServer((host, port), Handler)
    print(f"Ticket board running at http://{host}:{port}")
    print("Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
