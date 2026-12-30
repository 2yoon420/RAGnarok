const $ = (id) => document.getElementById(id);
let mode = "contract";
const typed = { contract: "", resume: "" };  // 종류별로 넣은 문서. 이 창이 열려 있는 동안만 둔다
let sessions = {};                           // 종류별 마지막 결과
let job = null;                              // 진행 중인 비교 { controller, kind, body, startedAt }
let pasting = true;
let company = null, picked = null, peekOpen = false;
let copied = "";                            // 고른 공고에서 붙여넣기 칸으로 옮겨 둔 글

// 문서 내용은 항상 textContent로 넣는다(붙여 넣은 글이 코드로 실행되지 않게).
function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children.filter((c) => c != null));
  return node;
}
function button(className, onClick, ...children) {
  const node = el("button", className, ...children);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}
function icon(name, extra = "") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", `icon ${extra}`);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}
// 서버가 모르는 상태를 보내도 화면이 멈추지 않게 한다
const look = (status) => STATUS[status] || { label: status, tone: "plain", check: true };

// ---------- 화면 이동 ----------
// 비교를 시작하면 배너의 녹색이 아래 끝에서부터 커튼처럼 내려와 바탕을 채우고, 돌아가면 배너 자리까지 올라간다(style.css의 .curtain)
const CALM = matchMedia("(prefers-reduced-motion: reduce)").matches;
const CURTAIN_MS = CALM ? 0 : 900;
const LEAVE_MS = CALM ? 0 : 250; // 비교 중 화면이 옅어지는 시간(style.css의 .leaving)
let curtainTimer = 0;
// 지금 화면에서 녹색이 끝나는 높이. 문서 입력 화면은 배너, 첫 화면은 로고 줄의 아래 끝
function greenEdge() {
  const green = document.querySelector($("view-input").hidden ? ".top" : "#view-input .intro");
  return green.getBoundingClientRect().bottom + scrollY;
}
function setNight(night, edge) {
  const { classList } = document.body;
  if (classList.contains("on-night") === night) return;
  const curtain = document.querySelector(".curtain");
  curtain.style.setProperty("--edge", `${edge}px`);
  curtain.getBoundingClientRect(); // 시작 자리를 먼저 잡아야 거기서부터 움직인다
  classList.toggle("on-night", night);
  classList.add("curtain-moving");
  clearTimeout(curtainTimer);
  curtainTimer = setTimeout(() => classList.remove("curtain-moving"), CURTAIN_MS);
}
function show(view, push = true) {
  const night = view !== "home" && view !== "input";
  const from = greenEdge(); // 화면을 바꾸기 전의 자리
  for (const v of ["home", "input", "loading", "fail", "result"]) $(`view-${v}`).hidden = v !== view;
  document.body.classList.toggle("on-narrow", ["home", "input", "fail"].includes(view));
  document.body.classList.toggle("on-home", view === "home");
  document.body.classList.toggle("on-input", view === "input");
  $("choose-again").hidden = view !== "input";
  $("now").hidden = view !== "result";
  setNight(night, night ? from : greenEdge());
  document.body.classList.toggle("has-chat", canAsk());
  toggleChat(false);
  $("help").close();
  if (push) history.pushState({ view, mode }, "");
  else history.replaceState({ view, mode }, "");
  scrollTo(0, 0);
  if (view === "home" || view === "input") $(`view-${view}`).querySelector("h1").focus({ preventScroll: true });
}
function setMode(next) {
  mode = next;
  const t = TEXT[mode];
  $("compare-label").textContent = mode === "contract" ? "계약서 비교하기" : "자소서 비교하기";
  $("intro-title").replaceChildren(el("span", "", t.when), " ", t.title);
  $("intro-text").textContent = t.intro;
  $("now").textContent = t.now;
  $("mine-label").textContent = t.doc;
  $("mine").placeholder = `${t.doc} 내용을 붙여넣어 주세요`;
  $("mine").value = typed[mode];
  updateCounts();
  $("size").hidden = mode !== "contract"; // 회사 규모는 법령을 고를 때만 필요하다
  $("privacy-note").hidden = !onServer(mode); // 서버 없이 볼 때는 문서를 보내지 않는다
  $("resume-note").hidden = mode !== "resume" || !CONFIG.useServer || CONFIG.resumeServer;
  sizeError();
  fieldError("mine");
  fieldError("posting");
}
addEventListener("popstate", (e) => {
  if (!e.state) return;
  stopJob();
  setMode(e.state.mode);
  if (e.state.view === "result" && sessions[mode]) { drawResult(); show("result", false); }
  else show(e.state.view === "home" ? "home" : "input", false);
});
function goInput() { stopJob(); setMode(mode); show("input"); }
function goHome() {
  stopJob();
  if ($("view-home").hidden) show("home");
}
$("home").addEventListener("click", (e) => { e.preventDefault(); goHome(); });
$("choose-again").addEventListener("click", goHome);
document.querySelectorAll(".choice").forEach((b) => b.addEventListener("click", () => {
  setMode(b.dataset.mode);
  show("input");
}));
$("edit").addEventListener("click", goInput);
$("fail-edit").addEventListener("click", goInput);
$("restart").addEventListener("click", () => {
  document.querySelectorAll("input[name=size]").forEach((r) => { r.checked = false; });
  typed.contract = typed.resume = "";
  $("posting").value = $("company").value = "";
  company = picked = null;
  pasting = true;
  copied = "";
  $("mine").value = "";
  sessions = {};
  drawPicker();
  goHome();
});

