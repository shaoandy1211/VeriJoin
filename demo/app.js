"use strict";
const el = id => document.getElementById(id);
function node(tag, text = "", cls = "") {
  const n = document.createElement(tag);
  n.className = cls;
  n.textContent = text;
  return n;
}
function button(label, handler, cls = "") {
  const b = node("button", label, cls);
  b.type = "button";
  b.onclick = handler;
  return b;
}
const offlineNote = "Preset model replies · Live AST gating, join probing, deterministic routing, and SQLite execution";
const liveNote = "Model-generated replies · The same local verification and SQL execution";
let settings, state, mode = "offline", pendingMode, lab = false, version = 0, request;
let catalog = null, changing = false, historyItems = [], lastOutput, priorSettings;
const count = n => n + (n === 1 ? " row" : " rows");
const escapeCSV = value => {
  let s = value == null ? "" : String(value);
  if (typeof value === "string" && /^(?:[\t\r\n]|\s*[=+@\-＝＋－＠])/.test(s)) s = "'" + s;
  return '"' + s.replaceAll('"', '""') + '"';
};
function csv(columns, rows) {
  return "\ufeff" + [columns, ...rows].map(row => row.map(escapeCSV).join(",")).join("\r\n") + "\r\n";
}
function download(file, content, type) {
  const a = document.createElement("a");
  const url = URL.createObjectURL(new Blob([content], {type}));
  a.href = url;
  a.download = file;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function api(path, payload, signal) {
  const options = payload ? {method: "POST", signal, headers: {"X-VeriJoin":"local", "Content-Type":"application/json"},
    body: JSON.stringify(payload)} : {};
  const response = await fetch("/api/" + path, options);
  if (!response.ok) throw new Error("Request unavailable");
  return response.json();
}
function notice(text = "") {
  el("error").textContent = text;
  el("error").hidden = !text;
}
function sampleKey() {
  return Object.keys(settings.cases).find(k => settings.cases[k].question &&
    settings.cases[k].question === el("question").value.trim());
}
function refresh() {
  const live = mode === "live";
  const question = el("question").value.trim();
  const sample = sampleKey();
  el("mode").textContent = live ? "Live LLM" : "Offline Sandbox";
  el("mode").classList.toggle("live",live);
  el("offlineHelp").hidden = live || !question || !!sample;
  for (const b of el("samples").children) {
    b.setAttribute("aria-pressed", sample===b.dataset.sample && state.role===sample && state.preset);
  }
  el("run").disabled = !!request || changing || !state.tables.length || !question || (!live && !sample);
  el("run").textContent = request ? "Running…" : lab ? "Run comparison →" : "Run VeriJoin →";
}

function stopPlayback() {
  clearInterval(playback);
  playback = null;
  el("play").setAttribute("aria-pressed","false");
  el("play").textContent = "Play steps";
}

function emptyResult(text, loading = false) {
  el("output").setAttribute("aria-busy",loading);
  el("output").replaceChildren(node("section",text,loading ? "loading" : "empty"));
}

function invalidate() {
  ++version;
  stopPlayback();
  request?.abort();
  request = null;
  lastOutput = null;
  notice();
  if (el("inspect").open) el("inspect").close();
  el("inspectBody").replaceChildren();
  el("trace").hidden = true;
  currentPreset = null;
  el("steps").replaceChildren();
  el("timing").textContent = "";
  el("stages").replaceChildren();
  el("lab").hidden = !lab;
  el("labCost").textContent = "";
  el("output").className = "";
  if (lab) renderSteps();
  emptyResult(!state.tables.length ? "No columns granted. Choose Edit policy to grant access." :
    lab ? "Run a comparison to inspect all four stages on one shared draft." :
    "Run VeriJoin to see the decision and verification trace.");
  refresh();
}
function inspect(title, content) {
  stopPlayback();
  el("inspectTitle").textContent = title;
  el("inspectBody").replaceChildren(content);
  el("inspect").showModal();
}
function tableView(columns, rows, title = "Query result") {
  const wrap = node("div", "", "tablewrap");
  wrap.tabIndex = 0;
  const table = document.createElement("table");
  table.setAttribute("aria-label", title);
  const head = table.createTHead().insertRow();
  const body = table.createTBody();
  let active = -1, direction = 1;
  function draw() {
    body.replaceChildren();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const value of row) {
        const cell = node("td", value == null ? "NULL" : String(value));
        if (typeof value === "number") cell.className = "numeric";
        cell.title = cell.textContent;
        tr.append(cell);
      }
    }
  }
  columns.forEach((name, index) => {
    const th = document.createElement("th");
    const sort = button(name + " ↕", () => {
      direction = active === index ? -direction : 1;
      active = index;
      rows.sort((a,b) => direction * String(a[index] ?? "").localeCompare(String(b[index] ?? ""), "en", {numeric:true}));
      for (const [i, cell] of Array.from(head.cells).entries()) {
        cell.setAttribute("aria-sort", i === index ? (direction > 0 ? "ascending" : "descending") : "none");
        cell.firstChild.textContent = columns[i] + (i === index ? (direction > 0 ? " ↑" : " ↓") : " ↕");
      }
      draw();
    });
    if (rows.length && typeof rows[0][index] === "number") th.className = "numeric";
    th.append(sort);
    head.append(th);
  });
  draw();
  wrap.append(table);
  return wrap;
}
function explorer() {
  el("tables").replaceChildren();
  const n = state.tables.length;
  for (const t of state.tables) {
    const details = node("details");
    const summary = node("summary");
    summary.append(document.createTextNode(t.name), node("span", t.count === null ? "Unavailable" : count(t.count)));
    const chips = node("div", "", "columns");
    for (const name of t.columns) {
      const tag = t.pk.includes(name) ? " PK" : t.fk.includes(name) ? " FK" : "";
      const chip = node("code", name);
      chip.append(node("span",t.types[name]+tag));
      chips.append(chip);
    }
    const preview = button("Preview 3 rows ›", async () => {
      const stamp = version;
      try {
        const sample = await api("preview", {table:t.name, revision:state.revision});
        if (stamp !== version) return;
        inspect("Safe Sample Preview · " + t.name,
          sample.rows.length ? tableView(sample.columns, sample.rows) : node("p", "No rows to preview."));
      } catch {
        if (stamp === version) notice("Preview unavailable for the current permissions.");
      }
    }, "link");
    details.append(summary, chips, preview);
    el("tables").append(details);
  }
  if (!n) el("tables").append(node("p","No tables visible.","muted"));
}
function renderHistory() {
  el("clearHistory").hidden = !historyItems.length;
  el("historyList").replaceChildren();
  if (!historyItems.length) el("historyList").append(node("p","No queries in this session.","muted"));
  for (const entry of historyItems) {
    const row = node("div", "", "entry");
    const recall = () => {
      el("historyDialog").close();
      el("question").value = entry.question;
      invalidate();
      el("question").focus();
    };
    const line = node("div", "", "line");
    line.append(node("span", entry.role+" · "+entry.status+" · "+entry.time), button("Re-run", () => {
      recall();
      if (!el("run").disabled) execute();
      else notice("Use Live LLM or review the current permissions. Re-run never changes your role.");
    }, "link"));
    row.append(button(entry.question, recall, "recall"), line);
    el("historyList").append(row);
  }
}
function remember(question, status) {
  historyItems.unshift({question, status, role:state.roles[state.role].name,
    time:new Date().toLocaleTimeString("en-GB",{hour:"2-digit",minute:"2-digit"})});
  historyItems = historyItems.slice(0, 30);
  renderHistory();
}

