// 팀에서 아직 정하지 않은 것은 여기만 고치면 화면 전체에 반영된다.
const CONFIG = {
  appName: "서명전야",
  // 서버로 열면 실제 API를 부르고, 파일을 더블클릭하거나 #loading 같은 미리보기 주소로 열면 예시 응답을 쓴다
  useServer: location.protocol.startsWith("http") && !location.hash,
  resumeServer: true,      // false면 자소서 비교는 서버를 부르지 않고 예시 결과만 보여 준다
  questions: true,         // 결과 화면 오른쪽 아래 질문창
  chatLabel: "궁금한 점이 있으신가요?",
  postingSearch: false,    // 기업에서 공고 고르기. 공고 목록 API가 없어 꺼 둠. false면 직접 붙여넣기만 남는다
  exampleResult: true,     // 비교에 실패했을 때 '예시 결과 보기' 버튼
  maxChars: 20000,
  slowAfterMs: 20000,      // 이 시간이 지나면 '조금 더 걸리고 있어요' 안내
  timeoutMs: 65000,        // 서버 제한(60초)보다 조금 길게
};

// 서버가 보내는 상태 값(왼쪽)과 화면에 보일 이름(label), 색(tone).
// check가 true면 위쪽 '확인할 조건'에, false면 아래 접힌 목록에 들어간다.
const STATUS = {
  "불리": { label: "불리", tone: "bad", check: true },
  "빠짐": { label: "빠짐", tone: "warn", check: true },
  "재확인": { label: "재확인", tone: "info", check: true },
  "우대": { label: "우대", tone: "good", check: false },
  "일치": { label: "일치", tone: "plain", check: false },
  "중립": { label: "중립", tone: "plain", check: false }, // 계약서에만 있고 유리하지도 불리하지도 않은 조건
  "안 보임": { label: "안 보임", tone: "bad", check: true },
  "보완": { label: "보완", tone: "yellow", check: true },
  "충족": { label: "충족", tone: "good", check: false },
};

const TEXT = {
  contract: {
    doc: "근로계약서", docNote: "내가 받은 문서", postingNote: "지원 당시 공고", quote: "contract_quote", legend: ["불리", "빠짐", "재확인", "우대"],
    title: "서명하기 전, 공고와 같은지 확인하세요",
    intro: "채용공고와 근로계약서를 비교해 달라지거나 빠진 조건을 찾아 드려요.",
    tagline: "채용공고와 근로계약서를 나란히 놓고 달라지거나 빠진 조건을 확인합니다",
    loading: "공고와 계약서를 비교하고 있어요",
    list: "확인할 조건", finding: "확인할 조건을 찾고 있어요", other: "그 밖의 조건",
    found: (n) => `서명 전에 확인할 조건이 ${n}개 있어요`,
    clear: "서명 전에 확인할 조건을 찾지 못했어요",
    clearText: "찾지 못했다고 해서 문제가 없다는 뜻은 아니에요. 임금, 근로시간, 휴일은 서명하기 전에 계약서에서 직접 한 번 더 확인해 주세요.",
    none: "비교할 조건을 찾지 못했어요",
    noneText: "문서에서 임금이나 근로시간 같은 근로조건이 보이지 않았어요. 공고와 계약서의 내용을 빠짐없이 넣었는지 확인해 주세요.",
    ask: "이 공고와 계약서에 대해 물어보세요", askNote: "공고, 계약서, 법령에서 찾은 내용으로만 답해요.",
    footer: "AI가 만든 참고용 결과이며 법률 자문이 아닙니다.",
  },
  resume: {
    doc: "자기소개서", docNote: "내가 쓴 문서", postingNote: "지원할 공고", quote: "resume_quote", legend: ["안 보임", "보완", "충족"],
    title: "지원하기 전, 빠진 내용이 없는지 확인하세요",
    intro: "채용공고와 자기소개서를 비교해 보완할 내용을 찾아 드려요.",
    tagline: "채용공고와 자기소개서를 나란히 놓고 빠지거나 보완할 내용을 확인합니다",
    loading: "공고와 자기소개서를 비교하고 있어요",
    list: "보완할 내용", finding: "보완할 내용을 찾고 있어요", other: "충족된 내용",
    found: (n) => `지원 전에 보완할 내용이 ${n}개 있어요`,
    clear: "공고의 요건이 자기소개서에 모두 보여요",
    clearText: "합격 여부를 예측한 결과는 아니에요. 경험의 결과를 숫자로 적었는지 한 번 더 읽어 보세요.",
    none: "비교할 요건을 찾지 못했어요",
    noneText: "공고에서 자격요건이나 우대사항이 보이지 않았어요. 그 부분까지 넣었는지 확인해 주세요.",
    ask: "이 공고와 자기소개서에 대해 물어보세요", askNote: "공고와 자기소개서에서 찾은 내용으로만 답해요.",
    footer: "AI가 만든 참고용 결과입니다.",
  },
};

// 비교 실패 화면. code는 서버가 보내는 error.code다(이름은 팀과 맞춰야 함).
const FAILURES = {
  compare_failed: { icon: "error", title: "지금은 비교할 수 없어요", text: "비교하는 AI가 응답하지 않았어요. 잠시 뒤 다시 시도해 주세요." },
  timeout: { icon: "clock", title: "비교가 너무 오래 걸려서 멈췄어요", text: "1분 안에 끝나지 않았어요. 잠시 뒤 다시 시도해 주세요." },
  network: { icon: "offline", title: "서버에 연결하지 못했어요", text: "인터넷 연결과 서버가 켜져 있는지 확인한 뒤 다시 시도해 주세요." },
};