// ---------- 사용법 ----------
const help = $("help");
$("help-open").addEventListener("click", () => {
  const step = !$("view-home").hidden ? 0 : !$("view-result").hidden ? 2 : 1;
  help.querySelectorAll("li").forEach((li, i) => (i === step ? li.setAttribute("aria-current", "step") : li.removeAttribute("aria-current")));
  help.showModal();
});
for (const id of ["help-close", "help-done"]) $(id).addEventListener("click", () => help.close());
help.addEventListener("click", (e) => { if (e.target === help) help.close(); }); // 창 바깥을 눌러도 닫힌다

// ---------- 시작 화면 ----------
function fieldError(name, message) {
  $(`${name}-error`).textContent = message || "";
  $(`${name}-error`).hidden = !message;
  $(`${name}-sheet`).classList.toggle("wrong", !!message);
}
function check(name, text, label) {
  let message = "";
  if (!text.trim()) message = name === "posting" && !pasting ? "비교할 채용공고를 골라 주세요." : `${label} 내용을 넣어 주세요.`;
  else if (text.length > CONFIG.maxChars) message = `${label}가 너무 길어요. ${CONFIG.maxChars.toLocaleString()}자 안으로 줄여 주세요. (지금 ${text.length.toLocaleString()}자)`;
  fieldError(name, message);
  return !message;
}
function sizeError(message) {
  $("size-error").textContent = message || "";
  $("size-error").hidden = !message;
}
document.querySelectorAll("input[name=size]").forEach((r) => r.addEventListener("change", () => sizeError()));
const postingText = () => (pasting ? $("posting").value : picked?.text || "");
function updateCounts() {
  for (const id of ["mine", "posting"]) {
    const length = $(id).value.length;
    const count = $(`${id}-count`);
    count.textContent = `${length.toLocaleString()} / ${CONFIG.maxChars.toLocaleString()}자`;
    count.classList.toggle("over-limit", length > CONFIG.maxChars);
  }
  $("mine-example").hidden = !!$("mine").value;
}
$("mine").addEventListener("input", () => { typed[mode] = $("mine").value; fieldError("mine"); updateCounts(); });
$("posting").addEventListener("input", () => { fieldError("posting"); updateCounts(); });
$("mine-example").addEventListener("click", () => {
  if (!$("mine").value) {
    $("mine").value = typed[mode] = SAMPLE[mode].document;
    fieldError("mine");
    updateCounts();
  }
  $("mine").focus();
  $("mine").setSelectionRange(0, 0); // 글의 끝이 아니라 첫 줄부터 보여 준다
  $("mine").scrollTop = 0;
});

$("posting-switch").addEventListener("click", () => {
  // 고른 공고를 이어서 고칠 수 있게 옮긴다. 직접 쓴 글은 덮어쓰지 않는다
  if (!pasting && picked && ["", copied].includes($("posting").value)) $("posting").value = copied = picked.text;
  pasting = !pasting;
  fieldError("posting");
  drawPicker();
  $(pasting ? "posting" : "company").focus();
});
$("company").addEventListener("input", () => { company = picked = null; drawPicker(); });
$("company-clear").addEventListener("click", () => { $("company").value = ""; company = picked = null; drawPicker(); $("company").focus(); });