function applyState(next) {
  if (state) {
    // Discard a question if a previously visible identifier is revoked.
    const names = s => s.tables.flatMap(t => [t.name, ...t.columns]).map(n => n.toLowerCase());
    const allowed = new Set(names(next));
    const removed = names(state).filter(n => !allowed.has(n));
    const visible = text => !removed.some(n => text.toLowerCase().includes(n));
    historyItems = historyItems.filter(x => visible(x.question));
    if (!visible(el("question").value)) el("question").value = "";
  }
  state = next;
  invalidate();
  for (const id of ["role","adminRole"]) {
    el(id).replaceChildren();
    for (const [k, role] of Object.entries(state.roles)) el(id).add(new Option(role.name,k));
    el(id).value = state.role;
  }
  el("preview").textContent = el("admin").open ? (state.ddl || "No permitted columns.") : "";
  el("deleteRole").disabled = !state.roles[state.role].removable;
  explorer();
  renderHistory();
}
function grants() {
  return Object.fromEntries(state.tables.map(t => [t.name,t.columns]));
}
function policyMessage(text, error = false) {
  el("policyStatus").textContent = text;
  el("policyStatus").className = error ? "danger" : "good";
}
function drawTree() {
  const view = grants();
  const tree = el("tree");
  tree.replaceChildren();
  for (const [table, fields] of Object.entries(catalog)) {
    const group = node("details");
    group.open = true;
    const header = node("summary");
    const all = document.createElement("input");
    all.type = "checkbox";
    all.setAttribute("aria-label", table);
    const counter = node("span", "", "muted");
    header.append(all, document.createTextNode(table+" "), counter);
    group.append(header);
    const boxes = fields.map(name => {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.dataset.table = table;
      box.value = name;
      box.checked = Object.hasOwn(view, table) && view[table].includes(name);
      const label = node("label");
      label.append(box, document.createTextNode(name));
      group.append(label);
      return box;
    });
    function sync() {
      const selected = boxes.filter(b => b.checked).length;
      all.indeterminate = selected > 0 && selected < boxes.length;
      all.checked = selected === boxes.length;
      counter.textContent = "(" + selected + "/" + boxes.length + ")";
    }
    all.onchange = () => { for (const b of boxes) b.checked = all.checked; sync(); saveTree(); };
    for (const b of boxes) b.onchange = () => {sync();saveTree();};
    sync();
    tree.append(group);
  }
}
function saveTree() {
  const selected = Object.create(null);
  for (const b of el("tree").querySelectorAll("input[data-table]:checked")) {
    (selected[b.dataset.table] ??= []).push(b.value);
  }
  return changePolicy("admin/policy", {grants:selected}, true);
}
async function openPolicy() {
  stopPlayback();
  policyTab(false);
  el("preview").textContent = state.ddl || "No permitted columns.";
  el("admin").showModal();
  el("creator").hidden = true;
  el("newRole").value = "";
  el("clone").checked = false;
  policyMessage("");
  const token = state.revision;
  try {
    const data = await api("admin/catalog",{revision:token});
    if (token !== state.revision || !el("admin").open) return;
    catalog = data.tables;
    drawTree();

  } catch { policyMessage("Catalog unavailable. Reload this page.", true); }
}
async function changePolicy(path, values, keepTree=false) {
  if (changing) return false;
  changing = true;
  invalidate();
  const controls = [...el("admin").querySelectorAll("input,button,select"),el("role"),...el("samples").children,el("manage")];
  for (const control of controls) control.disabled = true;
  try {
    const body = path === "role" ? values : {...values, revision:state.revision};
    const next = await api(path,body);
    applyState(next);
    if (el("admin").open && catalog && !keepTree) drawTree();
    el("creator").hidden = true;
    el("newRole").value = "";
    el("clone").checked = false;
    policyMessage("Policy applied. Previous results and certificates cleared.");
    return true;
  } catch {
    if (el("admin").open && catalog) drawTree();
    el("role").value = el("adminRole").value = state.role;
    if (el("admin").open) policyMessage("Change rejected. Check the role and permissions.",true);
    else notice("Could not change roles. Reload the page.");
    return false;
  } finally {
    changing = false;
    for (const control of controls) control.disabled = false;
    el("deleteRole").disabled = !state.roles[state.role].removable;
    refresh();
  }
}
function validPolicy(doc, tables) {
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) return false;
  const keys = Object.keys(doc).sort();
  if (keys.join(",") !== "grants,role" || typeof doc.role !== "string" ||
      !doc.role.trim() || doc.role.length > 40 || !doc.grants || typeof doc.grants !== "object" ||
      Array.isArray(doc.grants)) return false;
  return Object.entries(doc.grants).every(([t, fields]) =>
    Object.hasOwn(tables,t) && Array.isArray(fields) && fields.length > 0 &&
    new Set(fields).size === fields.length && fields.every(c => typeof c === "string" && tables[t].includes(c)));
}
async function importFile() {
  const file = el("policyFile").files[0];
  const token = state.revision;
  el("policyFile").value = "";
  if (!file) return;
  try {
    if (file.size > 250000) throw new Error();
    const raw = await file.text();
    const doc = JSON.parse(raw);
    if (!el("admin").open || token !== state.revision || !catalog || !validPolicy(doc,catalog)) throw new Error();
    // A valid document has two envelope keys and one key per table.
    const keyCount = [...raw.matchAll(/"(?:[^"\\]|\\.)*"\s*:/g)].length;
    if (keyCount !== 2 + Object.keys(doc.grants).length) throw new Error();
    await changePolicy("admin/policy", {grants:doc.grants});
  } catch { policyMessage("Invalid policy file. Existing permissions were kept.",true); }
}

