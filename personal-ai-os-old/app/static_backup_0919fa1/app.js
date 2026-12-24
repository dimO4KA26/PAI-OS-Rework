/* ============================================================
   Personal AI OS — Mini App logic
   ============================================================ */

const tg = window.TelegramWebApp || {};

// Expand to full height & ready
if (tg.ready) tg.ready();
if (tg.expand) tg.expand();

// Theme colors
if (tg.setHeaderColor) tg.setHeaderColor("#FFFFFF");
if (tg.setBackgroundColor) tg.setBackgroundColor("#FFFFFF");
if (tg.HapticFeedback) { /* available on tap */ }

// ---------------- State ----------------
const state = {
  page: "today",
  tasks: [
    { id: 1, title: "Позвонить в банк", done: false, priority: 2, deadline: "14:00" },
    { id: 2, title: "Проверить транскрибацию видео", done: false, priority: 3, deadline: "16:30" },
    { id: 3, title: "Отправить отчёт за неделю", done: true, priority: 1, deadline: "12:00" },
    { id: 4, title: "Записаться на приём к врачу", done: false, priority: 2, deadline: "завтра 10:00" },
  ],
  reminders: [
    { id: 1, text: "Повторить видеозахват в 19:00", time: "19:00", pending: true },
  ],
  cards: [
    { id: 1, title: "Магия книжных эмоций", type: "book", status: "ready", duration: null },
    { id: 2, title: "YouTube:วิธีทำกาแฟ", type: "video", status: "transcribing", duration: "12:40" },
    { id: 3, title: "Рецепт карбонары", type: "recipe", status: "ready", duration: null },
  ],
  captures: [
    { id: 1, type: "link", content: "https://youtu.be/dQw4w9WgXcQ", status: "ready" },
    { id: 2, type: "voice", content: "Голосовая заметка про встречу", status: "transcribing" },
    { id: 3, type: "text", content: "Идея для статьи про минимализм", status: "error" },
  ],
  habits: [
    { id: 1, name: "Утренняя зарядка", streak: 5, done: false },
    { id: 2, name: "Чтение 20 мин", streak: 12, done: true },
    { id: 3, name: "Выпить стакан воды", streak: 3, done: false },
  ],
  workouts: [
    { id: 1, type: "Сила", date: "Вчера", meta: "3×10 присед, 70 кг" },
    { id: 2, type: "Кардио", date: "Пн", meta: "Бег 5 км, 25 мин" },
  ],
  screen: {
    total: 3,
    iphone: 2,
    pc: 1,
    top: [
      { app: "Telegram", mins: 45 },
      { app: "Safari", mins: 32 },
      { app: "Notion", mins: 28 },
    ],
  },
  ownerId: 1858140225,
  tz: "Europe/Chisinau",
  aiProvider: "gemini",
  aiModel: "gemini-3.5-flash-lite",
  aiKeyConfigured: true,
  devices: [
    { name: "iPhone", status: "Активно", type: "mobile" },
    { name: "ПК (рабочий)", status: "Активно", type: "desktop" },
  ],
};

// ---------------- Helpers ----------------
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function renderTasks(listEl, tasks, emptyEl) {
  listEl.innerHTML = "";
  if (!tasks.length) {
    emptyEl.hidden = false;
    return;
  }
  emptyEl.hidden = true;
  tasks.forEach((t) => {
    const li = document.createElement("li");
    li.className = "task-item" + (t.done ? " done" : "");
    li.innerHTML = `
      <div class="task-checkbox ${t.done ? "checked" : ""}" data-id="${t.id}" aria-label="${t.done ? 'Отметить невыполненным' : 'Отметить выполненным'}"></div>
      <div class="task-title">${escapeHtml(t.title)}</div>
      <span class="task-meta">${escapeHtml(t.deadline)}</span>
    `;
    listEl.appendChild(li);
  });
}

