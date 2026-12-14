// Dashboard logic. Polls /api/summary and renders one row per target.
const rows = document.getElementById("rows");
const errorBox = document.getElementById("error");
const form = document.getElementById("add-form");

// Escape text before inserting it into HTML, so names and URLs cannot inject markup.
function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function statusCell(up) {
  if (up === null) return '<span class="pill unknown">pending</span>';
  return up
    ? '<span class="pill up">up</span>'
    : '<span class="pill down">down</span>';
}

async function refresh() {
  try {
    const response = await fetch("/api/summary");
    if (!response.ok) throw new Error("could not load targets");
    const items = await response.json();
    if (items.length === 0) {
      rows.innerHTML = '<tr><td colspan="6" class="empty">No targets yet. Add one above.</td></tr>';
      return;
    }
    rows.innerHTML = items.map((t) => `
      <tr>
        <td><strong>${escapeHtml(t.name)}</strong><div class="muted small">${escapeHtml(t.url)}</div></td>
        <td>${statusCell(t.up)}</td>
        <td class="num">${t.latency_ms === null ? "–" : Math.round(t.latency_ms) + " ms"}</td>
        <td class="num">${t.uptime_percent === null ? "–" : t.uptime_percent.toFixed(1) + "%"}</td>
        <td class="small">${t.last_checked_at ? new Date(t.last_checked_at).toLocaleTimeString() : "–"}</td>
        <td><button class="link" data-id="${t.id}">Delete</button></td>
      </tr>`).join("");
    errorBox.textContent = "";
  } catch (err) {
    errorBox.textContent = err.message;
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = {
    name: document.getElementById("name").value.trim(),
    url: document.getElementById("url").value.trim(),
    interval_seconds: Number(document.getElementById("interval").value),
  };
  const response = await fetch("/api/targets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({ detail: "request failed" }));
    errorBox.textContent = typeof data.detail === "string" ? data.detail : "request failed";
    return;
  }
  form.reset();
  document.getElementById("interval").value = "60";
  refresh();
});

rows.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-id]");
  if (!button) return;
  await fetch(`/api/targets/${button.dataset.id}`, { method: "DELETE" });
  refresh();
});

refresh();
setInterval(refresh, 15000);
