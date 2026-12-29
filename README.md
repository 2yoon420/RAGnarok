# RAGnarok: 채용공고 비교 도우미

> 서비스 이름은 아직 정하지 않았습니다. 후보: 딜체크, 서명전야, 미미르

채용공고 하나를 기준으로, **지원 전에는 내 경험과**, **서명 전에는 근로계약서와** 비교해 주는 웹 서비스입니다. 부족한 요건과 달라지거나 빠진 근로조건을 찾고, 관련 법령의 원문과 출처를 함께 보여 줍니다.

가천대학교 계절학기 Furiosa NPU 기반 RAG 프로젝트로 만들고 있습니다. (최종 발표 2026-12-31)

## 왜 만드나

채용공고와 실제 근로조건은 다를 수 있습니다. [직장갑질119 설문](https://biz.sbs.co.kr/amp/article/20000252362)(직장인 1,000명, 2025년 6월)에서 약 35%가 공고나 입사 제안의 조건이 실제와 같지 않았다고 답했습니다.

적용되는 법은 회사 규모에 따라 다르고, 계약서에서 빠진 내용은 눈에 잘 띄지 않습니다. 그래서 서명하기 전에 확인할 조건을 근거와 함께 보여 주려고 합니다.

## 주요 기능

| | 지원 전 | 서명 전 (핵심) |
|---|---|---|
| 비교 | 공고와 내 경험 | 공고와 근로계약서 |
| 알려 주는 것 | 갖춘 요건과 보완할 요건 | 불리한 조건, 빠진 조건, 더 좋은 조건, 같은 조건 |
| 근거 | 공고와 자기소개서 문장 | 공고와 계약서 문장, 관련 법령 원문 |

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
```

내 경험 비교는 법령을 검색하지 않고 공고와 자기소개서만 비교합니다.

## 기술

| 구분 | 사용하는 것 |
|---|---|
| 화면 | HTML, CSS, JavaScript |
| 서버 | Python 3.12, FastAPI |
| 패키지 관리 | uv (`pyproject.toml`, `uv.lock`) |
| 검색 | Chroma, LangChain, Advanced RAG |
| 모델 | 조건 추출 `Qwen3-30B-A3B-FP8`, 임베딩 `Qwen3-Embedding-8B`, 재정렬 `Qwen3-Reranker-8B`, 비교와 설명 `gpt-oss-120b`(협의 중) |
| 모델 실행 | Furiosa RNGD(NPU)에서 실행되는 모델을 공용 API로 호출 |
| 테스트 | pytest |

## 팀

| 이름 | 담당 |
|---|---|
| 정도욱(팀장) | 테스트, 기록, 발표 |
| 강금강 | 데이터 확보, 전처리 |
| 송중현 | 서비스 기능, 화면, 서버 API |
| 이후윤 | RAG, NPU 추론 연동 |

팀이 아직 정하지 않은 것은 [CLAUDE.md의 목록](CLAUDE.md#아직-정하지-않은-것)에 모아 두었습니다.

## 저장소 구조

```
├── app/               서비스 (송중현)
│   ├── main.py        서버와 API
│   ├── service.py     비교 결과를 화면용으로 정리
│   ├── rules.py       LLM 없이 하는 간이 비교
│   └── static/        화면 (HTML, CSS, JavaScript)
├── rag/               RAG와 모델 연동 (이후윤)
│   ├── extract.py     공고와 계약서에서 조건 뽑기
│   ├── index.py       임베딩과 벡터 DB 저장
│   ├── search.py      법령 검색과 재정렬
│   ├── compare.py     조건 비교 (담당 협의 중)
│   └── llm.py         모델 호출과 설명
├── data/              법령 자료와 가상 문서 (강금강)
├── tests/             테스트 (정도욱)
├── tasks/             기능별 PRD와 작업 목록 (각자 만듦)
├── .agent/            3-file system 규칙 파일 3개 (함께 씀)
├── CLAUDE.md          팀원 모두의 Claude가 읽는 공통 규칙
├── .env.example       필요한 환경 변수 이름
├── pyproject.toml     사용하는 패키지 목록
└── uv.lock            설치할 패키지의 정확한 버전
```

앞으로 맞춰 갈 대략적인 구조입니다. `app/`은 아직 없고, 개발하면서 추가합니다. `data/`에는 자료 목록과 법령 원문만 있고, 안내서, 가상 문서, 채용공고는 팀 안에서만 나눕니다([data/README.md](data/README.md)). 파일 이름은 바뀔 수 있습니다.

## 팀원 시작 방법

1. 저장소를 내려받고 그 폴더로 들어갑니다.

   ```bash
   git clone https://github.com/2yoon420/RAGnarok.git
   cd RAGnarok
   git switch develop
   ```

2. [uv](https://docs.astral.sh/uv/getting-started/installation/)를 설치한 뒤, 저장소 루트에서 패키지를 설치합니다.

   ```bash
   uv sync
   ```

3. 저장소 루트에 `CLAUDE.local.md`를 만들고 본인 이름과 컴퓨터를 적습니다. 이 파일은 Git에 올라가지 않습니다.

   ```
   나는 [이름]이다. 컴퓨터는 [Mac 또는 Windows]다.
   ```

4. 저장소 루트에서 Claude Code를 켭니다. `CLAUDE.md`와 `CLAUDE.local.md`는 자동으로 읽힙니다.

5. `.env.example`을 복사해 `.env`를 만들고, 공용 API의 주소와 키를 네 곳에 똑같이 넣습니다. 주소는 `/v1`까지 적습니다.

   ```bash
   cp .env.example .env
   ```

API 키는 `.env`에만 넣고, GitHub나 채팅에 올리지 않습니다.

## 패키지 관리: uv

모두 같은 버전의 패키지를 쓰도록 [uv](https://docs.astral.sh/uv/getting-started/installation/)로 관리합니다. `pip install`과 `requirements.txt`는 쓰지 않습니다. 아래 명령은 저장소의 맨 위 폴더에서 실행합니다.

| 할 일 | 명령 | 언제 |
|---|---|---|
| 패키지 설치 | `uv sync` | 저장소를 처음 받았을 때, `develop`을 새로 받을 때마다 |
| 패키지 추가 | `uv add 패키지이름` | 새 패키지가 필요할 때 |
| 테스트 | `uv run pytest` | 커밋하기 전. API 키 없이 돌아감 |
| 서버 실행 | `uv run uvicorn app.main:app --reload` | `app/main.py`가 추가된 뒤 |

- 패키지를 추가하면 `pyproject.toml`과 `uv.lock`을 **함께** 커밋합니다.
- Python 3.12가 없으면 `uv sync`가 함께 받습니다.
- Mac은 Apple Silicon(M1 이후)과 macOS 14 이상이 필요합니다. Intel Mac에서는 Chroma가 쓰는 패키지의 설치 파일이 없습니다.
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
