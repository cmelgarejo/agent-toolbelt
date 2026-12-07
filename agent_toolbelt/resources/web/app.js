import { catalog, detectLanguage } from "./i18n.js";

const VIEWS = ["visible", "active", "finished", "archived", "trashed"];
const state = {
  language: detectLanguage(),
  view: "visible",
  query: "",
  runs: [],
  cursor: 0,
  generation: null,
  selectedId: null,
  detail: null,
  report: null,
  connection: "loading",
  notice: "",
  nextBefore: null,
  seenEvents: new Set(),
  invalidateTimer: null,
  detailAbort: null,
  source: null,
};

const el = (id) => document.getElementById(id);

function t(key) {
  const messages = catalog(state.language);
  return key.split(".").reduce((node, part) => (node == null ? null : node[part]), messages) || key;
}

function setConnection(value) {
  state.connection = value;
  el("status").textContent = t(value);
}

async function api(path, options = {}) {
  const headers = Object.assign({ "X-ATB-Request": "1" }, options.headers || {});
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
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
    el("auth-status").textContent = t("error");
    return false;
  }
  history.replaceState(null, "", location.pathname);
  el("auth-panel").classList.add("hidden");
  el("app").classList.remove("hidden");
  return true;
}

function renderList() {
  const list = el("run-list");
  list.innerHTML = "";
  if (!state.runs.length) {
    list.innerHTML = `<li class="muted">${t("noRuns")}</li>`;
    return;
  }
  for (const run of state.runs) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "row";
    button.dataset.id = run.id;
    if (run.id === state.selectedId) button.setAttribute("aria-current", "true");
    button.innerHTML = `<span class="phase">${escapeText(run.phase)}</span>
      <span>${escapeText(run.request)}</span>
      <span class="meta">${escapeText(run.workflow || "")} · ${escapeText(run.id.slice(0, 12))}</span>`;
    button.addEventListener("click", () => selectRun(run.id));
    item.appendChild(button);
    list.appendChild(item);
  }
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

function renderMarkdown(text) {
  // Escape first, then apply a small safe subset. No raw HTML.
  const escaped = escapeText(text);
  const withCode = escaped.replace(/```[\s\S]*?```/g, (block) => {
    const body = block.replace(/^```[^\n]*\n?/, "").replace(/```$/, "");
    return `<pre class="report">${body}</pre>`;
  });
  const withLinks = withCode.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, href) => {
    const safe = safeHref(href);
    return safe ? `<a href="${escapeText(safe)}" rel="noopener noreferrer">${label}</a>` : label;
  });
  return withLinks.replace(/\n\n/g, "<br><br>");
}

function actionButtons(detail) {
  const visibility = detail.visibility;
  const actions = [];
  if (visibility === "visible" && ["completed", "abandoned"].includes(detail.phase) && !detail.pending_approval) {
    actions.push(["archive", "archive"]);
  }
  if (visibility === "archived") {
    actions.push(["restore", "restore"], ["trash", "trash"]);
  }
  if (visibility === "trashed") {
    actions.push(["restore", "restore"]);
  }
  return actions;
}

function renderDetail() {
  const panel = el("detail-body");
  if (!state.detail) {
    panel.innerHTML = `<p class="muted">${t("details")}</p>`;
    return;
  }
  const detail = state.detail;
  const roles = (detail.executions || [])
    .map((item) => {
      const note = item.status === "running" ? t("livenessUnknown") : item.status;
      return `<li>${escapeText(item.role || "?")} / ${escapeText(item.harness || "?")} · ${escapeText(note)}</li>`;
    })
    .join("") || `<li class="muted">${t("noRuns")}</li>`;
  const attempts = (detail.attempts || [])
    .map((item) => `<li>${escapeText(item.kind)} · ${escapeText(item.phase || "")} · ${escapeText(item.timestamp || "")}</li>`)
    .join("") || `<li class="muted">—</li>`;
  const metrics = detail.phase_metrics
    ? `<pre class="report">${escapeText(JSON.stringify(detail.phase_metrics, null, 2))}</pre>`
    : `<p class="muted">${t("pendingMetrics")}</p>`;
  const buttons = actionButtons(detail)
    .map(([action, label]) => `<button type="button" data-action="${action}" class="${action === "trash" ? "danger" : ""}">${t(label)}</button>`)
    .join("");
  panel.innerHTML = `
    <h2>${escapeText(detail.id)}</h2>
    <p>${escapeText(detail.request)}</p>
    <p><strong>${t("phase")}:</strong> ${escapeText(detail.phase)}
       · <strong>${t("workflow")}:</strong> ${escapeText(detail.workflow || "—")}</p>
    <p><strong>${t("stopReason")}:</strong> ${escapeText(detail.stop_reason || "—")}</p>
    <div class="actions">${buttons}
      <button type="button" id="load-report">${t("loadReport")}</button>
      <button type="button" class="back mobile-only" id="back-list">${t("back")}</button>
    </div>
    <h3>${t("roles")}</h3><ul>${roles}</ul>
    <h3>${t("attempts")}</h3><ul>${attempts}</ul>
    <h3>${t("metrics")}</h3>${metrics}
    <h3>${t("report")}</h3>
    <div id="report-body">${state.report ? renderMarkdown(state.report) : `<p class="muted">${t("loadReport")}</p>`}</div>
    <p class="notice" id="detail-notice">${escapeText(state.notice)}</p>
  `;
  panel.querySelectorAll("[data-action]").forEach((button) => {
    button.addEventListener("click", () => mutate(button.dataset.action));
  });
  const load = panel.querySelector("#load-report");
  if (load) load.addEventListener("click", loadReport);
  const back = panel.querySelector("#back-list");
  if (back) back.addEventListener("click", () => {
    document.body.classList.remove("detail-open");
  });
}

