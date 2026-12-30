// 비교 결과 화면. 원문 두 장에 형광펜을 칠한다. 계약서는 그 아래 조건 카드를 누르면 제자리에서 설명이 펼쳐진다.
// 자소서는 고른 요건과 내 문장을 원문 위에서 선으로 잇고(연결선), 아래에서 하나씩 다듬는다(자소서 다듬기).
// mode, sessions, el, button, sourceLink, look은 app.js에, 문구와 상태는 config.js에 있다.
let markNodes = []; // 화면에 칠한 형광펜 { node, items, key }

function drawCompare() {
  const t = TEXT[mode], s = sessions[mode], resume = mode === "resume";
  markNodes = [];
  $("view-result").classList.toggle("for-resume", resume);
  $("cmp-cards").hidden = resume;
  $("cmp-links").hidden = !resume || !s.items.length;
  $("headline-kinds").hidden = !resume || !s.items.length;
  $("headline-kinds").textContent = resume ? kindSummary(s.items) : "";
  $("cmp-docs").replaceChildren(
    documentView("채용공고", t.postingNote, s.docs.posting, "posting"),
    documentView(t.doc, t.docNote, s.docs.mine, t.key));
  const count = (kind) => s.items.filter((i) => i.status === kind).length;
  // 자소서는 보완, 안 보임, 충족을 모두, 계약서는 찾은 상태만 보여 준다
  const kinds = resume ? NEED_KINDS : t.kinds.filter(count);
  $("cmp-kinds").replaceChildren(...kinds.map((kind) => {
    const node = button(`k-${look(kind).tone}`, () => pickKind(kind), `${look(kind).icon} ${look(kind).label} ${count(kind)}`);
    node.disabled = !count(kind);
    node.kind = kind;
    return node;
  }));
  $("cmp-head").hidden = !s.items.length || !kinds.length;
  $("cmp-cards-title").textContent = t.cards;
  $("cmp-skipped").hidden = !s.result.skipped;
  $("cmp-skipped").open = false;
  $("cmp-skipped-list").textContent = s.result.skipped || "";
  const others = s.items.filter((i) => !t.kinds.includes(i.status));
  $("cmp-others").hidden = !others.length;
  $("cmp-others").open = false;
  $("cmp-others-title").textContent = `${others.every((i) => i.status === "일치") ? "공고와 같은 조건" : t.other} ${others.length}`;
  $("cmp-others-list").replaceChildren(...others.map((i) => el("li", `k-${look(i.status).tone}`, el("span", "cmp-badge", look(i.status).label), `${i.category}: ${i[t.key] || i[`${t.key}_quote`] || i.title}`)));
  watchLine(resume && s.items.length > 0);
  drawPicked();
}

