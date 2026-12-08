import { catalog, detectLanguage, format } from "./i18n.js";

const VIEWS = ["visible", "active", "finished", "archived", "trashed"];
const THEME_KEY = "atb-theme";
const state = {
  language: detectLanguage(),
  theme: "dark",
  view: "visible",
  query: "",
  runs: [],
  cursor: 0,
  generation: null,
  selectedId: null,
  detail: null,
  report: null,
  reportLoading: false,
  connection: "loading",
  notice: "",
  seenEvents: new Set(),
  invalidateTimer: null,
  searchTimer: null,
  detailAbort: null,
  source: null,
  detailLoading: false,
  meta: null,
  modal: null,
};

const el = (id) => document.getElementById(id);

function loadStoredTheme() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch (_) {
    /* private mode */
  }
  return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function applyTheme(theme) {
  state.theme = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = state.theme;
  try {
    localStorage.setItem(THEME_KEY, state.theme);
  } catch (_) {
    /* private mode */
  }
  const toggle = el("theme-toggle");
  if (toggle) {
    const label = t(state.theme === "light" ? "themeDark" : "themeLight");
    toggle.textContent = state.theme === "light" ? "☀" : "☾";
    toggle.title = label;
    toggle.setAttribute("aria-label", label);
  }
}

function syncLanguageFlags() {
  const group = el("language-flags");
  if (!group) return;
  group.querySelectorAll(".lang-flag").forEach((button) => {
    const active = button.dataset.lang === state.language;
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
}

function shortcutSurfaceActive() {
  if (!document.hasFocus()) return false;
  const app = el("app");
  if (!app || app.classList.contains("hidden")) return false;
  if (state.modal) return false;
  const active = document.activeElement;
  if (active && (active.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName))) {
    return false;
  }
  if (active && active.closest("#auth-panel:not(.hidden)")) return false;
  const selection = window.getSelection();
  if (selection && !selection.isCollapsed && selection.toString().trim()) return false;
  if (active === document.body || active === document.documentElement || active == null) return true;
  return app.contains(active);
}

function t(key, values) {
  const messages = catalog(state.language);
  const text = key.split(".").reduce((node, part) => (node == null ? null : node[part]), messages) || key;
  return values ? format(text, values) : text;
}

function setConnection(value) {
  state.connection = value;
  const node = el("status");
  node.textContent = t(value);
  node.dataset.state = value;
}

async function api(path, options = {}) {
  const headers = Object.assign({ "X-ATB-Request": "1" }, options.headers || {});
  if (options.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { credentials: "same-origin", ...options, headers });
  if (response.status === 401) {
    setConnection("sessionExpired");
    el("app").classList.add("hidden");
    el("auth-panel").classList.remove("hidden");
    throw new Error("unauthorized");
  }
  return response;
}

async function exchange(code) {
  const response = await api("/api/v1/session", {
    method: "POST",
    body: JSON.stringify({ code }),
  });
  if (!response.ok) {
    const status = el("auth-status");
    status.textContent = t("authFailed");
    status.dataset.tone = "bad";
    return false;
  }
  history.replaceState(null, "", location.pathname);
  el("auth-panel").classList.add("hidden");
  el("app").classList.remove("hidden");
  return true;
}

function escapeText(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function safeHref(url) {
  try {
    if (!url || url.startsWith("/") || url.startsWith("#")) return url;
    const parsed = new URL(url, location.origin);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href;
  } catch (_) {
    return null;
  }
  return null;
}

function inlineMarkdown(text) {
  let value = escapeText(text);
  value = value.replace(/`([^`]+)`/g, (_, code) => `<code>${code}</code>`);
  value = value.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  value = value.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, (_, prefix, body) => `${prefix}<em>${body}</em>`);
  value = value.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, href) => {
    const safe = safeHref(href);
    return safe ? `<a href="${escapeText(safe)}" rel="noopener noreferrer">${label}</a>` : label;
  });
  return value;
}

function renderTable(rows) {
  if (rows.length < 2) return rows.map((row) => `<p>${inlineMarkdown(row)}</p>`).join("");
  const cells = rows.map((row) => row.replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim()));
  const isSep = (row) => row.every((cell) => /^:?-{3,}:?$/.test(cell));
  let head = cells[0];
  let body = cells.slice(1);
  if (body.length && isSep(body[0])) body = body.slice(1);
  else {
    head = null;
    body = cells;
  }
  const headHtml = head
    ? `<thead><tr>${head.map((cell) => `<th>${inlineMarkdown(cell)}</th>`).join("")}</tr></thead>`
    : "";
  const bodyHtml = `<tbody>${body.map((row) =>
    `<tr>${row.map((cell) => `<td>${inlineMarkdown(cell)}</td>`).join("")}</tr>`).join("")}</tbody>`;
  return `<table class="md-table">${headHtml}${bodyHtml}</table>`;
}

function renderMarkdown(text) {
  const source = String(text ?? "").replace(/\r\n?/g, "\n");
  const parts = [];
  let cursor = 0;
  const fence = /```([^\n]*)\n?([\s\S]*?)```/g;
  let match;
  while ((match = fence.exec(source))) {
    if (match.index > cursor) parts.push({ type: "text", value: source.slice(cursor, match.index) });
    parts.push({ type: "code", lang: match[1].trim(), value: match[2].replace(/\n$/, "") });
    cursor = match.index + match[0].length;
  }
  if (cursor < source.length) parts.push({ type: "text", value: source.slice(cursor) });

  const html = [];
  for (const part of parts) {
    if (part.type === "code") {
      html.push(`<pre class="report"><code>${escapeText(part.value)}</code></pre>`);
      continue;
    }
    const lines = part.value.split("\n");
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) {
        i += 1;
        continue;
      }
      const heading = /^(#{1,6})\s+(.*)$/.exec(line);
      if (heading) {
        const level = heading[1].length;
        html.push(`<h${level}>${inlineMarkdown(heading[2])}</h${level}>`);
        i += 1;
        continue;
      }
      if (/^\|.+\|$/.test(line.trim())) {
        const rows = [];
        while (i < lines.length && /^\|.+\|$/.test(lines[i].trim())) {
          rows.push(lines[i].trim());
          i += 1;
        }
        html.push(renderTable(rows));
        continue;
      }
      if (/^>\s?/.test(line)) {
        const quotes = [];
        while (i < lines.length && /^>\s?/.test(lines[i])) {
          quotes.push(lines[i].replace(/^>\s?/, ""));
          i += 1;
        }
        html.push(`<blockquote>${quotes.map((item) => `<p>${inlineMarkdown(item)}</p>`).join("")}</blockquote>`);
        continue;
      }
      if (/^([-*+]|\d+\.)\s+/.test(line) || /^\s{2,}([-*+]|\d+\.)\s+/.test(line)) {
        const items = [];
        while (i < lines.length && (/^([-*+]|\d+\.)\s+/.test(lines[i]) || /^\s{2,}([-*+]|\d+\.)\s+/.test(lines[i]))) {
          const nested = /^\s{2,}/.test(lines[i]);
          const body = lines[i].replace(/^\s*([-*+]|\d+\.)\s+/, "");
          items.push({ nested, body });
          i += 1;
        }
        const ordered = /^\d+\./.test(line.trim());
        const tag = ordered ? "ol" : "ul";
        html.push(`<${tag}>${items.map((item) =>
          `<li class="${item.nested ? "nested" : ""}">${inlineMarkdown(item.body)}</li>`).join("")}</${tag}>`);
        continue;
      }
      const paragraph = [line];
      i += 1;
      while (i < lines.length && lines[i].trim()
        && !/^(#{1,6})\s+/.test(lines[i])
        && !/^\|.+\|$/.test(lines[i].trim())
        && !/^>\s?/.test(lines[i])
        && !/^([-*+]|\d+\.)\s+/.test(lines[i])
        && !/^\s{2,}([-*+]|\d+\.)\s+/.test(lines[i])) {
        paragraph.push(lines[i]);
        i += 1;
      }
      html.push(`<p>${paragraph.map(inlineMarkdown).join("<br>")}</p>`);
    }
  }
  return `<div class="report-html">${html.join("")}</div>`;
}

function formatTokens(tokens) {
  if (!tokens || typeof tokens !== "object") return null;
  const total = Object.values(tokens).reduce((sum, value) => sum + (Number.isFinite(value) ? value : 0), 0);
  return total ? t("tokens", { count: total }) : null;
}

function formatMetrics(metrics) {
  if (!metrics) return `<p class="empty">${escapeText(t("pendingMetrics"))}</p>`;
  const lines = Object.entries(metrics).map(([phase, data]) => {
    const parts = [];
    if (data && data.duration_ms != null) parts.push(t("duration", { ms: data.duration_ms }));
    const tokenLabel = formatTokens(data && data.tokens);
    if (tokenLabel) parts.push(tokenLabel);
    if (!parts.length) parts.push(t("pendingMetrics"));
    return `<div class="metric-line"><span class="name">${escapeText(phase)}</span><span class="vals">${escapeText(parts.join(" · "))}</span></div>`;
  });
  return `<div class="metrics">${lines.join("") || `<p class="empty">${escapeText(t("pendingMetrics"))}</p>`}</div>`;
}

function actionButtons(detail) {
  const visibility = detail.visibility;
  const actions = [];
  if (visibility === "visible" && ["completed", "abandoned"].includes(detail.phase) && !detail.pending_approval) {
    actions.push(["archive", "archive"]);
  }
  if (visibility === "archived") actions.push(["restore", "restore"], ["trash", "trash"]);
  if (visibility === "trashed") actions.push(["restore", "restore"]);
  return actions;
}

function workerButtons(detail) {
  const buttons = [];
  const worker = detail.worker;
  const posix = state.meta && state.meta.posix_controls;
  if (worker === "running" && posix) {
    buttons.push(["pause", "pauseWorker"], ["stop", "stopWorker"]);
  } else if (worker === "paused" && posix) {
    buttons.push(["continue", "continueWorker"], ["stop", "stopWorker"]);
  } else if (worker === "stopping") {
    buttons.push(["stopping", "stoppingWorker"]);
  } else if (detail.resumable) {
    buttons.push(["resume", "resumeWorker"]);
  }
  if (detail.launch_id) buttons.push(["log", "launchLog"]);
  return buttons;
}

function closeModal() {
  state.modal = null;
  const root = el("modal-root");
  root.classList.add("hidden");
  root.setAttribute("aria-hidden", "true");
  el("modal-body").innerHTML = "";
  el("modal-title").textContent = "";
}

function openModal(title, bodyHtml, { focusSelector } = {}) {
  state.modal = { title };
  const root = el("modal-root");
  el("modal-title").textContent = title;
  el("modal-body").innerHTML = bodyHtml;
  root.classList.remove("hidden");
  root.setAttribute("aria-hidden", "false");
  const focus = focusSelector ? el("modal-body").querySelector(focusSelector) : null;
  if (focus) focus.focus();
}

function renderList() {
  const list = el("run-list");
  const empty = el("list-empty");
  list.innerHTML = "";
  el("run-count").textContent = t("runsCount", { count: state.runs.length });
  if (!state.runs.length) {
    empty.textContent = t("emptyList");
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");
  for (const run of state.runs) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "row";
    button.dataset.id = run.id;
    if (run.id === state.selectedId) button.setAttribute("aria-current", "true");
    button.innerHTML = `
      <span class="phase" data-phase="${escapeText(run.phase)}">${escapeText(run.phase)}</span>
      <span class="request">${escapeText(run.request)}</span>
      <span class="meta">${escapeText(run.workflow || "legacy")} · ${escapeText(run.id.slice(0, 12))}</span>`;
    button.addEventListener("click", () => selectRun(run.id));
    item.appendChild(button);
    list.appendChild(item);
  }
}

function renderDetail() {
  const panel = el("detail-body");
  if (state.detailLoading && !state.detail) {
    panel.innerHTML = `<div class="skeleton" aria-hidden="true"><span></span><span></span><span></span><span></span></div>`;
    return;
  }
  if (!state.detail) {
    panel.innerHTML = `<div class="empty-detail"><p class="empty">${escapeText(t("details"))}</p></div>`;
    return;
  }
  const detail = state.detail;
  const roles = (detail.executions || []).map((item) => {
    const note = item.status === "running" ? t("livenessUnknown") : (item.status || "unknown");
    return `<li><span class="role">${escapeText(item.role || "?")}</span><span class="meta">${escapeText(item.harness || "?")} · ${escapeText(note)}</span></li>`;
  }).join("") || `<li><span class="meta">${escapeText(t("noRuns"))}</span></li>`;

  const attempts = (detail.attempts || []).map((item) => {
    const outcome = item.outcome || (item.passed == null ? "" : item.passed ? "passed" : "failed");
    return `<li><span class="role">${escapeText(item.phase || item.kind)}</span><span class="meta">${escapeText(item.kind)} · ${escapeText(item.timestamp || "")}${outcome ? ` · ${escapeText(outcome)}` : ""}</span></li>`;
  }).join("") || `<li><span class="meta">—</span></li>`;

  const buttons = actionButtons(detail)
    .map(([action, label]) => `<button type="button" data-action="${action}" class="${action === "trash" ? "danger" : ""}">${escapeText(t(label))}</button>`)
    .join("");
  const workers = workerButtons(detail)
    .map(([action, label]) => {
      const disabled = action === "stopping" ? "disabled" : "";
      return `<button type="button" data-worker="${action}" ${disabled}>${escapeText(t(label))}</button>`;
    })
    .join("");

  panel.innerHTML = `
    <div class="detail-head">
      <div class="id-row">
        <p class="run-id">${escapeText(detail.id)}</p>
        <button type="button" class="ghost" id="copy-id">${escapeText(t("copyId"))}</button>
        <button type="button" class="ghost back" id="back-list">${escapeText(t("back"))}</button>
      </div>
      <p class="request">${escapeText(detail.request)}</p>
    </div>
    <div class="facts">
      <div class="fact"><span class="label">${escapeText(t("phase"))}</span><span class="value phase">${escapeText(detail.phase)}</span></div>
      <div class="fact"><span class="label">${escapeText(t("workflow"))}</span><span class="value">${escapeText(detail.workflow || "—")}</span></div>
      <div class="fact"><span class="label">${escapeText(t("visibility"))}</span><span class="value">${escapeText(detail.visibility)}</span></div>
      <div class="fact"><span class="label">${escapeText(t("revision"))}</span><span class="value">${escapeText(detail.revision)}</span></div>
      <div class="fact"><span class="label">${escapeText(t("worker"))}</span><span class="value">${escapeText(detail.worker || t("workerIdle"))}</span></div>
    </div>
    <div class="fact">
      <span class="label">${escapeText(t("stopReason"))}</span>
      <span class="value">${escapeText(detail.stop_reason || "—")}</span>
    </div>
    <div class="actions">${buttons}${workers}
      <button type="button" id="load-report" ${state.reportLoading ? "disabled" : ""}>${escapeText(t("loadReport"))}</button>
    </div>
    ${state.notice ? `<p class="notice">${escapeText(state.notice)}</p>` : ""}
    <section class="section"><h3>${escapeText(t("roles"))}</h3><ul>${roles}</ul></section>
    <section class="section"><h3>${escapeText(t("attempts"))}</h3><ul>${attempts}</ul></section>
    <section class="section"><h3>${escapeText(t("metrics"))}</h3>${formatMetrics(detail.phase_metrics)}</section>
  `;

  panel.querySelectorAll("[data-action]").forEach((button) => {
    button.addEventListener("click", () => mutate(button.dataset.action));
  });
  panel.querySelectorAll("[data-worker]").forEach((button) => {
    button.addEventListener("click", () => {
      if (button.dataset.worker === "log") return openLaunchLog(detail.launch_id);
      return workerAction(button.dataset.worker);
    });
  });
  const load = panel.querySelector("#load-report");
  if (load) load.addEventListener("click", loadReport);
  const back = panel.querySelector("#back-list");
  if (back) back.addEventListener("click", () => {
    document.body.classList.remove("detail-open");
  });
  const copy = panel.querySelector("#copy-id");
  if (copy) copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(detail.id);
      copy.textContent = t("copied");
      setTimeout(() => { copy.textContent = t("copyId"); }, 1200);
    } catch (_) {
      state.notice = t("error");
      renderDetail();
    }
  });
}

async function loadSnapshot({ quiet } = {}) {
  if (!quiet) setConnection(state.source ? "reconnecting" : "loading");
  const params = new URLSearchParams({ view: state.view, q: state.query });
  if (state.generation) params.set("generation", state.generation);
  const response = await api(`/api/v1/snapshot?${params}`);
  const payload = await response.json();
  if (payload.reset) {
    state.generation = payload.generation;
    return loadSnapshot({ quiet });
  }
  state.runs = payload.runs || [];
  state.cursor = payload.cursor || 0;
  state.generation = payload.generation;
  renderList();
  setConnection("connected");
}

async function loadMeta() {
  const response = await api("/api/v1/meta");
  if (!response.ok) return;
  state.meta = await response.json();
}

async function selectRun(id) {
  state.selectedId = id;
  state.report = null;
  state.notice = "";
  state.detailLoading = true;
  document.body.classList.add("detail-open");
  renderList();
  renderDetail();
  if (state.detailAbort) state.detailAbort.abort();
  state.detailAbort = new AbortController();
  const selected = id;
  try {
    const response = await api(`/api/v1/runs/${id}`, { signal: state.detailAbort.signal });
    if (!response.ok) {
      state.detail = null;
      state.detailLoading = false;
      renderDetail();
      return;
    }
    const detail = await response.json();
    if (state.selectedId !== selected) return;
    state.detail = detail;
    state.detailLoading = false;
    renderDetail();
  } catch (error) {
    if (error.name === "AbortError") return;
    state.detailLoading = false;
    setConnection("error");
  }
}

async function loadReport() {
  if (!state.selectedId) return;
  state.reportLoading = true;
  renderDetail();
  try {
    const response = await api(`/api/v1/runs/${state.selectedId}/report`);
    if (!response.ok) {
      state.notice = t("error");
      return;
    }
    state.report = await response.text();
    openModal(t("report"), renderMarkdown(state.report));
  } finally {
    state.reportLoading = false;
    renderDetail();
  }
}

async function openLaunchLog(launchId) {
  if (!launchId) return;
  const response = await api(`/api/v1/launches/${launchId}`);
  if (!response.ok) {
    state.notice = t("error");
    renderDetail();
    return;
  }
  const payload = await response.json();
  openModal(t("launchLog"), renderMarkdown("```text\n" + (payload.body || "") + "\n```"));
}

async function mutate(action) {
  if (!state.detail) return;
  if (action === "trash" && !window.confirm(t("confirmTrash"))) return;
  const response = await api(`/api/v1/runs/${state.detail.id}/actions`, {
    method: "POST",
    body: JSON.stringify({ action, expected_revision: state.detail.revision }),
  });
  if (response.status === 409) {
    state.notice = t("concurrent");
    await selectRun(state.detail.id);
    await loadSnapshot({ quiet: true });
    return;
  }
  if (!response.ok) {
    state.notice = t("error");
    renderDetail();
    return;
  }
  const result = await response.json();
  state.detail = { ...state.detail, visibility: result.visibility, revision: result.revision };
  state.notice = "";
  await loadSnapshot({ quiet: true });
  renderDetail();
}

async function workerAction(action) {
  if (!state.detail) return;
  const response = await api(`/api/v1/runs/${state.detail.id}/worker`, {
    method: "POST",
    body: JSON.stringify({ action }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    state.notice = (payload.error && payload.error.message) || t("error");
    renderDetail();
    return;
  }
  state.notice = "";
  await selectRun(state.detail.id);
  await loadSnapshot({ quiet: true });
}

function openNewTaskModal() {
  const workflows = (state.meta && state.meta.workflows) || ["sdlc"];
  const harnesses = ["", ...((state.meta && state.meta.harnesses) || [])];
  const repo = (state.meta && state.meta.repo) || "";
  openModal(t("newTask"), `
    <form id="task-form" class="form-grid">
      <label><span>${escapeText(t("repository"))}</span>
        <input value="${escapeText(repo)}" disabled>
      </label>
      <label><span>${escapeText(t("request"))}</span>
        <textarea id="task-request" rows="4" required maxlength="10000"></textarea>
      </label>
      <label><span>${escapeText(t("workflow"))}</span>
        <select id="task-workflow">${workflows.map((name) =>
          `<option value="${escapeText(name)}" ${name === "sdlc" ? "selected" : ""}>${escapeText(name)}</option>`).join("")}</select>
      </label>
      <label><span>${escapeText(t("checkCommand"))}</span>
        <input id="task-check" maxlength="1000" placeholder="${escapeText(t("blankDefault"))}">
      </label>
      <label><span>${escapeText(t("harness"))}</span>
        <select id="task-harness">${harnesses.map((name) =>
          `<option value="${escapeText(name)}">${escapeText(name || t("blankDefault"))}</option>`).join("")}</select>
      </label>
      <p class="hint">${escapeText(t("taskHint"))}</p>
      <p id="task-error" class="notice hidden"></p>
      <div class="actions">
        <button type="submit" class="primary">${escapeText(t("startTask"))}</button>
        <button type="button" class="ghost" data-close="1">${escapeText(t("cancel"))}</button>
      </div>
    </form>
  `, { focusSelector: "#task-request" });
  const form = el("modal-body").querySelector("#task-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = el("modal-body").querySelector("#task-error");
    error.classList.add("hidden");
    const body = {
      request: el("modal-body").querySelector("#task-request").value,
      workflow: el("modal-body").querySelector("#task-workflow").value,
      check: el("modal-body").querySelector("#task-check").value,
      harness: el("modal-body").querySelector("#task-harness").value,
    };
    const response = await api("/api/v1/tasks", { method: "POST", body: JSON.stringify(body) });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      error.textContent = (payload.error && payload.error.message) || t("error");
      error.classList.remove("hidden");
      return;
    }
    closeModal();
    state.notice = t("taskStarted");
    await loadSnapshot({ quiet: true });
    renderDetail();
  });
}

async function openConfigModal() {
  const response = await api("/api/v1/config");
  if (!response.ok) {
    state.notice = t("error");
    renderDetail();
    return;
  }
  const payload = await response.json();
  const fields = payload.fields.map((field, index) => {
    const label = field.key === "+" ? t("newSkill") : `${field.table}.${field.key}`;
    return `<label><span>${escapeText(label)}</span>
      <input data-index="${index}" value="${escapeText(field.value)}" maxlength="10000">
    </label>`;
  }).join("");
  openModal(t("configuration"), `
    <form id="config-form" class="form-grid">
      <p class="hint mono">${escapeText(payload.path)}</p>
      ${fields}
      <p id="config-error" class="notice hidden"></p>
      <div class="actions">
        <button type="submit" class="primary">${escapeText(t("saveConfig"))}</button>
        <button type="button" class="ghost" data-close="1">${escapeText(t("cancel"))}</button>
      </div>
    </form>
  `, { focusSelector: "input[data-index]" });
  const form = el("modal-body").querySelector("#config-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = el("modal-body").querySelector("#config-error");
    error.classList.add("hidden");
    const values = [...el("modal-body").querySelectorAll("input[data-index]")]
      .sort((a, b) => Number(a.dataset.index) - Number(b.dataset.index))
      .map((input) => input.value);
    const save = await api("/api/v1/config", {
      method: "POST",
      body: JSON.stringify({ revision: payload.revision, values }),
    });
    if (save.status === 409) {
      error.textContent = t("configConflict");
      error.classList.remove("hidden");
      return;
    }
    if (!save.ok) {
      const body = await save.json().catch(() => ({}));
      error.textContent = (body.error && body.error.message) || t("error");
      error.classList.remove("hidden");
      return;
    }
    closeModal();
    state.notice = t("configSaved");
    await loadMeta();
    renderDetail();
  });
}

function scheduleInvalidate() {
  if (state.invalidateTimer) return;
  state.invalidateTimer = setTimeout(async () => {
    state.invalidateTimer = null;
    try {
      await loadSnapshot({ quiet: true });
      if (state.selectedId) await selectRun(state.selectedId);
    } catch (_) {
      setConnection("error");
    }
  }, 150);
}

function openEvents() {
  if (state.source) {
    state.source.close();
    state.source = null;
  }
  const params = new URLSearchParams({ after: String(state.cursor) });
  if (state.generation) params.set("generation", state.generation);
  const source = new EventSource(`/api/v1/events?${params}`);
  state.source = source;
  source.addEventListener("run.changed", (event) => {
    if (event.lastEventId && state.seenEvents.has(event.lastEventId)) return;
    if (event.lastEventId) {
      state.seenEvents.add(event.lastEventId);
      state.cursor = Math.max(state.cursor, Number(event.lastEventId));
    }
    setConnection("connected");
    scheduleInvalidate();
  });
  source.addEventListener("reset", async () => {
    state.seenEvents.clear();
    source.close();
    state.source = null;
    await loadSnapshot({ quiet: true });
    openEvents();
  });
  source.onerror = () => setConnection("reconnecting");
  source.onopen = () => setConnection("connected");
}

function applyI18n() {
  document.documentElement.lang = state.language === "pt-BR" ? "pt-BR" : state.language;
  el("title").textContent = t("title");
  el("list-heading").textContent = t("queue");
  el("search").placeholder = t("search");
  el("view-label").textContent = t("views." + state.view);
  syncLanguageFlags();
  el("refresh").textContent = t("refresh");
  el("new-task").textContent = t("newTask");
  el("open-config").textContent = t("configuration");
  el("auth-title").textContent = t("signIn");
  el("auth-code-label").textContent = t("code");
  el("auth-submit").textContent = t("signIn");
  el("auth-lead").textContent = t("authLead");
  el("auth-hint").textContent = t("authHint");
  el("shortcuts").textContent = t("shortcuts");
  el("scope-note").textContent = t("scopeNote");
  const placeholder = el("detail-placeholder");
  if (placeholder) placeholder.textContent = t("details");
  setConnection(state.connection);
  const select = el("view");
  select.innerHTML = VIEWS.map((view) => `<option value="${view}">${escapeText(t("views." + view))}</option>`).join("");
  select.value = state.view;
  renderList();
  renderDetail();
}

function bindChrome() {
  el("view").addEventListener("change", async (event) => {
    state.view = event.target.value;
    el("view-label").textContent = t("views." + state.view);
    await loadSnapshot();
  });
  el("search").addEventListener("input", (event) => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(async () => {
      state.query = event.target.value.trim();
      await loadSnapshot({ quiet: true });
    }, 200);
  });
  el("refresh").addEventListener("click", async () => {
    await loadSnapshot();
    if (state.selectedId) await selectRun(state.selectedId);
  });
  el("new-task").addEventListener("click", openNewTaskModal);
  el("open-config").addEventListener("click", openConfigModal);
  el("theme-toggle").addEventListener("click", () => {
    applyTheme(state.theme === "light" ? "dark" : "light");
  });
  el("language-flags").addEventListener("click", (event) => {
    const button = event.target.closest(".lang-flag");
    if (!button || !button.dataset.lang) return;
    state.language = button.dataset.lang;
    applyI18n();
  });
  el("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const code = new FormData(event.target).get("code");
    if (await exchange(code)) await bootApp();
  });
  el("modal-close").addEventListener("click", closeModal);
  el("modal-root").addEventListener("click", (event) => {
    if (event.target.dataset.close) closeModal();
  });
  document.addEventListener("keydown", async (event) => {
    if (state.modal && event.key === "Escape") {
      closeModal();
      return;
    }
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (!shortcutSurfaceActive()) return;
    const tag = event.target.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") {
      if (event.key === "Escape" && tag === "INPUT") {
        event.target.blur();
      }
      return;
    }
    if (event.key === "j" || event.key === "k") {
      if (!state.runs.length) return;
      const index = Math.max(0, state.runs.findIndex((run) => run.id === state.selectedId));
      const next = event.key === "j"
        ? Math.min(state.runs.length - 1, state.selectedId ? index + 1 : 0)
        : Math.max(0, state.selectedId ? index - 1 : 0);
      await selectRun(state.runs[next].id);
    } else if (event.key === "Enter" && state.selectedId) {
      document.body.classList.add("detail-open");
    } else if (event.key === "Escape") {
      document.body.classList.remove("detail-open");
    } else if (event.key === "v") {
      state.view = VIEWS[(VIEWS.indexOf(state.view) + 1) % VIEWS.length];
      el("view").value = state.view;
      el("view-label").textContent = t("views." + state.view);
      await loadSnapshot();
    } else if (event.key === "/") {
      event.preventDefault();
      el("search").focus();
      el("search").select();
    } else if (event.key === "p" && state.selectedId) {
      await loadReport();
    } else if (event.key === "n") {
      openNewTaskModal();
    } else if (event.key === "c") {
      await openConfigModal();
    } else if (event.key === "r") {
      await loadSnapshot();
      if (state.selectedId) await selectRun(state.selectedId);
    }
  });
}

async function bootApp() {
  applyI18n();
  try {
    await loadMeta();
    await loadSnapshot();
    openEvents();
  } catch (error) {
    if (error && error.message === "unauthorized") return;
    setConnection("error");
    el("list-empty").textContent = t("error");
    el("list-empty").classList.remove("hidden");
  }
}

async function main() {
  applyTheme(loadStoredTheme());
  bindChrome();
  applyI18n();
  try {
    const hash = location.hash.replace(/^#/, "");
    if (hash) {
      if (await exchange(hash)) await bootApp();
      else el("auth-panel").classList.remove("hidden");
      return;
    }
    const probe = await fetch("/api/v1/snapshot", { credentials: "same-origin" });
    if (probe.status === 401) {
      el("auth-panel").classList.remove("hidden");
      el("app").classList.add("hidden");
      return;
    }
    el("auth-panel").classList.add("hidden");
    el("app").classList.remove("hidden");
    await bootApp();
  } catch (error) {
    if (error && error.message === "unauthorized") return;
    setConnection("error");
  }
}

main();
