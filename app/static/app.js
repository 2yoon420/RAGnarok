const $ = (id) => document.getElementById(id);
let mode = "contract";
const typed = { contract: "", resume: "" };  // 종류별로 넣은 문서. 이 창이 열려 있는 동안만 둔다
let sessions = {};                           // 종류별 마지막 결과
let job = null;                              // 진행 중인 비교 { controller, kind, body, startedAt }
let pasting = !CONFIG.postingSearch;
let company = null, picked = null, peekOpen = false;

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
function show(view, push = true) {
  for (const v of ["input", "loading", "fail", "result"]) $(`view-${v}`).hidden = v !== view;
  document.body.classList.toggle("on-narrow", view === "input" || view === "fail");
  $("tagline").hidden = $("modes").hidden = view !== "result";
  document.body.classList.toggle("has-chat", canAsk());
  toggleChat(false);
  if (push) history.pushState({ view, mode }, "");
  else history.replaceState({ view, mode }, "");
  scrollTo(0, 0);
}
function setMode(next) {
  mode = next;
  const t = TEXT[mode];
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.mode === mode));
  document.querySelectorAll(".modes button").forEach((b) => (b.dataset.mode === mode ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
  $("intro-title").textContent = t.title;
  $("intro-text").textContent = t.intro;
  $("tagline").textContent = t.tagline;
  $("mine-label").textContent = t.doc;
  $("mine").placeholder = `${t.doc} 내용을 붙여넣어 주세요`;
  $("mine").value = typed[mode];
  $("size").hidden = mode !== "contract"; // 회사 규모는 법령을 고를 때만 필요하다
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
  else show("input", false);
});
function goInput() { stopJob(); setMode(mode); show("input"); }
$("home").addEventListener("click", (e) => { e.preventDefault(); goInput(); });
$("edit").addEventListener("click", goInput);
$("fail-edit").addEventListener("click", goInput);
$("restart").addEventListener("click", () => {
  document.querySelectorAll("input[name=size]").forEach((r) => { r.checked = false; });
  typed.contract = typed.resume = "";
  $("posting").value = $("company").value = "";
  company = picked = null;
  sessions = {};
  drawPicker();
  goInput();
});
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
document.querySelectorAll(".modes button").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.mode === mode) return;
  setMode(b.dataset.mode);
  if (sessions[mode]) { drawResult(); show("result"); } else show("input"); // 아직 비교하지 않은 종류면 시작 화면
}));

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
$("mine").addEventListener("input", () => { typed[mode] = $("mine").value; fieldError("mine"); });
$("posting").addEventListener("input", () => fieldError("posting"));

$("posting-switch").addEventListener("click", () => {
  if (!pasting && picked && !$("posting").value) $("posting").value = picked.text; // 고른 공고를 이어서 고칠 수 있게
  pasting = !pasting;
  fieldError("posting");
  drawPicker();
  $(pasting ? "posting" : "company").focus();
});
$("company").addEventListener("input", () => { company = picked = null; drawPicker(); });
$("company-clear").addEventListener("click", () => { $("company").value = ""; company = picked = null; drawPicker(); $("company").focus(); });

function drawPicker() {
  $("posting").hidden = !pasting;
  $("posting-search").hidden = pasting;
  $("posting-switch").hidden = !CONFIG.postingSearch;
  $("posting-switch").textContent = pasting ? "기업에서 고르기" : "직접 붙여넣기";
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
  if (!okMine) return $("mine").focus();
  if (!okPosting) return $(pasting ? "posting" : "company").focus();
  if (!okSize) return document.querySelector("input[name=size]").focus();
  start(mode, mode === "contract" ? { posting, contract: mine, company_size: size } : { posting, resume: mine });
});

// ---------- 비교하기 ----------
const mineOf = (kind, body) => (kind === "contract" ? body.contract : body.resume);