/* ---------- 고르기 ---------- */
// 계약서는 카드를 누르면 그 항목의 설명이 바로 아래에 펼쳐지고, 다시 누르면 접힌다.
// 형광펜은 접지 않는다. 누를 때마다 해당 카드를 펼치고 그 자리로 옮긴다.
const inOrder = (kind, items) => [...items].sort((a, b) => TEXT[kind].kinds.indexOf(a.status) - TEXT[kind].kinds.indexOf(b.status));
// 계약서는 모두 접힌 채로 시작한다. 자소서는 늘 하나를 골라 둔다
const firstOpen = (kind, items) => (kind === "resume" ? needOrder(items).slice(0, 1) : []);
function pick(items, fromMark) {
  const s = sessions[mode];
  const open = !fromMark && s.picked.includes(items[0]);
  s.picked = open ? s.picked.filter((i) => !items.includes(i)) : items;
  if (!s.picked.every((i) => i.status === s.kind)) s.kind = null; // 걸러 둔 상태와 다른 형광펜을 누르면 모두 보여 준다
  drawPicked();
  if (fromMark && s.picked.length) showCard();
}
// 상태 버튼은 아래 항목만 거르고, 그중 첫 항목을 펼친다. 다시 누르면 모두 보여 준다
function pickKind(kind) {
  const s = sessions[mode];
  s.kind = s.kind === kind ? null : kind;
  if (mode === "resume") {
    if (!needList().includes(s.picked[0])) s.picked = needList().slice(0, 1); // 고른 요건이 그 상태면 그대로 둔다
    followLine = true;
  } else if (s.kind) s.picked = inOrder(mode, s.items.filter((i) => i.status === kind)).slice(0, 1);
  drawPicked();
}
function drawPicked() {
  const { items, picked, kind } = sessions[mode];
  for (const { node, items: own } of markNodes) {
    const on = own.some((i) => picked.includes(i));
    if (mode === "resume") paintMark(node, on ? picked : own); // 겹친 문장은 고른 요건의 색으로 바꾼다
    node.setAttribute("aria-pressed", on);
    node.classList.toggle("dim", picked.length > 0 && !on);
  }
  for (const node of $("cmp-kinds").children) node.setAttribute("aria-pressed", node.kind === kind);
  if (mode === "resume") {
    drawNeed();
    return drawLine();
  }
  const shown = inOrder(mode, items.filter((i) => (kind ? i.status === kind : TEXT[mode].kinds.includes(i.status))));
  keepPlace($("cmp-cards"), () => $("cmp-cards").replaceChildren(...shown.map(card)));
}
// 다시 그려도 누른 카드에 그대로 머물고, 위쪽이 접혀도 화면에서 같은 자리에 둔다
function keepPlace(list, draw) {
  const item = document.activeElement?.item;
  const find = () => item && [...list.querySelectorAll("button")].find((n) => n.item === item);
  const before = find()?.getBoundingClientRect().top;
  draw();
  const node = find();
  if (!node || before === undefined) return;
  node.focus({ preventScroll: true });
  scrollBy({ top: node.getBoundingClientRect().top - before, behavior: "instant" });
}
// 형광펜에 해당하는 카드가 화면 밖에 있으면 보이는 곳까지 옮긴다
function showCard() {
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  $("cmp-cards").querySelector('[aria-expanded="true"]')?.parentElement.scrollIntoView({ block: "nearest", behavior: still ? "auto" : "smooth" });
}

/* ---------- 원문과 형광펜 ---------- */
// 원문에서 문구의 [시작, 끝]을 찾는다. 띄어쓰기와 줄바꿈 차이는 무시한다.
// 없거나 어느 것인지 정할 수 없으면 null을 돌려준다. anyway면 정할 수 없을 때 문구가 줄 전체인 곳, 없으면 첫 번째를 고른다.
function findText(source, quote, name, anyway) {
  const places = []; // 공백을 뺀 글자가 원문의 몇 번째 글자인지
  let packed = "";
  for (let i = 0; i < source.length; i += 1) {
    if (/\s/.test(source[i])) continue;
    packed += source[i];
    places.push(i);
  }
  const target = (quote || "").replace(/\s+/g, "");
  if (!target) return null;

  const isDigit = (text) => /^\d$/.test(text ?? "");
  const found = [];
  for (let at = packed.indexOf(target); at >= 0; at = packed.indexOf(target, at + 1)) {
    const end = at + target.length;
    // "3개월"을 "13개월" 안에서 찾지 않는다
    if (isDigit(target[0]) && isDigit(packed[at - 1])) continue;
    if (isDigit(target.at(-1)) && isDigit(packed[end])) continue;
    found.push([places[at], places[end - 1] + 1]);
  }
  if (found.length <= 1) return found[0] ?? null;

  // 여러 번 나오면 항목 이름이 있는 줄을 고른다
  const lineOf = ([start, end]) => {
    const lineEnd = source.indexOf("\n", end);
    return source.slice(start ? source.lastIndexOf("\n", start - 1) + 1 : 0, lineEnd < 0 ? source.length : lineEnd).replace(/\s+/g, "");
  };
  const named = found.filter((place) => lineOf(place).includes(name.replace(/\s+/g, "")));
  if (named.length === 1) return named[0];
  if (!anyway) return null;
  return found.find((place) => lineOf(place).replace(/^[^\p{L}\p{N}]+/u, "") === target) ?? found[0];
}

