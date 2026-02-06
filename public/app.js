const statusEl = document.getElementById("status");
const form = document.getElementById("ticket-form");
const editForm = document.getElementById("edit-form");
const drawer = document.getElementById("drawer");
const closeDrawerBtn = document.getElementById("close-drawer");

const colTodo = document.getElementById("col-todo");
const colInProgress = document.getElementById("col-in_progress");
const colDone = document.getElementById("col-done");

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

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function clearColumns() {
  colTodo.innerHTML = "";
  colInProgress.innerHTML = "";
  colDone.innerHTML = "";
}

function renderTicket(ticket) {
  const tags = (ticket.tags || []).map(t => `<span class="tag">${escapeHtml(t)}</span>`).join("");
  const priority = `<span class="priority">${escapeHtml(ticket.priority || "")}</span>`;
  const sync = ticket.sync_status ? `<span class="sync ${escapeHtml(ticket.sync_status)}">${escapeHtml(ticket.sync_status)}</span>` : "";
  return `
    <div class="ticket" data-id="${escapeHtml(ticket.id)}">
      <h3>${escapeHtml(ticket.title)}</h3>
      <div class="meta">
        <span>${escapeHtml(ticket.status || "")}</span>
        ${priority}
        ${sync}
        <span>${formatDate(ticket.updated_at)}</span>
      </div>
      <div class="meta">${tags}</div>
    </div>
  `;
}

function renderTickets(items) {
  clearColumns();
  if (!items.length) {
    colTodo.innerHTML = '<div class="note">No tickets yet.</div>';
    return;
  }
  for (const ticket of items) {
    const html = renderTicket(ticket);
    if (ticket.status === "in_progress") colInProgress.insertAdjacentHTML("beforeend", html);
    else if (ticket.status === "done") colDone.insertAdjacentHTML("beforeend", html);
    else colTodo.insertAdjacentHTML("beforeend", html);
  }

  document.querySelectorAll(".ticket").forEach(el => {
    el.addEventListener("click", () => {
      const id = el.getAttribute("data-id");
      const ticket = items.find(t => t.id === id);
      if (ticket) openDrawer(ticket);
    });
  });
}

async function loadTickets() {
  const data = await fetchJson("/api/tickets");
  renderTickets(data.items || []);
}

async function loadAddress() {
  try {
    const data = await fetchJson("/api/active-address");
    statusEl.textContent = `Active address: ${data.address}`;
  } catch (err) {
    statusEl.textContent = `Wallet check failed: ${err.message}`;
  }
}

function openDrawer(ticket) {
  drawer.classList.remove("hidden");
  editForm.elements.id.value = ticket.id;
  editForm.elements.title.value = ticket.title || "";
  editForm.elements.description.value = ticket.description || "";
  editForm.elements.status.value = ticket.status || "todo";
  editForm.elements.priority.value = ticket.priority || "medium";
  editForm.elements.tags.value = (ticket.tags || []).join(", ");
}

function closeDrawer() {
  drawer.classList.add("hidden");
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const formData = new FormData(form);
  const payload = {
    title: formData.get("title"),
    description: formData.get("description"),
    status: formData.get("status"),
    tags: formData.get("tags"),
    priority: formData.get("priority"),
    epochs: Number(formData.get("epochs")) || 3,
  };

  form.querySelector("button").disabled = true;
  statusEl.textContent = "Creating ticket on Walrus…";

  try {
    await fetchJson("/api/tickets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    statusEl.textContent = "Ticket created (syncing in background).";
    form.reset();
    form.elements.epochs.value = payload.epochs;
    await loadTickets();
  } catch (err) {
    const hint = err?.data?.hint ? ` (${err.data.hint})` : "";
    statusEl.textContent = `Create failed: ${err.message}${hint}`;
  } finally {
    form.querySelector("button").disabled = false;
  }
});

editForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const formData = new FormData(editForm);
  const id = formData.get("id");
  const payload = {
    title: formData.get("title"),
    description: formData.get("description"),
    status: formData.get("status"),
    tags: formData.get("tags"),
    priority: formData.get("priority"),
    epochs: Number(formData.get("epochs")) || 3,
  };

  editForm.querySelector("button").disabled = true;
  statusEl.textContent = "Updating ticket on Walrus…";

  try {
    await fetchJson(`/api/tickets/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    statusEl.textContent = "Ticket updated (syncing in background).";
    closeDrawer();
    await loadTickets();
  } catch (err) {
    const hint = err?.data?.hint ? ` (${err.data.hint})` : "";
    statusEl.textContent = `Update failed: ${err.message}${hint}`;
  } finally {
    editForm.querySelector("button").disabled = false;
  }
});

closeDrawerBtn.addEventListener("click", closeDrawer);

drawer.addEventListener("click", (e) => {
  if (e.target === drawer) closeDrawer();
});

loadAddress();
loadTickets();
