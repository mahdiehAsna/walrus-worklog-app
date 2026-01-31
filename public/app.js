const statusEl = document.getElementById("status");
const form = document.getElementById("worklog-form");
const logsEl = document.getElementById("logs");
const refreshBtn = document.getElementById("refresh");

async function fetchJson(url, opts) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || "Request failed");
    err.data = data;
    throw err;
  }
  return data;
}

function formatDate(iso) {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function renderLogs(items) {
  if (!items.length) {
    logsEl.innerHTML = '<div class="note">No entries yet.</div>';
    return;
  }
  logsEl.innerHTML = items.map(item => {
    const title = item.title || "Untitled";
    const blob = item.blob_id || "(pending/failed)";
    const objectId = item.blob_object_id || "(n/a)";
    return `
      <div class="log">
        <h3>${escapeHtml(title)}</h3>
        <div class="meta">${formatDate(item.timestamp)} · epochs: ${item.epochs}</div>
        <div>${escapeHtml(item.text)}</div>
        <div class="mono">blob_id: ${escapeHtml(blob)}</div>
        <div class="mono">blob_object_id: ${escapeHtml(objectId)}</div>
      </div>
    `;
  }).join("");
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

async function loadLogs() {
  const data = await fetchJson("/api/logs");
  renderLogs(data.items || []);
}

async function loadAddress() {
  try {
    const data = await fetchJson("/api/active-address");
    statusEl.textContent = `Active address: ${data.address}`;
  } catch (err) {
    statusEl.textContent = `Wallet check failed: ${err.message}`;
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const formData = new FormData(form);
  const payload = {
    title: formData.get("title"),
    text: formData.get("text"),
    epochs: Number(formData.get("epochs")) || 3,
  };

  form.querySelector("button").disabled = true;
  statusEl.textContent = "Storing on Walrus…";

  try {
    const res = await fetchJson("/api/store", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    statusEl.textContent = `Stored: ${res.entry.blob_id || "(pending)"}`;
    form.reset();
    form.elements.epochs.value = payload.epochs;
    await loadLogs();
  } catch (err) {
    const hint = err?.data?.hint ? ` (${err.data.hint})` : "";
    statusEl.textContent = `Store failed: ${err.message}${hint}`;
  } finally {
    form.querySelector("button").disabled = false;
  }
});

refreshBtn.addEventListener("click", loadLogs);

loadAddress();
loadLogs();
