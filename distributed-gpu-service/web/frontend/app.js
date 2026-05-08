// Vanilla-JS dashboard. All API traffic goes through /api/v1/, which the
// web backend proxies to the GPU server using the user's session JWT.
"use strict";

const API = "/api/v1";

async function api(path, opts = {}) {
  const r = await fetch(API + path, {
    credentials: "same-origin",
    ...opts,
  });
  if (r.status === 401) {
    window.location.href = "/signin";
    throw new Error("not signed in");
  }
  if (!r.ok) {
    const text = await r.text();
    throw new Error(`${r.status}: ${text}`);
  }
  const ctype = r.headers.get("content-type") || "";
  return ctype.includes("application/json") ? r.json() : r.text();
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "html") node.innerHTML = v;
    else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2), v);
    } else node.setAttribute(k, v);
  }
  for (const c of children) {
    if (c == null) continue;
    node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return node;
}

function setTab(name) {
  document.querySelectorAll("nav button").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === name)
  );
  document.querySelectorAll(".tab").forEach((s) =>
    s.classList.toggle("active", s.id === `tab-${name}`)
  );
  if (name === "jobs") refreshJobs();
  if (name === "models") refreshModels();
  if (name === "api-token") loadApiToken();
}

document.querySelectorAll("nav button").forEach((b) =>
  b.addEventListener("click", () => setTab(b.dataset.tab))
);

async function loadMe() {
  try {
    const me = await fetch("/auth/me", { credentials: "same-origin" });
    if (!me.ok) {
      window.location.href = "/signin";
      return;
    }
    const data = await me.json();
    document.getElementById("who").textContent =
      `${data.email} (${data.provider})`;
  } catch (_) {
    window.location.href = "/signin";
  }
}

async function refreshGpus() {
  const div = document.getElementById("gpus");
  div.replaceChildren("loading...");
  try {
    const info = await api("/system/gpus");
    if (!info.cuda_available) {
      div.replaceChildren(el("p", {}, "CUDA not available on the server."));
      return;
    }
    const table = el("table");
    table.appendChild(
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          el("th", {}, "idx"),
          el("th", {}, "name"),
          el("th", {}, "free / total (MB)"),
          el("th", {}, "compute")
        )
      )
    );
    const tbody = el("tbody");
    for (const d of info.devices) {
      tbody.appendChild(
        el(
          "tr",
          {},
          el("td", {}, String(d.index)),
          el("td", {}, d.name),
          el("td", {}, `${d.free_memory_mb} / ${d.total_memory_mb}`),
          el("td", {}, d.compute_capability || "?")
        )
      );
    }
    table.appendChild(tbody);
    div.replaceChildren(table);
  } catch (e) {
    div.replaceChildren(el("p", { class: "status-failed" }, String(e.message)));
  }
}

async function refreshJobs() {
  const out = await api("/jobs");
  const tbody = document.querySelector("#jobs-table tbody");
  tbody.replaceChildren();
  for (const j of out.jobs) {
    const tr = el(
      "tr",
      {},
      el("td", { class: "id" }, j.id),
      el("td", {}, j.name),
      el("td", { class: `status-${j.status}` }, j.status),
      el("td", {}, new Date(j.submitted_at).toLocaleString()),
      el("td", {}, j.exit_code === null ? "-" : String(j.exit_code))
    );
    const actions = el("td");
    actions.appendChild(
      el("button", { class: "link", onclick: () => viewJob(j.id) }, "view")
    );
    if (j.status === "running" || j.status === "queued") {
      actions.appendChild(
        el(
          "button",
          {
            class: "link",
            onclick: async () => {
              await api(`/jobs/${j.id}`, { method: "DELETE" });
              refreshJobs();
            },
          },
          "cancel"
        )
      );
    }
    tr.appendChild(actions);
    tbody.appendChild(tr);
  }
  const recent = document.getElementById("recent");
  if (recent) {
    const t = document.querySelector("#jobs-table").cloneNode(true);
    recent.replaceChildren(t);
  }
}

