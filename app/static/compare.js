// 비교 결과 화면. 계약서는 원문 두 장에 형광펜을 칠하고, 그 아래 조건 카드를 누르면 제자리에서 설명이 펼쳐진다.
// 자소서는 공고의 요건과 내 문장을 한 줄씩 선으로 잇는다(아래 '요건과 문장 잇기').
// mode, sessions, el, button, sourceLink, look은 app.js에, 문구와 상태는 config.js에 있다.
let markNodes = []; // 화면에 칠한 형광펜 { node, items }

function drawCompare() {
  const t = TEXT[mode], s = sessions[mode], linked = mode === "resume";
  markNodes = [];
  $("view-result").classList.toggle("linked", linked);
  $("cmp-docs").hidden = linked;
  $("cmp-cards").hidden = linked;
  $("cmp-links").hidden = !linked || !s.items.length;
  $("headline-kinds").hidden = !linked || !s.items.length;
  $("headline-kinds").textContent = linked ? kindSummary(s.items) : "";
  $("cmp-docs").replaceChildren(...(linked ? [] : [
    documentView(t.doc, t.docNote, s.docs.mine, t.key),
    documentView("채용공고", t.postingNote, s.docs.posting, "posting")]));
  const count = (kind) => s.items.filter((i) => i.status === kind).length;
  // 자소서는 제목의 순서대로 충족부터 모두, 계약서는 찾은 상태만 보여 준다
  const kinds = linked ? [...t.kinds].reverse() : t.kinds.filter(count);
  $("cmp-kinds").replaceChildren(...kinds.map((kind) => {
    const node = button(`k-${look(kind).tone}`, () => pickKind(kind), `${look(kind).icon} ${look(kind).label} ${count(kind)}`);
    node.disabled = !count(kind);
    node.kind = kind;
    return node;
  }));
  $("cmp-head").hidden = !s.items.length || !kinds.length;
  $("cmp-cards-title").hidden = linked;
  $("cmp-cards-title").textContent = t.cards;
  $("cmp-skipped").hidden = !s.result.skipped;
  $("cmp-skipped").open = false;
  $("cmp-skipped-list").textContent = s.result.skipped || "";
  const others = s.items.filter((i) => !t.kinds.includes(i.status));
  $("cmp-others").hidden = !others.length;
  $("cmp-others").open = false;
  $("cmp-others-title").textContent = `${others.every((i) => i.status === "일치") ? "공고와 같은 조건" : t.other} ${others.length}`;
  $("cmp-others-list").replaceChildren(...others.map((i) => el("li", `k-${look(i.status).tone}`, el("span", "cmp-badge", look(i.status).label), `${i.category}: ${i[t.key] || i[`${t.key}_quote`] || i.title}`)));
  drawPicked();
}

/* ---------- 고르기 ---------- */
// 카드나 줄을 누르면 그 항목의 설명이 바로 아래에 펼쳐지고, 다시 누르면 접힌다.
// 형광펜은 접지 않는다. 누를 때마다 해당 카드를 펼치고 그 자리로 옮긴다.
const isPicked = (items) => {
  const { picked } = sessions[mode];
  return items.length > 0 && items.length === picked.length && items.every((i) => picked.includes(i));
};
const inOrder = (kind, items) => [...items].sort((a, b) => TEXT[kind].kinds.indexOf(a.status) - TEXT[kind].kinds.indexOf(b.status));
// 계약서는 가장 먼저 확인할 항목을 펼쳐 둔다. 확인할 것이 없으면 모두 접어 둔다. 자소서는 늘 모두 접어 둔다
const firstOpen = (kind, items) => (kind === "resume" ? []
  : inOrder(kind, items.filter((i) => TEXT[kind].kinds.includes(i.status) && look(i.status).check)).slice(0, 1));
function pick(items, fromMark) {
  const s = sessions[mode];
  const open = !fromMark && s.picked.includes(items[0]);
  s.picked = open ? s.picked.filter((i) => !items.includes(i)) : items;
  if (!s.picked.every((i) => i.status === s.kind)) s.kind = null; // 걸러 둔 상태와 다른 형광펜을 누르면 모두 보여 준다
  drawPicked();
  if (fromMark && s.picked.length) showCard();
}
// 상태 버튼은 카드나 줄만 거른다. 계약서는 그중 첫 항목을 펼친다. 다시 누르면 모두 보여 준다
function pickKind(kind) {
  const s = sessions[mode];
  s.kind = s.kind === kind ? null : kind;
  if (s.kind && mode === "resume") s.picked = s.picked.filter((i) => i.status === kind); // 누른 줄만 펼친다
  else if (s.kind) s.picked = inOrder(mode, s.items.filter((i) => i.status === kind)).slice(0, 1);
  drawPicked();
}
function drawPicked() {
  const { items, picked, kind } = sessions[mode];
  for (const { node, items: own } of markNodes) {
    const on = own.some((i) => picked.includes(i));
    node.setAttribute("aria-pressed", on);
    node.classList.toggle("dim", picked.length > 0 && !on);
  }
  for (const node of $("cmp-kinds").children) node.setAttribute("aria-pressed", node.kind === kind);
  if (mode === "resume") return drawLinks();
  const shown = inOrder(mode, items.filter((i) => (kind ? i.status === kind : TEXT[mode].kinds.includes(i.status))));
  keepPlace($("cmp-cards"), () => $("cmp-cards").replaceChildren(...shown.map(card)));
}
// 다시 그려도 누른 카드나 줄에 그대로 머물고, 위쪽이 접혀도 화면에서 같은 자리에 둔다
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
// 없거나 어느 것인지 정할 수 없으면 null을 돌려준다.
function findText(source, quote, name) {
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
  const named = found.filter(([start, end]) => {
    const lineEnd = source.indexOf("\n", end);
    const line = source.slice(source.lastIndexOf("\n", start - 1) + 1, lineEnd < 0 ? source.length : lineEnd);
    return line.replace(/\s+/g, "").includes(name.replace(/\s+/g, ""));
  });
  return named.length === 1 ? named[0] : null;
}