function riskText(signals) {
  if (!signals?.length) return "No cross-table join edges";
  if (signals.every(s => s.status === "CERTIFIED")) return signals.length + " visible foreign keys certified";
  return signals.map(s => {
    if (s.status !== "HIGH-RISK") return s.status.toLowerCase();
    const title = s.code === "independent_primary_keys" ? "Unlinked PK" : "Zero overlap";
    const overlap = s.hits.map((h,i) => h + "/" + s.n[i]).join(" and ");
    return "HIGH-RISK · " + title + " · " + overlap + " matches · " +
      (s.alternative.length ? "Visible alternative" : "No visible FK path");
  }).join(" / ");
}
function refusalInfo(data) {
  const issue = data.Cert_ref?.audit?.issue;
  if (data.reason === "unverified_independent_pk") {
    return ["Unlinked PK", "Key values can coincide without a verified relationship. No permitted path supports this join."];
  }
  if (issue === "MISSING_CONDITION") {
    return ["MISSING_CONDITION", "A required filter cannot be verified with the available columns. An unfiltered total would answer a different question."];
  }
  if (issue === "MISSING_COLUMN") return ["MISSING_COLUMN", "The current grants cannot support all required fields."];
  return [data.reason.replaceAll("_"," "), "The proposed answer could not be verified under the current policy."];
}
function displayJSON(value, indent = "") {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  const array = Array.isArray(value);
  const entries = Object.entries(value);
  if (!entries.length) return JSON.stringify(value);
  if (array && value.every(v => v === null || typeof v !== "object")) {
    const compact = "[" + value.map(v => JSON.stringify(v)).join(", ") + "]";
    if (compact.length <= 72) return compact;
  }
  const next = indent + "  ";
  const lines = entries.map(([key,v]) =>
    next + (array ? "" : JSON.stringify(key) + ": ") + displayJSON(v,next));
  return (array ? "[" : "{") + "\n" + lines.join(",\n") + "\n" + indent + (array ? "]" : "}");
}