function renderHabits(listEl, habits) {
  listEl.innerHTML = "";
  habits.forEach((h) => {
    const div = document.createElement("div");
    div.className = "habit-item";
    div.innerHTML = `
      <div class="habit-name">${escapeHtml(h.name)}</div>
      <span class="habit-streak">Серия: ${h.streak} дн.</span>
      <button class="habit-checkbox ${h.done ? "checked" : ""}" data-id="${h.id}" aria-label="${h.done ? 'Отметить невыполненным' : 'Отметить выполненным'}">
        ${h.done ? "✔" : "○"}
      </button>
    `;
    listEl.appendChild(div);
  });
}

function renderWorkouts(listEl, workouts) {
  listEl.innerHTML = "";
  workouts.forEach((w) => {
    const div = document.createElement("div");
    div.className = "workout-item";
    div.innerHTML = `
      <div class="workout-name">${escapeHtml(w.type)}</div>
      <span class="workout-meta">${escapeHtml(w.date)} · ${escapeHtml(w.meta)}</span>
    `;
    listEl.appendChild(div);
  });
}

function renderCaptures(listEl, captures) {
  listEl.innerHTML = "";
  captures.forEach((c) => {
    const div = document.createElement("div");
    div.className = "capture-item";
    div.innerHTML = `
      <span>${escapeHtml(c.content)}</span>
      <span class="capture-status ${c.status}">${labelStatus(c.status)}</span>
    `;
    listEl.appendChild(div);
  });
}

function renderReminders(listEl, reminders) {
  listEl.innerHTML = "";
  reminders.forEach((r) => {
    const div = document.createElement("div");
    div.className = "reminder-item";
    div.innerHTML = `
      <span>${escapeHtml(r.text)}</span>
      <span class="task-meta">${escapeHtml(r.time)} · ${r.pending ? "ожидает" : "отправлено"}</span>
    `;
    listEl.appendChild(div);
  });
}

function renderCards(gridEl, cards) {
  gridEl.innerHTML = "";
  cards.forEach((c) => {
    const div = document.createElement("div");
    div.className = "card-item";
    div.innerHTML = `
      <div class="card-item-thumb">${thumbIcon(c.type)}</div>
      <div class="card-item-title">${escapeHtml(c.title)}</div>
      <div class="card-item-meta">${c.type} · <span class="capture-status ${c.status}">${labelStatus(c.status)}</span></div>
    `;
    gridEl.appendChild(div);
  });
}

function renderScreen(screen) {
  $("#screen-total").textContent = screen.total;
  $("#screen-iphone").textContent = screen.iphone;
  $("#screen-pc").textContent = screen.pc;
  $("#screen-big-total").textContent = screen.total;
  const top = $("#screen-top");
  top.innerHTML = screen.top.map((a) => `<div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid #E5E7EB;"><span>${escapeHtml(a.app)}</span><span class="mono">${a.mins} мин</span></div>`).join("");
  const ctx = $("#trendCanvas").getContext("2d");
  drawTrend(ctx, [1.2, 2.8, 2.1, 3.4, 2.9, 3.1, screen.total]);
}