async function loadSnapshot() {
  setConnection(state.source ? "reconnecting" : "loading");
  const params = new URLSearchParams({ view: state.view, q: state.query });
  if (state.generation) params.set("generation", state.generation);
  const response = await api(`/api/v1/snapshot?${params}`);
  const payload = await response.json();
  if (payload.reset) {
    state.generation = payload.generation;
    return loadSnapshot();
  }
  state.runs = payload.runs || [];
  state.cursor = payload.cursor || 0;
  state.generation = payload.generation;
  if (state.selectedId && !state.runs.some((run) => run.id === state.selectedId)) {
    // Keep selection if it merely left this view; detail can still refresh.
  }
  renderList();
  setConnection("connected");
}

async function selectRun(id) {
  state.selectedId = id;
  state.report = null;
  state.notice = "";
  document.body.classList.add("detail-open");
  renderList();
  if (state.detailAbort) state.detailAbort.abort();
  state.detailAbort = new AbortController();
  const selected = id;
  const response = await api(`/api/v1/runs/${id}`, { signal: state.detailAbort.signal });
  if (!response.ok) {
    state.detail = null;
    renderDetail();
    return;
  }
  const detail = await response.json();
  if (state.selectedId !== selected) return;
  state.detail = detail;
  renderDetail();
}

async function loadReport() {
  if (!state.selectedId) return;
  const response = await api(`/api/v1/runs/${state.selectedId}/report`);
  if (!response.ok) return;
  state.report = await response.text();
  renderDetail();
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
    await loadSnapshot();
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
  await loadSnapshot();
  renderDetail();
}

function scheduleInvalidate() {
  if (state.invalidateTimer) return;
  state.invalidateTimer = setTimeout(async () => {
    state.invalidateTimer = null;
    try {
      await loadSnapshot();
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
    await loadSnapshot();
    openEvents();
  });
  source.onerror = () => {
    setConnection("reconnecting");
  };
  source.onopen = () => setConnection("connected");
}

function applyI18n() {
  el("title").textContent = t("title");
  el("search").placeholder = t("search");
  el("view-label").textContent = t("views." + state.view);
  el("language-label").textContent = t("language");
  el("auth-title").textContent = t("signIn");
  el("auth-code-label").textContent = t("code");
  el("auth-submit").textContent = t("signIn");
  setConnection(state.connection);
  const select = el("view");
  select.innerHTML = VIEWS.map((view) => `<option value="${view}">${t("views." + view)}</option>`).join("");
  select.value = state.view;
  renderList();
  renderDetail();
}

function bindChrome() {
  el("view").addEventListener("change", async (event) => {
    state.view = event.target.value;
    await loadSnapshot();
  });
  el("search").addEventListener("keydown", async (event) => {
    if (event.key === "Enter") {
      state.query = event.target.value.trim();
      await loadSnapshot();
    }
  });
  el("language").addEventListener("change", (event) => {
    state.language = event.target.value;
    applyI18n();
  });
  el("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const code = new FormData(event.target).get("code");
    if (await exchange(code)) {
      await bootApp();
    }
  });
  document.addEventListener("keydown", async (event) => {
    const tag = event.target.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    if (event.key === "j" || event.key === "k") {
      if (!state.runs.length) return;
      const index = Math.max(0, state.runs.findIndex((run) => run.id === state.selectedId));
      const next = event.key === "j"
        ? Math.min(state.runs.length - 1, (state.selectedId ? index + 1 : 0))
        : Math.max(0, (state.selectedId ? index - 1 : 0));
      await selectRun(state.runs[next].id);
    } else if (event.key === "v") {
      state.view = VIEWS[(VIEWS.indexOf(state.view) + 1) % VIEWS.length];
      el("view").value = state.view;
      await loadSnapshot();
    } else if (event.key === "/") {
      event.preventDefault();
      el("search").focus();
    }
  });
}

async function bootApp() {
  applyI18n();
  await loadSnapshot();
  openEvents();
}

async function main() {
  bindChrome();
  el("language").value = state.language;
  applyI18n();
  const hash = location.hash.replace(/^#/, "");
  if (hash) {
    if (await exchange(hash)) await bootApp();
    return;
  }
  // Probe session: snapshot without cookie shows auth panel.
  const probe = await fetch("/api/v1/snapshot", { credentials: "same-origin" });
  if (probe.status === 401) {
    el("auth-panel").classList.remove("hidden");
    el("app").classList.add("hidden");
    return;
  }
  el("auth-panel").classList.add("hidden");
  el("app").classList.remove("hidden");
  await bootApp();
}

main();