function certificate(container, data) {
  const cert = data.Cert_ref;
  const [reason, explanation] = refusalInfo(data);
  const box = node("div","","notice");
  box.append(node("h3",reason),node("p",explanation),node("code","Cert_ref · "+cert.digest.slice(0,18),"digest"));
  const actions = node("div","","actions");
  const inspectButton = button("Inspect Cert_ref.json", () => {
    if (data === lastOutput) inspect("Cert_ref.json", node("pre", displayJSON(cert)));
  });
  const link = node("a","Download Cert_ref.json");
  link.href = data.download;
  link.download = "Cert_ref.json";
  actions.append(inspectButton,link);
  box.append(actions);
  container.append(box);
}
function sqlView(sql, highlight) {
  const pre = node("pre");
  for (const token of sql.split(/('(?:[^']|'')*'|\b(?:SELECT|JOIN|FROM|ON|WHERE|ORDER BY|GROUP BY|LIMIT|AS)\b)/gi)) {
    if (token.startsWith("'")) pre.append(node(highlight ? "mark" : "span", token,"literal"));
    else if (/^(SELECT|JOIN|FROM|ON|WHERE|ORDER BY|GROUP BY|LIMIT|AS)$/i.test(token)) pre.append(node("b",token));
    else pre.append(document.createTextNode(token));
  }
  return pre;
}
function resultActions(result, data) {
  const actions = node("div","","actions");
  const copy = button("Copy SQL", async () => {
    if (data !== lastOutput) return;
    try {
      await navigator.clipboard.writeText(result.sql);
      copy.textContent = "Copied";
    } catch { copy.textContent = "Copy unavailable"; }
  });
  const exportButton = button("Export CSV", () => {
    if (data === lastOutput) download("result.csv", csv(result.columns,result.rows),"text/csv;charset=utf-8");
  }, "good");
  actions.append(copy, exportButton);
  return actions;
}
function sqlBlock(result, refined) {
  const block = node("details","","sqlBlock");
  block.append(node("summary","Authorized SQL"),sqlView(result.sql,refined));
  return block;
}

function resultLabel(result) {
  if (result.status === "executed") return count(result.rows.length) + (result.truncated ? " shown" : "");
  return {refused:"Safe refusal",withheld:"Withheld",invalid:"Invalid response"}[result.status] || "Unavailable";
}