function drawTrend(ctx, values) {
  const w = ctx.canvas.width;
  const h = ctx.canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = "#0F172A";
  ctx.lineWidth = 2;
  ctx.beginPath();
  const max = Math.max(...values, 1);
  values.forEach((v, i) => {
    const x = (i / (values.length - 1)) * w;
    const y = h - (v / max) * (h - 20) - 10;
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

function labelStatus(s) {
  const map = { waiting: "ожидание", transcribing: "транскрибируется", ready: "готово", error: "ошибка" };
  return map[s] || s;
}

function thumbIcon(type) {
  const map = { video: "▶", book: "📖", movie: "🎬", recipe: "🍝", place: "📍" };
  return map[type] || "📄";
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ---------------- Pages ----------------
function showPage(pageId) {
  state.page = pageId;
  $$(".page").forEach((p) => p.classList.remove("active"));
  $$(".tab").forEach((t) => t.classList.remove("active"));
  $(`#page-${pageId}`).classList.add("active");
  $(`[data-page="${pageId}"]`).classList.add("active");

  // Render page-specific data
  if (pageId === "today") {
    renderTasks($("#today-tasks"), state.tasks.filter((t) => !t.done), $("#today-tasks-empty"));
    $("#today-task-count").textContent = state.tasks.filter((t) => !t.done).length;
    renderHabits($("#today-habits"), state.habits);
    renderScreen(state.screen);
    renderCaptures($("#recent-captures"), state.captures.slice(0, 5));
  }
  if (pageId === "tasks") {
    renderTasks($("#all-tasks"), state.tasks, $("#all-tasks-empty"));
    renderReminders($("#reminders"), state.reminders);
  }
  if (pageId === "cards") {
    renderCards($("#cards-grid"), state.cards);
    renderCaptures($("#all-captures"), state.captures);
  }
  if (pageId === "habits") {
    renderHabits($("#habits-list"), state.habits);
    renderWorkouts($("#workouts-list"), state.workouts);
  }
  if (pageId === "screentime") {
    renderScreen(state.screen);
  }
  if (pageId === "settings") {
    $("#settings-owner-id").textContent = state.ownerId;
    $("#settings-tz").value = state.tz;
    $("#settings-ai-provider").textContent = state.aiProvider;
    $("#settings-ai-model").textContent = state.aiModel;
    $("#settings-ai-key").textContent = state.aiKeyConfigured ? "Настроен" : "Не настроен";
    $("#settings-ai-key").className = "setting-pill " + (state.aiKeyConfigured ? "ok" : "");
    renderDevices($("#settings-devices"), state.devices);
  }
}

function renderDevices(el, devices) {
  el.innerHTML = "";
  devices.forEach((d) => {
    const div = document.createElement("div");
    div.className = "device-item";
    div.innerHTML = `
      <span class="device-name">${escapeHtml(d.name)}</span>
      <span class="device-status">${escapeHtml(d.status)}</span>
    `;
    el.appendChild(div);
  });
}

// ---------------- Navigation ----------------
$$(".tab").forEach((tab) => {
  tab.addEventListener("click", (e) => {
    e.preventDefault();
    showPage(tab.dataset.page);
  });
});

// ---------------- Interactions ----------------
// Task checkboxes
document.addEventListener("click", (e) => {
  const cb = e.target.closest(".task-checkbox");
  if (cb) {
    const id = Number(cb.dataset.id);
    const t = state.tasks.find((x) => x.id === id);
    if (t) {
      t.done = !t.done;
      showPage(state.page);
      if (tg.HapticFeedback) tg.HapticFeedback.impactOccurred("light");
    }
  }

  const hb = e.target.closest(".habit-checkbox");
  if (hb) {
    const id = Number(hb.dataset.id);
    const h = state.habits.find((x) => x.id === id);
    if (h) {
      h.done = !h.done;
      if (h.done) h.streak += 1;
      showPage(state.page);
      if (tg.HapticFeedback) tg.HapticFeedback.impactOccurred("light");
    }
  }
});

// New task modal
const modalTask = $("#modal-task");
$("#btn-add-task")?.addEventListener("click", () => {
  modalTask.classList.add("visible");
  $("#overlay")?.classList.add("visible");
});
$("#btn-task-close")?.addEventListener("click", closeTaskModal);
$("#btn-task-cancel")?.addEventListener("click", closeTaskModal);
$("#overlay")?.addEventListener("click", closeTaskModal);

function closeTaskModal() {
  modalTask.classList.remove("visible");
  $("#overlay")?.classList.remove("visible");
}

$("#form-task")?.addEventListener("submit", (e) => {
  e.preventDefault();
  const title = $("#task-title").value.trim();
  if (!title) return;
  const task = {
    id: Date.now(),
    title,
    desc: $("#task-desc").value.trim(),
    done: false,
    priority: Number($("#task-priority").value),
    deadline: $("#task-deadline").value || "без дедлайна",
  };
  state.tasks.unshift(task);
  closeTaskModal();
  $("#form-task").reset();
  showPage(state.page);
  if (tg.HapticFeedback) tg.HapticFeedback.impactOccurred("success");
  if (tg.MainButton) {
    tg.MainButton.setText("Задача создана");
    tg.MainButton.show();
    setTimeout(() => tg.MainButton.hide(), 1200);
  }
});

// New capture modal
const modalCapture = $("#modal-capture");
$("#fab")?.addEventListener("click", () => {
  modalCapture.classList.add("visible");
  $("#overlay")?.classList.add("visible");
});
$$(".capture-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    modalCapture.classList.add("visible");
    $("#overlay")?.classList.add("visible");
    $("#capture-type").value = btn.dataset.type;
  });
});
$$(".fab-item").forEach((item) => {
  item.addEventListener("click", () => {
    modalCapture.classList.add("visible");
    $("#overlay")?.classList.add("visible");
    $("#capture-type").value = item.dataset.type;
  });
});

$("#btn-capture-close")?.addEventListener("click", closeCaptureModal);
$("#btn-capture-cancel")?.addEventListener("click", closeCaptureModal);

function closeCaptureModal() {
  modalCapture.classList.remove("visible");
  $("#overlay")?.classList.remove("visible");
}

$("#form-capture")?.addEventListener("submit", (e) => {
  e.preventDefault();
  const content = $("#capture-content").value.trim();
  if (!content) return;
  const cap = {
    id: Date.now(),
    type: $("#capture-type").value,
    content,
    status: "waiting",
  };
  state.captures.unshift(cap);
  closeCaptureModal();
  $("#form-capture").reset();
  showPage(state.page);
  if (tg.HapticFeedback) tg.HapticFeedback.impactOccurred("success");
});

// Search
const searchInput = $("#search-input");
if (searchInput) {
  searchInput.addEventListener("input", () => {
    const q = searchInput.value.toLowerCase().trim();
    const results = $("#search-results");
    results.innerHTML = "";
    if (!q) return;
    const all = [];
    state.tasks.forEach((t) => all.push({ kind: "Задача", text: t.title }));
    state.cards.forEach((c) => all.push({ kind: "Карточка", text: c.title }));
    state.habits.forEach((h) => all.push({ kind: "Привычка", text: h.name }));
    state.captures.forEach((c) => all.push({ kind: "Захват", text: c.content }));
    const found = all.filter((a) => a.text.toLowerCase().includes(q));
    found.slice(0, 10).forEach((a) => {
      const div = document.createElement("div");
      div.className = "result-item";
      div.innerHTML = `<span style="color:#6B7280;font-size:11px;font-family:monospace">${escapeHtml(a.kind)}</span> ${escapeHtml(a.text)}`;
      results.appendChild(div);
    });
  });
}

$("#btn-search-clear")?.addEventListener("click", () => {
  searchInput.value = "";
  $("#search-results").innerHTML = "";
});

// Settings actions
$("#btn-backup")?.addEventListener("click", () => alert("Бэкап создан (демо)"));
$("#btn-export")?.addEventListener("click", () => alert("Экспорт JSON (демо)"));
$("#btn-restore-trigger")?.addEventListener("click", () => {
  $("#btn-restore")?.click();
});
$("#btn-logs")?.addEventListener("click", () => {
  const logs = $("#settings-logs");
  if (logs.hidden) {
    logs.hidden = false;
    logs.textContent = "[2026-12-20 10:09] Сервер запущен\n[2026-12-20 10:09] Бот инициализирован\n[2026-12-20 10:09] Видео-воркер запущен\n";
  } else {
    logs.hidden = true;
  }
});

// Init
showPage("today");