let logSocket = null;

async function viewJob(id) {
  const detail = document.getElementById("job-detail");
  detail.classList.remove("hidden");
  document.getElementById("jd-id").textContent = id;
  const meta = document.getElementById("jd-meta");
  meta.replaceChildren("loading...");

  const job = await api(`/jobs/${id}`);
  meta.replaceChildren(
    el(
      "pre",
      {},
      JSON.stringify(
        {
          status: job.status,
          submitted_at: job.submitted_at,
          started_at: job.started_at,
          ended_at: job.ended_at,
          exit_code: job.exit_code,
          gpus: job.gpus,
          error: job.error,
        },
        null,
        2
      )
    )
  );
  const arts = document.getElementById("jd-artifacts");
  arts.replaceChildren();
  for (const a of job.artifacts || []) {
    arts.appendChild(
      el(
        "li",
        {},
        el("a", { href: `${API}/jobs/${id}/artifacts/${a}`, target: "_blank" }, a)
      )
    );
  }

  const pre = document.getElementById("jd-logs");
  pre.replaceChildren();

  if (logSocket) {
    try {
      logSocket.close();
    } catch (_) {}
  }
  const wsProto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${wsProto}//${location.host}${API}/jobs/${id}/logs`);
  logSocket = ws;
  ws.onmessage = (ev) => {
    let frame;
    try {
      frame = JSON.parse(ev.data);
    } catch (_) {
      pre.appendChild(document.createTextNode(ev.data + "\n"));
      return;
    }
    if (frame.stream === "control") {
      pre.appendChild(
        el(
          "div",
          { class: "muted" },
          `[ended status=${frame.status} exit=${frame.exit_code}]`
        )
      );
      refreshJobs();
      return;
    }
    const line = el(
      "span",
      { class: frame.stream === "stderr" ? "err" : "" },
      (frame.line || "") + "\n"
    );
    pre.appendChild(line);
    pre.scrollTop = pre.scrollHeight;
  };
  ws.onerror = () => {
    pre.appendChild(el("div", { class: "err" }, "[log socket error]"));
  };
}

async function refreshModels() {
  const div = document.getElementById("models");
  div.replaceChildren("loading...");
  try {
    const out = await api("/models");
    if (out.models.length === 0) {
      div.replaceChildren(el("p", { class: "muted" }, "no models registered"));
      return;
    }
    const table = el("table");
    table.appendChild(
      el(
        "thead",
        {},
        el("tr", {}, el("th", {}, "name"), el("th", {}, "version"))
      )
    );
    const tbody = el("tbody");
    for (const m of out.models) {
      tbody.appendChild(
        el("tr", {}, el("td", {}, m.name), el("td", {}, m.version))
      );
    }
    table.appendChild(tbody);
    div.replaceChildren(table);
  } catch (e) {
    div.replaceChildren(el("p", { class: "status-failed" }, e.message));
  }
}

document.getElementById("inf-run").addEventListener("click", async () => {
  const out = document.getElementById("inf-result");
  out.textContent = "running...";
  try {
    const result = await api("/inference", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        model: document.getElementById("inf-model").value.trim(),
        version: document.getElementById("inf-version").value.trim() || "1",
        payload: JSON.parse(document.getElementById("inf-payload").value),
      }),
    });
    out.textContent = JSON.stringify(result, null, 2);
  } catch (e) {
    out.textContent = "error: " + e.message;
  }
});

async function loadApiToken() {
  try {
    const r = await fetch("/auth/api-token", { credentials: "same-origin" });
    if (!r.ok) return;
    const data = await r.json();
    document.getElementById("api-token").value = data.token || "";
    document.getElementById("api-token-exp").textContent = data.expires_at
      ? new Date(data.expires_at * 1000).toLocaleString()
      : "?";
  } catch (_) {}
}

(async function main() {
  await loadMe();
  await refreshGpus();
  await refreshJobs();
  setInterval(refreshJobs, 5000);
})();
