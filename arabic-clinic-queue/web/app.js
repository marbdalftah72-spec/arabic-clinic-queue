"use strict";
const $ = (id) => document.getElementById(id);
const arNum = (n) => Number(n).toLocaleString("ar-EG");
let currentTicketId = null;

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function showError(err) {
  const el = $("error");
  el.textContent = err ? `حدث خطأ: ${err.message}` : "";
  el.hidden = !err;
}

async function loadDepartments() {
  const { departments } = await api("/api/departments");
  $("department").innerHTML = departments
    .map((d) => `<option value="${d.key}">${d.name_ar}</option>`)
    .join("");
}

async function refreshBoard() {
  const dept = $("department").value || "general";
  const board = await api(`/api/board?department=${encodeURIComponent(dept)}`);
  $("board-dept").textContent = board.name_ar;
  const now = board.now_serving[0];
  $("now-serving").innerHTML = now
    ? `${now.code}<span class="counter">${now.counter || ""}</span>`
    : "—";
  $("waiting-count").textContent = arNum(board.waiting_count);
  $("avg-service").textContent = arNum(board.avg_service_minutes);
  $("next-codes").innerHTML = board.next_codes
    .map((c) => `<span>${c}</span>`)
    .join("");
  $("board-note").textContent = board.estimate_measured
    ? `متوسط الكشف محسوب من ${arNum(board.estimate_samples)} حالة منتهية.`
    : "متوسط الكشف قيمة افتراضية حتى تكتمل حالات كافية للقياس.";
}

$("issue").addEventListener("click", async () => {
  showError(null);
  try {
    const t = await api("/api/tickets", {
      method: "POST",
      body: JSON.stringify({
        department: $("department").value,
        priority: $("priority").value,
      }),
    });
    const out = $("ticket-out");
    out.hidden = false;
    out.innerHTML =
      `<div class="code">${t.code}</div>` +
      `<div>ترتيبك في الطابور: ${arNum(t.position)}</div>` +
      `<div>الانتظار المتوقع: نحو ${arNum(t.estimated_wait_minutes)} دقيقة` +
      `${t.estimate_measured ? "" : " (تقدير افتراضي)"}</div>`;
    await refreshBoard();
  } catch (err) { showError(err); }
});

$("call-next").addEventListener("click", async () => {
  showError(null);
  try {
    const { ticket } = await api("/api/call-next", {
      method: "POST",
      body: JSON.stringify({
        department: $("department").value,
        counter: $("counter").value,
      }),
    });
    const out = $("called-out");
    out.hidden = false;
    if (!ticket) {
      out.textContent = "لا يوجد أحد في الانتظار.";
      $("ticket-actions").hidden = true;
      currentTicketId = null;
    } else {
      currentTicketId = ticket.id;
      out.innerHTML = `تم نداء <span class="code">${ticket.code}</span> إلى ${ticket.counter}`;
      $("ticket-actions").hidden = false;
    }
    await refreshBoard();
  } catch (err) { showError(err); }
});

$("ticket-actions").addEventListener("click", async (event) => {
  const action = event.target.dataset.action;
  if (!action || currentTicketId === null) return;
  showError(null);
  try {
    const t = await api(`/api/tickets/${currentTicketId}/action`, {
      method: "POST",
      body: JSON.stringify({ action }),
    });
    $("called-out").innerHTML = `التذكرة <span class="code">${t.code}</span>: ${t.status}`;
    if (["done", "no_show", "waiting"].includes(t.status)) {
      $("ticket-actions").hidden = true;
      currentTicketId = null;
    }
    await refreshBoard();
  } catch (err) { showError(err); }
});

$("department").addEventListener("change", () => refreshBoard().catch(showError));

loadDepartments()
  .then(refreshBoard)
  .catch(showError);
setInterval(() => refreshBoard().catch(() => {}), 5000);