function workspaceResult(data) {
  const {result} = data;
  const card = node("section","","answer");
  const head = node("div","","resultHead");
  card.append(head);
  if (result.status === "refused") {
    card.classList.add("refusal");
    head.append(node("h2","Safe refusal","conclusion"),node("span","Refused","badge danger"));
    certificate(card,data);
  } else if (result.status === "executed") {
    head.append(node("h2","Verified result"),node("span",resultLabel(result),"badge good"));
    if (data.reason === "refined") head.append(node("span","M3 refined","badge amber"));
    head.append(resultActions(result,data));
    card.append(sqlBlock(result,data.reason==="refined"));
    card.append(result.rows.length ? tableView(result.columns,result.rows) :
      node("p","The authorized query returned no matching rows.","muted"));
  } else {
    head.append(node("h2","No answer released"));
    card.append(node("p","Check the model response and your permissions before trying again.","alert"));
  }
  el("output").replaceChildren(card);
}

const stepNames = ["Baseline","+M1","+M1+M2","Full VeriJoin"];
let playback = null;
let activeStep = 3;
let currentPreset = null;

function rail(index, labStep = false) {
  const row = node("span","","rail");
  row.append(node("span",labStep ? "0"+(index+1) : "M"+(index+1),"ordinal"));
  return row;
}

function renderSteps() {
  const stages = lastOutput?.ablation;
  const list = el("stages");
  list.replaceChildren();
  el("play").disabled = !stages;
  stepNames.forEach((name,index) => {
    const item = stages?.[index];
    const b = button("",() => {
      stopPlayback();
      chooseStep(index);
    },"station");
    b.disabled = !item;
    b.setAttribute("aria-pressed", !!item && index===activeStep);
    if (item) b.setAttribute("aria-controls","selectedResult");
    const warning = item?.action==="warning";
    const status = item ? resultLabel(item.result) + (warning ? " · Risk" : "") : "Not run";
    const tone = warning || item?.result.status==="refused" ? "danger" :
      index===3 && item?.result.status==="executed" ? "good" : "muted";
    b.append(rail(index,true),node("strong",name),node("span",status,"outcome "+tone));
    list.append(b);
  });
}

function describeStage(item, index, data) {
  const {result, signals} = item;
  if (result.status==="withheld") return "The access gate withheld the draft. No SQL was released.";
  if (result.status==="invalid" || result.status==="unavailable") return "This stage could not release a verified answer.";
  if (index===0) {
    if (currentPreset==="analyst") return "Coincidental key matches link tickets to the wrong customers.";
    if (currentPreset==="viewer" && data.reference_total!=null) {
      return "The draft drops the filter: "+result.rows[0][0]+" vs "+data.reference_total+" seats in the synthetic check.";
    }
    if (currentPreset==="manager" && !result.rows.length) return "The literal 'open' matches no stored status.";
    return "The shared draft runs after syntax, binding and permission checks.";
  }
  if (index===1) {
    if (item.action==="warning") return riskText(signals) + ". M1 warns without refusing.";
    return riskText(signals) + ". The draft is unchanged.";
  }
  if (index===2) {
    const audit = data.steps.find(s=>s.module==="M2");
    if (!audit) return "Processing stopped before the semantic audit.";
    if (result.status==="refused") return "The semantic router stopped the query before value recovery.";
    return audit.state==="repair" ? "The router accepted a single rechecked repair." :
      "The semantic audit kept the authorized draft.";
  }
  const recovery = data.steps.find(s=>s.module==="M3");
  if (!recovery) return "The earlier decision is final. Value recovery did not run.";
  if (data.reason==="refined") {
    if (currentPreset==="manager") return "Changing 'open' to 'OPN' recovered "+count(result.rows.length)+" after access and join checks.";
    return "Value recovery returned a revised query that passed access and join checks.";
  }
  if (data.reason==="original_retained") return "The refinement failed validation. The admitted query was retained.";
  if (result.status==="refused") return "The refinement ended in a refusal after the trial.";
  if (recovery.state==="shared_key_bypass") return "The confirmed shared key bypassed value recovery.";
  return "The authorized query was retained after the "+(recovery.trial||recovery.state).replaceAll("_"," ")+" trial.";
}