function drawPicker() {
  $("posting").hidden = !pasting;
  $("posting-count").hidden = !pasting;
  updateCounts();
  $("posting-search").hidden = pasting;
  $("posting-switch").hidden = !CONFIG.postingSearch;
  $("posting-switch").textContent = pasting ? "예시 공고 고르기" : "직접 붙여넣기";
  if (pasting) return;
  const word = $("company").value.trim().toLowerCase();
  $("company-clear").hidden = !$("company").value;
  const list = el("div", "picks");
  if (!company) {
    const found = api.companies().filter((c) => (c.name + c.industry).toLowerCase().includes(word));
    if (!found.length) {
      return $("posting-list").replaceChildren(el("div", "no-pick", el("p", "", "검색된 기업이 없어요. 공고 내용을 직접 넣어도 돼요."),
        button("text-btn", () => $("posting-switch").click(), "공고 직접 붙여넣기")));
    }
    list.append(...found.map((c) => button("pick", () => { company = c; picked = null; drawPicker(); },
      el("span", "one", el("b", "", c.name), el("small", "", c.industry)),
      el("span", "end", el("span", "count", `공고 ${c.postings.length}건`), icon("right")))));
    return $("posting-list").replaceChildren(list);
  }
  list.append(...company.postings.map((p) => {
    const row = button("pick", () => { picked = p; peekOpen = false; fieldError("posting"); drawPicker(); },
      el("span", "two", el("b", "", p.title), el("small", "", p.meta)),
      picked === p ? el("span", "count on", "선택됨") : icon("right"));
    row.setAttribute("aria-pressed", picked === p);
    return row;
  }));
  const nodes = [el("div", "pick-bar", button("text-btn", () => { company = picked = null; drawPicker(); }, "← 기업 다시 선택"), el("span", "", `${company.name} 채용공고 ${company.postings.length}건`)), list];
  if (picked) {
    const toggle = button("fold", () => { peekOpen = !peekOpen; drawPicker(); }, el("span", "", "고른 공고 내용 보기"), icon("down", "down"));
    toggle.setAttribute("aria-expanded", peekOpen);
    const body = el("p", "", picked.text);
    body.tabIndex = 0;
    nodes.push(el("div", "peek", toggle, peekOpen ? body : null));
  }
  $("posting-list").replaceChildren(...nodes);
}

$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  const mine = $("mine").value, posting = postingText();
  const okMine = check("mine", mine, TEXT[mode].doc), okPosting = check("posting", posting, "채용공고");
  const size = document.querySelector("input[name=size]:checked")?.value;
  const okSize = mode !== "contract" || !!size;
  sizeError(okSize ? "" : "회사 규모를 골라 주세요. 규모에 따라 적용되는 법령이 달라요.");
  if (!okPosting) return $(pasting ? "posting" : "company").focus();
  if (!okMine) return $("mine").focus();
  if (!okSize) return document.querySelector("input[name=size]").focus();
  start(mode, mode === "contract" ? { posting, contract: mine, company_size: size } : { posting, resume: mine });
});

// ---------- 비교하기 ----------
const mineOf = (kind, body) => (kind === "contract" ? body.contract : body.resume);

