"use strict";

const state = {
  user: null,
  tasks: [],
  notes: [],
  activity: [],
  stats: null,
  activeView: "overview",
  taskLayout: "board",
  selectedNoteId: null,
  searchQuery: "",
  filterPriority: "all",
  filterTag: "all",
  draggedTaskId: null,
  noteDirty: false,
  noteSaveTimer: null,
};

const VIEW_META = {
  overview: {
    title: "Overview",
    subtitle: "Live workspace telemetry & recent momentum",
  },
  tasks: {
    title: "Task Board",
    subtitle: "Drag cards across stages or switch to table view",
  },
  notes: {
    title: "Notes Studio",
    subtitle: "Markdown knowledge base with live split preview",
  },
  settings: {
    title: "Settings & Backup",
    subtitle: "Profile preferences, theme, and JSON export",
  },
};

const STATUS_LABELS = {
  todo: "To Do",
  in_progress: "In Progress",
  review: "Review",
  done: "Done",
};

const PRIORITY_ORDER = ["urgent", "high", "medium", "low"];

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatRelativeTime(isoString) {
  if (!isoString) return "";
  const then = new Date(isoString).getTime();
  const diffSec = Math.max(0, Math.floor((Date.now() - then) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

function showToast(message, type = "info") {
  const container = $("#toast-container");
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, 3200);
}

async function api(path, options = {}) {
  const config = {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  };
  const res = await fetch(path, config);
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : null;
  if (!res.ok) {
    const detail = data?.detail || `Request failed (${res.status})`;
    throw new Error(detail);
  }
  return data;
}

function applyTheme(theme) {
  const resolved = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", resolved);
  localStorage.setItem("flowdesk_theme", resolved);

  const sun = $("#theme-icon-sun");
  const moon = $("#theme-icon-moon");
  if (resolved === "dark") {
    sun?.classList.remove("hidden");
    moon?.classList.add("hidden");
  } else {
    sun?.classList.add("hidden");
    moon?.classList.remove("hidden");
  }

  const settingsTheme = $("#settings-theme");
  if (settingsTheme) settingsTheme.value = resolved;
}

function renderMarkdown(rawText) {
  const safe = escapeHtml(rawText || "");
  const lines = safe.split(/\r?\n/);
  const html = [];
  let inList = false;

  const formatInline = (line) =>
    line
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");

  for (const line of lines) {
    const trimmed = line.trim();

    if (/^[-*]\s+\[(x|X)\]\s+/.test(trimmed)) {
      if (!inList) {
        html.push("<ul>");
        inList = true;
      }
      const text = trimmed.replace(/^[-*]\s+\[(x|X)\]\s+/, "");
      html.push(`<li>&#9745; <s>${formatInline(text)}</s></li>`);
      continue;
    }

    if (/^[-*]\s+\[\s\]\s+/.test(trimmed)) {
      if (!inList) {
        html.push("<ul>");
        inList = true;
      }
      const text = trimmed.replace(/^[-*]\s+\[\s\]\s+/, "");
      html.push(`<li>&#9744; ${formatInline(text)}</li>`);
      continue;
    }

    if (/^[-*]\s+/.test(trimmed) || /^\d+\.\s+/.test(trimmed)) {
      if (!inList) {
        html.push("<ul>");
        inList = true;
      }
      const text = trimmed.replace(/^([-*]|\d+\.)\s+/, "");
      html.push(`<li>${formatInline(text)}</li>`);
      continue;
    }

    if (inList) {
      html.push("</ul>");
      inList = false;
    }

    if (trimmed.startsWith("### ")) {
      html.push(`<h3>${formatInline(trimmed.slice(4))}</h3>`);
    } else if (trimmed.startsWith("## ")) {
      html.push(`<h2>${formatInline(trimmed.slice(3))}</h2>`);
    } else if (trimmed.startsWith("# ")) {
      html.push(`<h1>${formatInline(trimmed.slice(2))}</h1>`);
    } else if (trimmed.startsWith("&gt; ")) {
      html.push(`<blockquote>${formatInline(trimmed.slice(5))}</blockquote>`);
    } else if (trimmed === "") {
      html.push("<br />");
    } else {
      html.push(`<p>${formatInline(trimmed)}</p>`);
    }
  }

  if (inList) html.push("</ul>");
  return html.join("");
}

// --- Session & Data Loading ---

async function bootstrap() {
  const savedTheme = localStorage.getItem("flowdesk_theme") || "dark";
  applyTheme(savedTheme);

  try {
    const session = await api("/api/auth/session");
    if (session.authenticated && session.user) {
      state.user = session.user;
      applyTheme(session.user.theme || savedTheme);
      showAppShell();
      await refreshDashboard();
    } else {
      showAuthScreen();
    }
  } catch (err) {
    showAuthScreen();
    showToast(`Could not reach backend: ${err.message}`, "error");
  }
}

function showAuthScreen() {
  $("#auth-screen").classList.remove("hidden");
  $("#app-shell").classList.add("hidden");
}

function showAppShell() {
  $("#auth-screen").classList.add("hidden");
  $("#app-shell").classList.remove("hidden");
  renderUserProfile();
}

function renderUserProfile() {
  if (!state.user) return;
  const initials = state.user.name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join("");

  $("#user-avatar").textContent = initials || "FD";
  $("#user-name").textContent = state.user.name;
  $("#user-role").textContent = state.user.role_title || "Workspace Member";

  $("#settings-name").value = state.user.name;
  $("#settings-role").value = state.user.role_title || "";
  $("#settings-email").value = state.user.email;
  $("#settings-theme").value = state.user.theme || "dark";
}

async function refreshDashboard() {
  const data = await api("/api/dashboard");
  state.user = data.user;
  state.tasks = data.tasks;
  state.notes = data.notes;
  state.activity = data.activity;
  state.stats = data.stats;

  if (!state.selectedNoteId || !state.notes.some((n) => n.id === state.selectedNoteId)) {
    state.selectedNoteId = state.notes[0]?.id ?? null;
  }

  renderUserProfile();
  renderAll();
}

function renderAll() {
  $("#nav-task-count").textContent = String(state.tasks.length);
  $("#nav-note-count").textContent = String(state.notes.length);

  renderOverview();
  renderTaskFilters();
  renderTasks();
  renderNotesList();
  renderSelectedNote();
}

// --- Overview Rendering ---

function renderOverview() {
  const stats = state.stats;
  if (!stats) return;

  $("#kpi-total").textContent = String(stats.total_tasks);
  $("#kpi-active-sub").textContent = `${stats.active_tasks} active`;
  $("#kpi-rate").textContent = `${stats.completion_rate}%`;
  $("#kpi-done-sub").textContent = `${stats.completed_tasks} completed`;
  $("#kpi-overdue").textContent = String(stats.overdue_tasks);
  $("#kpi-notes").textContent = String(stats.total_notes);
  $("#kpi-pinned-sub").textContent = `${stats.pinned_notes} pinned`;

  // Weekly Bar Chart
  const chartEl = $("#weekly-chart");
  const maxVal = Math.max(1, ...stats.weekly_activity.map((d) => d.count));
  chartEl.innerHTML = stats.weekly_activity
    .map((day) => {
      const pct = day.count === 0 ? 4 : Math.max(14, Math.round((day.count / maxVal) * 100));
      return `
        <div class="chart-col" title="${escapeHtml(day.date)}: ${day.count} updates">
          <span class="chart-count">${day.count}</span>
          <div class="chart-bar-wrap">
            <div class="chart-bar" style="height: ${pct}%"></div>
          </div>
          <span class="chart-label">${escapeHtml(day.label)}</span>
        </div>
      `;
    })
    .join("");

  // Priority Breakdown
  const total = Math.max(1, stats.total_tasks);
  $("#priority-bars").innerHTML = PRIORITY_ORDER.map((prio) => {
    const count = stats.by_priority[prio] || 0;
    const pct = Math.round((count / total) * 100);
    return `
      <div class="pbar-row">
        <div class="pbar-top">
          <span style="text-transform: capitalize;">${prio}</span>
          <span>${count} (${pct}%)</span>
        </div>
        <div class="pbar-track">
          <div class="pbar-fill pbar-${prio}" style="width: ${pct}%"></div>
        </div>
      </div>
    `;
  }).join("");

  // Pinned Notes
  const pinned = state.notes.filter((n) => n.pinned).slice(0, 4);
  const pinnedEl = $("#overview-pinned-notes");
  if (!pinned.length) {
    pinnedEl.innerHTML = `<div class="pinned-item"><span>No pinned notes yet. Pin a note in Notes Studio.</span></div>`;
  } else {
    pinnedEl.innerHTML = pinned
      .map(
        (n) => `
        <div class="pinned-item" data-open-note="${n.id}">
          <strong>${escapeHtml(n.title)}</strong>
          <span>${escapeHtml(n.tag)} &bull; ${formatRelativeTime(n.updated_at)}</span>
        </div>
      `
      )
      .join("");
  }

  // Activity Feed
  const feedEl = $("#activity-feed");
  if (!state.activity.length) {
    feedEl.innerHTML = `<li class="activity-item"><span>No workspace activity recorded yet.</span></li>`;
  } else {
    feedEl.innerHTML = state.activity
      .map(
        (item) => `
        <li class="activity-item">
          <span class="activity-text">
            <strong>${escapeHtml(item.action)}</strong> ${escapeHtml(item.entity_type)}:
            ${escapeHtml(item.entity_title)}
          </span>
          <span class="activity-time">${formatRelativeTime(item.created_at)}</span>
        </li>
      `
      )
      .join("");
  }
}

// --- Tasks Rendering & Drag/Drop ---

function getFilteredTasks() {
  const q = state.searchQuery.trim().toLowerCase();
  return state.tasks.filter((task) => {
    if (state.filterPriority !== "all" && task.priority !== state.filterPriority) return false;
    if (state.filterTag !== "all" && task.tag !== state.filterTag) return false;
    if (q) {
      const hay = `${task.title} ${task.description} ${task.tag}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderTaskFilters() {
  const tagSelect = $("#filter-tag");
  const current = state.filterTag;
  const tags = Array.from(new Set(state.tasks.map((t) => t.tag).filter(Boolean))).sort();
  tagSelect.innerHTML = `<option value="all">All Tags</option>` + tags.map((t) => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`).join("");
  tagSelect.value = tags.includes(current) ? current : "all";
  state.filterTag = tagSelect.value;
}

function isOverdue(task) {
  if (!task.due_date || task.status === "done") return false;
  const today = new Date().toISOString().slice(0, 10);
  return task.due_date < today;
}

function renderTasks() {
  const filtered = getFilteredTasks();
  const statuses = ["todo", "in_progress", "review", "done"];

  for (const status of statuses) {
    const zone = document.querySelector(`.col-dropzone[data-drop-status="${status}"]`);
    const countEl = document.querySelector(`[data-col-count="${status}"]`);
    const items = filtered.filter((t) => t.status === status);
    countEl.textContent = String(items.length);

    if (!items.length) {
      zone.innerHTML = `<div style="padding: 18px; text-align: center; font-size: 0.8rem; color: var(--text-dim);">Drop tasks here</div>`;
      continue;
    }

    zone.innerHTML = items
      .map((task) => {
        const overdueClass = isOverdue(task) ? "due-overdue" : "";
        const dueLabel = task.due_date ? (isOverdue(task) ? `Overdue (${task.due_date})` : task.due_date) : "No due date";
        const nextStatus = statuses[(statuses.indexOf(task.status) + 1) % statuses.length];
        return `
          <article class="task-card" draggable="true" data-task-id="${task.id}">
            <div class="task-card-top">
              <span class="badge priority-${escapeHtml(task.priority)}">${escapeHtml(task.priority)}</span>
              <span class="tag-chip">${escapeHtml(task.tag)}</span>
            </div>
            <h3 class="task-title">${escapeHtml(task.title)}</h3>
            ${task.description ? `<p class="task-desc">${escapeHtml(task.description)}</p>` : ""}
            <div class="task-footer">
              <span class="${overdueClass}">${escapeHtml(dueLabel)}</span>
              <div class="task-quick-actions">
                <button class="mini-btn" data-edit-task="${task.id}" type="button">Edit</button>
                <button class="mini-btn" data-advance-task="${task.id}" data-next-status="${nextStatus}" type="button" title="Move to ${STATUS_LABELS[nextStatus]}">&rarr;</button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");
  }

  // List Table View
  const tbody = $("#task-table-body");
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color: var(--text-dim); padding: 28px;">No matching tasks found.</td></tr>`;
  } else {
    tbody.innerHTML = filtered
      .map(
        (task) => `
        <tr>
          <td>
            <strong>${escapeHtml(task.title)}</strong>
            ${task.description ? `<div style="font-size: 0.78rem; color: var(--text-muted);">${escapeHtml(task.description)}</div>` : ""}
          </td>
          <td>${escapeHtml(STATUS_LABELS[task.status] || task.status)}</td>
          <td><span class="badge priority-${escapeHtml(task.priority)}">${escapeHtml(task.priority)}</span></td>
          <td><span class="tag-chip">${escapeHtml(task.tag)}</span></td>
          <td class="${isOverdue(task) ? "due-overdue" : ""}">${escapeHtml(task.due_date || "—")}</td>
          <td>
            <button class="mini-btn" data-edit-task="${task.id}" type="button">Edit</button>
          </td>
        </tr>
      `
      )
      .join("");
  }
}

async function moveTaskStatus(taskId, newStatus) {
  const task = state.tasks.find((t) => t.id === taskId);
  if (!task || task.status === newStatus) return;

  try {
    await api(`/api/tasks/${taskId}`, {
      method: "PATCH",
      body: JSON.stringify({ status: newStatus }),
    });
    await refreshDashboard();
    showToast(`Moved "${task.title}" to ${STATUS_LABELS[newStatus]}`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

// --- Task Modal ---

function openTaskModal(task = null) {
  $("#task-id").value = task ? String(task.id) : "";
  $("#task-title").value = task ? task.title : "";
  $("#task-description").value = task ? task.description : "";
  $("#task-status").value = task ? task.status : "todo";
  $("#task-priority").value = task ? task.priority : "medium";
  $("#task-tag").value = task ? task.tag : "General";
  $("#task-due").value = task ? task.due_date : "";
  $("#task-modal-title").textContent = task ? "Edit Task" : "Create New Task";
  $("#delete-task-btn").classList.toggle("hidden", !task);
  $("#task-modal").classList.remove("hidden");
  setTimeout(() => $("#task-title").focus(), 30);
}

function closeTaskModal() {
  $("#task-modal").classList.add("hidden");
}

// --- Notes Studio ---

function getFilteredNotes() {
  const q = state.searchQuery.trim().toLowerCase();
  if (!q) return state.notes;
  return state.notes.filter((n) => `${n.title} ${n.content} ${n.tag}`.toLowerCase().includes(q));
}

function renderNotesList() {
  const notes = getFilteredNotes();
  const listEl = $("#notes-list");
  if (!notes.length) {
    listEl.innerHTML = `<div style="padding: 16px; color: var(--text-dim); font-size: 0.85rem;">No notes match your filter.</div>`;
    return;
  }

  listEl.innerHTML = notes
    .map((n) => {
      const activeClass = n.id === state.selectedNoteId ? "active" : "";
      const snippet = n.content.replace(/[#>*`\n]/g, " ").trim().slice(0, 68) || "Empty note";
      return `
        <div class="note-list-item color-${escapeHtml(n.color)} ${activeClass}" data-select-note="${n.id}">
          <div class="note-list-title">
            <span>${escapeHtml(n.title)}</span>
            ${n.pinned ? `<span class="tag-chip">Pinned</span>` : ""}
          </div>
          <div class="note-list-snippet">${escapeHtml(snippet)}</div>
          <div style="display:flex; justify-content:space-between; font-size:0.72rem; color:var(--text-dim);">
            <span>${escapeHtml(n.tag)}</span>
            <span>${formatRelativeTime(n.updated_at)}</span>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderSelectedNote() {
  const note = state.notes.find((n) => n.id === state.selectedNoteId);
  const empty = $("#note-empty-state");
  const wrap = $("#note-editor-wrap");

  if (!note) {
    empty.classList.remove("hidden");
    wrap.classList.add("hidden");
    return;
  }

  empty.classList.add("hidden");
  wrap.classList.remove("hidden");

  $("#note-title-input").value = note.title;
  $("#note-tag-input").value = note.tag;
  $("#note-color-select").value = note.color || "slate";
  $("#note-content-input").value = note.content;
  $("#note-pin-btn").textContent = note.pinned ? "Pinned" : "Pin";
  $("#note-preview").innerHTML = renderMarkdown(note.content);
  $("#note-save-status").textContent = `Last saved ${formatRelativeTime(note.updated_at)}`;
  state.noteDirty = false;
}

async function saveCurrentNote(silent = false) {
  const note = state.notes.find((n) => n.id === state.selectedNoteId);
  if (!note) return;

  const title = $("#note-title-input").value.trim() || "Untitled Note";
  const content = $("#note-content-input").value;
  const tag = $("#note-tag-input").value.trim() || "Note";
  const color = $("#note-color-select").value;

  $("#note-save-status").textContent = "Saving...";
  try {
    const res = await api(`/api/notes/${note.id}`, {
      method: "PATCH",
      body: JSON.stringify({ title, content, tag, color }),
    });
    const idx = state.notes.findIndex((n) => n.id === note.id);
    if (idx !== -1) state.notes[idx] = res.note;
    state.noteDirty = false;
    $("#note-save-status").textContent = "Saved just now";
    renderNotesList();
    if (!silent) showToast("Note saved", "success");
  } catch (err) {
    $("#note-save-status").textContent = "Save failed";
    showToast(err.message, "error");
  }
}

function scheduleNoteAutosave() {
  state.noteDirty = true;
  $("#note-save-status").textContent = "Unsaved changes...";
  clearTimeout(state.noteSaveTimer);
  state.noteSaveTimer = setTimeout(() => {
    saveCurrentNote(true);
  }, 900);
}

// --- Navigation ---

function switchView(viewName) {
  if (!VIEW_META[viewName]) return;
  state.activeView = viewName;

  $$(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  $$(".view-section").forEach((sec) => {
    sec.classList.toggle("hidden", sec.id !== `view-${viewName}`);
  });

  $("#view-title").textContent = VIEW_META[viewName].title;
  $("#view-subtitle").textContent = VIEW_META[viewName].subtitle;

  closeMobileSidebar();
}

function openMobileSidebar() {
  $("#sidebar").classList.add("open");
  $("#sidebar-backdrop").classList.remove("hidden");
}

function closeMobileSidebar() {
  $("#sidebar").classList.remove("open");
  $("#sidebar-backdrop").classList.add("hidden");
}

// --- Event Listeners ---

function bindEvents() {
  // Auth tabs
  $$(".auth-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.dataset.authTab;
      $$(".auth-tab").forEach((t) => t.classList.toggle("active", t === tab));
      $("#login-form").classList.toggle("hidden", target !== "login");
      $("#register-form").classList.toggle("hidden", target !== "register");
    });
  });

  // Login form
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#login-error");
    errEl.classList.add("hidden");
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: $("#login-email").value,
          password: $("#login-password").value,
        }),
      });
      state.user = res.user;
      applyTheme(res.user.theme);
      showAppShell();
      await refreshDashboard();
      showToast(`Welcome back, ${res.user.name}!`, "success");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // Register form
  $("#register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#register-error");
    errEl.classList.add("hidden");
    try {
      const res = await api("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({
          name: $("#reg-name").value,
          role_title: $("#reg-role").value,
          email: $("#reg-email").value,
          password: $("#reg-password").value,
        }),
      });
      state.user = res.user;
      applyTheme(res.user.theme);
      showAppShell();
      await refreshDashboard();
      showToast("Account created & workspace ready!", "success");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // 1-Click Demo Login
  $("#demo-login-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/auth/demo", { method: "POST" });
      state.user = res.user;
      applyTheme(res.user.theme);
      showAppShell();
      await refreshDashboard();
      showToast("Signed into Demo Workspace", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Logout
  $("#logout-btn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    state.user = null;
    showAuthScreen();
    showToast("Signed out", "info");
  });

  // Sidebar navigation
  $$(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  $$("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.jump));
  });
  $("#open-sidebar-btn").addEventListener("click", openMobileSidebar);
  $("#close-sidebar-btn").addEventListener("click", closeMobileSidebar);
  $("#sidebar-backdrop").addEventListener("click", closeMobileSidebar);

  // Theme Toggle
  $("#theme-toggle-btn").addEventListener("click", async () => {
    const current = document.documentElement.getAttribute("data-theme") || "dark";
    const next = current === "dark" ? "light" : "dark";
    applyTheme(next);
    if (state.user) {
      try {
        const res = await api("/api/auth/preferences", {
          method: "PATCH",
          body: JSON.stringify({ theme: next }),
        });
        state.user = res.user;
      } catch {
        // Non-blocking if offline
      }
    }
  });

  // Global Search
  $("#global-search").addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    renderTasks();
    renderNotesList();
  });

  // Quick Task Form on Overview
  $("#quick-task-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("#quick-task-title").value.trim();
    if (!title) return;
    try {
      await api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({
          title,
          priority: $("#quick-task-priority").value,
          tag: $("#quick-task-tag").value.trim() || "General",
          status: "todo",
        }),
      });
      $("#quick-task-title").value = "";
      await refreshDashboard();
      showToast("Task added to To Do", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Pinned Note Click from Overview
  $("#overview-pinned-notes").addEventListener("click", (e) => {
    const card = e.target.closest("[data-open-note]");
    if (!card) return;
    state.selectedNoteId = Number(card.dataset.openNote);
    renderNotesList();
    renderSelectedNote();
    switchView("notes");
  });

  // Task Filters & Layout Switch
  $("#filter-priority").addEventListener("change", (e) => {
    state.filterPriority = e.target.value;
    renderTasks();
  });
  $("#filter-tag").addEventListener("change", (e) => {
    state.filterTag = e.target.value;
    renderTasks();
  });
  $("#mode-board-btn").addEventListener("click", () => {
    state.taskLayout = "board";
    $("#mode-board-btn").classList.add("active");
    $("#mode-list-btn").classList.remove("active");
    $("#kanban-board").classList.remove("hidden");
    $("#task-table-wrap").classList.add("hidden");
  });
  $("#mode-list-btn").addEventListener("click", () => {
    state.taskLayout = "list";
    $("#mode-list-btn").classList.add("active");
    $("#mode-board-btn").classList.remove("active");
    $("#kanban-board").classList.add("hidden");
    $("#task-table-wrap").classList.remove("hidden");
  });

  // Task Board Clicks (Edit & Advance)
  $("#view-tasks").addEventListener("click", (e) => {
    const editBtn = e.target.closest("[data-edit-task]");
    if (editBtn) {
      const task = state.tasks.find((t) => t.id === Number(editBtn.dataset.editTask));
      if (task) openTaskModal(task);
      return;
    }
    const advBtn = e.target.closest("[data-advance-task]");
    if (advBtn) {
      moveTaskStatus(Number(advBtn.dataset.advanceTask), advBtn.dataset.nextStatus);
    }
  });

  // Kanban Drag & Drop
  $("#kanban-board").addEventListener("dragstart", (e) => {
    const card = e.target.closest(".task-card");
    if (!card) return;
    state.draggedTaskId = Number(card.dataset.taskId);
    card.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
  });

  $("#kanban-board").addEventListener("dragend", (e) => {
    const card = e.target.closest(".task-card");
    if (card) card.classList.remove("dragging");
    $$(".col-dropzone").forEach((z) => z.classList.remove("drag-over"));
    state.draggedTaskId = null;
  });

  $$(".col-dropzone").forEach((zone) => {
    zone.addEventListener("dragover", (e) => {
      e.preventDefault();
      zone.classList.add("drag-over");
    });
    zone.addEventListener("dragleave", () => {
      zone.classList.remove("drag-over");
    });
    zone.addEventListener("drop", (e) => {
      e.preventDefault();
      zone.classList.remove("drag-over");
      if (state.draggedTaskId) {
        moveTaskStatus(state.draggedTaskId, zone.dataset.dropStatus);
      }
    });
  });

  // Task Modal
  $("#new-task-btn").addEventListener("click", () => openTaskModal(null));
  $$("[data-close-modal]").forEach((el) => el.addEventListener("click", closeTaskModal));

  $("#task-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("#task-id").value;
    const payload = {
      title: $("#task-title").value.trim(),
      description: $("#task-description").value.trim(),
      status: $("#task-status").value,
      priority: $("#task-priority").value,
      tag: $("#task-tag").value.trim() || "General",
      due_date: $("#task-due").value,
    };

    try {
      if (id) {
        await api(`/api/tasks/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
        showToast("Task updated", "success");
      } else {
        await api("/api/tasks", { method: "POST", body: JSON.stringify(payload) });
        showToast("Task created", "success");
      }
      closeTaskModal();
      await refreshDashboard();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("#delete-task-btn").addEventListener("click", async () => {
    const id = $("#task-id").value;
    if (!id) return;
    try {
      await api(`/api/tasks/${id}`, { method: "DELETE" });
      closeTaskModal();
      await refreshDashboard();
      showToast("Task deleted", "info");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Notes Studio
  $("#notes-list").addEventListener("click", async (e) => {
    const item = e.target.closest("[data-select-note]");
    if (!item) return;
    if (state.noteDirty) {
      clearTimeout(state.noteSaveTimer);
      await saveCurrentNote(true);
    }
    state.selectedNoteId = Number(item.dataset.selectNote);
    renderNotesList();
    renderSelectedNote();
  });

  const handleCreateNote = async () => {
    try {
      const res = await api("/api/notes", {
        method: "POST",
        body: JSON.stringify({
          title: "New Markdown Note",
          content: "# New Note\n\nStart writing your ideas here...",
          tag: "Note",
          pinned: false,
          color: "indigo",
        }),
      });
      state.selectedNoteId = res.note.id;
      await refreshDashboard();
      switchView("notes");
      $("#note-title-input").focus();
      showToast("Created new note", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  $("#new-note-btn").addEventListener("click", handleCreateNote);
  $("#empty-new-note-btn").addEventListener("click", handleCreateNote);

  $("#note-title-input").addEventListener("input", scheduleNoteAutosave);
  $("#note-tag-input").addEventListener("input", scheduleNoteAutosave);
  $("#note-color-select").addEventListener("change", () => saveCurrentNote(true));
  $("#note-content-input").addEventListener("input", (e) => {
    $("#note-preview").innerHTML = renderMarkdown(e.target.value);
    scheduleNoteAutosave();
  });

  $("#note-save-btn").addEventListener("click", () => {
    clearTimeout(state.noteSaveTimer);
    saveCurrentNote(false);
  });

  $("#note-pin-btn").addEventListener("click", async () => {
    const note = state.notes.find((n) => n.id === state.selectedNoteId);
    if (!note) return;
    try {
      await api(`/api/notes/${note.id}`, {
        method: "PATCH",
        body: JSON.stringify({ pinned: !note.pinned }),
      });
      await refreshDashboard();
      showToast(note.pinned ? "Note unpinned" : "Note pinned to Overview", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("#note-delete-btn").addEventListener("click", async () => {
    const note = state.notes.find((n) => n.id === state.selectedNoteId);
    if (!note) return;
    try {
      await api(`/api/notes/${note.id}`, { method: "DELETE" });
      state.selectedNoteId = null;
      await refreshDashboard();
      showToast("Note deleted", "info");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  const setNotePaneMode = (mode) => {
    const panes = $("#note-panes");
    panes.classList.remove("split", "write", "preview");
    panes.classList.add(mode);
    $("#note-tab-split").classList.toggle("active", mode === "split");
    $("#note-tab-write").classList.toggle("active", mode === "write");
    $("#note-tab-preview").classList.toggle("active", mode === "preview");
  };
  $("#note-tab-split").addEventListener("click", () => setNotePaneMode("split"));
  $("#note-tab-write").addEventListener("click", () => setNotePaneMode("write"));
  $("#note-tab-preview").addEventListener("click", () => setNotePaneMode("preview"));

  // Settings & Backup
  $("#profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const theme = $("#settings-theme").value;
      const res = await api("/api/auth/preferences", {
        method: "PATCH",
        body: JSON.stringify({
          name: $("#settings-name").value.trim(),
          role_title: $("#settings-role").value.trim(),
          theme,
        }),
      });
      state.user = res.user;
      applyTheme(res.user.theme);
      renderUserProfile();
      showToast("Preferences saved to SQLite", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("#export-json-btn").addEventListener("click", () => {
    window.location.href = "/api/workspace/export";
  });

  $("#reset-workspace-btn").addEventListener("click", async () => {
    try {
      await api("/api/workspace/reset", { method: "POST" });
      await refreshDashboard();
      showToast("Sample workspace data restored", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  const pingHealth = async () => {
    try {
      const res = await api("/api/health");
      $("#health-status-text").textContent = `Connected • DB: ${res.database} • ${formatRelativeTime(res.timestamp)}`;
    } catch (err) {
      $("#health-status-text").textContent = `Offline: ${err.message}`;
    }
  };
  $("#check-health-btn").addEventListener("click", pingHealth);
  pingHealth();

  const loadPolyglotStatus = async () => {
    const grid = $("#polyglot-grid");
    if (!grid) return;
    try {
      const res = await api("/api/polyglot/status");
      grid.innerHTML = res.engines
        .map((eng) => {
          const statusClass = eng.online ? "priority-low" : eng.runtime_installed ? "priority-medium" : "priority-high";
          const statusText = eng.online ? `Online :${eng.port}` : eng.runtime_installed ? "Ready" : "Code Only";
          return `
            <div class="polyglot-card">
              <div class="polyglot-top">
                <span class="polyglot-lang">${escapeHtml(eng.language)}</span>
                <span class="badge ${statusClass}">${escapeHtml(statusText)}</span>
              </div>
              <div class="polyglot-meta">
                <span>${escapeHtml(eng.file)}</span>
                <span>${Math.max(1, Math.round(eng.bytes / 1024))} KB</span>
              </div>
              <code class="polyglot-cmd">${escapeHtml(eng.command)}</code>
            </div>
          `;
        })
        .join("");
    } catch (err) {
      grid.innerHTML = `<div style="color: var(--text-muted); font-size: 0.85rem;">Could not inspect engines: ${escapeHtml(err.message)}</div>`;
    }
  };
  $("#refresh-polyglot-btn")?.addEventListener("click", loadPolyglotStatus);
  loadPolyglotStatus();

  // Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeTaskModal();
      closeMobileSidebar();
      return;
    }

    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (!state.user) return;

    if (e.key === "n" || e.key === "N") {
      e.preventDefault();
      openTaskModal(null);
    } else if (e.key === "/") {
      e.preventDefault();
      $("#global-search").focus();
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  bootstrap();
});