function comparisonCard(index, selected) {
  const data = lastOutput;
  const item = data.ablation[index];
  const {result} = item;
  const card = node("section","","stageCard");
  if (selected) card.id = "selectedResult";
  const header = node("div","","line");
  header.append(node("span",(selected ? "Selected" : "Reference")+" · 0"+(index+1),"side"));
  const tone = item.action==="warning" || result.status==="refused" ? "danger" :
    index===3 && result.status==="executed" ? "good" : "";
  header.append(node("span",resultLabel(result),"badge "+tone));
  const title = index===0 ? "Column-Hiding Baseline" : item.method;
  card.append(header,node("h2",title),node("p",describeStage(item,index,data),"description"));
  if (item.Cert_ref) {
    card.classList.add("refusal");
    certificate(card,data);
  } else if (result.status==="executed") {
    card.append(sqlBlock(result,index===3 && data.reason==="refined"));
    if (result.rows.length) card.append(tableView(result.columns,result.rows,title));
    else card.append(node("p","No matching rows.","muted"));
    if (index===3) card.append(resultActions(result,data));
  }
  card.append(node("p",item.calls+" call"+(item.calls===1?"":"s")+" (+"+item.added_calls+") · "+
    item.ms+" ms (+"+item.added_ms+" ms)","stageCost"));
  return card;
}

function chooseStep(index) {
  if (!lab || !lastOutput?.ablation) return;
  activeStep = index;
  const stations = el("stages").children;
  for (const [i,b] of Array.from(stations).entries()) b.setAttribute("aria-pressed",i===index);
  el("selectedResult").replaceWith(comparisonCard(index,true));
}
function playSteps() {
  if (playback !== null) return stopPlayback();
  if (!lab || !lastOutput?.ablation) return;
  chooseStep(0);
  if (el("lab").getBoundingClientRect().top > innerHeight/3) el("lab").scrollIntoView({block:"start"});
  el("play").textContent = "Stop playback";
  el("play").setAttribute("aria-pressed","true");
  const stamp = version;
  playback = setInterval(() => {
    if (stamp !== version || !lab || !lastOutput) return stopPlayback();
    chooseStep(activeStep+1);
    if (activeStep===3) stopPlayback();
  }, 2500);
}

function labResult(data, preset) {
  currentPreset = preset;
  activeStep = 3;
  el("lab").hidden = false;
  renderSteps();
  el("labCost").textContent = data.calls+" shared calls · "+data.elapsed_ms+
    " ms total. Select a stage to compare it with the baseline.";
  el("output").className = "pair";
  el("output").replaceChildren(comparisonCard(0,false),comparisonCard(3,true));
}