// key는 서버 응답의 "posting", "contract", "resume" 중 하나다
function documentView(title, note, source, key) {
  const body = el("div", "cmp-doc"), notes = el("div", "cmp-notes");
  body.tabIndex = 0;
  body.setAttribute("role", "region");
  body.setAttribute("aria-label", `${title} 원문`);
  const t = TEXT[mode], places = [];
  for (const item of sessions[mode].items.filter((i) => t.kinds.includes(i.status))) {
    const place = findText(source, item[`${key}_quote`], item.category, mode === "resume");
    if (place) places.push({ start: place[0], end: place[1], items: [item] });
    else if (item[key] || item[`${key}_quote`]) notes.append(mark([item], `위치를 찾지 못함: ${item.category}`, key));
    else if (key === t.key) notes.append(mark([item], `${t.missing}: ${item.category}`, key));
    else if (mode === "resume") notes.append(mark([item], `위치를 찾지 못함: ${item.category}`, key)); // 연결선이 시작할 자리
  }
  places.sort((a, b) => a.start - b.start);

  const merged = mode === "resume" ? splitPlaces(places) : mergePlaces(places);
  let last = 0;
  for (const place of merged) {
    body.append(source.slice(last, place.start), mark(place.items, source.slice(place.start, place.end), key));
    last = place.end;
  }
  // 공고는 형광펜이 끝난 뒤의 첫 빈 줄부터(자격요건, 우대사항 등) 접어 둔다. 계약서는 줄이지 않는다
  const gap = key === "posting" && merged.length ? source.slice(last).search(/\n\s*\n\s*\S/) : -1;
  if (gap < 0) body.append(source.slice(last));
  else {
    const rest = el("span", "", source.slice(last + gap));
    rest.hidden = true;
    const more = button("cmp-rest", () => {
      rest.hidden = !rest.hidden;
      more.setAttribute("aria-expanded", !rest.hidden);
      more.textContent = rest.hidden ? "공고의 나머지 내용 보기" : "나머지 내용 접기";
    }, "공고의 나머지 내용 보기");
    more.setAttribute("aria-expanded", "false");
    body.append(source.slice(last, last + gap), rest);
    notes.append(more);
  }
  return el("article", "paper", el("header", "", el("h3", "", title), el("small", "note", note)), body, notes);
}

// 계약서: 겹친 문구는 하나로 합친다
function mergePlaces(places) {
  const merged = [];
  for (const place of places) {
    const before = merged.at(-1);
    if (before && place.start < before.end) {
      before.end = Math.max(before.end, place.end);
      before.items.push(...place.items);
    } else merged.push(place);
  }
  return merged;
}
// 자소서: 한 문장이 여러 요건의 근거일 수 있어, 겹친 곳을 나눠 고른 요건의 문장만 강조할 수 있게 한다
function splitPlaces(places) {
  const cuts = [...new Set(places.flatMap((p) => [p.start, p.end]))].sort((a, b) => a - b);
  return cuts.slice(1).map((end, n) => ({ start: cuts[n], end, items: places.filter((p) => p.start <= cuts[n] && p.end >= end).flatMap((p) => p.items) }))
    .filter((p) => p.items.length);
}

// 여러 줄에 걸친 글도 자연스럽게 이어지도록 button 대신 span을 쓴다
function mark(items, text, key) {
  const node = el("span", "cmp-mark", text);
  paintMark(node, items);
  node.setAttribute("role", "button");
  node.tabIndex = 0;
  node.setAttribute("aria-label", `${items.map((i) => `${look(i.status).label}, ${i.category}`).join(" / ")}: ${text}`);
  const choose = mode === "resume" ? () => pickNeed(items) : () => pick(items, true);
  node.addEventListener("click", choose);
  node.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    choose();
  });
  markNodes.push({ node, items, key });
  return node;
}
// 여러 항목이 겹친 형광펜은 먼저 확인할 상태의 색을 쓴다
function paintMark(node, items) {
  const kind = TEXT[mode].kinds.find((name) => items.some((i) => i.status === name));
  node.className = `cmp-mark k-${look(kind).tone}`;
  node.dataset.kind = look(kind).label;
}

