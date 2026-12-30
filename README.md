# 서명전야

> RAGnarok 팀의 채용공고 비교 서비스

채용공고 하나를 기준으로, **지원 전에는 내 경험과**, **서명 전에는 근로계약서와** 비교해 주는 웹 서비스입니다. 부족한 요건과 달라지거나 빠진 근로조건을 찾고, 관련 법령의 원문과 출처를 함께 보여 줍니다.

가천대학교 계절학기 Furiosa NPU 기반 RAG 프로젝트로 만들고 있습니다. (최종 발표 2026-12-31)

## 왜 만드나

채용공고와 실제 근로조건은 다를 수 있습니다. [직장갑질119 설문](https://biz.sbs.co.kr/amp/article/20000252362)(직장인 1,000명, 2025년 6월)에서 약 35%가 공고나 입사 제안의 조건이 실제와 같지 않았다고 답했습니다.

적용되는 법은 회사 규모에 따라 다르고, 계약서에서 빠진 내용은 눈에 잘 띄지 않습니다. 그래서 서명하기 전에 확인할 조건을 근거와 함께 보여 주려고 합니다.

## 주요 기능

| | 지원 전 | 서명 전 (핵심) |
|---|---|---|
| 비교 | 공고와 내 경험 | 공고와 근로계약서 |
| 알려 주는 것 | 충족, 보완, 안 보임 | 불리, 빠짐, 재확인, 우대, 일치, 중립 |
| 근거 | 공고와 자기소개서 문장 | 공고와 계약서 문장, 관련 법령 원문 |
| 지금 상태 | 비교 코드는 있지만 화면에 연결하기 전이라 **예시 결과**가 나옴 | 실제로 비교함 |

**질문창:** 계약서를 비교한 뒤 "노동절에 쉬나요?"처럼 물으면 공고, 계약서, 법령에서 찾은 내용으로만 답하고 출처를 보여 줍니다. 앞의 대화를 이어서 물을 수 있고, 퇴직금과 수당은 코드로 계산합니다. 근거를 찾지 못하면 찾지 못했다고 답합니다.

**하지 않는 것:** 위법이나 사기 판정, 법률 자문, 합격 예측, 입력한 문서 저장

**입력한 문서의 처리:** 입력한 공고, 계약서, 자기소개서의 내용은 분석을 위해 공용 API(Furiosa)로 전송됩니다. 우리 서비스는 저장하지 않지만, 공용 API 쪽의 로그 보관 여부는 아직 확인하지 못했습니다. 개발과 시연에는 가상 문서만 씁니다.

## 동작 방식

```mermaid
flowchart LR
    P[채용공고] --> C[조건 비교]
    D[근로계약서] --> C
    C --> S[법령 검색<br/>회사 규모로 거르기, 재정렬]
    DB[(Chroma<br/>법령)] --> S
    S --> L[LLM 설명<br/>공용 API, Furiosa RNGD NPU]
    L --> R[항목별 결과<br/>원문, 법령, 물어볼 말]
    R --> Q[질문창<br/>출처와 함께 답변]
    S --> Q
```

내 경험 비교는 법령을 검색하지 않고 공고와 자기소개서만 비교합니다.

## 서비스 켜 보기

**키 없이 화면만 보기:** 저장소를 내려받고 `app/static/index.html`을 브라우저로 엽니다. 넣은 문서를 분석하지 않고 미리 만들어 둔 예시 결과를 보여 줍니다.

**실제로 비교하고 질문하기:** 아래 순서대로 합니다. 명령은 모두 저장소의 맨 위 폴더에서 실행합니다.

준비물은 [Git](https://git-scm.com/downloads), [uv](https://docs.astral.sh/uv/getting-started/installation/), 그리고 아래 네 모델을 쓸 수 있는 공용 API(Furiosa)의 주소와 키입니다. Mac은 Apple Silicon(M1 이후)과 macOS 14 이상이 필요합니다. Windows에서는 폴더 경로에 한글이 있으면 벡터 DB가 열리지 않으니 영문 폴더에 받습니다.

1. 저장소를 내려받고 패키지를 설치합니다.

   ```bash
   git clone https://github.com/2yoon420/RAGnarok.git
   cd RAGnarok
   uv sync
   ```

2. `.env.example`을 복사해 `.env`를 만들고, 공용 API의 주소와 키를 네 곳에 똑같이 넣습니다. 주소는 `/v1`까지 적습니다. 키는 `.env`에만 넣고 GitHub나 채팅에 올리지 않습니다.

   ```bash
   cp .env.example .env
   ```

3. 네 모델이 모두 "연결됨"으로 나오는지 확인합니다.

   ```bash
   uv run python -m rag.llm
   ```

4. 법령 벡터 DB를 준비합니다. DB는 GitHub에 없지만 저장소의 법령 원문으로 만들 수 있습니다. 세 명령을 차례로 실행합니다.

   ```bash
   uv run python -m rag.split data/01_법령 data/chunks.json
   ```

   ```bash
   uv run python -c "import json; from pathlib import Path; files = ['data/chunks.json', 'data/laws_extra.json']; chunks = [c for f in files for c in json.loads(Path(f).read_text(encoding='utf-8'))]; Path('data/chunks_all.json').write_text(json.dumps(chunks, ensure_ascii=False), encoding='utf-8'); print(len(chunks))"
   ```

   ```bash
   uv run python -m rag.index data/chunks_all.json chroma_db/laws
   ```

   가운데 명령은 `1153`을, 마지막 명령은 "조각 1153개 중 1153개 저장"과 "맞음" 세 줄을 보여 줍니다. 마지막 명령은 Mac에서 약 40초 걸렸습니다. 이미 있는 파일이나 폴더에는 덮어쓰지 않습니다.

5. 서버를 켜고 브라우저에서 <http://127.0.0.1:8000>을 엽니다. 끌 때는 `Ctrl+C`를 누릅니다.

   ```bash
   uv run uvicorn app.main:app
   ```

6. 화면에서 가상 회사의 공고를 고르거나 붙여넣고, 근로계약서와 회사 규모를 넣어 비교합니다. 비교에는 보통 15~25초가 걸립니다. 결과 화면의 오른쪽 아래에서 질문할 수 있습니다.

**팀이 쓰는 DB와 다른 점:** 팀의 서비스는 조각 1,317개짜리 DB를 씁니다. 위 방법으로 만든 1,153개에 퇴직급여법 시행령 164개를 더하고, 근로기준법 시행령 32개에 적용되는 회사 규모를 채운 것입니다. 유산휴가 일수처럼 이 자료가 필요한 질문은 답이 다를 수 있습니다. 팀원은 팀 공유 폴더에서 받아 4번에서 만드는 폴더 대신 `chroma_db/laws`에 넣습니다. 이미 있는 폴더는 이름을 바꿔 둡니다. 합치면 DB가 망가집니다. 자세한 비교는 [법령 자료 수정안](docs/법령_자료_수정안.md)에 있습니다.

## 지금까지의 결과

2026-12-29에 잰 값입니다. 그 뒤 코드와 벡터 DB가 바뀌어 지금 다시 재면 달라질 수 있습니다.

| 잰 것 | 결과 | 읽을 때 주의할 점 |
|---|---|---|
| 계약서 비교 | 개발용 가상 문서 4쌍에서 조건 44개를 모두 맞힘 (처음에는 38개) | 이 4쌍을 보면서 고친 점수라 실제 실력이 아님 |
| 처음 보는 문서의 비교 | 시험용 11쌍은 아직 돌리지 않음 | 완료 기준은 이 결과로 판단 |
| 법령 검색 | 정답이 있는 질문 30개 중 21개에서 상위 5개 안에 정답 | 목표 24개에 못 미침. 그 뒤 기준 점수를 0.2에서 0.05로 낮춤 |
| 회사 규모로 거르기 | 적용되지 않거나 규모를 모르는 조항이 40번 검색에서 52개, 거른 뒤에는 160번 검색에서 0개 | |
| 비교 시간 | 12번의 중앙값 14.8초, 최대 18.3초 | 공용 API라 시간대에 따라 다름 |

측정 방법과 단계별 표는 [작업 목록 5.0](tasks/tasks-prd-rag-compare.md), 개발하면서 겪은 문제와 해결은 [시행착오 기록](docs/시행착오.md)에 있습니다.

## 기술

| 구분 | 사용하는 것 |
|---|---|
| 화면 | HTML, CSS, JavaScript |
| 서버 | Python 3.12, FastAPI |
| 패키지 관리 | uv (`pyproject.toml`, `uv.lock`) |
| 검색 | Chroma, LangChain, Advanced RAG |
| 질문창 | LangGraph |
| 모델 | 조건 추출 `Qwen3-30B-A3B-FP8`, 임베딩 `Qwen3-Embedding-8B`, 재정렬 `Qwen3-Reranker-8B`, 비교와 설명 `gpt-oss-120b` |
| 모델 실행 | Furiosa RNGD(NPU)에서 실행되는 모델을 공용 API로 호출 |
| 테스트 | pytest |

## 팀

| 이름 | 담당 |
|---|---|
| 정도욱(팀장) | 테스트, 기록, 발표 |
| 강금강 | 데이터 확보, 전처리 |
| 송중현 | 서비스 기능, 화면, 서버 API |
| 이후윤 | RAG, NPU 추론 연동, 형상관리 |

팀이 아직 정하지 않은 것은 [CLAUDE.md의 목록](CLAUDE.md#아직-정하지-않은-것)에 모아 두었습니다.

## 저장소 구조

```
├── app/                 서비스 (송중현)
│   ├── main.py          서버와 API 주소
│   ├── service.py       AI 함수를 부르고 결과를 확인해 화면용으로 정리
│   ├── ai.py            서버가 부르는 AI 함수를 모아 둔 곳
│   ├── chat.py          질문창의 흐름 (LangGraph). 이어지는 질문 이해하기
│   ├── fake_ai.py       예시 응답
│   ├── schemas.py       화면과 주고받는 형식
│   ├── checks.py        인용문과 단정하는 말 확인
│   ├── errors.py        한국어 오류 안내
│   ├── samples/         가상 문서와 예시 결과
│   └── static/          화면 (HTML, CSS, JavaScript)
├── rag/                 RAG와 모델 연동 (이후윤)
│   ├── llm.py           모델 호출과 연결 확인
│   ├── split.py         법령 원문을 항 단위로 나누기
│   ├── scope.py         조항마다 적용되는 회사 규모
│   ├── index.py         임베딩과 벡터 DB 저장
│   ├── search.py        법령 검색과 재정렬
│   ├── schema.py        비교 결과의 형식, 항목과 상태 이름
│   ├── extract.py       공고와 계약서에서 조건 뽑기
│   ├── numbers.py       금액, 기간, 시각을 코드로 비교
│   ├── judge.py         문장의 뜻 비교, 설명과 물어볼 말
│   ├── compare.py       공고와 계약서 비교
│   ├── resume.py        공고와 자기소개서 비교 (화면에는 아직 연결 전)
│   ├── ask.py           질문에 답하기 (강금강)
│   ├── calculate.py     퇴직금과 수당 계산 (강금강)
│   ├── measure.py       검색 성능 재기
│   ├── measure_time.py  응답 시간 재기
│   └── questions.csv    검색 측정용 질문과 정답 조문
├── data/                법령 원문과 자료 목록 (강금강)
├── docs/                시행착오 기록, 법령 자료 수정안, 법령 찾기 안내
├── tests/               자동 테스트 (정도욱)
├── tasks/               기능별 PRD와 작업 목록 (각자 만듦)
├── .agent/              3-file system 규칙 파일 (함께 씀)
├── .github/workflows/   PR마다 도는 자동 테스트
├── CLAUDE.md            팀원 모두의 Claude가 읽는 공통 규칙
├── .env.example         필요한 환경 변수 이름
├── pyproject.toml       사용하는 패키지 목록
└── uv.lock              설치할 패키지의 정확한 버전
```

`data/`에는 자료 목록과 법령 원문만 있습니다. 안내서, 가상 문서, 채용공고와 벡터 DB는 팀 안에서만 나눕니다([data/README.md](data/README.md)).

## 팀원 시작 방법

1. 위의 [서비스 켜 보기](#서비스-켜-보기)대로 설치합니다. 기본 브랜치가 `develop`이라 내려받으면 바로 `develop`입니다.

2. 저장소 루트에 `CLAUDE.local.md`를 만들고 본인 이름과 컴퓨터를 적습니다. 이 파일은 Git에 올라가지 않습니다.

   ```
   나는 [이름]이다. 컴퓨터는 [Mac 또는 Windows]다.
   ```

3. 저장소 루트에서 Claude Code를 켭니다. `CLAUDE.md`와 `CLAUDE.local.md`는 자동으로 읽힙니다.

## 패키지 관리: uv

모두 같은 버전의 패키지를 쓰도록 [uv](https://docs.astral.sh/uv/getting-started/installation/)로 관리합니다. `pip install`과 `requirements.txt`는 쓰지 않습니다. 아래 명령은 저장소의 맨 위 폴더에서 실행합니다.

| 할 일 | 명령 | 언제 |
|---|---|---|
| 패키지 설치 | `uv sync` | 저장소를 처음 받았을 때, `develop`을 새로 받을 때마다 |
| 패키지 추가 | `uv add 패키지이름` | 새 패키지가 필요할 때 |
| 테스트 | `uv run pytest` | 커밋하기 전. API 키와 벡터 DB 없이 돌아감. PR을 보내면 GitHub에서도 자동으로 돌아감 |
| 서버 실행 | `uv run uvicorn app.main:app --reload` | 개발할 때. 코드를 고치면 서버가 저절로 다시 켜짐 |

- 패키지를 추가하면 `pyproject.toml`과 `uv.lock`을 **함께** 커밋합니다.
- Python 3.12가 없으면 `uv sync`가 함께 받습니다.
- Mac에서 테스트를 한 번에 돌리면 Chroma가 스레드를 계속 늘려 멈출 때가 있습니다. 그때는 `tests/test_ask.py`와 나머지를 나눠 돌립니다.
- Intel Mac에서는 Chroma가 쓰는 패키지의 설치 파일이 없습니다.
- `.venv/`는 각자 컴퓨터에 만들어지는 폴더라 커밋하지 않습니다.

## 개발 방법: 3-file system

규칙 파일은 함께 쓰고, PRD와 작업 목록은 **각자 맡은 기능별로** 만듭니다.

| 단계 | Claude에게 입력할 말 | 결과 |
|---|---|---|
| 1. 요구사항 | `@.agent/create-prd.md 를 사용해서 PRD를 만들어 줘. 만들 기능: [기능 설명]` | `tasks/prd-[기능명].md` |
| 2. 작업 나누기 | `@tasks/prd-[기능명].md 를 @.agent/generate-tasks.md 에 따라 나눠 줘.` | `tasks/tasks-prd-[기능명].md` |
| 3. 구현 | `@tasks/tasks-prd-[기능명].md 를 @.agent/process-task-list.md 에 따라 시작해 줘.` | 코드, 테스트, 커밋 |

각 단계의 결과를 직접 읽고 승인한 뒤 다음으로 넘어갑니다.

**함께 일하는 규칙**

- `main`과 `develop`에 바로 올리지 않고, `Feat/[기능이름]` 브랜치에서 작업한 뒤 `develop`으로 PR을 보냅니다. 자세한 순서는 아래 "브랜치 사용 방법"에 있습니다.
- PRD를 승인하기 전에, 결과를 주고받는 팀원에게 "다른 담당과 주고받는 것" 부분을 보여 줍니다.
- 함께 쓰는 `CLAUDE.md`와 `.agent/`를 바꿀 때는 먼저 팀에 알립니다.

## 브랜치 사용 방법

| 브랜치 | 용도 |
|---|---|
| `main` | 배포용. 형상관리 담당(이후윤)만 `develop`을 합치고 `v0.1.1` 같은 태그를 붙입니다 |
| `develop` | 팀원의 기능을 모으는 곳. 기본 브랜치 |
| `Feat/[기능이름]` | 각자 기능을 개발하는 곳. 예: `Feat/rag-search` |

`main`과 `develop`은 GitHub 규칙으로 보호되어 바로 push하면 거절됩니다. 모든 변경은 PR로 합칩니다.

1. 최신 `develop`에서 브랜치를 만듭니다.

   ```bash
   git switch develop
   git pull
   git switch -c Feat/기능이름
   ```

2. 개발한 파일을 커밋하고 push합니다.

   ```bash
   git push -u origin Feat/기능이름
   ```

3. GitHub에서 `develop`으로 PR을 보냅니다. 리뷰를 권장하지만 필수는 아니며, 급하면 바로 합칠 수 있습니다.
4. PR을 보낸 사람이 merge하고 GitHub의 브랜치를 지웁니다.
5. 내 컴퓨터의 브랜치도 지우고 `develop`을 다시 받습니다.

   ```bash
   git switch develop
   git pull
   git branch -d Feat/기능이름
   ```

충돌을 줄이려면 파일별로 담당을 나누고, 작은 단위로 자주 합치고, 고칠 범위를 미리 알립니다.

## 완료 기준

- 가상 공고와 계약서에 넣어 둔 문제의 80% 이상을 찾습니다.
- 법령 설명에는 모두 출처를 표시합니다.
- 근거가 없는 질문에는 추측하지 않고 근거를 찾지 못했다고 답합니다.

## 출처

`.agent/`의 규칙 파일은 Ryan Carson의 [ai-dev-tasks](https://github.com/snarktank/ai-dev-tasks)(Apache-2.0)를 한국어로 옮기고 이 프로젝트에 맞게 고친 것입니다. 라이선스 전문은 [.agent/LICENSE](.agent/LICENSE)에 있습니다.