function trace(data) {
  el("trace").hidden = false;
  el("timing").textContent = data.calls+" total calls · "+data.elapsed_ms+" ms";
  el("steps").replaceChildren();
  const audit = data.steps.find(s => s.module==="M2");
  const recovery = data.steps.find(s => s.module==="M3");
  const links = data.steps.filter(s => s.module==="M1");
  const risk = links.some(s => s.signals?.some(edge => edge.status==="HIGH-RISK"));
  const verdict = data.result.status;
  const stages = [
    links[0]?.state==="withheld" ? "Draft withheld" : risk ? "Risk flagged" :
      links[0]?.signals?.length ? "Links checked" : "No join edges",
    audit?.state==="repair" && !recovery ? (verdict==="refused"?"Repair refused":"Repair invalid") :
      ({keep:"Kept",repair:"Repaired",refuse:"Refused",invalid:"Invalid audit"}[audit?.state]||"Stopped"),
    recovery?.state==="reverified" ? (data.reason==="refined" ? "Refined" : "Reverified") :
      ({nonempty:"Nonempty",indeterminate:"Indeterminate",fallback:"Original retained",refused:"Refused",
        shared_key_bypass:"Bypassed"}[recovery?.state] || "Not run")
  ];
  ["Join Verifier","Semantic Auditor & Router","Value Recovery"].forEach((name,i) => {
    const module = "M"+(i+1);
    const items = data.steps.filter(s => s.module===module || (i===1 && s.module==="Repair"));
    const calls = data.stages.filter(s => (i===1 && ["audit","repair"].includes(s)) || (i===2 && s==="refine")).length;
    const ms = items.reduce((sum,s)=>sum+s.ms,0);
    const box = node("details","","step"+(items.length?"":" idle"));
    const top = node("summary");
    const label = items.length ? stages[i] : "Not run";
    const tone = /invalid|refused|risk|withheld/i.test(label) ? "danger" :
      /refined|repaired/i.test(label) ? "amber" : items.length ? "good" : "muted";
    top.append(rail(i),node("strong",name),node("span",label,"outcome "+tone),
      node("span",calls+" call"+(calls===1?"":"s")+" · "+(items.length?ms.toFixed(2)+" ms":"—"),"time"),
      node("span","Evidence","more"));
    const evidence = node("div","","evidence");
    if (!items.length) evidence.append(node("p","Processing stopped before this module."));
    for (const item of items) {
      if (i===0) {
        evidence.append(node("p",item.state==="withheld" ? "Draft withheld by the access gate." : riskText(item.signals)));
        if (item.skipped?.length) evidence.append(node("p","Skipped: "+item.skipped.join(", ")));
      } else if (i===1) {
        const reason = item.issue && item.issue !== "NONE" ? item.issue : item.reason;
        evidence.append(node("p",(item.module==="Repair" ? "Repair · " : "")+item.state.toUpperCase()+
          (reason ? " · "+reason.replaceAll("_"," ") : "")));
        if (item.cited?.length) evidence.append(node("p","Visible references: "+item.cited.join(", ")));
      } else {
        evidence.append(node("p",(item.trial ? item.trial+" → " : "") + item.state.replaceAll("_"," ")));
        for (const hint of item.hints || []) evidence.append(node("p",hint.column+" · "+hint.values.join(", ")+" · "+hint.coverage));
        if (item.state==="reverified") evidence.append(node("p","AST and M1 passed · "+riskText(item.signals)));
      }
    }
    if (!i) evidence.prepend(node("p","Draft + AST gate · "+data.steps[0].state+" · 1 call · "+data.steps[0].ms+" ms"));
    box.append(top,evidence);
    el("steps").append(box);
  });
}
function takeConnection() {
  if (el("env").checked) return null;
  const values = {url:el("url").value.trim(), model:el("model").value.trim(), key:el("key").value};
  el("key").value = "";
  return values;
}
function modePanel(value) {
  pendingMode = value;
  el("offline").setAttribute("aria-pressed",value==="offline");
  el("live").setAttribute("aria-pressed",value==="live");
  el("modeDescription").textContent = value==="live" ? liveNote : offlineNote;
  el("connection").hidden = value!=="live";
  el("manual").hidden = el("env").checked;
  el("status").textContent = "";
}
function openSettings() {
  stopPlayback();
  priorSettings = {serverEnv:el("env").checked,url:el("url").value,model:el("model").value};
  modePanel(mode);
  el("modelDialog").showModal();
}
async function testModel() {
  el("test").disabled = true;
  el("status").textContent = "Checking model list…";
  let ok = false;
  try {
    ok = (await api("test",{connection:takeConnection()})).ok;
  } catch {}
  el("status").textContent = ok ? "Model listed. Re-enter a manual key to run." : "Check the endpoint, model ID and credentials.";
  el("status").className = ok ? "good" : "danger";
  el("test").disabled = false;
}
async function execute() {
  if (el("run").disabled || changing) return;
  const question = el("question").value.trim();
  const sample = sampleKey();
  if (mode==="live" && !el("env").checked && (!el("url").value || !el("model").value)) {
    openSettings();
    el("status").textContent = "Enter a base URL and model before running.";
    return;
  }
  invalidate();
  const stamp = version;
  request = new AbortController();
  refresh();
  const payload = {revision:state.revision, role:state.role, mode, ablation:lab, enable_repair:el("repair").checked};
  if (mode==="live") {
    payload.question = question.replace(/\s+/g," ");
    payload.connection = takeConnection();
  } else payload.sample = sample;
  emptyResult("Checking the draft against current permissions…",true);
  try {
    const data = await api("run",payload,request.signal);
    if (stamp !== version) return;
    lastOutput = data;
    el("output").setAttribute("aria-busy","false");
    if (lab) labResult(data, mode==="offline" && sample===state.role && state.preset ? sample : null);
    else {
      workspaceResult(data);
      trace(data);
    }
    if (["executed","refused"].includes(data.result.status)) remember(question,data.result.status);
  } catch {
    if (stamp === version) {
      emptyResult("No results released.");
      notice("Request unavailable. Check the question, permissions and model settings. Reload if the policy changed.");
    }
  } finally {
    if (stamp === version) {
      request = null;
      refresh();
    }
  }
}
function tab(next) {
  if (lab === next) return;
  lab = next;
  for (const key of ["workspace","labTab"]) {
    const active = (key==="labTab")===lab;
    el(key).setAttribute("aria-selected",active);
    el(key).tabIndex = active ? 0 : -1;
    if (active) el("canvas").setAttribute("aria-labelledby",key);
  }
  el("canvas").classList.toggle("comparing",lab);
  invalidate();
}
async function samplePrompt(key) {
  if (!key) return;
  if (!await changePolicy("role",{role:key,reset:true})) return;
  el("question").value = settings.cases[key].question;
  invalidate();
  // Never dispatch a live request merely by selecting a question.
  if (mode==="offline") execute();
}
function policyTab(showDDL) {
  el("grantsView").hidden = showDDL;
  el("ddlView").hidden = !showDDL;
  for (const id of ["grantsTab","ddlTab"]) {
    const active = (id==="ddlTab")===showDDL;
    el(id).setAttribute("aria-selected",active);
    el(id).tabIndex = active ? 0 : -1;
  }
}

