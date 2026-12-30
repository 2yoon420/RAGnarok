// 비교 결과 화면(계약서, 자소서). 팀의 시연 화면(형광펜, 상태 버튼, 두 줄 카드)을 우리 서버 응답에 맞춰 옮겼다.
// mode, sessions, el, button, sourceLink, look은 app.js에, 문구와 상태는 config.js에 있다.
let markNodes = []; // 화면에 칠한 형광펜 { node, items }

function drawCompare() {
  const t = TEXT[mode], s = sessions[mode];
  markNodes = [];
  $("cmp-docs").replaceChildren(
    documentView(t.doc, t.docNote, s.docs.mine, t.key),
    documentView("채용공고", t.postingNote, s.docs.posting, "posting"));
  $("cmp-kinds").replaceChildren(...t.kinds.map((kind) => {
    const items = s.items.filter((i) => i.status === kind);
    const node = button(`k-${look(kind).tone}`, () => pickKind(kind), `${look(kind).icon} ${look(kind).label} ${items.length}`);
    node.disabled = !items.length;
    node.kind = kind;
    return node;
  }));
  $("cmp-kinds").hidden = $("cmp-hint").hidden = !s.items.length;
  const others = s.items.filter((i) => !t.kinds.includes(i.status));
  $("cmp-others").hidden = !others.length;
  $("cmp-others").open = false;
  $("cmp-others-title").textContent = `${t.other} ${others.length}`;
  $("cmp-others-list").replaceChildren(...others.map((i) => el("li", `k-${look(i.status).tone}`, el("span", "cmp-badge", look(i.status).label), `${i.category}: ${i[t.key] || i[`${t.key}_quote`] || i.title}`)));
  $("cmp-cards-title").textContent = t.cards;
  $("cmp-grounds-title").textContent = t.grounds;
  drawPicked();
}

/* ---------- 고르기 ---------- */
// 카드나 형광펜을 누르면 그 항목의 설명이 옆에 나온다. 다시 누르면 안내 글로 돌아간다.
const isPicked = (items) => {
  const { picked } = sessions[mode];
  return items.length > 0 && items.length === picked.length && items.every((i) => picked.includes(i));
};
function pick(items) {
  const s = sessions[mode];
  s.picked = isPicked(items) ? [] : items;
  if (!s.picked.every((i) => i.status === s.kind)) s.kind = null; // 걸러 둔 상태와 다른 형광펜을 누르면 모두 보여 준다
  drawPicked();
  if (s.picked.length) showDetail();
}
// 상태 버튼은 카드만 거른다
function pickKind(kind) {
  const s = sessions[mode];
  s.kind = s.kind === kind ? null : kind;
  s.picked = [];
  drawPicked();
}
function drawPicked() {
  const t = TEXT[mode], { items, picked, kind } = sessions[mode];
  const focus = picked.length ? picked : items.filter((i) => i.status === kind);
  for (const { node, items: own } of markNodes) {
    node.setAttribute("aria-pressed", own.some((i) => picked.includes(i)));
    node.classList.toggle("dim", focus.length > 0 && !own.some((i) => focus.includes(i)));
  }
  for (const node of $("cmp-kinds").children) node.setAttribute("aria-pressed", node.kind === kind);
  $("cmp-hint").textContent = picked.length ? `${picked.map((i) => i.category).join(", ")} 내용을 보고 있어요. 다시 누르면 닫혀요.`
    : kind ? `'${look(kind).label}'만 보고 있어요. 다시 누르면 모두 보여요.` : t.hint;

  const shown = items.filter((i) => (kind ? i.status === kind : t.kinds.includes(i.status)))
    .sort((a, b) => t.kinds.indexOf(a.status) - t.kinds.indexOf(b.status));
  $("cmp-columns").hidden = !shown.length;
  const focused = document.activeElement?.item; // 카드를 다시 그려도 누른 카드에 그대로 머문다
  $("cmp-cards").replaceChildren(...shown.map(card));
  if (focused) [...$("cmp-cards").children].find((n) => n.item === focused)?.focus({ preventScroll: true });
  $("cmp-detail").scrollTop = 0;
  $("cmp-grounds").replaceChildren(...(picked.length ? picked.map(mode === "contract" ? ground : tipBox)
    : [el("p", "cmp-guide", el("span", "wide-only", `왼쪽 ${t.guide}`), el("span", "small-only", `위의 ${t.guide}`))]));
}
// 누른 항목의 설명이 화면 밖에 있으면 보이는 곳까지 옮긴다
function showDetail() {
  const small = matchMedia("(max-width: 800px)").matches;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  $("cmp-detail").scrollIntoView({ block: small ? "start" : "nearest", behavior: still ? "auto" : "smooth" });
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
  body.append(source.slice(last));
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
  node.addEventListener("click", () => pick(items));
  node.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    pick(items);
  });
  markNodes.push({ node, items });
  return node;
}