async function start(kind, body, push = true) {
  stopJob();
  const me = job = { controller: new AbortController(), kind, body, startedAt: Date.now() };
  const t = TEXT[kind];
  $("view-loading").classList.remove("leaving");
  $("loading-title").textContent = t.loading;
  $("loading-list").textContent = t.finding;
  $("loading-text").textContent = "길어도 1분 안에 결과를 알려 드려요.";
  $("loading-docs").replaceChildren(paper("채용공고", t.postingNote, body.posting), paper(t.doc, t.docNote, mineOf(kind, body)));
  show("loading", push);
  $("loading-title").focus({ preventScroll: true });
  tick();
  me.timer = setInterval(tick, 1000);
  try {
    const result = await api.compare(kind, body, me.controller.signal);
    // 결과가 바로 와도 커튼이 다 내려온 뒤에 보여 준다
    await new Promise((done) => { setTimeout(done, me.startedAt + CURTAIN_MS - Date.now()); });
    if (job !== me) return;
    $("view-loading").classList.add("leaving");
    await new Promise((done) => { setTimeout(done, LEAVE_MS); });
    if (job !== me) return;
    stopJob();
    finish(kind, body, result);
  } catch (e) {
    if (job !== me) return;
    stopJob();
    fail(kind, body, e);
  }
}
function tick() {
  if (!job) return;
  const ms = Date.now() - job.startedAt;
  $("elapsed").textContent = `${Math.floor(ms / 1000)}초 지났어요`;
  const slow = "조금 더 걸리고 있어요. 1분이 지나면 멈추고 알려 드릴게요.";
  if (ms > CONFIG.slowAfterMs && $("loading-text").textContent !== slow) $("loading-text").textContent = slow;
}
function stopJob() {
  if (!job) return;
  clearInterval(job.timer);
  const { controller } = job;
  job = null;
  controller.abort();
}
$("cancel").addEventListener("click", () => { stopJob(); setMode(mode); show("input", false); });

let failed = null;
function fail(kind, body, error) {
  // 입력이 문제라고 서버가 알려 준 경우에는 시작 화면의 해당 칸에 보여 준다
  if (error instanceof ApiError && error.message && /posting|contract|resume|company_size/.test(error.code)) {
    setMode(kind);
    show("input", false);
    if (/company_size/.test(error.code)) return sizeError(error.message);
    return fieldError(/posting/.test(error.code) ? "posting" : "mine", error.message);
  }
  failed = { kind, body };
  const f = FAILURES[error.code] || FAILURES.compare_failed;
  $("fail-icon").setAttribute("href", `#i-${f.icon}`);
  $("fail-title").textContent = f.title;
  $("fail-text").textContent = f.text;
  $("kept-mine").textContent = `${TEXT[kind].doc} ${mineOf(kind, body).length.toLocaleString()}자`;
  $("kept-posting").textContent = `채용공고 ${body.posting.length.toLocaleString()}자`;
  $("show-example").hidden = !CONFIG.exampleResult;
  show("fail", false);
  $("fail-title").focus({ preventScroll: true });
}
$("retry").addEventListener("click", () => start(failed.kind, failed.body, false));
$("show-example").addEventListener("click", () => finish(failed.kind, failed.body, exampleResult(failed.kind)));

function finish(kind, body, result) {
  const docs = result.documents || { posting: body.posting, mine: mineOf(kind, body) };
  const items = result.items || [];
  if (kind === "resume" && result.example && !result.suggestions?.length) result.suggestions = SAMPLE.resume.result.suggestions;
  sessions[kind] = { result, items, body, docs, kind: null, picked: firstOpen(kind, items), thread: [], used: [] };
  setMode(kind);
  drawResult();
  show("result", false);
  $("headline").focus({ preventScroll: true });
}

// ---------- 문서 원문 ----------
// 비교하는 동안 보여 준다. 한 줄씩 나누고 '제1조(…)'나 '[자격요건]'은 작은 제목으로 보여 준다.
function paper(title, note, text) {
  const body = el("div", "paper-text");
  body.tabIndex = 0;
  body.setAttribute("role", "region");
  body.setAttribute("aria-label", `${title} 원문`);
  for (const line of text.split("\n")) {
    const head = line.match(/^\s*(제\s*\d+\s*조\s*(\([^)]*\))?|\[[^\]]+\]$)/)?.[0] || "";
    if (head) body.append(el("small", "", head.trim()));
    if (line.length > head.length || !head) body.append(el("p", "", line.slice(head.length)));
  }
  return el("article", "paper", el("header", "", el("h3", "", title), el("small", "", note)), body);
}
// ---------- 결과 ----------
function drawResult() {
  const t = TEXT[mode], s = sessions[mode];
  const checks = s.items.filter((i) => look(i.status).check);
  $("headline").textContent = !s.items.length ? t.none : !checks.length ? t.clear : mode === "resume" ? linkTitle(s.items) : t.found(checks.length);
  $("clear-text").textContent = s.items.length ? t.clearText : t.noneText;
  $("clear-text").hidden = checks.length > 0;
  // 서버의 안내(warning)가 있으면 그대로, 화면에 들어 있는 예시면 예시라고 알려 준다
  $("example-note").textContent = s.result.warning || "미리 만든 예시 결과예요. 넣은 문서를 실제로 비교한 내용이 아니에요.";
  $("example-note").hidden = !s.result.warning && !s.result.example;
  $("chat-hello").textContent = `${t.ask}.`;
  $("ask-note").textContent = t.askNote;
  $("footer").textContent = t.footer;
  $("footer").hidden = !s.items.length;
  drawThread();
  drawCompare();
}

