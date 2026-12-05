"use strict";

const $ = (id) => document.getElementById(id);
const svgNS = "http://www.w3.org/2000/svg";
const iconPaths = {
  runs: "M4 5h16v14H4z M4 10h16 M9 10v9",
  projects: "M3 7h7l2 2h9v11H3z M3 7V4h7l2 3h7v2",
  agents: "M6 8h12l2 3v7H4v-7z M12 8V4 M10 4h4 M8 13h1 M15 13h1 M9 20h6",
  memory: "M5 5c0-3 14-3 14 0v14c0 3-14 3-14 0z M5 5c0 3 14 3 14 0 M5 12c0 3 14 3 14 0",
  skills: "M5 4h12l2 2v14H5z M8 9h8 M8 13h8 M8 17h4",
  tools: "M9 4h6v3H9z M4 7h16v13H4z M4 12h16 M10 12v2h4v-2",
  bench: "M4 4v16h16 M8 16v-4 M13 16V7 M18 16v-7",
  refresh: "M20 11a8 8 0 1 0-2 6 M20 5v6h-6",
  plus: "M12 5v14 M5 12h14",
  close: "m6 6 12 12 M18 6 6 18",
  graph: "M3 4h6v6H3z M15 2h6v6h-6z M15 16h6v6h-6z M9 7h3v12h3 M12 5h3",
};

function icon(name) {
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("icon");
  const path = document.createElementNS(svgNS, "path");
  path.setAttribute("d", iconPaths[name]);
  svg.append(path);
  return svg;
}

function el(tag, classes = "", ...children) {
  const node = document.createElement(tag);
  node.className = classes;
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined) node.append(child);
  }
  return node;
}

function button(label, onClick, classes = "", iconName = "") {
  const node = el("button", "button " + classes, iconName ? icon(iconName) : null, label);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function title(name, description, action) {
  return el("div", "page-head", el("div", "", el("h1", "", name), el("p", "subtle", description)), action);
}

function panel(heading, content, extra) {
  return el("section", "panel", el("header", "panel-head", el("h2", "", heading), extra), content);
}

function valueOrDash(value) {
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
}

const states = {
  succeeded: ["已完成", "success"], successful: ["成功", "success"],
  running: ["运行中", "live"], active: ["活动", "live"], available: ["已检测到", "success"],
  completed: ["已完成", "success"], qualified: ["符合条件", "success"], published: ["已发布", "success"],
  pending: ["待运行", ""], queued: ["排队中", "live"], waiting_approval: ["待审批", "warn"],
  waiting: ["等待中", "warn"], paused: ["已暂停", "warn"], stopping: ["正在暂停", "warn"], pausing: ["正在暂停", "warn"],
  interrupted: ["已中断", "warn"], cancelling: ["正在取消", "warn"],
  cancelled: ["已取消", ""], canceled: ["已取消", ""], skipped: ["已跳过", ""],
  blocked: ["受阻", "warn"], unavailable: ["未检测到", ""], failed: ["失败", "error"],
  timed_out: ["超时", "error"], selected: ["已选用", "success"],
  unresolved: ["待解决", "warn"], conflict: ["冲突", "warn"], verified: ["已核验", "success"],
  unchecked: ["未核验", ""], unverified: ["未核验", ""], not_checked: ["未检查", ""],
  conflicted: ["冲突", "warn"], draft: ["草稿", ""], builtin: ["内置", ""],
  missing: ["缺失", ""], found: ["已检测到", "success"], satisfied: ["已满足", "success"], unknown: ["未知", ""],
  budget_exhausted: ["预算耗尽", "warn"],
};

function badge(status) {
  const [label, flavor] = states[status] || [valueOrDash(status), ""];
  return el("span", "badge " + flavor, label);
}

function number(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function seconds(value) {
  return number(value) === null ? "—" : Math.max(0, Math.ceil(value)) + " 秒";
}

function format(value, unit = "") {
  const text = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 6 }).format(value);
  return unit === "%" ? text + unit : (unit ? text + " " + unit : text);
}

const views = {
  runs: "运行工作台", projects: "科研项目", agents: "Agent 后端",
  memory: "项目记忆", skills: "科研技能", tools: "工具注册表", bench: "基准对照",
};

const cache = {};
let section = "";
let selectedRun = "";
let selectedStep = "";
let filterProject = "";
let searchProject = "";
let searchQuery = "";
let lastSnapshot = "";
let refreshNumber = 0;
let refreshPending = false;
let graphObserver;
let sessionToken;
let editorAction;
let messageTimer;
let comparison;

function connection(online) {
  $("connection-dot").className = online ? "online" : "offline";
  $("connection-label").textContent = online ? "已连接本机" : "连接中断";
}

function feedback(message, failed = false) {
  clearTimeout(messageTimer);
  const banner = $("message");
  banner.textContent = message;
  banner.className = failed ? "error" : "";
  if (message && !failed) messageTimer = setTimeout(() => feedback(""), 3800);
}