/* ---------- 카드와 그 옆의 설명 ---------- */
function card(item) {
  const t = TEXT[mode], l = look(item.status);
  const wanted = { 필수: "채용공고 자격요건", 우대: "채용공고 우대사항" }[item.kind] || "채용공고"; // 자소서 비교에만 있다
  const side = (name, value) => el("span", "", el("small", "", name), value || "적혀 있지 않아요");
  const node = button(`cmp-card k-${l.tone}`, () => pick([item]),
  el("span", "cmp-title", el("span", "cmp-badge", `${l.icon} ${l.label}`), item.category, el("span", "cmp-more", "›")),
  el("span", "cmp-pair", side(wanted, item.posting || item.posting_quote), side(t.doc, item[t.key] || item[`${t.key}_quote`])),
  item.explanation ? el("span", "cmp-reason", item.explanation) : null);
  node.item = item;
  node.setAttribute("aria-pressed", isPicked([item]));
  return node;
}

function tipBox(item) {
  return el("div", "cmp-box", el("h4", "", item.category), el("p", item.tip ? "cmp-request" : "note", item.tip || TEXT.resume.noGrounds));
}
function ground(item) {
  const box = el("div", "cmp-box", el("h4", "", item.category));
  if (!look(item.status).check) { box.append(el("p", "note", TEXT.contract.noGrounds)); return box; }
  if (item.question) {
    const copy = button("", async () => {
      try { await navigator.clipboard.writeText(item.question); copy.textContent = "복사했어요"; } catch { copy.textContent = "복사하지 못했어요"; }
      setTimeout(() => { copy.textContent = "복사"; }, 1500);
    }, "복사");
    box.append(el("div", "cmp-request", el("strong", "", "회사에 이렇게 물어보세요"), el("p", "", item.question), copy));
  }
  // '근거가 없음'과 '불러오지 못함'은 뜻이 다르므로 따로 알려 준다
  if (item.sources_failed) {
    box.append(el("strong", "", "관련 법령을 불러오지 못했어요"), el("p", "note", "근거가 없다는 뜻은 아니에요. 위의 비교 결과는 그대로 볼 수 있고, 법령은 다시 비교하면 나올 수 있어요."),
      button("text-btn", () => start("contract", sessions.contract.body), "다시 비교하기"));
  } else if (!item.sources?.length) {
    box.append(el("strong", "", "관련 법령 근거를 찾지 못했어요"), el("p", "note", "가지고 있는 법령 자료에는 이 조건과 맞는 조문이 없었어요. 궁금하면 고용노동부 상담(국번 없이 1350)에서 확인할 수 있어요."));
  }
  for (const law of item.sources || []) {
    const quote = el("div", "cmp-quote", law.text);
    quote.tabIndex = 0;
    const about = [law.scope && `적용: ${law.scope}`, law.page && `PDF ${law.page}쪽`].filter(Boolean).join(" · ");
    box.append(el("div", "cmp-source", el("strong", "", law.title), el("span", "note", about)),
      ...[law.summary ? el("p", "note", law.summary) : null, quote, sourceLink(law)].filter(Boolean));
  }
  return box;
}