function sourceLink(src) {
  if (!src.url?.startsWith("https://")) return null; // PDF나 공고, 계약서 문장에는 링크가 없다
  const link = el("a", "", "출처 보기");
  Object.assign(link, { href: src.url, target: "_blank", rel: "noopener noreferrer" });
  return link;
}
// ---------- 질문창 ----------
// 서버는 자소서 질문을 아직 받지 않으므로, 자소서는 예시 결과에서만 질문 버튼을 보여 준다
const canAsk = () => CONFIG.questions && !$("view-result").hidden && !!sessions[mode]?.items.length
  && (mode === "contract" || !!sessions[mode].result.example);
function toggleChat(open) {
  $("qa").hidden = !open;
  $("chat-open").hidden = open || !canAsk();
  $("chat-open").setAttribute("aria-expanded", open);
  if (open) $("chat-body").scrollTop = $("chat-body").scrollHeight;
}
$("chat-open").addEventListener("click", () => { toggleChat(true); $("question").focus({ preventScroll: true }); });
function closeChat() { toggleChat(false); $("chat-open").focus({ preventScroll: true }); }
$("chat-close").addEventListener("click", closeChat);
$("qa").addEventListener("keydown", (e) => { if (e.key === "Escape" && !e.isComposing) closeChat(); });

function drawThread() {
  const s = sessions[mode], waiting = s.thread.some((t) => t.pending);
  $("thread").replaceChildren(...s.thread.flatMap((t) => [el("div", "q", t.question), answer(t)]));
  $("suggestions").replaceChildren(...(s.result.suggestions || []).filter((q) => !s.used.includes(q)).map((q) => {
    const b = button("", () => ask(q), q);
    b.disabled = waiting;
    return b;
  }));
  $("send").disabled = waiting;
  $("chat-body").scrollTop = $("chat-body").scrollHeight;
}
function answer(t) {
  if (t.pending) return el("div", "a", el("p", "", "문서에서 답을 찾고 있어요", el("span", "dots", el("i"), el("i"), el("i"))));
  if (t.failed) return el("div", "a quiet", el("p", "", t.failed), button("text-btn", () => ask(t.question, t), "다시 물어보기"));
  if (t.notice) return el("div", "a quiet", el("p", "", t.notice));
  const understood = t.understood ? el("span", "note", `이렇게 이해했어요: ${t.understood}`) : null;
  if (!t.found) return el("div", "a quiet", understood, el("p", "", "제공된 문서에서 근거를 찾지 못했습니다"), el("span", "note", `공고나 ${TEXT[mode].doc}에 적힌 낱말을 넣어 물어보면 찾기 쉬워요.`));
  const text = el("div", "source");
  text.hidden = true;
  const chips = (t.sources || []).map((src) => {
    const chip = button("", () => {
      const open = chip.getAttribute("aria-expanded") !== "true";
      chips.forEach((c) => c.setAttribute("aria-expanded", open && c === chip));
      const about = [src.scope && `적용: ${src.scope}`, src.page && `PDF ${src.page}쪽`].filter(Boolean).join(" · ");
      text.replaceChildren(...[about ? `${about}\n` : null, src.text, sourceLink(src)].filter(Boolean));
      text.hidden = !open;
    }, src.label || { posting: "채용공고", contract: "내 계약서" }[src.kind] || src.title);
    chip.setAttribute("aria-expanded", "false");
    return chip;
  });
  return el("div", "a", understood, t.warning ? el("span", "note", t.warning) : null, el("p", "", t.answer), el("div", "chips", ...chips), text);
}
async function ask(question, again) {
  const kind = mode, s = sessions[kind];
  if (s.thread.some((t) => t.pending)) return;
  if (again) s.thread.splice(s.thread.indexOf(again), 1);
  // 서버는 대화를 저장하지 않으므로 최근 대화를 함께 보낸다. 실패한 질문은 뺀다. 안내는 서버가 되물은 말일 수 있어 함께 보낸다
  const history = s.thread.filter((t) => "found" in t).slice(-5).map((t) => ({ question: t.understood || t.question, answer: t.answer ?? t.notice ?? null }));
  const turn = { question, pending: true };
  s.thread.push(turn);
  s.used.push(question);
  drawThread();
  try {
    Object.assign(turn, await api.ask(kind, { question, posting: s.docs.posting, contract: s.docs.mine, company_size: s.body.company_size, history }, { local: !!s.result.documents, example: !!s.result.example }));
  } catch (e) { turn.failed = (e instanceof ApiError && e.message) || "지금은 답할 수 없어요. 잠시 뒤 다시 물어봐 주세요."; }
  turn.pending = false;
  if (sessions[mode] === s) drawThread();
}
$("ask").addEventListener("submit", (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (!question || $("send").disabled) return;
  $("question").value = "";
  ask(question);
});