/* ---------- 조건 카드 (계약서) ---------- */
function card(item, n) {
  const t = TEXT[mode], l = look(item.status), open = sessions[mode].picked.includes(item);
  const side = (name, value) => el("span", "cmp-side", el("small", "", name), el("span", "", value || `${name === t.doc ? "계약서" : "공고"}에 적혀 있지 않아요`));
  const row = button("cmp-row", () => pick([item]),
    el("span", "cmp-title", el("span", "cmp-badge", `${l.icon} ${l.label}`), item.category),
    side("채용공고", item.posting || item.posting_quote), side(t.doc, item[t.key] || item[`${t.key}_quote`]));
  row.item = item;
  row.setAttribute("aria-expanded", open);
  const node = el("div", `cmp-card k-${l.tone}`, row);
  if (open) {
    const more = detail(item);
    more.id = `cmp-detail-${n}`;
    row.setAttribute("aria-controls", more.id);
    node.append(more);
  }
  return node;
}

// 왼쪽은 살펴본 결과와 회사에 물어볼 말, 오른쪽은 관련 법령. 우대는 살펴본 결과만 보여 준다
function detail(item) {
  const left = el("div"), right = el("div"), check = look(item.status).check;
  const why = item.explanation || (check ? "" : item.title);
  if (why) left.append(el("small", "", "살펴본 결과"), el("p", "", why));
  if (check && item.question) {
    const copy = button("cmp-copy", async () => {
      try { await navigator.clipboard.writeText(item.question); copy.textContent = "복사했어요"; } catch { copy.textContent = "복사하지 못했어요"; }
      setTimeout(() => { copy.textContent = "질문 복사"; }, 1500);
    }, "질문 복사");
    left.append(el("small", "", "회사에 이렇게 물어보세요"), el("p", "cmp-ask", item.question), copy);
  }
  if (!check) return el("div", "cmp-detail", left);
  right.append(...grounds(item));
  return el("div", "cmp-detail", left, right);
}
function grounds(item) {
  // '근거가 없음'과 '불러오지 못함'은 뜻이 다르므로 따로 알려 준다
  if (item.sources_failed) {
    return [el("strong", "", "관련 법령을 불러오지 못했어요"), el("p", "note", "근거가 없다는 뜻은 아니에요. 비교 결과는 그대로 볼 수 있고, 법령은 다시 비교하면 나올 수 있어요."),
      button("text-btn", () => start("contract", sessions.contract.body), "다시 비교하기")];
  }
  if (!item.sources?.length) {
    return [el("strong", "", "관련 법령 근거를 찾지 못했어요"), el("p", "note", "가지고 있는 법령 자료에는 이 조건과 맞는 조문이 없었어요. 궁금하면 고용노동부 상담(국번 없이 1350)에서 확인할 수 있어요.")];
  }
  return [el("small", "", "관련 법령"), ...item.sources.map((law) => {
    const quote = el("div", "cmp-quote", law.text);
    quote.tabIndex = 0;
    const about = [law.scope && `적용: ${law.scope}`, law.page && `PDF ${law.page}쪽`].filter(Boolean).join(" · ");
    return el("div", "cmp-law", el("div", "cmp-source", el("strong", "", law.title), el("span", "note", about)), law.summary ? el("p", "note", law.summary) : null, quote, sourceLink(law));
  })];
}

/* ---------- 자소서 다듬기 ---------- */
// 고칠 요건을 먼저, 그 안에서는 필수를 먼저 보여 준다. 나머지는 서버가 보낸 순서 그대로다.
const NEED_KINDS = ["보완", "안 보임", "충족"];
function needOrder(items) {
  const rank = (i) => (look(i.status).check ? 0 : 2) + (i.kind === "우대" ? 1 : 0);
  return items.filter((i) => TEXT.resume.kinds.includes(i.status)).sort((a, b) => rank(a) - rank(b));
}
// 상태 버튼으로 거른 요건. 이전·다음 버튼은 이 안에서 움직인다
function needList() {
  const { items, kind } = sessions.resume;
  return needOrder(items).filter((i) => !kind || i.status === kind);
}
const isMet = (i) => i.status === "충족";

