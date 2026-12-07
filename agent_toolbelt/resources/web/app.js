import { catalog, detectLanguage, format } from "./i18n.js";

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
  reportLoading: false,
  connection: "loading",
  notice: "",
  seenEvents: new Set(),
  invalidateTimer: null,
  searchTimer: null,
  detailAbort: null,
  source: null,
  detailLoading: false,
};

const el = (id) => document.getElementById(id);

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

function renderMarkdown(text) {
  const escaped = escapeText(text);
  const withCode = escaped.replace(/```[\s\S]*?```/g, (block) => {
    const body = block.replace(/^```[^\n]*\n?/, "").replace(/```$/, "");
    return `<pre class="report">${body}</pre>`;
  });
  const withLinks = withCode.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, href) => {
    const safe = safeHref(href);
    return safe ? `<a href="${escapeText(safe)}" rel="noopener noreferrer">${label}</a>` : label;
  });
  return `<div class="report-html">${withLinks.replace(/\n\n/g, "<br><br>")}</div>`;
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

  const reportBlock = state.reportLoading
    ? `<div class="skeleton"><span></span><span></span><span></span></div>`
    : (state.report ? renderMarkdown(state.report) : `<p class="empty">${escapeText(t("loadReport"))}</p>`);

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
    </div>
    <div class="fact">
      <span class="label">${escapeText(t("stopReason"))}</span>
      <span class="value">${escapeText(detail.stop_reason || "—")}</span>
    </div>
    <div class="actions">${buttons}
      <button type="button" id="load-report" ${state.reportLoading ? "disabled" : ""}>${escapeText(t("loadReport"))}</button>
    </div>
    ${state.notice ? `<p class="notice">${escapeText(state.notice)}</p>` : ""}
    <section class="section"><h3>${escapeText(t("roles"))}</h3><ul>${roles}</ul></section>
    <section class="section"><h3>${escapeText(t("attempts"))}</h3><ul>${attempts}</ul></section>
    <section class="section"><h3>${escapeText(t("metrics"))}</h3>${formatMetrics(detail.phase_metrics)}</section>
    <section class="section"><h3>${escapeText(t("report"))}</h3><div id="report-body">${reportBlock}</div></section>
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
  } finally {
    state.reportLoading = false;
    renderDetail();
  }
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
  el("language-label").textContent = t("language");
  el("refresh").textContent = t("refresh");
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
  el("language").addEventListener("change", (event) => {
    state.language = event.target.value;
    applyI18n();
  });
  el("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const code = new FormData(event.target).get("code");
    if (await exchange(code)) await bootApp();
  });
  document.addEventListener("keydown", async (event) => {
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
    } else if (event.key === "r") {
      await loadSnapshot();
      if (state.selectedId) await selectRun(state.selectedId);
    }
  });
}

async function bootApp() {
  applyI18n();
  try {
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
  bindChrome();
  el("language").value = state.language;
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