// key는 서버 응답의 "posting", "contract", "resume" 중 하나다
function documentView(title, note, source, key) {
  const body = el("div", "cmp-doc"), notes = el("div", "cmp-notes");
  body.tabIndex = 0;
  body.setAttribute("role", "region");
  body.setAttribute("aria-label", `${title} 원문`);
  const t = TEXT[mode], places = [];
  for (const item of sessions[mode].items.filter((i) => t.kinds.includes(i.status))) {
    const place = findText(source, item[`${key}_quote`], item.category);
    if (place) places.push({ start: place[0], end: place[1], items: [item] });
    else if (item[key] || item[`${key}_quote`]) notes.append(mark([item], `위치를 찾지 못함: ${item.category}`));
    else if (key === t.key) notes.append(mark([item], `${t.missing}: ${item.category}`));
  }
  places.sort((a, b) => a.start - b.start);

  // 겹친 문구는 하나로 합친다
  const merged = [];
  for (const place of places) {
    const before = merged.at(-1);
    if (before && place.start < before.end) {
      before.end = Math.max(before.end, place.end);
      before.items.push(...place.items);
    } else merged.push(place);
  }
  let last = 0;
  for (const place of merged) {
    body.append(source.slice(last, place.start), mark(place.items, source.slice(place.start, place.end)));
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

// 여러 줄에 걸친 글도 자연스럽게 이어지도록 button 대신 span을 쓴다
function mark(items, text) {
  const kind = TEXT[mode].kinds.find((name) => items.some((i) => i.status === name));
  const node = el("span", `cmp-mark k-${look(kind).tone}`, text);
  node.dataset.kind = look(kind).label;
  node.setAttribute("role", "button");
  node.tabIndex = 0;
  node.setAttribute("aria-label", `${items.map((i) => `${look(i.status).label}, ${i.category}`).join(" / ")}: ${text}`);
  node.addEventListener("click", () => pick(items, true));
  node.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    pick(items, true);
  });
  markNodes.push({ node, items });
  return node;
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

/* ---------- 요건과 문장 잇기 (자소서) ---------- */
// 한 줄에 공고의 요건, 상태, 내 문장을 놓고 선으로 잇는다. 줄을 누르면 바로 아래에 이유와 보완 방법이 펼쳐진다.
// 고칠 요건을 먼저, 그 안에서는 필수를 먼저 보여 준다. 나머지는 서버가 보낸 순서 그대로다.
function linkOrder(items) {
  const rank = (i) => (look(i.status).check ? 0 : 2) + (i.kind === "우대" ? 1 : 0);
  return [...items].sort((a, b) => rank(a) - rank(b));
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

function drawLinks() {
  const { items, kind } = sessions.resume, list = $("cmp-links");
  const shown = linkOrder(items.filter((i) => (kind ? i.status === kind : TEXT.resume.kinds.includes(i.status))));
  keepPlace(list, () => list.replaceChildren(el("div", "link-head", el("h2", "", "공고가 찾는 것"), el("h2", "", "내 자소서에서 찾은 문장")), ...shown.map(linkItem)));
}
function linkItem(item, n) {
  const l = look(item.status), open = isPicked([item]), quote = item.resume_quote;
  const row = button("link-row", () => pick([item]),
    el("span", "link-need", item.kind ? el("small", "", item.kind) : null, el("span", "", item.category)),
    el("span", "link-line", el("span", "cmp-badge", `${l.icon || ""} ${l.label}`.trim())),
    el("span", `link-mine${quote ? "" : " empty"}`, el("span", "", quote || "근거 문장이 없어요")));
  row.item = item;
  row.setAttribute("aria-expanded", open);
  const node = el("div", `link-item k-${l.tone} ${isMet(item) ? "met" : quote ? "partial" : "missing"}`, row);
  if (open) {
    const part = (name, text) => (text ? el("div", "", el("small", "", name), el("p", "", text)) : el("div", ""));
    const detail = el("div", "link-detail", part("살펴본 결과", item.explanation), part(isMet(item) ? "한 번 더 확인해 보세요" : "이렇게 보완해 보세요", item.tip));
    detail.id = `link-detail-${n}`;
    row.setAttribute("aria-controls", detail.id);
    node.append(detail);
  }
  return node;
}