function linkTitle(items) {
  const met = items.filter(isMet).length;
  return `${items.length}개 요건 중 ${met ? `${met}개를 충족했어요` : "충족한 요건이 아직 없어요"}`;
}
function kindSummary(items) {
  return ["필수", "우대"].map((kind) => [kind, items.filter((i) => i.kind === kind)]).filter(([, own]) => own.length)
    .map(([kind, own]) => `${kind} 요건 ${own.filter(isMet).length}/${own.length} 충족`).join(" · ");
}

// 여러 요건의 근거인 문장은 누를 때마다 다음 요건으로 넘어간다
function pickNeed(items) {
  const s = sessions.resume;
  const item = items[(items.indexOf(s.picked[0]) + 1) % items.length];
  s.picked = [item];
  if (s.kind && item.status !== s.kind) s.kind = null; // 걸러 둔 상태와 다른 형광펜을 누르면 모두 보여 준다
  followLine = true;
  drawPicked();
}

function drawNeed() {
  const list = needList(), item = sessions.resume.picked[0], at = list.indexOf(item);
  if (!item) return $("cmp-links").replaceChildren();
  const l = look(item.status), part = (name, className, text) => (text ? el("div", "", el("small", "", name), el("p", className, text)) : el("div"));
  const move = (label, step) => {
    const node = button("need-move", () => {
      pickNeed([list[at + step]]);
      // 새로 그린 뒤에도 누른 버튼에 머문다. 끝에 닿아 누를 수 없으면 반대쪽 버튼으로 옮긴다
      const [prev, next] = $("cmp-links").querySelectorAll(".need-move");
      const [same, other] = step < 0 ? [prev, next] : [next, prev];
      (same.disabled ? other : same).focus({ preventScroll: true });
    }, label);
    node.disabled = !list[at + step];
    return node;
  };
  const body = el("div", "cmp-detail",
    el("div", "need-name", el("span", "cmp-badge", `${l.icon || ""} ${l.label}`.trim()), el("h3", "", item.category), item.kind ? el("small", "", `${item.kind} 요건`) : null),
    part("내 자소서에서 찾은 문장", item.resume_quote ? "" : "need-none", item.resume_quote || TEXT.resume.missing),
    part("살펴본 결과", "", item.explanation),
    part(isMet(item) ? "한 번 더 확인해 보세요" : "이렇게 보완해 보세요", "cmp-ask", item.tip));
  $("cmp-links").setAttribute("aria-live", "polite");
  $("cmp-links").replaceChildren(el("div", `cmp-card need k-${l.tone}`, body,
    el("div", "need-foot", el("p", "", "실제로 한 경험만 적어 주세요. 없는 경험이나 숫자는 지어내지 마세요."),
      el("div", "need-nav", move("← 이전", -1), el("span", "", `${at + 1} / ${list.length}`), move("다음 →", 1)))));
}

/* ---------- 연결선 (자소서) ---------- */
// 고른 요건의 형광펜과 내 문장의 형광펜을 잇는다. 글자를 가리지 않게 줄 사이를 지나 종이 사이에서만 휜다.
// 좌표는 그릴 때마다 다시 잰다. 문서를 스크롤하거나 화면과 글의 크기가 바뀌면 다시 그린다.
let followLine = false; // 다음에 그릴 때 문서를 고른 문장까지 스크롤한다
let lineFrame = 0;
const lineWatch = new ResizeObserver(() => redrawLine());
function redrawLine() {
  cancelAnimationFrame(lineFrame);
  lineFrame = requestAnimationFrame(drawLine);
}
function watchLine(on) {
  lineWatch.disconnect();
  if (!on) return;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "need-line");
  svg.setAttribute("aria-hidden", "true");
  $("cmp-docs").append(svg);
  followLine = true;
  lineWatch.observe($("cmp-docs"));
  document.fonts?.ready.then(redrawLine); // 글꼴이 늦게 오면 줄바꿈이 달라진다
  for (const body of $("cmp-docs").querySelectorAll(".cmp-doc")) {
    lineWatch.observe(body);
    body.addEventListener("scroll", redrawLine, { passive: true });
  }
}