function tabs(ids, activate) {
  ids.forEach((id, i) => {
    el(id).onclick = () => activate(i===1);
    el(id).onkeydown = event => {
      if (!["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key==="Home" ? 0 : event.key==="End" ? 1 : 1-i;
      activate(next===1);
      el(ids[next]).focus();
    };
  });
}
function bindEvents() {
  for (const b of document.querySelectorAll("[data-close]")) b.onclick = () => b.closest("dialog").close();
  tabs(["workspace","labTab"],tab);
  tabs(["grantsTab","ddlTab"],policyTab);
  for (const choice of el("samples").children) choice.onclick = () => samplePrompt(choice.dataset.sample);
  el("play").onclick = playSteps;
  el("question").oninput = el("repair").onchange = invalidate;
  el("question").onkeydown = e => {
    if ((e.ctrlKey || e.metaKey) && e.key==="Enter") { e.preventDefault(); execute(); }
  };
  el("run").onclick = execute;
  el("clearHistory").onclick = () => {
    historyItems=[];
    renderHistory();
    el("historyDialog").querySelector(".close").focus();
  };
  el("historyToggle").onclick = () => {
    stopPlayback();
    el("historyDialog").showModal();
  };
  el("role").onchange = el("adminRole").onchange = e => changePolicy("role",{role:e.target.value});
  el("manage").onclick = () => openPolicy();
  el("admin").onclose = () => {
    catalog=null;
    el("tree").replaceChildren();
    el("preview").textContent="";
  };
  el("admin").oncancel = e => { if (changing) e.preventDefault(); };
  el("inspect").onclose = () => el("inspectBody").replaceChildren();
  el("addRole").onclick = () => {el("creator").hidden=false;el("newRole").focus();};
  el("createRole").onclick = () => changePolicy("admin/create",{name:el("newRole").value.trim(),clone:el("clone").checked});
  el("newRole").onkeydown = e => {if (e.key==="Enter") el("createRole").click();};
  el("deleteRole").onclick = () => changePolicy("admin/delete",{});
  el("restore").onclick = () => changePolicy("role",{role:state.role,reset:true});
  el("clear").onclick = () => changePolicy("admin/policy",{grants:{}});
  el("importPolicy").onclick = () => el("policyFile").click();
  el("policyFile").onchange = importFile;
  el("exportPolicy").onclick = () => download("policy.json",
    JSON.stringify({role:state.roles[state.role].name,grants:grants()},null,2)+"\n","application/json");
  el("settings").onclick = el("mode").onclick = openSettings;
  el("live").onclick = () => modePanel("live");
  el("offline").onclick = () => modePanel("offline");
  el("modelDialog").onclose = () => {
    if (el("modelDialog").returnValue !== "apply") {
      el("env").checked = priorSettings.serverEnv;
      el("url").value = priorSettings.url;
      el("model").value = priorSettings.model;
      el("key").value = "";
    }
    if (mode!=="live") el("key").value = "";
    el("modelDialog").returnValue = "";
  };
  el("saveModel").onclick = () => {
    mode = pendingMode;
    el("modelDialog").close("apply");
    invalidate();
  };
  for (const name of ["url","model","env"]) el(name).oninput = () => {
    el("key").value = "";
    modePanel(pendingMode);
  };
  el("test").onclick = testModel;
}
async function init() {
  settings = await api("cases");
  if (settings.custom) {
    mode = "live";
    el("database").textContent = "Local snapshot · Read-only";
    el("offline").disabled = true;
    el("samples").hidden = true;
  }
  el("env").checked = settings.live;
  el("env").disabled = !settings.live;
  if (!settings.custom) {
    el("samples").hidden = false;
    for (const b of el("samples").children) b.title = settings.cases[b.dataset.sample].role;
  }
  bindEvents();
  applyState(settings.state);
  delete settings.state;
  if (state.preset) {
    el("question").value = settings.cases[state.role].question;
    refresh();
    execute();
  }
}
init().catch(() => {
  emptyResult("Workspace unavailable.");
  notice("Could not load this session. Reload the page.");
});