async function start(kind, body, push = true) {
  stopJob();
  const me = job = { controller: new AbortController(), kind, body, startedAt: Date.now() };
  const t = TEXT[kind];
  $("loading-title").textContent = t.loading;
  $("loading-list").textContent = t.finding;
  $("loading-text").textContent = "길어도 1분 안에 결과를 알려 드려요.";
  $("loading-docs").replaceChildren(paper(t.doc, t.docNote, mineOf(kind, body)), paper("채용공고", t.postingNote, body.posting));
  show("loading", push);
  $("loading-title").focus({ preventScroll: true });
  tick();
  me.timer = setInterval(tick, 1000);
  try {
    const result = await api.compare(kind, body, me.controller.signal);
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
  const first = items.find((i) => look(i.status).check);
  sessions[kind] = { result, items, body, docs, open: first || null, otherOpen: !first, thread: [], used: [] };
  setMode(kind);
  drawResult();
  show("result", false);
  $("headline").focus({ preventScroll: true });
}

// ---------- 문서 원문 ----------
// 한 줄씩 나누고 '제1조(…)'나 '[자격요건]'은 작은 제목으로, 찾은 문장은 형광펜으로 보여 준다.
function paper(title, note, text, marks = [], onMark) {
  const body = el("div", "paper-text");
  body.tabIndex = 0;
  body.setAttribute("role", "region");
  body.setAttribute("aria-label", `${title} 원문`);
  let at = 0;
  for (const line of text.split("\n")) {
    const head = line.match(/^\s*(제\s*\d+\s*조\s*(\([^)]*\))?|\[[^\]]+\]$)/)?.[0] || "";
    if (head) body.append(el("small", "", head.trim()));
    if (line.length > head.length || !head) body.append(el("p", "", ...pieces(text, at + head.length, at + line.length, marks, onMark)));
    at += line.length + 1;
  }
  return el("article", "paper", el("header", "", el("h3", "", title), el("small", "", note)), body);
}
function pieces(text, from, to, marks, onMark) {
  const out = [];
  let at = from;
  for (const m of marks) {
    const s = Math.max(m.from, at), e = Math.min(m.to, to);
    if (s >= e) continue;
    out.push(text.slice(at, s));
    const node = el("mark", `t-${look(m.item.status).tone}`, text.slice(s, e));
    node.item = m.item;
    node.tabIndex = 0;
    node.setAttribute("role", "button");
    node.addEventListener("click", () => onMark(m.item));
    node.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); onMark(m.item); } });
    out.push(node);
    at = e;
  }
  out.push(text.slice(at, to));
  return out;
}
function findMarks(text, items, key) {
  const marks = [];
  for (const item of items) {
    if (look(item.status).tone === "plain" || !item[key]) continue; // 일치와 중립은 칠하지 않는다
    const from = text.indexOf(item[key]), to = from + item[key].length;
    if (from >= 0 && !marks.some((m) => from < m.to && to > m.from)) marks.push({ from, to, item });
  }
  return marks.sort((a, b) => a.from - b.from);
}

// ---------- 결과 ----------
function drawResult() {
  const t = TEXT[mode], s = sessions[mode];
  const checks = s.items.filter((i) => look(i.status).check), others = s.items.filter((i) => !look(i.status).check);
  $("headline").textContent = !s.items.length ? t.none : checks.length ? t.found(checks.length) : t.clear;
  $("clear-text").textContent = s.items.length ? t.clearText : t.noneText;
  $("clear-text").hidden = checks.length > 0;
  // 서버의 안내(warning)가 있으면 그대로, 화면에 들어 있는 예시면 예시라고 알려 준다
  $("example-note").textContent = s.result.warning || "미리 만든 예시 결과예요. 넣은 문서를 실제로 비교한 내용이 아니에요.";
  $("example-note").hidden = !s.result.warning && !s.result.example;
  $("legend").replaceChildren(...(s.items.some((i) => look(i.status).tone !== "plain") ? t.legend : []).map((k) => el("span", "", el("i", `t-${look(k).tone}`), look(k).label)));
  $("docs").replaceChildren(
    paper(t.doc, t.docNote, s.docs.mine, findMarks(s.docs.mine, s.items, t.quote), openFromMark),
    paper("채용공고", t.postingNote, s.docs.posting, findMarks(s.docs.posting, s.items, "posting_quote"), openFromMark));
  $("list-title").textContent = t.list;
  $("check-block").hidden = !checks.length;
  $("other-block").hidden = !others.length;
  $("other-title").textContent = `${t.other} ${others.length}`;
  $("chat-hello").textContent = `${t.ask}.`;
  $("ask-note").textContent = t.askNote;
  $("footer").textContent = t.footer;
  $("footer").hidden = !s.items.length;
  drawLists();
  drawThread();
}
function drawLists() {
  const s = sessions[mode];
  $("checks").replaceChildren(...s.items.filter((i) => look(i.status).check).map(row));
  $("others").replaceChildren(...s.items.filter((i) => !look(i.status).check).map(row));
  $("others").hidden = !s.otherOpen;
  $("other-toggle").setAttribute("aria-expanded", s.otherOpen);
  document.querySelectorAll("#docs mark").forEach((m) => m.classList.toggle("on", m.item === s.open));
}
$("other-toggle").addEventListener("click", () => { sessions[mode].otherOpen = !sessions[mode].otherOpen; drawLists(); });

function openFromMark(item) {
  const s = sessions[mode];
  s.open = item;
  if (!look(item.status).check) s.otherOpen = true;
  drawLists();
  const node = [...document.querySelectorAll(".item")].find((n) => n.item === item);
  node.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
  node.querySelector("button").focus({ preventScroll: true });
}
function row(item) {
  const s = sessions[mode], open = s.open === item, l = look(item.status);
  const head = button("row", () => {
    s.open = open ? null : item;
    drawLists();
    [...document.querySelectorAll(".item")].find((n) => n.item === item).querySelector("button").focus({ preventScroll: true });
  }, el("span", `badge t-${l.tone}`, l.label), el("b", "", item.title || item.category), icon("down", "down"));
  head.setAttribute("aria-expanded", open);
  const node = el("div", "item", head, open ? el("div", "open", ...(mode === "contract" ? contractDetail(item) : resumeDetail(item))) : null);
  node.item = item;
  return node;
}