async function request(path, body, plainText = false) {
  const options = {cache: "no-store"};
  if (body !== undefined) {
    if (!sessionToken) sessionToken = (await request("/api/session")).token;
    options.method = "POST";
    options.headers = {"Content-Type": "application/json", "X-PhyAOS-Token": sessionToken};
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (!response.ok) {
    if (response.status === 403 && body !== undefined) sessionToken = null;
    let message = "请求失败（" + response.status + "）";
    try {
      const payload = await response.json();
      if (typeof payload.error === "string") message = payload.error;
      else if (typeof payload.message === "string") message = payload.message;
    } catch {
      // Keep the status code when the server has no JSON error.
    }
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return plainText ? response.text() : response.json();
}

function runPath(id, suffix = "") {
  return "/api/runs/" + encodeURIComponent(id) + suffix;
}

function viewName() {
  const key = window.location.hash.slice(1);
  return Object.hasOwn(views, key) ? key : "runs";
}

function setSection() {
  section = viewName();
  for (const link of document.querySelectorAll("[data-view]")) {
    const current = link.dataset.view === section;
    if (current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  $("breadcrumb").replaceChildren("科研控制台", el("span", "", "/"), views[section]);
  document.title = views[section] + " · PhyAOS";
  lastSnapshot = "";
  feedback("");
  render();
  refresh();
}

async function refresh() {
  const turn = ++refreshNumber;
  refreshPending = true;
  const current = section;
  const data = {};
  try {
    if (current === "runs") {
      const [list, projects] = await Promise.all([request("/api/runs"), request("/api/projects")]);
      if (turn !== refreshNumber) return;
      data.runs = list.runs;
      data.projects = projects.projects;
      const visible = filteredRuns(data.runs);
      if (!visible.some((run) => run.id === selectedRun)) {
        selectedRun = visible[0]?.id || "";
        selectedStep = "";
      }
      if (selectedRun) {
        try {
          data.detail = await request(runPath(selectedRun));
        } catch (error) {
          if (error.status !== 404) throw error;
        }
      }
    } else if (current === "memory") {
      data.projects = (await request("/api/projects")).projects;
      if (turn !== refreshNumber) return;
      if (!searchProject) searchProject = data.projects[0]?.id || "";
      const query = new URLSearchParams({project: searchProject, q: searchQuery});
      data.entries = searchProject ? (await request("/api/memory?" + query)).entries : [];
    } else {
      Object.assign(data, await request("/api/" + current));
    }
    if (turn !== refreshNumber) return;
    cache[current] = data;
    connection(true);
    render();
  } catch (error) {
    if (turn !== refreshNumber) return;
    connection(false);
    feedback(error.message, true);
    if (!cache[current]) $("content").replaceChildren(title(views[current], ""), el("p", "empty", "暂时无法读取本机数据。"));
    $("content").setAttribute("aria-busy", "false");
  } finally {
    if (turn === refreshNumber) refreshPending = false;
  }
}

function filteredRuns(runs) {
  return filterProject ? runs.filter((item) => item.project === filterProject) : runs;
}

function dataSnapshot(data) {
  return JSON.stringify([section, data, filterProject, selectedStep, comparison],
    (key, value) => key === "remaining_seconds" ? undefined : value);
}

function render() {
  const data = cache[section];
  if (!data) {
    $("content").setAttribute("aria-busy", "true");
    $("content").replaceChildren(title(views[section], ""), el("p", "empty", "正在读取本机科研记录…"));
    return;
  }
  const snapshot = dataSnapshot(data);
  const remaining = document.querySelector("[data-live-remaining]");
  if (section === "runs" && remaining) remaining.textContent = seconds(data.detail?.remaining_seconds);
  if (snapshot === lastSnapshot) return;
  lastSnapshot = snapshot;
  graphObserver?.disconnect();
  const renderer = {
    runs: renderRuns, projects: renderProjects, agents: renderAgents, memory: renderMemory,
    skills: renderSkills, tools: renderTools, bench: renderBench,
  }[section];
  $("content").replaceChildren(renderer(data));
  $("content").setAttribute("aria-busy", "false");
}

function options(choices, value) {
  const select = el("select", "");
  for (const [key, label] of choices) {
    const option = el("option", "", label);
    option.value = key;
    select.append(option);
  }
  select.value = value;
  return select;
}

function renderRuns(data) {
  const runs = filteredRuns(data.runs);
  const stat = (label, count) => el("div", "stat", el("span", "", label), el("strong", "", String(count)));
  const stats = el("div", "stat-line",
    stat("运行记录", runs.length),
    stat("运行中", runs.filter((run) => run.active || run.status === "running" || run.status === "queued").length),
    stat("等待审批", runs.filter((run) => run.status === "waiting_approval").length),
    stat("已完成", runs.filter((run) => run.status === "succeeded").length));
  const projects = new Map(data.projects.map((item) => [item.id, item.name]));
  for (const run of data.runs) {
    if (!projects.has(run.project)) projects.set(run.project, run.project);
  }
  const project = options([["", "全部项目"], ...projects], filterProject);
  project.setAttribute("aria-label", "按项目筛选");
  project.addEventListener("change", () => {
    filterProject = project.value;
    refresh();
  });
  const list = el("ul", "run-list");
  for (const run of runs) {
    const choose = el("button", "run-row",
      el("strong", "", run.description?.split("\n")[0] || run.id),
      el("div", "run-row-meta", el("span", "mono", projects.get(run.project) || run.project), badge(run.status)));
    choose.type = "button";
    choose.title = run.id;
    if (run.id === selectedRun) choose.setAttribute("aria-current", "true");
    choose.addEventListener("click", () => {
      selectedRun = run.id;
      selectedStep = "";
      refresh();
    });
    list.append(el("li", "", choose));
  }
  const detail = data.detail
    ? renderRun(data.detail)
    : el("section", "panel recent-empty", icon("graph"), el("h2", "", "尚无运行记录"),
      el("p", "subtle", "可用公开的 FHS 2005 算例创建任务，查看论文数值复现与独立归档校验。"),
      button("载入 FHS 2005 算例", () => openRun(true), "primary"));
  return el("div", "", title(views.runs, "按项目查看工作流、步骤依赖和验证产物。"), stats,
    el("div", "workspace-columns", panel("运行记录", runs.length ? list : el("p", "empty", "此范围内暂无任务。"), project), detail));
}

function measure(label, value) {
  return el("div", "measure", el("small", "", label), el("strong", "", value));
}

function renderRun(run) {
  const visibleStatus = run.operation === "cancel" ? "cancelling" : run.operation === "pause" ? "pausing" : run.status;
  const summary = el("div", "panel-body",
    el("div", "run-title", el("div", "",
      el("h2", "", run.description?.split("\n")[0] || run.id),
      el("p", "quiet-text", "项目 " + run.project),
      el("span", "mono quiet-text", run.id)), badge(visibleStatus)));
  const controls = el("div", "run-actions buttons");
  if (run.managed && run.active && !run.operation && ["pending", "queued", "running"].includes(run.status)) {
    controls.append(button("暂停调度", () => control(run, "pause")), button("取消运行", () => confirmCancel(run), "danger"));
  }
  const resumable = run.status === "paused" || run.recoverable ||
    (run.status === "interrupted" && run.steps.some((step) => step.status === "pending") &&
      !run.steps.some((step) => step.status === "interrupted"));
  if (!run.active && resumable) controls.append(button("恢复调度", () => control(run, "resume"), "primary"));
  if (run.report) controls.append(button("查看科研报告", () => showText("科研报告", runPath(run.id, "/report"), true)));
  if (controls.childNodes.length) summary.append(controls);
  const remainingValue = el("strong", "", seconds(run.remaining_seconds));
  remainingValue.dataset.liveRemaining = "";
  const budget = [
    measure("任务时限", seconds(run.max_seconds)),
    el("div", "measure", el("small", "", "剩余时限"), remainingValue),
  ];
  if (number(run.agent_limit) !== null) budget.push(measure("Agent 调用配额", valueOrDash(run.agent_reservations) + " / " + run.agent_limit));
  summary.append(el("div", "measure-grid", budget));
  if (run.error) summary.append(el("p", "quiet-text long", run.error));
  const children = [el("section", "panel", summary), renderGraph(run)];
  const metrics = Array.isArray(run.metrics) ? run.metrics.filter((item) => number(item.value) !== null) : [];
  if (metrics.length) {
    const unitGroups = Map.groupBy ? Map.groupBy(metrics, (item) => item.unit || "") : new Map();
    if (!unitGroups.size) {
      for (const metric of metrics) {
        const unit = metric.unit || "";
        if (!unitGroups.has(unit)) unitGroups.set(unit, []);
        unitGroups.get(unit).push(metric);
      }
    }
    children.push(panel("数值结果", el("div", "panel-body metric-groups",
      [...unitGroups].map(([unit, items]) => chart(items, unit)))));
  }
  return el("div", "run-detail", children);
}

function chart(data, unit, absoluteScale = 0) {
  const scale = absoluteScale || Math.max(...data.map(({value}) => Math.abs(value))) || 1;
  const signed = data.some(({value}) => value < 0);
  return el("div", "chart", data.map(({label, value}) => {
    const bar = el("i", value < 0 ? "chart-bar negative" : "chart-bar");
    const width = Math.min(100, Math.abs(value) * (signed ? 50 : 100) / scale);
    bar.style.width = width + "%";
    bar.style.left = (signed ? (value < 0 ? 50 - width : 50) : 0) + "%";
    const track = el("span", "chart-track" + (signed ? " signed" : ""), bar);
    track.setAttribute("aria-hidden", "true");
    return el("div", "chart-row", el("span", "long", label), track, el("output", "", format(value, unit)));
  }));
}

function renderGraph(run) {
  if (!run.steps.length) return panel("工作流依赖", el("p", "empty", "等待工作流步骤写入。"));
  const specs = new Map(run.steps.map((step) => [step.id, step]));
  const depths = new Map();
  function depth(step, chain = new Set()) {
    if (depths.has(step.id)) return depths.get(step.id);
    if (chain.has(step.id)) return 0;
    const next = new Set([...chain, step.id]);
    const parents = (step.after || []).map((id) => specs.get(id)).filter(Boolean);
    const layer = parents.length ? Math.max(...parents.map((parent) => depth(parent, next))) + 1 : 0;
    depths.set(step.id, layer);
    return layer;
  }
  let step = specs.get(selectedStep) || run.steps.find((item) => item.status === "waiting_approval") || run.steps[0];
  const groups = new Map();
  const nodeMap = new Map();
  for (const item of run.steps) {
    const rank = depth(item);
    if (!groups.has(rank)) groups.set(rank, el("div", "graph-column"));
    const node = el("button", "graph-node", el("strong", "mono", item.id),
      el("small", "mono", item.action), badge(item.status));
    node.type = "button";
    node.setAttribute("aria-pressed", String(item.id === step.id));
    node.addEventListener("click", () => {
      selectedStep = item.id;
      step = item;
      for (const [id, element] of nodeMap) element.setAttribute("aria-pressed", String(id === item.id));
      body.replaceChildren(stepDetail(run, step));
      lastSnapshot = dataSnapshot(cache.runs);
    });
    nodeMap.set(item.id, node);
    groups.get(rank).append(node);
  }
  const wires = document.createElementNS(svgNS, "svg");
  wires.classList.add("graph-links");
  wires.setAttribute("aria-hidden", "true");
  const definitions = document.createElementNS(svgNS, "defs");
  const arrow = document.createElementNS(svgNS, "marker");
  arrow.setAttribute("id", "dependency-arrow");
  arrow.setAttribute("viewBox", "0 0 8 8");
  arrow.setAttribute("refX", "7");
  arrow.setAttribute("refY", "4");
  arrow.setAttribute("markerWidth", "6");
  arrow.setAttribute("markerHeight", "6");
  arrow.setAttribute("orient", "auto");
  const tip = document.createElementNS(svgNS, "polygon");
  tip.setAttribute("points", "0,0 8,4 0,8");
  arrow.append(tip);
  definitions.append(arrow);
  const graph = el("div", "graph", wires, [...groups].sort((before, after) => before[0] - after[0]).map((entry) => entry[1]));
  function draw() {
    if (!graph.isConnected) return;
    const box = graph.getBoundingClientRect();
    wires.replaceChildren(definitions);
    for (const node of run.steps) {
      const end = nodeMap.get(node.id).getBoundingClientRect();
      for (const predecessor of node.after || []) {
        if (!nodeMap.has(predecessor)) continue;
        const start = nodeMap.get(predecessor).getBoundingClientRect();
        const x1 = start.right - box.left;
        const x2 = end.left - box.left;
        const y1 = start.top + start.height / 2 - box.top;
        const y2 = end.top + end.height / 2 - box.top;
        const center = (x1 + x2) / 2;
        const path = document.createElementNS(svgNS, "path");
        path.setAttribute("d", "M " + x1 + " " + y1 + " H " + center + " V " + y2 + " H " + x2);
        path.setAttribute("marker-end", "url(#dependency-arrow)");
        wires.append(path);
      }
    }
  }
  graphObserver = new ResizeObserver(draw);
  graphObserver.observe(graph);
  requestAnimationFrame(draw);
  const body = el("div", "step-body", stepDetail(run, step));
  return panel("工作流依赖", el("div", "panel-body", el("div", "graph-scroll", graph), body));
}

function stepDetail(run, step) {
  const summary = el("div", "buttons", el("h3", "mono", step.id), badge(step.status));
  const attempts = Array.isArray(step.attempts) ? step.attempts.length : step.attempts;
  const notice = "前置步骤 " + ((step.after || []).join("、") || "无") + " · " + valueOrDash(attempts) + " 次尝试";
  const details = [summary, el("p", "quiet-text", notice)];
  if (step.approved_by) details.push(el("p", "quiet-text", "审核人 " + step.approved_by));
  if (step.error) details.push(el("pre", "", step.error));
  const assets = el("div", "asset-list");
  for (const item of step.artifacts || []) {
    const query = new URLSearchParams({step: step.id, name: item.name});
    assets.append(button(item.label || item.name, () => showText(item.label || item.name, runPath(run.id, "/artifact?" + query)), "small"));
  }
  if (assets.childNodes.length) details.push(assets);
  if (step.status === "waiting_approval" && !run.active) {
    details.push(button("查看并审批", () => approve(run, step), "primary small"));
  }
  if (step.retry_eligible && !run.active) {
    details.push(button("重试此步骤", () => retry(run, step), "small"));
  }
  return el("div", "step-body-inner", details);
}

async function control(run, action, step, reviewer) {
  const body = {action};
  if (step) body.step = step;
  if (reviewer) body.reviewer = reviewer;
  try {
    await request(runPath(run.id, "/control"), body);
    feedback("已提交操作。");
    await refresh();
  } catch (error) {
    feedback(error.message, true);
    if ($("editor").open) throw error;
  }
}

function confirmCancel(run) {
  openEditor("取消运行", [
    el("p", "subtle", "正在执行的步骤会收到停止请求，并保留已写入的运行记录。"),
  ], "确认取消", () => control(run, "cancel"));
}

function retry(run, step) {
  openEditor("重试步骤", [
    el("p", "subtle", "确认上一次尝试已经停止，再重试 " + step.id + "。"),
  ], "重试步骤", () => control(run, "retry", step.id));
}

async function approve(run, step) {
  const reviewer = input("text", "reviewer", {required: true, maxLength: 100});
  const preview = el("pre", "", "正在读取审批记录…");
  const save = $("save-editor");
  openEditor("审批 " + step.id, [preview, field("审核人", reviewer)], "批准并继续", async () => {
    if (!reviewer.value.trim()) throw new Error("请输入审核人。");
    await control(run, "approve", step.id, reviewer.value.trim());
  });
  save.disabled = true;
  try {
    preview.textContent = await request(runPath(run.id, "/approval?" + new URLSearchParams({step: step.id})), undefined, true);
    if (preview.isConnected) save.disabled = false;
  } catch (error) {
    preview.textContent = error.message;
  }
}

async function showText(name, path, report = false) {
  const pre = el("pre", "", "正在加载…");
  openEditor(name, [pre]);
  try {
    const text = await request(path, undefined, true);
    if (report) pre.replaceWith(renderReport(text));
    else pre.textContent = text;
  } catch (error) {
    pre.textContent = error.message;
  }
}

function renderReport(text) {
  const report = el("div", "report-document");
  const lines = text.split(/\r?\n/);
  const clean = (line) => line.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/\*\*|\x60/g, "");
  const cells = (row) => row.trim().slice(1, -1).split("|").map((cell) => clean(cell.trim()));
  const isRow = (line) => /^\s*\|.*\|\s*$/.test(line);
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index].trim();
    if (!line) continue;
    if (isRow(line) && /^\s*\|[\s:|\-]+\|\s*$/.test(lines[index + 1] || "")) {
      const headings = cells(line);
      const rows = [];
      index += 2;
      while (index < lines.length && isRow(lines[index])) {
        rows.push(cells(lines[index]));
        index += 1;
      }
      index -= 1;
      report.append(table(headings, rows));
      continue;
    }
    const heading = line.match(/^#{1,6}\s+(.+)$/);
    report.append(heading ? el("h3", "", clean(heading[1])) : el("p", "long", clean(line)));
  }
  report.append(el("details", "", el("summary", "", "查看 Markdown 原文"), el("pre", "", text)));
  return report;
}

function table(headings, rows) {
  if (!rows.length) return el("p", "empty", "暂无记录。");
  const head = el("thead", "", el("tr", "", headings.map((label) => {
    const cell = el("th", "", label);
    cell.scope = "col";
    return cell;
  })));
  return el("div", "table-scroll", el("table", "data-table", head,
    el("tbody", "", rows.map((row) => el("tr", "", row.map((value) => el("td", "long", value)))))));
}

function renderProjects(data) {
  const rows = data.projects.map((project) => [
    [el("strong", "", project.name), el("p", "mono quiet-text", project.id)],
    valueOrDash(project.description),
    el("div", "buttons",
      button("查看任务", () => {
        filterProject = project.id;
        if (section === "runs") refresh();
        else window.location.hash = "runs";
      }, "small"),
      button("编辑", () => editProject(project), "small")),
  ]);
  return el("div", "", title(views.projects, "管理项目名称和说明，按项目查看工作流与记忆。",
    button("添加项目", () => editProject(), "primary", "plus")), panel("项目列表", table(["项目", "说明", "操作"], rows)));
}

function editProject(project) {
  const id = input("text", "id", {required: true, pattern: "[a-z0-9][a-z0-9\\-]{0,62}", value: project?.id || "", readOnly: Boolean(project)});
  const name = input("text", "name", {required: true, value: project?.name || "", maxLength: 100});
  const description = el("textarea", "");
  description.value = project?.description || "";
  description.maxLength = 1000;
  openEditor(project ? "编辑科研项目" : "添加科研项目", [
    field("项目标识", id, "使用小写字母、数字或连字符。"),
    field("项目名称", name), field("说明", description),
  ], "保存项目", async () => {
    await request("/api/projects", {id: id.value, name: name.value, description: description.value});
    feedback("项目已保存。");
    await refresh();
  });
}

function details(summaryText, content) {
  return el("details", "", el("summary", "", summaryText), el("pre", "", JSON.stringify(content, null, 2)));
}

function renderAgents(data) {
  const rows = data.agents.map((agent) => [
    el("strong", "mono", agent.id), valueOrDash(agent.executable),
    badge(agent.status), valueOrDash(agent.version), badge(agent.authentication),
    agent.capabilities ? details("展开能力", agent.capabilities) : "—",
  ]);
  return el("div", "", title(views.agents, "查看本机命令和已登记的后端能力。创建任务时可保存本次运行许可。"),
    panel("后端状态", table(["后端", "命令", "检测状态", "版本", "认证", "能力"], rows)));
}

function renderMemory(data) {
  const project = options([...data.projects.map((item) => [item.id, item.name])], searchProject);
  const query = input("search", "q", {placeholder: "例如 FHS、收敛判据", value: searchQuery});
  const submit = el("button", "button primary", "搜索");
  submit.type = "submit";
  const form = el("form", "search-form", field("项目", project), field("关键词", query), submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    searchProject = project.value;
    searchQuery = query.value;
    refresh();
  });
  const entries = data.entries.map((item) => {
    const flags = el("div", "buttons", badge(item.status), badge(item.trust), el("span", "quiet-text", item.kind));
    const block = el("article", "panel memory-entry", el("h2", "", item.key), flags, el("p", "", item.content));
    if (item.sources?.length) {
      const sources = el("ul", "quiet-text", item.sources.map((source) =>
        el("li", "long", typeof source === "string" ? source : (source.source || "—"))));
      block.append(el("details", "", el("summary", "", "查看来源"), sources));
    }
    if (["unresolved", "conflicted", "conflict", "candidate"].includes(item.status)) {
      block.append(el("div", "buttons", button("选用此版本", () => resolveMemory(item), "small")));
    }
    return block;
  });
  return el("div", "", title(views.memory, "按项目检索观测、判断和待处理的记忆冲突。"),
    data.projects.length ? form : null,
    entries.length ? el("div", "memory-list", entries) : el("section", "panel", el("p", "empty",
      data.projects.length ? "此项目没有匹配的记忆。" : "添加项目或运行任务后，可在此查看项目记忆。")));
}

function resolveMemory(item) {
  const reason = el("textarea", "");
  reason.required = true;
  reason.maxLength = 1000;
  openEditor("选择记忆版本", [el("pre", "", item.content), field("选择理由", reason)], "确认选用", async () => {
    await request("/api/memory/resolve", {
      project: item.project || searchProject, entry_id: item.id, reason: reason.value,
    });
    feedback("记忆冲突已处理。");
    await refresh();
  });
}

function stripFields(record, excluded) {
  return Object.fromEntries(Object.entries(record).filter(([key]) => !excluded.includes(key)));
}

function renderSkills(data) {
  const rows = data.skills.map((item) => [
    el("strong", "", item.name || item.id), badge(item.status),
    valueOrDash(item.description || item.summary),
    details("查看记录", stripFields(item, ["name", "status", "description", "summary"])),
  ]);
  return el("div", "", title(views.skills, "浏览内置技能和本地技能演化记录。",
    button("记录失败案例", captureSkill, "primary", "plus")),
    panel("技能列表", table(["技能", "状态", "说明", "记录"], rows)));
}

function renderTools(data) {
  const rows = data.tools.map((item) => [
    el("strong", "", item.name || item.id), valueOrDash(item.version), badge(item.status),
    valueOrDash(item.description || item.summary),
    el("div", "buttons", details("查看记录", stripFields(item, ["name", "version", "status", "description", "summary"])),
      item.status === "qualified" && item.draft_id && item.evaluation_id
        ? button("审批发布", () => publishTool(item), "small") : null),
  ]);
  return el("div", "", title(views.tools, "查看当前科研工具及其版本、审批和评价记录。",
    button("登记工具草案", stageTool, "primary", "plus")),
    panel("工具列表", table(["工具", "版本", "状态", "说明", "记录"], rows)));
}

function captureSkill() {
  const name = input("text", "name", {required: true, maxLength: 64});
  const evidence = el("textarea", "");
  evidence.required = true;
  openEditor("记录技能失败案例", [field("技能名称", name), field("实际表现与证据", evidence)], "保存案例", async () => {
    await request("/api/skills/capture", {name: name.value.trim(), evidence: evidence.value});
    feedback("技能案例已记录。");
    await refresh();
  });
}

async function fileText(fileInput, {maxBytes = 1024 * 1024, json = true} = {}) {
  const file = fileInput.files[0];
  if (!file || file.size > maxBytes) throw new Error("请选择大小不超过 " + (maxBytes / 1024) + " KiB 的文件。");
  try {
    const text = new TextDecoder("utf-8", {fatal: true, ignoreBOM: true}).decode(await file.arrayBuffer());
    return json ? text.replace(/^\uFEFF/, "") : text;
  } catch {
    throw new Error("请选择 UTF-8 格式的文件。");
  }
}

function stageTool() {
  const manifest = input("file", "manifest", {required: true, accept: ".json,application/json"});
  const source = input("file", "source", {required: true, accept: ".py,text/x-python,text/plain"});
  openEditor("登记工具草案", [field("工具契约 JSON", manifest), field("Python 源文件", source)],
    "登记草案", async () => {
      const [contract, implementation] = await Promise.all([
        fileText(manifest), fileText(source, {maxBytes: 256 * 1024, json: false}),
      ]);
      await request("/api/tools/stage", {manifest: contract, source: implementation});
      feedback("工具草案已登记。");
      await refresh();
    });
}

function publishTool(item) {
  const reviewer = input("text", "reviewer", {required: true, maxLength: 100});
  openEditor("审批工具发布", [
    el("p", "long", item.name),
    el("p", "quiet-text mono", "评估记录 " + item.evaluation_id),
    el("p", "quiet-text", "本次批准的调用权限为 JSON 标准输入和输出。"),
    field("审核人", reviewer),
  ], "批准发布", async () => {
    await request("/api/tools/publish", {draft_id: item.draft_id, evaluation_id: item.evaluation_id,
      reviewer: reviewer.value.trim(), permission: "json-stdio"});
    feedback("工具版本已发布。");
    await refresh();
  });
}

function renderBench(data) {
  const selected = comparison || data.reports[0];
  const controls = button("导入并比较", compareBench, "primary", "plus");
  const root = el("div", "", title(views.bench, "导入冻结清单和结果记录，计算各组配对比较。", controls));
  if (!selected) {
    root.append(panel("比较结果", el("p", "empty", "暂无已加载的对照报告。")));
    return root;
  }
  const variants = Object.entries(selected.arms || {});
  const header = el("p", "quiet-text", "基线 " + valueOrDash(selected.baseline) + " · " +
    (selected.evidence_kind === "fixture" ? "演示证据" : "观测证据"));
  const rates = variants.filter(([, arm]) => number(arm.raw_completion_rate) !== null)
    .map(([id, arm]) => ({label: id, value: arm.raw_completion_rate * 100}));
  const rows = variants.map(([id, arm]) => [el("strong", "mono", id), valueOrDash(arm.planned_repeats),
    valueOrDash(arm.observed_repeats), valueOrDash(arm.qualified_completions),
    number(arm.cost?.known_total_usd) === null ? "未知" : format(arm.cost.known_total_usd, "USD")]);
  root.append(panel("各组结果", el("div", "", el("div", "panel-body", header), table(["分组", "计划", "已观测", "合格完成", "已知费用"], rows))));
  if (rates.length) root.append(panel("原始完成率", el("div", "panel-body", chart(rates, "%", 100))));
  if (selected.comparisons) root.append(panel("配对差异", el("div", "panel-body",
    Object.entries(selected.comparisons).map(([name, result]) => details(name, result)))));
  return root;
}

function compareBench() {
  const frozen = input("file", "frozen", {required: true, accept: ".json,application/json"});
  const results = input("file", "results", {required: true, accept: ".json,application/json"});
  openEditor("导入基准记录", [field("冻结清单 JSON", frozen), field("结果记录 JSON", results)], "运行比较", async () => {
    const [frozenData, resultData] = await Promise.all([fileText(frozen), fileText(results)]);
    comparison = await request("/api/bench/compare", {frozen: frozenData, results: resultData});
    feedback("配对比较已完成。");
    render();
  });
}

function input(type, name, properties = {}) {
  const node = el("input", "");
  node.type = type;
  node.name = name;
  Object.assign(node, properties);
  return node;
}

function field(label, control, hint) {
  return el("label", "field", el("span", "", label), control, hint ? el("small", "quiet-text", hint) : null);
}

function openEditor(heading, fields, actionLabel, action) {
  const dialog = $("editor");
  editorAction = action;
  $("editor-title").textContent = heading;
  $("editor-fields").replaceChildren(...fields);
  $("editor-error").textContent = "";
  $("save-editor").textContent = actionLabel || "保存";
  $("save-editor").hidden = !action;
  $("save-editor").disabled = false;
  $("cancel-editor").textContent = action ? "取消" : "关闭";
  if (!dialog.open) {
    dialog.showModal();
    $("editor-fields").querySelector("textarea:not([readonly]), input:not([readonly]), select")?.focus();
  }
}

function openRun(template = false) {
  const task = el("textarea", "mono");
  task.name = "task";
  task.required = true;
  const fhsGoal = "复现并验证 FHS 2005。";
  task.placeholder = "从下面的算例或模板开始，也可粘贴包含 phyaos-plan 代码块的 Markdown。";
  if (template) task.value = fhsGoal;
  const project = input("text", "project", {placeholder: "留空时沿用计划中的标识", value: filterProject, maxLength: 63});
  const repo = input("text", "repo", {placeholder: "留空时可读取控制台启动目录"});
  const commit = input("text", "base_commit", {placeholder: "可自动读取，或粘贴完整提交哈希", spellcheck: false});
  const limit = input("number", "max_invocations", {min: 1, max: 128, step: 1, value: 1});
  const backends = ["codex", "claude", "antigravity"].map((id) => input("checkbox", id, {value: id}));
  const includeMemory = input("checkbox", "include_memory");
  const allowConditional = input("checkbox", "allow_conditional");
  const usePermit = input("checkbox", "use_permit");
  const lookupStatus = el("small", "quiet-text");
  lookupStatus.setAttribute("role", "status");
  let checkoutEdit = 0;
  repo.addEventListener("input", () => {
    checkoutEdit += 1;
    commit.value = "";
    lookupStatus.textContent = "仓库路径已修改，请重新读取或填写该仓库的提交。";
  });
  commit.addEventListener("input", () => {
    checkoutEdit += 1;
    lookupStatus.textContent = "";
  });
  const readCheckout = button("读取仓库与当前提交", async () => {
    const edit = checkoutEdit;
    readCheckout.disabled = true;
    lookupStatus.textContent = "正在读取 Git 工作树…";
    try {
      const checkout = await request("/api/runs/checkout", {repo: repo.value.trim()});
      if (edit !== checkoutEdit) return;
      repo.value = checkout.repo;
      commit.value = checkout.base_commit;
      lookupStatus.textContent = "已填入当前提交。Agent 将从这个版本开始，未提交的改动不会带入。";
    } catch (error) {
      if (edit === checkoutEdit) lookupStatus.textContent = error.message;
    } finally {
      readCheckout.disabled = false;
    }
  }, "small");
  const permitFields = el("div", "permit-fields",
    field("Git 仓库", repo, "填写本机 Git 仓库路径，例如 C:/Research/project。"),
    el("div", "buttons", readCheckout),
    field("冻结提交", commit, "这是 Agent 工作区使用的代码版本。也可以手填历史提交的完整哈希。"), lookupStatus,
    field("最大调用次数", limit, "整个任务可调用后端的总次数，试用填 1。"),
    el("div", "", el("span", "", "允许的后端"), el("div", "buttons", backends.map((checkbox) =>
      el("label", "check", checkbox, checkbox.value)))),
    el("label", "check", includeMemory, "允许向后端提供冻结的项目记忆"),
    el("label", "check", allowConditional, "允许有条件的后端能力"),
    el("small", "quiet-text", "单次试用只需选择一个后端。使用 Antigravity 的只读模式时，需勾选有条件的后端能力。"));
  permitFields.hidden = true;
  usePermit.addEventListener("change", () => { permitFields.hidden = !usePermit.checked; });
  openEditor("新建科研任务", [
    field("任务 Markdown", task),
    el("div", "buttons", button("填入 FHS 2005 算例", () => {
      task.value = fhsGoal;
      usePermit.checked = false;
      permitFields.hidden = true;
      task.focus();
    }, "small"), button("填入 Codex 只读模板", () => {
      const plan = {schema_version: 1, project: "agent-test", steps: [{id: "review", action: "agent-run",
        approval: true, inputs: {prompt: "阅读仓库文档，用三点概括这个项目的用途。", backend: "codex", required: ["read_only"]}}]};
      task.value = "```phyaos-plan\n" + JSON.stringify(plan, null, 2) + "\n```";
      usePermit.checked = true;
      permitFields.hidden = false;
      backends.forEach((backend) => { backend.checked = backend.value === "codex"; });
      includeMemory.checked = false;
      allowConditional.checked = false;
      limit.value = "1";
      task.focus();
    }, "small")),
    field("项目标识（可选）", project, "用于归档和检索同一项目的任务。"),
    el("label", "", usePermit, "配置 Agent 运行许可"),
    el("small", "quiet-text", "包含 Agent 步骤的任务才需要配置许可。FHS 2005 算例可直接运行。"), permitFields,
  ], "创建并运行", async () => {
    const body = {task: task.value};
    if (project.value.trim()) body.project = project.value.trim();
    if (usePermit.checked) {
      const allowed = backends.filter((item) => item.checked).map((item) => item.value);
      if (!repo.value.trim() || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(commit.value.trim())) {
        throw new Error("请点击「读取仓库与当前提交」，或手动填写仓库路径及完整提交哈希。");
      }
      if (!allowed.length) throw new Error("请至少选择一个允许的后端。");
      if (!Number.isInteger(limit.valueAsNumber) || limit.valueAsNumber < 1 || limit.valueAsNumber > 128) {
        throw new Error("最大调用次数须为 1 至 128 之间的整数。");
      }
      body.agent_permit = {
        repo: repo.value.trim(), base_commit: commit.value.trim(), backends: allowed, max_invocations: limit.valueAsNumber,
        include_memory: includeMemory.checked, allow_conditional: allowConditional.checked,
      };
    }
    const created = await request("/api/runs", body);
    selectedRun = created.id;
    selectedStep = "";
    filterProject = "";
    feedback("任务已提交。");
    if (section !== "runs") window.location.hash = "runs";
    else await refresh();
  });
}

for (const slot of document.querySelectorAll("[data-icon]")) slot.append(icon(slot.dataset.icon));
$("open-run").addEventListener("click", () => openRun());
$("refresh-view").addEventListener("click", () => refresh());
for (const id of ["close-editor", "cancel-editor"]) $(id).addEventListener("click", () => $("editor").close());
$("editor-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const action = editorAction;
  if (!action || $("save-editor").disabled) return;
  $("save-editor").disabled = true;
  $("editor-error").textContent = "";
  try {
    await action();
    if (editorAction === action) $("editor").close();
  } catch (error) {
    if (editorAction === action) $("editor-error").textContent = error.message;
  } finally {
    if (editorAction === action) $("save-editor").disabled = false;
  }
});
window.addEventListener("hashchange", setSection);
setSection();
setInterval(() => {
  if (section === "runs" && document.visibilityState === "visible" && !refreshPending) refresh();
}, 2500);
