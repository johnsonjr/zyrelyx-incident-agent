"use strict";

const $ = (id) => document.getElementById(id);

// Every value from the server is set as text, never as HTML. Claims and
// alerts are untrusted input.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined));
  return node;
}

const state = { catalog: null, health: null };
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const show = (value) => (typeof value === "string" ? value : JSON.stringify(value));
const formatMs = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms.toFixed(2)} ms`);

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("The server did not respond. Check that it is running, then try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  if (response.status === 429) {
    const wait = response.headers.get("Retry-After") || "60";
    throw new Error(`The run limit was reached. Try again in ${plural(Number(wait), "second")}.`);
  }
  if (response.status === 401) throw new Error("This server needs a valid run token.");
  throw new Error(typeof data.detail === "string" ? data.detail
    : `The request failed with HTTP ${response.status}.`);
}

function showError(message) {
  $("error").textContent = message || "";
  $("error").hidden = !message;
}

// ---------------------------------------------------------------- claims

function evidenceBlock(item) {
  const lines = item.found ? item.lines : ["No output with this id was collected in this run"];
  return el("div", { class: "source" }, el("code", {}, item.citation),
    el("ul", {}, lines.map((line) => el("li", {}, line))));
}

function diffLine(kind, sign, text) {
  const label = kind === "minus" ? "Rejected draft: " : "Published: ";
  return el("div", { class: `diff ${kind}` },
    el("span", { "aria-hidden": "true" }, sign),
    el("span", { "aria-label": label + text }, text));
}

function changeText(change) {
  const list = (v) => (Array.isArray(v) ? v.join(", ") || "nothing" : show(v));
  return el("p", {}, `Change ${change.field} from `, el("code", {}, list(change.from)), " to ",
    el("code", {}, list(change.to)));
}

function rejectedCard(claim) {
  const cf = claim.counterfactual || { changes: [] };
  const rows = [el("dt", {}, "Needed"), el("dd", {}, claim.expected),
    el("dt", {}, "Found"), el("dd", {}, claim.observed)];
  if (cf.changes.length) {
    rows.push(el("dt", {}, "Supported instead"),
      el("dd", {}, el("p", {}, cf.supported_text), cf.changes.map(changeText)));
  }
  if (cf.evidence_twin) {
    rows.push(el("dt", {}, "Would ship if"), el("dd", {}, el("p", {}, cf.evidence_twin),
      el("button", { type: "button", class: "link", onclick: () => runScenario("INC-002") },
        "Run the incident where that happened")));
  }
  return el("article", { class: "claim" },
    diffLine("minus", "−", claim.draft_text),
    el("div", { class: "body" }, claim.evidence.map(evidenceBlock), el("dl", {}, rows),
      el("p", { class: "meta" }, "Rule: ", el("code", {}, claim.code),
        claim.planted ? el("span", { class: "planted" }, " Planted by you") : null)));
}

function verifiedCard(claim) {
  return el("article", { class: "claim" },
    diffLine("plus", "+", claim.published_text),
    el("div", { class: "body" }, claim.evidence.map(evidenceBlock),
      el("p", { class: "meta" }, `Draft said: ${claim.draft_text}`,
        claim.planted ? el("span", { class: "planted" }, " Planted by you") : null)));
}

function renderReport(report) {
  const verified = report.verification.filter((c) => c.verdict === "shipped");
  const rejected = report.verification.filter((c) => c.verdict === "rejected")
    .sort((a, b) => b.planted - a.planted);
  const routing = report.routing;
  $("empty").hidden = true;
  $("result").hidden = false;
  $("headline").textContent =
    `${plural(verified.length, "claim")} published, ${rejected.length} rejected`;
  $("subline").textContent = `${report.incident_id}. Read ${routing.calls_made} of `
    + `${plural(routing.calls_available, "source")} in ${plural(routing.rounds.length, "round")}. `
    + (report.provider === "stub" ? "Deterministic stub, no live model."
      : `Live model ${report.model}.`);
  $("degraded").hidden = !report.degraded_mode;
  $("degraded").textContent = report.degraded_mode ? `Degraded run: ${report.degraded_mode}` : "";
  $("verified-count").textContent = `(${verified.length})`;
  $("rejected-count").textContent = `(${rejected.length})`;
  $("verified").replaceChildren(...(verified.length ? verified.map(verifiedCard)
    : [el("p", { class: "note" }, "Nothing in the draft was supported.")]));
  $("rejected").replaceChildren(...(rejected.length ? rejected.map(rejectedCard)
    : [el("p", { class: "note" }, "Nothing was rejected.")]));
  $("rounds").replaceChildren(
    ...routing.rounds.map((round) => el("li", {}, el("strong", {}, `Round ${round.round}`),
      el("ul", {}, round.calls.map((c) => el("li", {}, el("code", {}, c.call),
        el("span", { class: "why" }, ` ${c.reason}${c.ok ? "" : " (failed)"}`)))))),
    ...(routing.skipped.length ? [el("li", { class: "skipped" }, el("strong", {}, "Not read"),
      el("ul", {}, routing.skipped.map((c) => el("li", {}, el("code", {}, c.call),
        el("span", { class: "why" }, ` ${c.reason}`)))))] : []));
  if (!routing.rounds.length) {
    $("rounds").append(el("li", {}, el("strong", {}, "Nothing read"),
      el("span", { class: "why" }, "No telemetry exists for this service.")));
  }
  $("postmortem").textContent = report.postmortem;
}

// ----------------------------------------------------------------- trace

function depthOf(span, byId) {
  let depth = 0;
  for (let p = byId.get(span.parent_id); p; p = byId.get(p.parent_id)) depth += 1;
  return depth;
}

function spanRow(span, start, total, byId) {
  const attrs = span.attributes;
  const failed = span.events.some((e) => e.name === "tool.failed");
  const rejects = span.events.some((e) => e.name === "claim.rejected");
  const bar = el("span", { class: `bar${failed ? " warn" : rejects ? " reject" : ""}` });
  bar.style.left = `${Math.min(99, ((span.start_ns - start) / total) * 100)}%`;
  bar.style.width = `${((span.end_ns - span.start_ns) / total) * 100}%`;
  const name = el("span", { class: "name" },
    span.name + (attrs["tool.target"] ? ` ${attrs["tool.target"]}` : ""));
  name.style.paddingLeft = `${depthOf(span, byId)}em`;
  const rows = [
    ...Object.entries(attrs).map(([k, v]) => [k, show(v)]),
    ...span.events.map((e) => [e.name,
      Object.entries(e.attributes).map(([k, v]) => `${k}=${show(v)}`).join("  ")]),
  ];
  const detail = el("div", { class: "detail", hidden: "" },
    el("dl", {}, rows.map(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])));
  const button = el("button", {
    type: "button", class: "span", "aria-expanded": "false",
    onclick: () => {
      detail.hidden = !detail.hidden;
      button.setAttribute("aria-expanded", String(!detail.hidden));
    },
  }, name, el("span", { class: "track" }, bar),
  el("span", { class: "time" }, formatMs(span.duration_ms)));
  return el("div", {}, button, detail);
}

async function renderTrace(id) {
  const { spans } = await api(`/traces/${encodeURIComponent(id)}`);
  const root = spans.find((s) => s.name === "incident.run");
  const byId = new Map(spans.map((s) => [s.span_id, s]));
  const total = Math.max(1, root.end_ns - root.start_ns);
  const a = root.attributes;
  $("trace-note").textContent = `${plural(spans.length, "span")}, `
    + `${formatMs(root.duration_ms)}. `
    + (a["run.degraded"] ? "Degraded run. " : "")
    + "Select a span to see its attributes, retries and rejections.";
  $("waterfall").replaceChildren(...spans.map((s) => spanRow(s, root.start_ns, total, byId)));
}

async function refreshTraces(selected) {
  const { traces } = await api("/traces");
  $("trace-section").hidden = traces.length === 0;
  if (!traces.length) return;
  $("traces").replaceChildren(...traces.map((t) => {
    const a = t.attributes;
    const time = t.started_ns ? new Date(t.started_ns / 1e6).toLocaleTimeString() : "";
    return el("option", { value: t.trace_id },
      `${time} ${a["incident.id"]}, ${a["report.claims_shipped"] ?? 0} published, `
      + `${a["report.claims_rejected"] ?? 0} rejected${a["run.degraded"] ? ", degraded" : ""}`);
  }));
  const known = traces.some((t) => t.trace_id === selected);
  $("traces").value = known ? selected : traces[0].trace_id;
  await renderTrace($("traces").value);
}

// ------------------------------------------------------------------- run

function plantedClaims() {
  const raw = $("claims").value.trim();
  if (!raw) return [];
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch {
    $("editor").open = true;
    throw new Error("The planted claim is not valid JSON.");
  }
  return Array.isArray(parsed) ? parsed : [parsed];
}

async function run() {
  const live = $("provider").value === "live";
  const headers = { "Content-Type": "application/json" };
  if ($("token").value) headers.Authorization = `Bearer ${$("token").value}`;
  showError("");
  $("run").disabled = true;
  $("run").textContent = "Running…";
  try {
    const scope = $("scope").value;
    const scenario = state.catalog.scenarios.find((s) => s.id === $("scenario").value);
    const report = live
      ? await api("/run", { method: "POST", headers,
        body: JSON.stringify({ ...scenario.alert, diagnostic_scope: scope }) })
      : await api("/demo/run", { method: "POST", headers,
        body: JSON.stringify({ scenario: scenario.id, diagnostic_scope: scope,
          claims: plantedClaims() }) });
    renderReport(report);
    await refreshTraces(report.trace_id);
    $("headline").focus({ preventScroll: true });
  } catch (error) {
    showError(error.message);
  } finally {
    $("run").disabled = false;
    $("run").textContent = "Run incident";
  }
}

async function runScenario(id) {
  $("scenario").value = id;
  await run();
  $("headline").scrollIntoView({ block: "center" });
}

function applyPlant() {
  const strip = ({ text, kind, citations, facts }) => ({ text, kind, citations, facts });
  const choice = $("plant").value;
  const picked = state.catalog.decoys.filter((d) => choice === "all" || d.id === choice);
  $("claims").value = picked.length ? JSON.stringify(picked.map(strip), null, 2) : "";
}

function applyProvider() {
  const live = $("provider").value === "live";
  $("plant").disabled = live;
  $("claims").disabled = live;
}

async function start() {
  [state.catalog, state.health] = await Promise.all([api("/demo/catalog"), api("/health")]);
  $("scenario").replaceChildren(...state.catalog.scenarios.map((s) =>
    el("option", { value: s.id }, `${s.id}: ${s.name}`)));
  $("plant").append(...state.catalog.decoys.map((d) => el("option", { value: d.id }, d.text)),
    el("option", { value: "all" }, `All ${state.catalog.decoys.length} false claims`));
  const { provider, run_token_required: tokenRequired, trace_store: store } = state.health;
  $("provider").replaceChildren(el("option", { value: "stub" }, "Stub, free"));
  if (provider !== "stub") $("provider").append(el("option", { value: "live" }, `Live, ${provider}`));
  $("provider-field").hidden = provider === "stub";
  $("token-field").hidden = !tokenRequired;
  $("mode").textContent = `Synthetic telemetry. Traces ${store === "sqlite"
    ? "persist across restarts" : "are kept in memory"}.`;
  applyProvider();
  await refreshTraces();
}

$("controls").addEventListener("submit", (event) => { event.preventDefault(); run(); });
$("plant").addEventListener("change", applyPlant);
$("provider").addEventListener("change", applyProvider);
$("traces").addEventListener("change", (event) =>
  renderTrace(event.target.value).catch((error) => showError(error.message)));
start().catch((error) => showError(error.message));