function contractDetail(item) {
  const nodes = item.explanation ? [el("p", "", item.explanation)] : [];
  if (item.question) {
    const copy = button("text-btn", async () => {
      try { await navigator.clipboard.writeText(item.question); copy.textContent = "복사했어요"; } catch { copy.textContent = "복사하지 못했어요"; }
      setTimeout(() => { copy.textContent = "복사"; }, 1500);
    }, "복사");
    nodes.push(el("div", "box low", el("h3", "", icon("chat"), "회사에 이렇게 물어보세요", copy), el("p", "", `“${item.question}”`)));
  }
  if (look(item.status).check) nodes.push(...laws(item));
  return nodes;
}
function laws(item) {
  // '근거가 없음'과 '불러오지 못함'은 뜻이 다르므로 따로 알려 준다
  if (item.sources_failed) {
    return [el("div", "box", el("h3", "", icon("offline"), "관련 법령을 불러오지 못했어요"),
      el("p", "small", "근거가 없다는 뜻은 아니에요. 위의 비교 결과는 그대로 볼 수 있고, 법령은 다시 비교하면 나올 수 있어요."),
      button("text-btn again", () => start("contract", sessions.contract.body), "다시 비교하기"))];
  }
  if (!item.sources?.length) {
    return [el("div", "box", el("h3", "", "관련 법령 근거를 찾지 못했어요"),
      el("p", "small", "가지고 있는 법령 자료에는 이 조건과 맞는 조문이 없었어요. 궁금하면 고용노동부 상담(국번 없이 1350)에서 확인할 수 있어요."))];
  }
  return item.sources.map((law) => {
    return el("div", "box", el("h3", "", law.title), law.summary ? el("p", "small", law.summary) : null,
      law.scope ? el("span", "scope", `적용: ${law.scope}`) : null, el("p", "small", law.text),
      law.page ? el("span", "scope", `출처: PDF ${law.page}쪽`) : null, sourceLink(law));
  });
}
function sourceLink(src) {
  if (!src.url?.startsWith("https://")) return null; // PDF나 공고, 계약서 문장에는 링크가 없다
  const link = el("a", "", "출처 보기");
  Object.assign(link, { href: src.url, target: "_blank", rel: "noopener noreferrer" });
  return link;
}
function resumeDetail(item) {
  return [
    el("p", "", item.explanation),
    item.tip ? el("div", "box low", el("h3", "", "이렇게 보완해 보세요"), el("p", "", item.tip)) : null,
    el("div", "box", el("h3", "", item.kind === "우대" ? "채용공고 우대사항" : "채용공고 자격요건"), el("p", "small", item.posting_quote)),
    el("div", "box", el("h3", "", "내 자소서 문장"), el("p", "small", item.resume_quote || "관련 내용이 보이지 않아요")),
  ].filter(Boolean);
}

// ---------- 질문창 ----------
const canAsk = () => CONFIG.questions && !$("view-result").hidden && !!sessions[mode]?.items.length;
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
  if (t.failed) return el("div", "a quiet", el("p", "", "지금은 답할 수 없어요. 잠시 뒤 다시 물어봐 주세요."), button("text-btn", () => ask(t.question, t), "다시 물어보기"));
  if (t.notice) return el("div", "a quiet", el("p", "", t.notice));
  if (!t.found) return el("div", "a quiet", el("p", "", "제공된 문서에서 근거를 찾지 못했습니다"), el("span", "note", `공고나 ${TEXT[mode].doc}에 적힌 낱말을 넣어 물어보면 찾기 쉬워요.`));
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
  return el("div", "a", t.warning ? el("span", "note", t.warning) : null, el("p", "", t.answer), el("div", "chips", ...chips), text);
}
async function ask(question, again) {
  const kind = mode, s = sessions[kind];
  if (s.thread.some((t) => t.pending)) return;
  if (again) s.thread.splice(s.thread.indexOf(again), 1);
  const turn = { question, pending: true };
  s.thread.push(turn);
  s.used.push(question);
  drawThread();
  try {
    Object.assign(turn, await api.ask(kind, { question, posting: s.docs.posting, contract: s.docs.mine, company_size: s.body.company_size }, { local: !!s.result.documents, example: !!s.result.example }));
  } catch { turn.failed = true; }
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
  "no-company": () => { $("company").value = "없는회사"; drawPicker(); },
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
function openItem(n) { sessions[mode].open = sessions[mode].items[n]; drawLists(); }

addEventListener("hashchange", () => location.reload());
drawPicker();
setMode(mode);
show("input", false);
if (!CONFIG.useServer) PREVIEW[location.hash.slice(1)]?.();
