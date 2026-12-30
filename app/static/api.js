// 화면이 서버와 주고받는 곳. 비교 결과의 모양은 rag/schema.py의 CompareResult를 따른다.
// 형식이 바뀌면 이 파일을 먼저 맞춘다.
class ApiError extends Error {
  constructor(code, message) { super(message); this.code = code; }
}

async function callServer(url, body, signal) {
  const stop = new AbortController();
  let late = false;
  const timer = setTimeout(() => { late = true; stop.abort(); }, CONFIG.timeoutMs);
  const cancel = () => stop.abort();
  signal?.addEventListener("abort", cancel);
  try {
    const res = await fetch(url, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), signal: stop.signal,
    });
    const data = await res.json().catch(() => null);
    if (res.ok && data) return data;
    const code = data?.error?.code || (res.status === 504 ? "timeout" : "compare_failed");
    throw new ApiError(code, data?.error?.message || "");
  } catch (e) {
    if (e instanceof ApiError) throw e;
    if (signal?.aborted) throw new ApiError("cancelled", "");
    throw new ApiError(late ? "timeout" : "network", "");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
  }
}

// ---------- 예시 응답 ----------
// demo는 화면모음에서 특정 상태를 열 때만 쓴다. (예: index.html#fail-server)
const demo = { compare: "", ask: "", delay: 3500 };

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => { clearTimeout(timer); reject(new ApiError("cancelled", "")); });
  });
}

function exampleResult(kind, variant) {
  const r = structuredClone(SAMPLE[kind].result);
  r.example = true;
  r.documents = { posting: SAMPLE.posting, mine: SAMPLE[kind].document };
  if (variant === "same") {
    r.documents.mine = SAMPLE.sameContract;
    r.items = structuredClone(SAMPLE.sameItems);
    r.suggestions = [];
  }
  if (variant === "none") Object.assign(r, { items: [], suggestions: [], documents: { posting: "안녕하세요. 문의 주셔서 감사합니다.", mine: "회의록\n다음 회의는 금요일입니다." } });
  if (variant === "law-none") r.items[2].sources = [];
  if (variant === "law-failed") Object.assign(r.items[2], { sources: [], sources_failed: true });
  return r;
}

const onServer = (kind) => CONFIG.useServer && (kind === "contract" || CONFIG.resumeServer);

const api = {
  async compare(kind, body, signal) {
    if (onServer(kind)) return callServer(kind === "contract" ? "/api/compare" : "/api/compare-resume", body, signal);
    if (demo.compare === "hang") return wait(1e9, signal);
    await wait(demo.delay, signal);
    if (FAILURES[demo.compare]) throw new ApiError(demo.compare, "");
    return exampleResult(kind, demo.compare);
  },
  // 서버는 계약서 질문만 받는다. 화면에 들어 있는 예시 결과(local)와 자소서 질문은 여기서 답한다
  async ask(kind, body, { local, example }, signal) {
    if (CONFIG.useServer && kind === "contract" && !local) return callServer("/api/ask", body, signal);
    if (demo.ask === "hang") return wait(1e9, signal);
    await wait(demo.ask ? 0 : 1500, signal);
    if (demo.ask === "none") return { found: false, sources: [] };
    if (demo.ask === "fail") throw new ApiError("ask_failed", "");
    if (!example) return { notice: "자소서에 대한 질문은 아직 준비 중이에요." }; // 실제 결과에 예시 답을 섞지 않는다
    const known = SAMPLE.answers[body.question];
    if (known) return { ...known, warning: "미리 만든 예시 답변이에요." };
    return { notice: "예시 결과에서는 추천 질문에만 답할 수 있어요." };
  },
  // 기업별 공고 목록. 서버 API PRD에는 아직 없는 기능이라 지금은 가상 회사만 보여 준다.
  companies: () => SAMPLE.companies,
};