// ---------- 시작 ----------
document.title = CONFIG.appName;
$("chat-label").textContent = $("chat-title").textContent = CONFIG.chatLabel;
document.querySelectorAll("[data-app-name]").forEach((n) => { n.textContent = CONFIG.appName; });

function fillSample(kind) {
  typed[kind] = SAMPLE[kind].document;
  company = api.companies()[0];
  picked = company.postings[0];
  pasting = !CONFIG.postingSearch;
  $("posting").value = pasting ? picked.text : "";
  setMode(kind);
  drawPicker();
}
const sampleBody = (kind) => (kind === "contract" ? { posting: SAMPLE.posting, contract: SAMPLE.contract.document, company_size: "30명 이상" } : { posting: SAMPLE.posting, resume: SAMPLE.resume.document });

// 특정 상태를 바로 여는 주소. 화면모음.html에서 쓴다.
const PREVIEW = {
  picked: () => { fillSample("contract"); peekOpen = true; drawPicker(); },
  paste: () => { fillSample("contract"); pasting = true; $("posting").value = ""; drawPicker(); },
  "input-error": () => { typed.contract = SAMPLE.contract.document.repeat(80); setMode("contract"); $("form").requestSubmit(); },
  "no-company": () => { pasting = false; $("company").value = "없는회사"; drawPicker(); },
  loading: () => { demo.compare = "hang"; start("contract", sampleBody("contract"), false); },
  "loading-slow": () => { demo.compare = "hang"; start("contract", sampleBody("contract"), false); job.startedAt -= 24000; tick(); },
  "fail-server": () => previewFail("compare_failed"),
  "fail-timeout": () => previewFail("timeout"),
  "fail-network": () => previewFail("network"),
  contract: () => previewResult("contract"),
  resume: () => previewResult("resume"),
  same: () => previewResult("contract", "same"),
  none: () => previewResult("contract", "none"),
  "law-none": () => { previewResult("contract", "law-none"); openItem(2); },
  "law-failed": () => { previewResult("contract", "law-failed"); openItem(2); },
  chat: () => { previewResult("contract"); toggleChat(true); },
  "chat-resume": () => { previewResult("resume"); toggleChat(true); ask(SAMPLE.resume.result.suggestions[0]); },
  "ask-wait": () => { demo.ask = "hang"; previewResult("contract"); ask(SAMPLE.contract.result.suggestions[0]); toggleChat(true); },
  "ask-none": () => { demo.ask = "none"; previewResult("contract"); ask("회사 근처에 주차할 수 있나요?"); toggleChat(true); },
  "ask-failed": () => { demo.ask = "fail"; previewResult("contract"); ask(SAMPLE.contract.result.suggestions[0]); toggleChat(true); },
};
function previewFail(code) { fillSample("contract"); fail("contract", sampleBody("contract"), new ApiError(code, "")); }
function previewResult(kind, variant) { fillSample(kind); finish(kind, sampleBody(kind), exampleResult(kind, variant)); }
function openItem(n) { pick([sessions.contract.items[n]]); }

addEventListener("hashchange", () => location.reload());
drawPicker();
setMode(mode);
const preview = !CONFIG.useServer && PREVIEW[location.hash.slice(1)];
show(preview ? "input" : "home", false);
if (preview) preview();