// 형광펜의 여러 줄 가운데 연결선이 닿을 줄. 문서 안에서 스크롤되어 안 보이면 보이는 끝에 맞춘다
function lineEnd(key, item, side, box) {
  const nodes = markNodes.filter((m) => m.key === key && m.items.includes(item)).map((m) => m.node);
  if (!nodes.length) return null;
  const rects = nodes.flatMap((node) => [...node.getClientRects()]).filter((r) => r.width);
  if (!rects.length) return null;
  const view = nodes[0].closest(".cmp-doc")?.getBoundingClientRect();
  const seen = view ? rects.filter((r) => r.bottom > view.top + 4 && r.bottom < view.bottom + 4) : rects;
  const far = side === "right" ? (a, b) => (b.right > a.right ? b : a) : (a, b) => (b.left < a.left ? b : a);
  const paper = nodes[0].closest(".paper").getBoundingClientRect();
  const edge = { left: paper.left - box.left, right: paper.right - box.left };
  if (seen.length) {
    const rect = seen.reduce(far);
    return { ...edge, x: rect[side] - box.left, y: rect.bottom - box.top + 1, seen: true };
  }
  const y = rects[0].top < view.top ? view.top : view.bottom;
  return { ...edge, x: (side === "right" ? view.right : view.left) - box.left, y: y - box.top, seen: false };
}
function followMark(key, item) {
  const node = markNodes.find((m) => m.key === key && m.items.includes(item))?.node, body = node?.closest(".cmp-doc");
  if (!body) return;
  const view = body.getBoundingClientRect(), rect = node.getBoundingClientRect();
  if (rect.top < view.top || rect.bottom > view.bottom) body.scrollTop += rect.top - view.top - Math.max(0, (view.height - rect.height) / 2);
}
function drawLine() {
  const svg = $("cmp-docs").querySelector(".need-line"), item = mode === "resume" && sessions.resume?.picked[0];
  const box = $("cmp-docs").getBoundingClientRect();
  if (!svg || !box.width) return; // 결과 화면이 아직 안 보이면 보일 때 다시 불린다
  svg.replaceChildren();
  if (!item) return;
  if (followLine) for (const key of ["posting", "resume"]) followMark(key, item);
  followLine = false;
  const [left, right] = $("cmp-docs").querySelectorAll(".paper");
  const stacked = right.getBoundingClientRect().top >= left.getBoundingClientRect().bottom; // 휴대폰: 문서가 위아래로 놓인다
  const from = lineEnd("posting", item, stacked ? "left" : "right", box), to = lineEnd("resume", item, "left", box);
  if (!from || !to) return;
  let path;
  if (stacked) {
    const x = from.left + 9; // 글이 없는 왼쪽 여백을 따라 내려간다
    path = `M${from.x} ${from.y}H${x + 6}Q${x} ${from.y} ${x} ${from.y + 6}V${to.y - 6}Q${x} ${to.y} ${x + 6} ${to.y}H${to.x}`;
  } else {
    const a = Math.max(from.x, from.right - 26), b = Math.min(to.x, to.left + 26), mid = (a + b) / 2;
    path = `M${from.x} ${from.y}H${a}C${mid} ${from.y} ${mid} ${to.y} ${b} ${to.y}H${to.x}`;
  }
  const add = (tag, attrs) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    svg.append(node);
  };
  svg.setAttribute("class", `need-line k-${look(item.status).tone}${item.resume_quote ? "" : " none"}`);
  add("path", { d: path, class: "halo" });
  add("path", { d: path });
  for (const end of [from, to]) if (end.seen) add("circle", { cx: end.x, cy: end.y, r: 4.5 });
}
