"""질문에 답하기: 계산은 코드로, 나머지는 법령 찾기 → 답 쓰기 → 문장마다 근거 확인.

app/ai.py가 부르는 answer_question이 있다. 답과 함께 돌려주는 출처는 저장된 법령이거나,
공고와 계약서에 그대로 있는 줄이다. 회사 규모에 적용되지 않는 법령은 출처로 쓰지 않는다.
"""

import re
from dataclasses import dataclass

from pydantic import BaseModel

from rag import llm
from rag.calculate import calculate
from rag.extract import DOCUMENT_RULE, as_document, mark_empty
from rag.index import open_store
from rag.judge import find_wording_problem
from rag.schema import Source, employees_for
from rag.scope import (
    EQUALITY,
    FIXED_TERM,
    HIRING,
    HOLIDAY_LAW,
    HOLIDAY_RULE,
    LABOR,
    MINIMUM_WAGE,
    MINIMUM_WAGE_DECREE,
    RETIREMENT,
    find_scope,
    scope_label,
)
from rag.search import MINIMUM_WAGE_COUNTED, MINIMUM_WAGE_RATE, find_laws

UNKNOWN_SIZE_WARNING = (
    "회사 규모를 몰라 모든 회사에 적용되는 법으로만 답했어요. 규모를 고르면 더 자세히 답할 수 있어요."
)
NO_VERDICT = "법에 맞는지는 이 서비스가 판단하지 않아요. 고용노동부 상담전화 1350에서 확인할 수 있어요."
SEE_SOURCES = "질문과 관련된 조항을 찾았어요. 아래 출처의 원문을 직접 확인해 주세요."
SEE_MORE = "질문과 관련된 조항도 아래 출처에 넣었어요. 원문을 함께 확인해 주세요."
SEE_PENALTY = "벌칙의 내용과 예외는 아래 출처의 조문 원문에서 확인해 주세요."
RATE_BASIS = (
    "수습 급여의 비율(%)은 보통 월급이 기준이고 법의 비율은 최저임금이 기준이라, 두 숫자를 바로 견줄 수 없어요."
)
NO_PENALTY = "벌칙은 이 서비스가 설명하지 않아요. 고용노동부 상담전화 1350에서 확인할 수 있어요."
RETRY = "\n\n앞의 답은 판단이나 결론만 있어 쓸 수 없었다. 자료에 적힌 내용만 그대로 옮겨 다시 쓴다."
# 모델이 답할 조항이 있는데도 가끔 빈 답을 낸다. 답이 없는 질문에 억지로 답하지 않게 비워도 된다고 함께 알린다.
RETRY_EMPTY = "\n\n법령을 하나씩 다시 살핀다. 질문한 내용을 바로 정한 조항이 있으면 그 내용을 sentences에 쓴다. 없으면 sentences를 비운다."
SMALL = "4명 이하"
LARGEST = "30명 이상"  # 규모 때문에 빠진 조항이 있는지 찾을 때 쓴다
TOP_K = 5
MAX_NOT_APPLIED = 2
LONG_LINE = 150
# 제6조제4항만 보고 식대가 빠진다고 답하기 쉽다. 두 조항을 함께 읽어야 맞으므로 답을 정해 둔다.
_MEAL_IN_MINIMUM = re.compile(
    r"(식대|식비|밥값|교통비).*최저(임금|시급).*(포함|들어|산입|계산)|최저(임금|시급).*(식대|식비|밥값|교통비).*(포함|들어|산입|계산)"
)
MEAL_ANSWER = """매달 돈으로 주는 식대와 교통비는 2024년부터 모두 최저임금 계산에 들어가요.
식사처럼 돈이 아닌 것으로 주는 것은 들어가지 않아요."""

# 짧게 일하는지 묻는 말. 짧게 일하면 보험이 적용되는 기준이 다르다.
_SHORT_HOURS = r"(짧|시간|아르바이트|알바|파트 ?타임|주말|단기)"
# 보험 하나에 드는지 묻는 말. "건강보험은 꼭 들어야 하나요?"는 맞는 조항이 1위여도 재정렬 점수가 기준보다 낮아 버려진다.
# 급여나 보험료 금액을 묻는 말에는 가입 조항이 답이 되지 않는다.
_JOINS = r"^(?!.*(적[혀힌]|급여|휴[가직]|다[쳐쳤친]|얼마|몇)).*{}.*(들|드나|드는|가입|꼭|의무|필수|내야|내나|안 ?내|빼|빠지|제외|해 ?[주줘준])"

# 노동절은 회사 규모와 관계없이 유급휴일이다. 5명 이상에만 적용되는 공휴일 조항과 따로 정해져 있다.
LABOR_DAY_LAW = "노동절 제정에 관한 법률"
_LABOR_DAY = re.compile(r"노동절|근로자의 ?날|메이 ?데이|5 ?월 ?1 ?일")
_HOLIDAY_LAWS = (f"{LABOR} 제55조제2항", f"{LABOR} 시행령 제30조제2항", f"{HOLIDAY_RULE} 제2조")
# 검색만으로는 잘 나오지 않거나 일부만 나오면 틀리기 쉬운 조항. 답은 적지 않고 볼 조항만 적는다.
ALWAYS_READ: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        r"해고|(잘|짤)(리|릴|려|렸|린)",
        (f"{LABOR} 제23조제1항", f"{LABOR} 제26조", f"{LABOR} 제27조제1항", f"{LABOR} 제27조제2항"),
    ),
    (
        r"수습.*(최저|월급|임금|급여|시급|%|퍼센트|감액|깎)|(최저|월급|임금|급여|시급|감액|깎).*수습",
        (f"{MINIMUM_WAGE} 제5조제2항", f"{MINIMUM_WAGE_DECREE} 제3조"),
    ),
    (
        r"(공고|광고).*(계약|달라|다르|다른|바뀌|바꾸)|계약.*(공고|광고)",
        (f"{HIRING} 제4조제3항",),
    ),
    (  # 집이나 휴대폰 계약의 갱신은 근로계약과 관계없다
        r"^(?!.*(전세|월세|임대|임차|집주인|보증금|부동산|휴대폰|핸드폰|통신사)).*((계약직|기간제).*(\d ?년|정규직|최대|계속|몇 ?년)|재계약|정규직.*(전환|바꿔|바뀌)|계약.*(갱신|만료|연장)|갱신.*계약|계약(이|은|도)? ?(기간이? ?)?(끝나|끝났|종료))",
        (f"{FIXED_TERM} 제4조제1항", f"{FIXED_TERM} 제4조제2항"),
    ),
    (
        r"(야근|잔업|(연장|야간|휴일|초과) ?근[로무]).*(수당|돈|임금|받|배)|(연장|야간|휴일|초과|가산) ?(수당|임금)",
        tuple(f"{LABOR} 제56조제{n}항" for n in (1, 2, 3)),
    ),
    (r"주휴", (f"{LABOR} 제55조제1항", f"{LABOR} 시행령 제30조제1항", f"{LABOR} 제18조제3항")),
    (
        r"52 ?시간|(주|하루|일주일|1일).{0,8}시간.*(넘|초과|최대|까지|이상 ?일)|(연장 ?근로|야근|잔업).*(몇 ?시간|한도|최대|얼마나 할)",
        (f"{LABOR} 제50조제1항", f"{LABOR} 제50조제2항", f"{LABOR} 제53조제1항"),
    ),
    (  # 18세 미만은 한도가 다르다
        r"^(?!.*(고등학생|중학생|청소년|미성년|18세)).*(일주일|한 ?주|1 ?주|하루).{0,8}(몇|최대).{0,6}시간",
        (f"{LABOR} 제50조제1항", f"{LABOR} 제50조제2항", f"{LABOR} 제53조제1항"),
    ),
    (r"계약서.*(받아야|안 ?[주줘써쓰]|못 ?받|교부|작성|써야|쓰지)", (f"{LABOR} 제17조제1항", f"{LABOR} 제17조제2항")),
    (_LABOR_DAY.pattern, (LABOR_DAY_LAW, *_HOLIDAY_LAWS)),
    (r"공휴일|빨간 ?날|(명절|설날|추석)(?! ?(상여|보너스|선물|떡값))", (f"{LABOR} 제55조제2항",)),
    (
        r"(4|사)대 ?보험",
        ("국민연금법 제8조제1항", "국민건강보험법 제6조제2항", "고용보험법 제8조제1항", "산업재해보상보험법 제6조"),
    ),
    (_JOINS.format("국민 ?연금"), ("국민연금법 제8조제1항",)),
    (_JOINS.format("건강 ?보험"), ("국민건강보험법 제6조제2항",)),
    (_JOINS.format("고용 ?보험"), ("고용보험법 제8조제1항",)),
    (_JOINS.format("산재 ?보험"), ("산업재해보상보험법 제6조",)),
    (r"퇴직금", tuple(f"{RETIREMENT} 제{n}조제1항" for n in (4, 8, 9))),
    (r"연차", (f"{LABOR} 제60조제1항", f"{LABOR} 제60조제2항")),
    (r"^(?!.*(노조|노동조합|근로자 ?대표)).*투표", (f"{LABOR} 제10조",)),
    (
        r"연차.*(안 ?쓴|못 ?쓴|안 ?쓰|못 ?쓰(?!게)|남은|남았|남으|미사용|없어|사라|소멸|돈|수당|보상)|(안 ?쓴|못 ?쓴|남은|미사용).*연차",
        (f"{LABOR} 제60조제7항", f"{LABOR} 제61조제1항", f"{LABOR} 제61조제2항"),
    ),
    (r"취업 ?규칙.*(불리|나빠|바꾸|바꿔|바꾼|바뀌|변경|동의)", (f"{LABOR} 제94조제1항",)),
    (
        r"(아르바이트|알바|단시간|파트 ?타임|시간제).*(더 ?일|초과|연장|추가|야근|잔업|수당)",
        (f"{FIXED_TERM} 제6조제1항", f"{FIXED_TERM} 제6조제3항"),
    ),
    (r"경비|감시|단속적|관리자|관리직|관리 ?감독", (f"{LABOR} 제63조", f"{LABOR} 시행령 제34조")),
    (
        r"(망하|망해|망했|파산|도산|부도|폐업|문을 ?닫).*(월급|임금|급여|퇴직금|돈)|(월급|임금|급여).*(망하|망해|망했|파산|도산|부도|폐업|문을 ?닫)",
        (f"{LABOR} 제38조제1항", f"{LABOR} 제38조제2항"),
    ),
    (
        r"^(?!.*퇴직금).*(월급|임금|급여|주급|시급|알바비).*(안 ?[주줘준]|못 ?받|미지급|체불|밀[리려렸린릴]|떼[이먹]|주지 ?않)",
        (f"{LABOR} 제43조제1항", f"{LABOR} 제43조제2항", f"{LABOR} 제107조제1항"),
    ),
    (r"(월급|임금|급여|주급|시급|알바비).*(밀[리려렸린릴]|체불)", (f"{LABOR} 제37조제1항", f"{LABOR} 제43조의8제1항")),
    (
        r"(임산부|임신|산모|산후|출산 ?후|출산한).*(야근|야간|밤|휴일|주말|연장|시간 ?외|잔업)|(야근|야간|밤|휴일|주말|연장|시간 ?외|잔업).*(임산부|임신|산모|산후|출산 ?후|출산한)",
        (f"{LABOR} 제70조제2항", f"{LABOR} 제71조", f"{LABOR} 제74조제5항"),
    ),
    (
        r"육아 ?휴직.*(얼마|며칠|몇|언제까지|기간|나누|나눠|쓸 수|쓰나|신청)",
        (f"{EQUALITY} 제19조제1항", f"{EQUALITY} 제19조제2항", f"{EQUALITY} 제19조의4제1항"),
    ),
    (
        r"(계약직|기간제|아르바이트|알바|단시간|파트 ?타임).*(상여|보너스|성과급|차별|복지|정규직과|정직원과|다르게 ?대우)",
        (f"{FIXED_TERM} 제2조", f"{FIXED_TERM} 제8조제1항", f"{FIXED_TERM} 제8조제2항", f"{FIXED_TERM} 제9조제1항"),
    ),
    (r"^(?!.*(공고|(법|최저) ?기준)).*(계약(?!직).*(실제|막상)|실제.*계약(?!직))", (f"{LABOR} 제19조제1항",)),
    (
        r"(법|최저 ?기준).{0,12}(나쁜|나쁘|낮은|낮게|못 ?미치|미달|안 ?맞|불리).*(서명|사인|계약|동의)|(서명|사인|계약|동의).*(법|최저 ?기준).{0,12}(나쁜|나쁘|낮은|낮게|못 ?미치|미달|안 ?맞|불리)",
        (f"{LABOR} 제15조제1항", f"{LABOR} 제15조제2항"),
    ),
    (
        r"(부서|지역|지점|근무지|지사|지방).*(보내|보낸|옮기|옮겨|옮긴|바꾸|바꿔|바꾼|바뀌|가라|발령|이동)|전근|전직(?! ?(장|회사|원))|전보(?!다)|인사 ?(발령|이동)",
        (f"{LABOR} 제23조제1항",),
    ),
    (
        r"(월급|임금|급여|주급|시급|알바비).*(부모|엄마|아빠|어머니|아버지|보호자|친권자)|(부모|엄마|아빠|어머니|아버지|보호자|친권자).*(월급|임금|급여|주급|시급|알바비)",
        (f"{LABOR} 제43조제1항", f"{LABOR} 제68조"),
    ),
    (r"^(?!.*휴[가직]).*(결혼|혼인|임신|출산).*(그만|퇴사|퇴직|사직|나가라|해고)", (f"{EQUALITY} 제11조제2항",)),
    (  # 며칠인지와 유급인지가 다른 항에 있다
        r"^(?!.*(해고|배우자|남편|아내|와이프|신랑|아빠)).*(출산|산전|산후).{0,6}휴가",
        (f"{LABOR} 제74조제1항", f"{LABOR} 제74조제4항"),
    ),
    (
        r"^(?!.*([유사]산|해고))(?=.*(배우자|남편|아내|와이프|신랑|아빠))(?=.*(출산|아[이기]를? ?낳))(?=.*(휴가|쉬|쉴|며칠))",
        tuple(f"{EQUALITY} 제18조의2제{n}항" for n in (1, 3, 4)),
    ),
    (r"휴게 ?시간|쉬는 ?시간", (f"{LABOR} 제54조제1항",)),
    # 짧게 일하면 빠지는 기준은 법이 아니라 시행령에 있다
    (rf"^(?!.*적[혀힌])(?=.*(국민 ?연금|(4|사)대 ?보험)).*{_SHORT_HOURS}", ("국민연금법 제8조제1항", "국민연금법 시행령 제2조")),
    (rf"^(?!.*적[혀힌])(?=.*(건강 ?보험|(4|사)대 ?보험)).*{_SHORT_HOURS}", ("국민건강보험법 제6조제2항", "국민건강보험법 시행령 제9조")),
    (  # 짧게 일해도 적용되는 예외가 시행령의 다른 항에 있다
        rf"^(?!.*적[혀힌])(?=.*(고용 ?보험|(4|사)대 ?보험)).*{_SHORT_HOURS}",
        ("고용보험법 제10조제1항", "고용보험법 시행령 제3조제1항", "고용보험법 시행령 제3조제2항"),
    ),
    (  # 무엇을 어겼는지 말하지 않고 벌칙만 물었을 때
        r"^((그럼|그러면|이러면|이런 경우|이 경우)[ ,]*)?(회사|사장님?|사업주|사용자)?(도|가|는|은|이)? ?(법적으로 )?(처벌|벌금|징역|과태료|벌칙)[^.?!]*[.?!]?$",
        tuple(f"{LABOR} 제{n}" for n in ("107조제1항", "109조제1항", "110조", "114조", "116조제2항")),
    ),
)
# 회사 규모에 따라 적용되지 않는다고 말할 때 근거로 보여 줄 적용 범위 조항
# 왼쪽 조항을 볼 때는 오른쪽 조항을 모델에 주지 않는다. 상황이 다른 조항인데 모델이 섞어서 말한다.
LEAVE_OUT = {
    f"{MINIMUM_WAGE_DECREE} 제3조": (f"{MINIMUM_WAGE} 제6조",),  # 수습의 최저임금 ↔ 일반 최저임금
    # 공고와 계약서의 차이 ↔ 계약서와 법·실제 근로조건·취업규칙의 차이
    f"{HIRING} 제4조제3항": tuple(f"{LABOR} 제{n}조" for n in (15, 19, 97)),
    f"{LABOR} 제19조제1항": tuple(f"{LABOR} 제{n}조" for n in (15, 97)),  # 계약서와 실제 ↔ 계약서와 법·취업규칙
    f"{LABOR} 제15조제1항": (f"{LABOR} 제97조",),  # 계약서와 법 ↔ 계약서와 취업규칙
    f"{LABOR} 제70조제2항": (f"{LABOR} 제70조제1항",),  # 임산부의 야간근로 ↔ 18세 이상 여성의 야간근로
    f"{EQUALITY} 제18조의2제1항": (f"{EQUALITY} 제18조의4",),  # 배우자의 출산 ↔ 배우자의 유산ㆍ사산
}
# 근로기준법 제8장(재해보상)은 일하다 다치거나 병든 경우만 정한다. 이런 말이 없는 질문에 주면
# 모델이 휴업보상(제79조, 60%)을 회사 사정으로 쉴 때의 휴업수당(제46조, 70%)과 섞는다.
INJURY_LAWS = tuple(f"{LABOR} 제{n}조" for n in range(78, 93))
_INJURY = re.compile(
    r"다[치쳐쳤친칠]|부상|상해|질병|질환|아[프파팠픈]|병[원들가]|직업병|산재|산업 ?재해|재해|업무상|사고|요양|장[해애]"
    r"|사망|죽|유족|장례|치료|입원|수술|골절|화상|몸|건강|과로"
)
# 해고된 사람의 우선 재고용과 구제명령. 계약이 끝나 갱신되지 않은 일에 주면 모델이 해고와 섞는다.
DISMISSAL_LAWS = (f"{LABOR} 제25조", f"{LABOR} 제30조")
_RENEWAL = re.compile(r"갱신|재계약|만료|계약.*(끝나|끝났|종료)")
_DISMISSAL = re.compile(r"해고|(잘|짤)(리|릴|려|렸|린)|부당|구제|노동위|복직|중간에|도중|쫓겨|내보")
# 임산부는 두 경우를 함께 이르는 말이고 경우마다 조건이 다르다. 질문 뒤에 붙여 모델에만 준다.
_EXPECTING = re.compile(r"임신|산후|출산|18세|청소년|고등학생|미성년")
SPLIT_EXPECTING = "임산부는 임신 중인 근로자와 산후 1년이 지나지 않은 근로자를 함께 이르는 말이다. text에 '임산부'라고 쓰지 말고 '임신 중이면 ~', '산후 1년이 지나지 않았으면 ~'으로 나누어 따로 답한다."
# 4대보험에 드는 기준을 묻는 말. 공고나 계약서에 적힌 내용을 물으면 문서대로 답하므로 뺀다.
_NOT_ABOUT_DOCUMENT = r"^(?!.*(공고|계약서|적혀|적힌|쓰여|써 ?있)).*"
_FOUR_INSURANCES = re.compile(_NOT_ABOUT_DOCUMENT + r"(4|사)대 ?보험")
_LIMITED_INSURANCE = re.compile(_NOT_ABOUT_DOCUMENT + r"(국민 ?연금|건강 ?보험|고용 ?보험|(4|사)대 ?보험)")
INSURANCES = {
    "국민연금": r"국민 ?연금",
    "건강보험": r"건강 ?보험",
    "고용보험": r"고용 ?보험",
    "산재보험": r"산재|산업재해보상보험",
}
EACH_INSURANCE = "4대보험은 국민연금, 건강보험, 고용보험, 산재보험이다. 네 문장에 하나씩 나누어 보험 이름을 적는다. 누가 가입하거나 적용되는지 먼저 쓰고, 제외되는 조건은 그 뒤에 이어 쓴다. 제외되는 조건이 없다거나 적혀 있지 않다는 말은 붙이지 않는다. 시간 기준은 자료에 적힌 숫자로 쓴다. 기준과 예외는 보험마다 다르므로 서로 옮겨 쓰지 않는다."
# 짧은 근로시간, 공무원, 농업의 예외. 4대보험을 두루 물었을 때 주면 이 예외만 쓰다가 고용보험의 문장이 통째로 빠진다.
INSURANCE_EXCEPTIONS = ("고용보험법 제10조", "고용보험법 시행령 제3조")
# 일하는 시간을 말하지 않은 질문에 더한다. 넣지 않으면 드문 직업의 예외만 늘어놓는다.
COMMON_CASE = "공무원이나 농업처럼 특별한 직업의 예외와, 일하는 시간이 짧은 사람의 기준은 묻지 않았으므로 쓰지 않는다."
# 짧게 일하는 사람이 물었을 때만 더한다. 모델은 "제외돼요"에서 문장을 끝내고 예외를 자주 빠뜨린다.
# 보험 하나만 물었을 때 더한다. 넣지 않으면 드문 직업의 예외를 늘어놓고, COMMON_CASE를 주면 "의무예요"라고만 답한다.
ONE_INSURANCE = "누가 가입 대상인지 자료에 적힌 조건과 함께 먼저 쓴다. 자료에 고용 기간이나 나이에 따라 제외되거나 가입하지 않을 수 있는 사람이 있으면 다음 문장에 이어 쓴다. 공무원, 군인, 농업처럼 특별한 직업의 예외는 묻지 않았으므로 쓰지 않는다."
ONE_INSURANCE_IN_DOCUMENT = "공고나 계약서에 보험에 관한 줄이 있으면, 마지막에 '계약서에는 ~라고 적혀 있어요'처럼 그 줄의 내용을 한 문장으로 옮긴다. 그 보험이 적혀 있지 않다는 말은 쓰지 않는다."
_ONE_INSURANCE = re.compile("|".join(_NOT_ABOUT_DOCUMENT[:-2] + _JOINS.format(name)[1:] for name in ("국민 ?연금", "건강 ?보험", "고용 ?보험", "산재 ?보험")))
# "제외돼요"로 끝나고 누가 가입하는지는 말하지 않은 문장
_ONLY_LEFT_OUT = re.compile(r"^(?!.*(모든|가입자가 ?(되(?!지)|돼|됩)|가입해야)).*(제외|않|없|면제)\S*( 수 있\S*)?$")
# 짧게 일해도 고용보험이 적용되는 예외. 시간을 묻지 않았을 때 주면 3개월이 지나야 드는 것처럼 답한다.
SHORT_HOURS_LAW = "고용보험법 시행령 제3조제2항"
_SPECIAL_JOB = re.compile(r"공무원|군인|교사|교직원|우체국|농|어업|어부|임업|가사|외국인")
SHORT_HOURS_EXCEPTION = "일하는 시간에 따라 다르다. 국민연금, 건강보험, 고용보험의 문장에는 1개월에 60시간 이상 일하면 원칙적으로 가입하고 그보다 짧으면 제외된다는 기준을 함께 쓴다. 국민연금과 고용보험은 '하지만'으로 이어 예외도 같은 문장에 쓴다. 국민연금의 예외는 3개월 이상 일하면서 회사의 동의를 받아 가입을 희망하는 때이고, 고용보험의 예외는 3개월 이상 계속 일하는 때다. 건강보험은 기준만 쓴다. 한 달에 몇 시간인지 계산하거나 '60시간 미만이므로'처럼 결론짓지 않고 '60시간 미만이면'처럼 기준으로 쓴다. 묻지 않은 보험은 쓰지 않는다."
INSURANCE_IN_DOCUMENT = "공고나 계약서에 보험에 관한 줄이 있으면, 네 문장 뒤에 '계약서에는 ~라고 적혀 있어요'처럼 그 내용을 한 문장 더 쓴다."
RETRY_INSURANCE = "\n\n앞의 답에서 {}에 관한 문장은 쓸 수 없었다. 이 보험만 자료에 적힌 내용으로 한 문장씩 다시 쓴다."
# 탄력적 근로시간제의 정산만 정한 조항. 다른 질문에 주면 모델이 모든 초과근로의 기준으로 잘못 쓴다.
AVERAGED_HOURS_LAW = f"{LABOR} 제51조의3"
_AVERAGED_HOURS = re.compile(r"탄력|단위 ?기간|유연 ?근[로무]")
# 모델이 자주 빠뜨리거나 섞는 조건. 조문 뒤에 붙여 모델에만 주고, 화면의 출처와 근거 확인에는 쓰지 않는다.
READ_WITH_CARE = {
    f"{LABOR} 제10조": "두 가지를 모두 쓴다. 청구하면 사용자가 거부하지 못한다는 것과, 투표하는 데 지장이 없으면 회사가 청구한 시간을 변경할 수 있다는 것이다. '지장'은 회사 업무가 아니라 투표하는 데 생기는 지장이다.",
    f"{LABOR} 제61조제1항": "보상할 의무가 없는 것은 사용자가 1호와 2호의 조치를 모두 한 때뿐이다. 이 조건 없이 보상할 의무가 없다고 쓰지 않는다.",
    f"{LABOR} 제94조제1항": "불리하게 바꿀 때는 근로자 과반수의 노동조합이 있으면 그 노동조합의 동의를, 없으면 근로자 과반수의 동의를 받아야 한다. 의견만 듣는 것은 불리하지 않게 바꿀 때다.",
    f"{LABOR} 제55조제2항": "공휴일은 회사가 유급휴일로 보장해야 하는 날이다. '공휴일이므로 쉰다'고 이어 쓰지 말고 '유급휴일로 보장해야 한다'고 쓴다.",
    f"{FIXED_TERM} 제4조제2항": "2년 '이상'이 아니라 2년을 '초과'했을 때다. 제1항 단서의 예외가 없어야 한다는 조건도 함께 쓴다. 회사가 계약을 갱신해야 하는지, 안 해도 되는지는 이 조문에 없으므로 쓰지 않는다.",
    f"{FIXED_TERM} 제6조제1항": "12시간은 일하는 시간 전체가 아니라 소정근로시간을 넘긴 초과근로의 한도다. 동의를 받아도 이 한도를 넘길 수 없다.",
    f"{FIXED_TERM} 제6조제3항": "제1항의 초과근로는 계약으로 정한 소정근로시간을 넘긴 근로다. 하루 8시간이나 1주 40시간을 넘지 않아도 가산한다.",
    f"{LABOR} 제63조": "3호는 고용노동부장관의 승인을 받은 사람만이다. 경비원처럼 감시하는 일은 승인을 받았는지에 따라 다르다고 쓴다.",
    f"{LABOR} 시행령 제34조": "직책의 이름이 아니라 실제로 하는 일로 정한다. 관리자라고 모두 제외된다고 쓰지 않고, 관리ㆍ감독 업무를 하는 사람은 제외된다고 쓴다.",
    f"{LABOR} 제37조제1항": "일하는 중에 밀린 월급의 지연이자는 정해진 월급날의 다음 날부터 붙는다(제2호). 14일은 퇴직하거나 사망했을 때다(제1호).",
    f"{LABOR} 제70조제2항": "사람마다 조건이 다르므로 두 문장으로 나누어 쓴다. 임신 중인 근로자는 본인의 명시적인 청구와 고용노동부장관의 인가가, 산후 1년이 지나지 않은 근로자는 본인의 동의와 고용노동부장관의 인가가 모두 있어야 한다. '임산부가 청구하면', '임산부가 동의하면'처럼 묶어 쓰지 않는다. '허용'이라는 말 대신 '시킬 수 있다'고 쓴다.",
    f"{LABOR} 제74조제5항": "임신 중인 사람에게만 적용된다. 산후 1년이 지나지 않은 사람의 시간외근로는 제71조의 한도를 따른다. '임산부'가 아니라 '임신 중인 근로자'라고 쓴다.",
    f"{LABOR} 제74조제1항": "휴가의 전체 기간만 정한다. 전부 유급이라고 쓰지 않는다. 유급인 기간은 제4항의 최초 60일(한 번에 둘 이상 자녀를 임신했으면 75일)이다.",
    f"{LABOR} 제74조제4항": "회사가 유급으로 해야 하는 기간만 정한다. 나머지 기간이 무급인지는 이 조문에 없고 고용보험의 급여가 따로 있으므로 '무급'이라고 쓰지 않는다.",
    f"{LABOR} 제54조제1항": "휴게시간을 주지 않아도 되는 것은 근로시간이 4시간이고 근로자가 명시적으로 요청했을 때뿐이다. 두 조건을 한 문장에 함께 쓴다.",
    "고용보험법 시행령 제3조제1항": "이 시간보다 짧게 일해도 3개월 이상 계속 일하거나 일용근로자이면 적용된다(제2항). 이 예외를 반드시 함께 쓴다.",
    "국민연금법 시행령 제2조": "1개월 소정근로시간이 60시간 미만이면 원칙적으로 사업장가입자에서 제외된다(제4호). 3개월 이상 계속 일하더라도 회사의 동의를 받아 가입을 희망해야 포함된다. 기준과 이 예외를 한 문장에 함께 쓴다. 근로일수 8일 기준은 일용근로자에게만 쓰는 것이므로(제1호) 일용직을 물을 때만 쓴다.",
    "국민건강보험법 시행령 제9조": "1개월 소정근로시간이 60시간 미만이면 직장가입자에서 제외된다(제1호). 이 기준을 함께 쓴다.",
    f"{LABOR} 제43조제1항": "'직접'은 일한 사람 본인에게 준다는 뜻이다. 받은 뒤에 어떻게 쓰는지는 이 조문에 없으므로 쓰지 않는다.",
    f"{LABOR} 제43조의8제1항": "법원에 청구하는 일이고 누구나 할 수 있는 것이 아니다. 세 경우 중 하나에 해당해야 한다는 조건과 '법원'을 한 문장에 함께 쓴다.",
    f"{FIXED_TERM} 제8조제1항": "같거나 비슷한 일을 하는 정규직과 비교해 합리적인 이유 없이 불리하게 대우하는 것이 차별이다. 똑같이 받아야 한다고 쓰지 않는다.",
    f"{FIXED_TERM} 제9조제1항": "시정 신청은 차별이 있은 날(계속되면 끝난 날)부터 6개월 안에 해야 한다. 기한을 함께 쓴다.",
    f"{EQUALITY} 제19조제1항": "사업주가 허용해야 하는 휴직이다. '허용된다'가 아니라 '신청하면 쓸 수 있다'고 쓴다. 휴원·휴교·방학은 제6항의 짧은 육아휴직에만 필요한 사유다.",
    f"{EQUALITY} 제19조제2항": "6개월을 더 쓸 수 있는 세 경우가 무엇인지 함께 쓴다.",
    f"{EQUALITY} 제19조의4제1항": "1주나 2주 단위로 쓰는 것은 제19조제6항의 짧은 육아휴직이다. 3회로 나누어 쓰는 것과 다른 제도이고, 그 횟수에도 들어가지 않는다.",
    f"{LABOR} 제15조제1항": "제1항과 제2항을 한 문장으로 합쳐, 계약서의 조건이 법의 기준에 미치지 못하면 그 부분은 법에서 정한 기준에 따른다고 쓴다. '무효'라는 말은 쓰지 않는다.",
    f"{LABOR} 제19조제1항": "'계약서에 적힌 조건과 실제가 다르면'이라는 조건을 함께 쓴다. '위반'이라는 말은 쓰지 않는다.",
    f"{LABOR} 제23조제1항": "전직은 다른 부서나 근무지로 옮기게 하는 일도 포함한다. 해고나 전직을 할 수 없다고만 쓰지 않고 정당한 이유가 필요하다고 쓴다.",
    f"{LABOR} 제38조제1항": "담보된 채권이 먼저라는 예외는 제2항의 최종 3개월분 임금에는 적용되지 않는다. 둘을 한 문장에 함께 쓴다.",
}
SCOPE_LAWS = {  # 법: (적용되는 최소 인원, 적용 범위 조항)
    LABOR: (5, f"{LABOR} 제11조제2항"),
    FIXED_TERM: (5, f"{FIXED_TERM} 제3조제2항"),
    HIRING: (30, f"{HIRING} 제3조"),
}

# 질문에 적힌 4명 이하 회사. "4명 이상"이나 "직원 4명이 야근하면"은 회사 크기가 아니므로 뺀다.
_SMALL = re.compile(
    r"(?<![\d,])[1-4] ?(명|인) ?(인|이하|미만|짜리|밖|뿐|사업장|가게|회사|규모)"
    r"|(직원|근로자|종업원|알바생?)(이|은|수가|수는)? ?(모두|전부|총)? ?[1-4] ?(명|인)"
    r"(?! ?이? ?(이상|넘|초과|(같이 |함께 |모두 )?(야근|연장|휴일|주말|잔업)))"
    r"|(?<![\d,])(5|다섯) ?(명|인) ?미만"
)
_ASKS_VERDICT = re.compile(r"위법|불법|위반|괜찮|문제(가|는)? ?(없|있|되|돼|될)|사기|도 (되나|되는|되죠|될까|돼요|됩니까)")
_ASKS_PENALTY = re.compile(r"처벌|벌금|징역|과태료|벌칙|감옥")
_PAY_RATE = re.compile(r"(월급|급여|임금|연봉).{0,8}\d+ ?(%|퍼센트|프로)")
_PENALTY_LAW = re.compile(r"벌칙|과태료")

# 이 서비스는 법을 어겼는지 판정하지 않고, 형량은 모델이 자주 틀린다. 이런 문장은 보내지 않는다.
_VERDICT = re.compile(
    r"합법|적법|위배|위반|무효|유효|효력이 없|부합|충족(?!하면|한 경우|할 때)|맞지 않|문제(가|는)? ?(없|있|되|돼|될)|괜찮|(바꾼|어긴) 것|해당(해|합|돼|됩|되지(?! ?않으면))"
    r"|법(에서|에서는|적으로|으로|이)? ?(허용|정당|가능)|기준에 (맞|따라 설정)|의미(예요|입니다|해요|합니다)"
    r"|허용(되|돼|된|될|됩)|적용될 수 없|기준보다|최저임금(액)?보다.{0,12}(낮|적)게.{0,8}수 없"
    r"|근로계약이 아니|기준과.{0,25}(일치|다르|달라|어긋)|최저임금.{0,25}이하로.{0,6}(해야|줘야)"
    r"|한도를 (넘|초과)|초과하고 있|(수정|변경)하는 것이|징역|벌금|과태료|처벌|벌칙|양벌"
)
# 모델이 자료를 이어 스스로 내린 결론은 자주 틀린다.
_CONCLUSION = re.compile(r"^(따라서|그러므로|그래서|결론적으로|즉|그 결과)[ ,]|므로|때문에|(내용|조건)이 (돼|되|됩)|않게 (돼|되|됩)|수도 있|실제 근로관계")
# 앞 문장을 뺐을 때 혼자 남으면 어색한 이음말과, 무엇을 가리키는지 알 수 없는 말
_CONNECTIVE = re.compile(r"^(하지만|그러나|그렇지만|그 뒤에|그 후에|다만|단|또한|또|그리고|반면|반면에|더불어|예를 들어|같은 법 (시행령 )?제\S+(에 따라|에 따르면))[ ,]+")
_POINTS_BACK = re.compile(r"^(이는|이것은|이를|이때|이 경우|이런 경우|이러한 경우|그 경우)[ ,]|^.{0,30}(도|역시) 같은 (내용|취지)")
# 근거로 든 자료에 이 낱말이 없는데 쓰면 지어낸 것으로 본다.
_ONLY_IF_CITED = ("우선", "자동", "무조건", "해석", "자유")
# 계약서의 "월급의 90%"와 법의 "최저임금의 90%"는 기준이 다른데 모델이 자주 섞는다.
_WAGE_RATE = re.compile(r"(?<!최저)(?<!통상)(월급|급여|임금)(을|를|의|은|는|이|가)? ?(약 )?\d+ ?(%|퍼센트)")
# 휴업수당은 평균임금의 70%가 통상임금보다 많을 때 통상임금으로 줄 수 있다. 모델은 이 조건을 뒤집어 말하기도 한다.
_REVERSED_LIMIT = re.compile(r"통상임금(이|가) .{0,20}(초과|넘|많|높|크)")
# 수습 3개월은 최저임금을 낮출 수 있는 기간이다. 모델은 수습 자체를 3개월까지만 둘 수 있다고 잘못 말한다.
_PROBATION_LIMIT = re.compile(r"수습 ?(기간)?[은을이].{0,40}(이내|까지|이하|넘|초과).{0,12}(정해야|정하도록|해야|제한|둘 수 (있|없)|할 수 없)")
_RIGHT = re.compile(r"(요구|청구|주장|신청)(?=[을를]? ?할 (?:수|권리가) 있)")
# "받을 권리가 있다"는 회사의 의무나 근로자의 권리를 정한 조문이 있을 때만 쓴다. 하지 말라고만 한 조문으로는 쓰지 않는다.
_ENTITLED = re.compile(r"권리(가|도) ?(있|생기|생겨|보장)|권리를 ?(가지|가져|가집|갖)")
_GIVES_RIGHT = re.compile(r"권리|야 한다|수 있다|유급")
# 공고는 근로계약이 아니므로 공고를 근거로 요구할 수 있다고 말하지 않는다.
_RIGHT_FROM_POSTING = re.compile(r"(공고|광고).{0,60}((요구|청구|주장)(을|를)? ?할 (수|권리가) 있|권리(가|를|도) ?(있|가지|가져|갖))")
# 시효 조항은 "3년간 행사하지 아니하면 소멸한다"고만 적는다. "3년 이내에 청구할 수 있다"는 같은 뜻이다.
_CLAIM_PERIOD = re.compile(r"\d+ ?년 ?(이내|안|내|동안|간|까지)(에|에만|만)? ?청구")
# (조항, 이렇게 말하려면, 함께 있어야 하는 말). 조건을 빼면 누구에게나 맞는 것처럼 읽혀 틀린다.
_NEEDS_CONDITION = (
    # 투표하는 데 지장이 없으면 회사가 시간을 바꿀 수 있다. 모델이 "업무에 지장"이라고 바꿔 쓰거나 거꾸로 말한다.
    ((f"{LABOR} 제10조",), re.compile(r"(업무|회사|영업|근무|사업)((?!투표|선거|권리|행사|직무).){0,10}지장"), re.compile(r"(?!)")),
    ((f"{LABOR} 제10조",), re.compile(r"(변경|조정|바꿀|바꾸|옮길|옮기)\S* ?수 있"), re.compile(r"지장(이|을|은)? ?(없|주지 않|되지 않)")),
    ((f"{LABOR} 제10조",), re.compile(r"지장이 (없[^,변조바옮]{0,12}거부|있.{0,25}거부\S* ?수 있)"), re.compile(r"(?!)")),
    (
        (f"{LABOR} 제60조제7항", f"{LABOR} 제61조"),
        re.compile(r"의무(가|는|도)? ?없|(보상|수당|돈)\S* ?(\S+ )?(않|못|없)"),
        re.compile(r"촉구|촉진|조치|절차|알려|알리|통보|통지"),
    ),
    # 조항이 ""이면 어떤 법을 근거로 들었든 본다.
    ((f"{LABOR} 제63조",), re.compile(r"경비|감시|단속"), re.compile(r"승인")),
    (("",), re.compile(r"경비.{0,20}근로시간.{0,20}(적용|제외)"), re.compile(r"승인")),
    (("",), re.compile(r"(관리자|관리직).{0,20}근로시간.{0,20}(적용|제외)"), re.compile(r"감독|업무|하는 일")),
    # 담보된 채권보다도 먼저인 것은 최종 3개월분 임금과 재해보상금뿐이다.
    ((f"{LABOR} 제38조",), re.compile(r"담보[^,외]{0,15}(보다|있더라도|있어도)(?!.*않)"), re.compile(r"3개월|재해")),
    ((f"{LABOR} 제70조제2항",), re.compile(r"동의|청구"), re.compile(r"인가")),
    ((f"{LABOR} 제70조",), re.compile(r"(사용자|회사|사업주)의 청구"), re.compile(r"(?!)")),
    # 쉬운 일로 바꾸는 것은 시간외근로를 시키는 조건이 아니다.
    ((f"{LABOR} 제74조제5항",), re.compile(r"시키려면"), re.compile(r"(?!)")),
    ((f"{FIXED_TERM} 제4조",), re.compile(r"2 ?년 ?(이상|동안|만 )"), re.compile(r"초과|넘")),
    # 막대한 지장이 "있을" 때 시기를 바꿀 수 있다. 모델이 거꾸로 말하기도 한다.
    ((f"{LABOR} 제60조제5항",), re.compile(r"지장이 없.{0,25}(변경|바꿀|바꾸)\S* ?수 있"), re.compile(r"(?!)")),
    # 최저임금 때문에 임금을 낮추지 말라는 조항이다. 지각이나 징계로 깎는 일과 관계없다.
    ((f"{MINIMUM_WAGE} 제6조제2항",), re.compile(r"지각|실수|파손|징계|감급"), re.compile(r"(?!)")),
    (("",), re.compile(r"13 ?세"), re.compile(r"인허")),
    ((f"{LABOR} 제51조",), re.compile(r"48 ?시간"), re.compile(r"탄력|단위 ?기간")),
    # 회사 탓이 아니면 연차가 없어질 뿐이다. 보상하지 않아도 되는지는 제61조의 조치를 했는지에 따른다.
    ((f"{LABOR} 제60조제7항", f"{LABOR} 제61조"), re.compile(r"귀책 ?사유가 없.{0,15}보상"), re.compile(r"(?!)")),
    # 출산전후휴가는 90일이지만 유급은 최초 60일(둘 이상이면 75일)이다. 나머지가 무급이라는 말은 조문에 없고,
    # 고용보험의 급여까지 없는 것처럼 읽힌다.
    ((f"{LABOR} 제74조제1항", f"{LABOR} 제74조제4항"), re.compile(r"[유무]급"), re.compile(r"^(?!.*(무급|유급이 아니)).*(60|75) ?일")),
    # 20일 이내에 청구하는 것은 배우자 유산ㆍ사산휴가다. 배우자 출산전후휴가의 기한이 아니다.
    ((f"{EQUALITY} 제18조의4",), re.compile(r"출산"), re.compile(r"유산|사산")),
    ((f"{LABOR} 제54조제1항",), re.compile(r"요청|원하지 않|이용하지 않|(주지 않아|안 줘|없어)도"), re.compile(r"(?<!\d)4 ?시간")),
    # 갱신해야 하는지, 안 해도 되는지는 이 조문에 없다.
    ((f"{FIXED_TERM} 제4조",), re.compile(r"갱신|재계약|연장하|재량|(종료|끝낼) ?(할 )?수 있|의무(가|는|도)? ?없"), re.compile(r"반복|총 ?기간|통틀|합쳐|합한")),
    ((f"{LABOR} 제74조제5항",), re.compile(r"(임산부|산후|출산).*(시간 ?외|연장 ?근로|야근)"), re.compile(r"임신")),
    # 4명 이하여서 고용보험에서 빠지는 것은 법인이 아닌 농업, 임업, 어업의 사업뿐이다.
    (("고용보험법",), re.compile(r"(4|네) ?(명|인) ?(이하|까지)|(5|다섯) ?(명|인) ?미만"), re.compile(r"농.*(법인|개인)|(법인|개인).*농")),
    # 계약서에 꼭 적어야 하는 것으로 정한 조건에 사회보험은 없다.
    ((f"{LABOR} 제17조",), re.compile(r"보험|국민연금"), re.compile(r"(?!)")),
    (("고용보험법",), re.compile(r"신청(하면|할 경우|해서|하는 경우)"), re.compile(r"농")),
    (("산업재해보상보험법",), re.compile(r"(4|네) ?(명|인) ?(이하|까지)|(5|다섯) ?(명|인) ?미만"), re.compile(r"농|임업|어업|수렵")),
    # 3개월 이상 일하면 바로 적용되는 것은 고용보험이다. 국민연금은 회사의 동의와 본인의 희망이 필요하고, 건강보험에는 없다.
    (("국민연금법 시행령 제2조",), re.compile(r"60 ?시간 ?(미만|보다|이 ?안|에 못)|3 ?개월"), re.compile(r"동의|희망|원칙|소득")),
    (("국민연금법 시행령 제2조",), re.compile(r"3 ?개월"), re.compile(r"동의|희망|강사")),
    # 18세 미만 근로자는 본인이 원하지 않을 때만 빠진다.
    (("국민연금법",), re.compile(r"18 ?세 ?미만.*(아니|아닙|없|제외)"), re.compile(r"원하|원치|희망")),
    (("국민연금법 시행령 제2조",), re.compile(r"8 ?일"), re.compile(r"일용")),
    (("국민건강보험법",), re.compile(r"3 ?개월|예외[는도가]? ?(동일|같)"), re.compile(r"고용 ?보험|국민 ?연금")),
    ((f"{LABOR} 제37조제1항",), re.compile(r"14 ?일"), re.compile(r"퇴직|퇴사|그만두|사망")),
    ((f"{EQUALITY} 제19조의4제1항",), re.compile(r"[12] ?주|주 단위"), re.compile(r"별도|별개|따로|다른 제도|짧은|단기|포함(되|하)지 않|1년에 ?(1 ?회|한 ?번)")),
    # 방학이나 휴교는 1주나 2주만 쓰는 짧은 육아휴직의 사유다. 보통의 육아휴직에는 필요하지 않다.
    ((f"{EQUALITY} 제19조",), re.compile(r"방학|휴교|휴원"), re.compile(r"짧은|단기|주 단위|1 ?주")),
    # 3회는 한 해가 아니라 육아휴직 전체를 나누는 횟수다.
    ((f"{EQUALITY} 제19조의4제1항",), re.compile(r"(1년|한 해|매년|해마다)(에|마다)? ?(최대 ?)?(3|세) ?[회번]"), re.compile(r"(?!)")),
    # 월급을 받은 뒤에 어떻게 쓰는지는 조문에 없다. 부모가 대신 받아도 된다는 말로 읽힐 수 있다.
    ((f"{LABOR} 제43조제1항", f"{LABOR} 제68조"), re.compile(r"받(은|으신) ?(뒤|후|다음)"), re.compile(r"(?!)")),
    ((f"{LABOR} 제43조의8",), re.compile(r"손해 ?배상|3 ?배|세 배"), re.compile(r"고의|3개월|석 달|세 달")),
    ((f"{FIXED_TERM} 제8조",), re.compile(r"(받아|지급해|줘|주어)야|똑같|동일하게|동등하게"), re.compile(r"합리적|차별")),
    # 최저임금만큼 "주기로 한 것"으로 본다. 이미 준 것으로 보는 것이 아니다.
    ((f"{MINIMUM_WAGE} 제6조제3항",), re.compile(r"(지급한|준) 것으로"), re.compile(r"(?!)")),
    # 12시간은 초과근로의 한도다. 전체 근로시간의 한도로 읽히면 안 된다.
    ((f"{FIXED_TERM} 제6조제1항",), re.compile(r"12 ?시간"), re.compile(r"(초과|추가|연장) ?근[로무]|소정 ?근로|정한 (근로)?시간")),
)
# 짧게 일해서 고용보험에서 빠진다는 말과, 그래도 적용되는 예외(시행령 제3조제2항). 두 문장으로 나누어 써도 된다.
_INSURANCE_LAWS = ("고용보험법 제10조제1항", "고용보험법 시행령 제3조제1항")
_LEFT_OUT_OF_INSURANCE = re.compile(r"^(?=.*(시간|짧)).*(제외|대상이 아니|않|못|안 (들|가입)|때만|경우에만)")
_INSURANCE_EXCEPTION = re.compile(r"(3 ?개월|석 ?달|세 ?달) ?이상")
# 국민연금과 건강보험은 1개월에 60시간보다 짧게 일하면 빠진다. 짧게 일하는 사람에게 이 기준 없이 가입한다고 하면 틀린다.
_HOURS_LIMITED = ("국민연금", "건강보험")
# 보험법은 적용되는 사업과 사람을 정한 법이다. "모든 사업에 적용되므로 가입해야 한다"는 새 결론이 아니다.
_INSURANCE_NAMES = ("국민연금법", "국민건강보험법", "고용보험법", "산업재해보상보험법")
_COVERED_SO = re.compile(r"(적용되|대상이|제외되|가입자가 되)므로")
# 동의를 받으면 12시간을 넘겨도 된다는 말. 제6조제1항은 동의를 받아도 12시간까지만 정한다.
_CONSENT_OVER_LIMIT = re.compile(r"12 ?시간(을|를)? ?(초과|넘)[^,]{0,25}(려면|경우|때)[^,]{0,20}동의")
# 취업규칙을 불리하게 바꿀 때 필요한 것은 의견이 아니라 동의다. 모델은 노동조합이 없으면 의견만 들으면 된다고 섞는다.
_OPINION_ONLY = re.compile(r"동의.{0,40}없.{0,40}의견|^(?!.*불리.*동의).*의견|(전체|전원|모든 근로자)의? ?동의")
# 자료에 없다는 말은 근거를 보여 줄 수 없다.
_ABSENCE = re.compile(
    r"(내용|규정|제한|조항|조건|언급|명시|항목|기준|요소|사유)(이|가|은|는|도|된 것은|된 바)? ?(별도로 |따로 |전혀 )?"
    r"(없(?!으면|을 ?(경우|때)|는 ?(경우|한))|적혀 있지 않|확인되지 않|나와 있지 않|(되어|돼) 있지 않)|(되어|돼|적혀|들어) 있지 않|(명시|규정|언급|의무화)하고 있지 않|(금지|제한)(하지|하고 있지|되지) 않"
    r"|자료(에|에는|에서) ?(\S+ )?(없|명시되|명시돼)"
)

_SYSTEM = f"""근로계약서에 서명하기 전인 사람의 질문에 쉬운 말로 답한다. {DOCUMENT_RULE}

받는 자료는 이름표가 붙은 법령([1], [2] …), 채용공고의 줄([공a], [공b] …), 근로계약서의 줄([계a], [계b] …)이다. 줄의 이름표는 문서에 적힌 "제1조", "1."과 관계없다.

- sentences: 답을 한 문장씩 네 문장까지. 물어본 것에 먼저 답한다.
  - text: "~해요"체 한 문장. 이름표는 적지 않는다.
  - refs: 그 문장의 내용이 적혀 있는 자료의 이름표. 예: ["2"], ["계e"], ["공c", "계e"]. 그 이름표의 자료에 적힌 내용만 text에 쓴다. 근거가 없는 문장은 만들지 않는다.
- "받을 수 있나요", "해야 하나요", "며칠인가요"처럼 권리나 기준을 물으면 법령을 근거로 답하고, 법령에 있는 조건과 예외를 빠뜨리지 않는다. 공고나 계약서에도 관련된 조건이 있으면 "계약서에는 ~"처럼 어디에 적힌 것인지 밝혀 덧붙인다.
- "적혀 있나요", "제 월급은 얼마인가요"처럼 문서의 내용을 물으면 공고와 계약서를 근거로 답한다.
- 조항이 정해 둔 상황(예: 경영상 이유로 해고할 때)이 질문과 다르면 쓰지 않는다.
- 최저임금법의 수습 3개월은 최저임금을 낮출 수 있는 기간이다. 수습기간 자체의 한도가 아니다.
- 공고와 계약서의 내용이 다르면 "공고에는 ~", "계약서에는 ~"처럼 나누어 말한다.
- 채용공고는 근로계약이 아니다. 근로계약에 관한 조항을 공고에 그대로 적용하지 않는다.
- 조항에 조건이나 "다음 각 호"가 있으면 누구에게나 되는 것처럼 쓰지 않는다. 어떤 조건이 있는지 함께 적는다.
- 조항의 내용만 옮긴다. "~므로", "따라서"로 이어 새 결론을 만들지 않는다. 기준이 다른 비율이나 금액(예: 월급의 90%와 최저임금의 90%)을 같은 것으로 다루지 않는다.
- [빈칸]은 아무것도 적지 않은 칸이다. 적혀 있다고 하지 않고 "계약서의 주휴일 칸은 비어 있어요"처럼 쓴다. 다른 내용으로 짐작해 채우지 않는다.
- 자료에 답이 없으면 sentences를 비운다. 앞으로의 연봉이나 합격처럼 적혀 있지 않은 일은 예측하지 않는다. 자료에 없다는 문장도 만들지 않는다.
- not_applied: "이 회사에는 적용되지 않는 법령" 가운데 질문한 내용을 바로 정한 것의 번호. 이 법령의 내용은 sentences에 쓰지 않는다.
- 법을 어겼는지, 문제가 되는지, 기준을 충족하는지 판단하지 않는다. 지켜야 할 기준만 알려 준다. "위법", "위반", "불법", "사기"라는 말과 벌칙은 쓰지 않는다.
- 금액을 계산하지 않는다."""


class _Sentence(BaseModel):
    text: str
    refs: list[str]


class _Reply(BaseModel):
    sentences: list[_Sentence]
    not_applied: list[int]


@dataclass(frozen=True)
class Law:
    """저장된 값 그대로의 법령 조각."""

    title: str
    heading: str | None
    text: str
    min_employees: int
    kind: str
    url: str | None
    page: int | None

    def as_source(self) -> dict:
        """화면에 보낼 출처. 적용 범위를 정한 조항은 규모와 관계없이 보여 주므로 규모를 적지 않는다."""
        return {
            "kind": self.kind,
            "title": self.title,
            "text": self.text,
            "scope": None if self.sets_scope else scope_label(self.min_employees),
            "url": self.url,
            "page": self.page,
        }

    @property
    def sets_scope(self) -> bool:
        return (self.heading or "").replace(" ", "") == "적용범위"

    @property
    def name(self) -> str:
        return f"{self.title}({self.heading})" if self.heading else self.title


def hide_personal(text: str) -> str:
    """주민등록번호, 전화번호, 이메일을 가린 뒤 모델에 보낸다. 이름과 주소는 가리지 못한다."""
    text = re.sub(r"(?<!\d)\d{6}\s*-\s*\d{7}(?!\d)", "[주민등록번호]", text)
    text = re.sub(r"(?<!\d)0\d{1,2}[-. ]?\d{3,4}[-. ]?\d{4}(?!\d)", "[전화번호]", text)
    return re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[이메일]", text)


def get_laws(titles: list[str]) -> list[Law]:
    """이름으로 찾은 법령을 받은 순서대로. 적용 규모를 확인하지 못한 조항은 뺀다."""
    if not titles:
        return []
    found = open_store().get(where={"title": {"$in": titles}}, include=["documents", "metadatas"])
    laws = {
        data["title"]: Law(
            title=data["title"],
            heading=data.get("heading"),
            text=text,
            min_employees=data["min_employees"],
            kind=data["kind"],
            url=data["url"],
            page=data.get("page"),
        )
        for text, data in zip(found["documents"], found["metadatas"])
        if "min_employees" in data
    }
    return [laws[title] for title in dict.fromkeys(titles) if title in laws]


def _collect_laws(
    question: str, company_size: str, always: list[Law]
) -> tuple[list[Law], list[Law], list[Law], str | None]:
    """(적용되는 법령, 적용되지 않지만 꼭 알릴 법령, 적용되지 않는 다른 법령, 검색 경고)."""
    employees = employees_for(company_size)
    found = find_laws(question, company_size, TOP_K)
    laws = [law for law in always if law.min_employees <= employees]
    laws += [law for law in get_laws([source.title for source in found.sources]) if law not in laws]
    left_out = tuple(title for law in always for title in LEAVE_OUT.get(law.title, ()))
    if not _INJURY.search(question):
        left_out += INJURY_LAWS
    if _RENEWAL.search(question) and not _DISMISSAL.search(question):
        left_out += DISMISSAL_LAWS
    if not _AVERAGED_HOURS.search(question):
        left_out += (AVERAGED_HOURS_LAW,)
    if _FOUR_INSURANCES.search(question) and not re.search(_SHORT_HOURS, question):
        left_out += INSURANCE_EXCEPTIONS
    if not re.search(_SHORT_HOURS + r"|개월|일용", question):
        left_out += (SHORT_HOURS_LAW,)
    laws = [law for law in laws if not law.title.startswith(left_out)]
    must_tell = [law for law in always if law.min_employees > employees]
    if must_tell:
        # 적용되지 않는 조항은 코드가 알린다. 적용 범위 조항까지 주면 모델이 법 전체가 적용되지 않는다고 말한다.
        laws = [law for law in laws if not law.sets_scope]
        # 차별 금지가 적용되지 않는 회사에서 차별의 뜻만 보여 주면 적용되는 것처럼 읽힌다.
        if any(law.title == f"{FIXED_TERM} 제8조제1항" for law in must_tell):
            laws = [law for law in laws if law.title != f"{FIXED_TERM} 제2조"]
    if _LABOR_DAY.search(question):
        must_tell = [law for law in must_tell if law.title not in _HOLIDAY_LAWS]
    others = []
    if not always and employees < employees_for(LARGEST):
        wider = get_laws([source.title for source in find_laws(question, LARGEST, TOP_K).sources])
        others = [law for law in wider if law.min_employees > employees and not law.sets_scope]
    return laws, must_tell, others, found.warning


def _applies_partly(law: Law) -> bool:
    """4명 이하 회사에도 일부 내용은 적용되는 조항인가."""
    match = re.fullmatch(r"(.+) (제\d+조(?:의\d+)?)(?:제(\d+)항)?", law.title)
    if not match:
        return False
    law_name, article, paragraph = match.groups()
    return "일부 내용만" in (find_scope(law_name, article, paragraph and int(paragraph)).note or "")


def _tell_not_applied(laws: list[Law], company_size: str) -> list[str]:
    """규모 때문에 근거로 쓰지 않은 조항을 저장된 이름으로 알린다."""
    lines = []
    partly = [law for law in laws if _applies_partly(law)]
    if partly:
        lines.append(f"상시 4명 이하인 회사에는 일부 내용만 적용되는 조항이 있어요: {', '.join(law.name for law in partly)}.")
    rest = [law for law in laws if law not in partly]
    for employees in sorted({law.min_employees for law in rest}):
        names = ", ".join(law.name for law in rest if law.min_employees == employees)
        if company_size == "모름":
            lines.append(f"상시 {employees}명 이상인 회사라면 이 조항도 적용돼요: {names}.")
        else:
            lines.append(f"상시 {employees}명 이상인 회사에 적용되는 조항이라 이 회사에는 적용되지 않아요: {names}.")
    return lines


def _numbers(text: str) -> set[str]:
    """글에 나온 숫자. 뜻이 같은 다른 표현도 함께 넣는다."""
    text = text.replace(",", "")
    found = set(re.findall(r"\d+(?:\.\d+)?", text))
    for part in re.findall(r"100분의 ?(\d+)", text):
        found |= {part, str(100 - int(part))}
    found |= {str(int(number) * 10_000) for number in re.findall(r"(\d+)만", text)}
    found |= {str(int(number) // 10_000) for number in found if number.isdigit() and int(number) % 10_000 == 0}
    return found


def _is_supported(
    sentence: _Sentence, question: str, laws: dict[str, Law], lines: dict[str, str], name_document: bool
) -> bool:
    """문장이 근거로 든 자료에서 나왔고, 하지 말아야 할 말이 없는지 본다.

    name_document가 참이면 문서에 적힌 조건을 말할 때 어느 문서인지 밝혀야 한다.
    """
    text = sentence.text.strip()
    if not text or not sentence.refs or any(ref not in laws and ref not in lines for ref in sentence.refs):
        return False
    # "노동절은 공휴일에 해당한다"는 조문의 목록에 있는 사실이다. 법을 어겼는지 판단한 말이 아니다.
    holidays = (f"{HOLIDAY_LAW} 제2조", f"{HOLIDAY_RULE} 제2조", LABOR_DAY_LAW)
    judged = text
    if any(laws[ref].title in holidays for ref in sentence.refs if ref in laws):
        judged = re.sub(r"(공휴일|유급휴일)에 해당", r"\1", text)
    concluded = text
    if all(ref in laws and laws[ref].title.startswith(_INSURANCE_NAMES) for ref in sentence.refs):
        concluded = _COVERED_SO.sub("", text)
    if _VERDICT.search(judged) or _CONCLUSION.search(concluded) or any(rule.search(text) for rule in (_ABSENCE, _PROBATION_LIMIT, _REVERSED_LIMIT, _RIGHT_FROM_POSTING, _CONSENT_OVER_LIMIT)):
        return False
    cited = [laws[ref] for ref in sentence.refs if ref in laws]
    quoted = " ".join(lines[ref] for ref in sentence.refs if ref in lines)
    # 퇴직금이 월급에 포함됐다는 것은 문서에 적힌 말일 뿐이다. 법과 이어 "따로 받지 않는다"고 결론짓지 않는다.
    if "퇴직" in text and "포함" in text and (cited or not re.search(r"공고|계약서", text)):
        return False
    if "퇴직" in text and re.search(r"않아도 (돼|되|됩|된)|강제하", text):
        return False
    # 2024년부터의 비율은 부칙에 있다. 제6조제4항만 보고 쓴 문장은 틀리기 쉽다.
    if {law.title for law in cited} & {MINIMUM_WAGE_COUNTED, MINIMUM_WAGE_RATE} == {MINIMUM_WAGE_COUNTED}:
        return False
    source = " ".join([quoted, *(f"{law.title} {law.text}" for law in cited)])
    if not _numbers(text) <= _numbers(f"{source} {question}"):
        return False
    # 모델이 가끔 한자를 섞는다. "비상(非常)한 경우"처럼 조문에 있는 한자는 괜찮다.
    if not set(re.findall(r"[\u4e00-\u9fff]", text)) <= set(source):
        return False
    # "당연히 사업장가입자가 된다"는 자동으로 가입된다는 말이다.
    if any(word in text and word not in source and not (word == "자동" and "당연히" in source) for word in _ONLY_IF_CITED):
        return False
    # 연장근로나 야간근로에 필요한 것은 근로자의 동의나 합의다. 모델이 가끔 사용자의 동의라고 바꿔 쓴다.
    if re.search(r"(사용자|회사|사업주)의 동의", text) and not re.search(r"(사용자|사업주)의 동의", source):
        return False
    # 조문에 없는 권리를 만들지 않는다.
    law_text = " ".join(law.text for law in cited)
    in_time = "시효로 소멸" in law_text and _CLAIM_PERIOD.search(text)
    if any(right not in law_text and not (right == "청구" and in_time) for right in _RIGHT.findall(text)):
        return False
    if _ENTITLED.search(text) and not _GIVES_RIGHT.search(law_text):
        return False
    for titles, claim, condition in _NEEDS_CONDITION:
        if any(law.title.startswith(titles) for law in cited) and claim.search(text) and not condition.search(text):
            return False
    # 임신 중이면 청구, 산후 1년이 지나지 않았으면 동의다. 임산부를 한데 묶어 한쪽만 말하면 틀린다.
    if any(law.title == f"{LABOR} 제70조제2항" for law in cited) and not _EXPECTING.search(question + text):
        if ("동의" in text) != ("청구" in text):
            return False
    # 다른 날로 바꿀 수 있다는 것은 공휴일 조항의 예외다. 노동절을 정한 법에는 없다.
    if _LABOR_DAY.search(question + text) and re.search(r"대체|합의|바꿀 수|바꾸어|바꿔", text):
        return False
    if "불리" in question + text and any(law.title == f"{LABOR} 제94조제1항" for law in cited) and _OPINION_ONLY.search(text):
        return False
    # 법원에 청구해야 하는 일을 누구나 바로 받을 수 있는 것처럼 말하면 안 된다.
    if "청구" in text and "법원" in source and "법원" not in text:
        return False
    # 평균임금은 월급과 다른 말이다. 근거로 든 자료에 있을 때만 빼고 본다. 예: 휴업수당은 평균임금의 70% 이상
    rate_text = text.replace("평균임금", "") if "평균임금" in source else text
    if _WAGE_RATE.search(rate_text) and (cited or "최저" in text):
        return False
    # 두 문서가 다를 때 무엇이 적용되는지는 문서만 보고 말할 수 없다.
    if not cited and re.search(r"다르면|다를 (경우|때)|다르더라도|공고와 다른", text):
        return False
    # 공고는 근로계약이 아니므로 공고의 조건을 그대로 지켜야 한다고 말할 수 없다.
    if any(ref.startswith("공") for ref in sentence.refs) and re.search(r"적용.{0,3}야|(지켜|따라|지급해|줘)야", text):
        return False
    # 법이 정한 내용이라고 말하려면 법령을 근거로 들어야 한다. 문서에 적힌 말을 옮길 때는 괜찮다.
    if not cited and (name_document or "법" in text.replace("방법", "")) and not re.search(r"공고|계약서", text):
        return False
    known = [(law.title, law.text) for law in cited] + [("", quoted)]
    sources = [
        Source(kind="law", title=title, summary=None, text=body, scope=None, url=None, page=None) for title, body in known
    ]
    return find_wording_problem(text, sources) is None


def _misses_exception(sentence: _Sentence, sentences: list[_Sentence], question: str, laws: dict[str, Law], *rest) -> bool:
    """짧게 일할 때의 기준을 빠뜨렸는가. 한 문장에 없어도 다른 문장에 있으면 괜찮다.

    고용보험은 빠진다고만 하고 3개월 이상 일하면 적용된다는 예외를, 국민연금과 건강보험은 60시간 기준을 말하지 않은 때다.
    """
    if any(ref in laws for ref in sentence.refs) and re.search(_SHORT_HOURS, question):
        for name in _HOURS_LIMITED:
            if name in sentence.text and not any(
                name in other.text and "60시간" in other.text.replace(" ", "") and _is_supported(other, question, laws, *rest)
                for other in sentences
            ):
                return True
    cited = [laws[ref].title for ref in sentence.refs if ref in laws]
    if not any(title.startswith(_INSURANCE_LAWS) for title in cited) or not _LEFT_OUT_OF_INSURANCE.search(sentence.text):
        return False
    return not any(
        _INSURANCE_EXCEPTION.search(other.text) and _is_supported(other, question, laws, *rest) for other in sentences
    )


def _keep_supported(sentences: list[_Sentence], *known) -> list[_Sentence]:
    """확인을 통과한 문장만 남긴다. 바로 앞 문장을 뺐으면 이어지는 말도 다듬거나 뺀다."""
    kept, dropped = [], False
    for sentence in sentences:
        if not _is_supported(sentence, *known) or _misses_exception(sentence, sentences, *known) or (dropped and _POINTS_BACK.search(sentence.text)):
            dropped = True
            continue
        if dropped or not kept:
            sentence.text = _CONNECTIVE.sub("", sentence.text.strip())
        kept.append(sentence)
        dropped = False
    return kept


def _insurance_order(sentence: _Sentence) -> int:
    """보험을 말하는 순서. 여러 보험을 묶은 문장은 앞에, 문서에 적힌 내용은 맨 뒤에 둔다."""
    if not any(ref.isdigit() for ref in sentence.refs):
        return len(INSURANCES)
    return next((n for n, words in enumerate(INSURANCES.values()) if re.search(words, sentence.text)), -1)


def _missing_insurances(question: str, sentences: list[_Sentence]) -> list[str]:
    """4대보험을 물었을 때 법령으로 답하지 않은 보험. 다른 질문이면 빈 목록."""
    if not _FOUR_INSURANCES.search(question):
        return []
    text = " ".join(sentence.text for sentence in sentences if any(ref.isdigit() for ref in sentence.refs))
    return [name for name, words in INSURANCES.items() if not re.search(words, text)]


def _name_documents(sentences: list[_Sentence], documents: dict[str, dict[str, str]]) -> None:
    """공고만 본 문장과 계약서만 본 문장이 함께 있으면 어느 문서의 내용인지 앞에 적는다."""
    names = {"posting": "공고에는 이렇게 적혀 있어요: ", "contract": "계약서에는 이렇게 적혀 있어요: "}
    only = [next((k for k in names if all(ref in documents[k] for ref in s.refs)), None) for s in sentences]
    if set(names) <= set(only):
        for sentence, kind in zip(sentences, only):
            if kind and not re.search(r"공고|계약서", sentence.text):
                sentence.text = names[kind] + sentence.text


def _split_lines(document: str) -> list[str]:
    """문서를 줄로 나눈다. 줄바꿈 없이 붙여 넣은 긴 줄은 조, 항목, 문장에서 나눈다."""
    lines = []
    for line in document.splitlines():
        if len(line) > LONG_LINE:
            lines += re.split(r"(?<=다\.)\s+|\s+(?=제\s?\d+조\s?[(\[])|\s+(?=\d{1,2}\.\s)|\s+(?=[-○●▪■]\s)", line)
        else:
            lines.append(line)
    return [line.strip() for line in lines if line.strip()]


def _name_lines(document: str, mark: str) -> dict[str, str]:
    """줄마다 이름표를 붙인다. 숫자를 쓰면 모델이 계약서의 "제6조"를 여섯째 줄로 잘못 안다."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    names = (f"{mark}{a}{b}" for a in ("", *letters, *(x + y for x in letters for y in letters)) for b in letters)
    return dict(zip(names, _split_lines(document)))


def _show_law(law: Law) -> str:
    care = READ_WITH_CARE.get(law.title)
    return f"{law.name}\n{law.text}" + (f"\n(읽을 때 주의: {care})" if care else "")


def _show(numbered: dict[str, str]) -> str:
    return "\n".join(f"[{number}] {text}" for number, text in numbered.items()) or "(없음)"


def _write_answer(
    question: str, posting: str, contract: str, laws: list[Law], others: list[Law], name_document: bool
) -> tuple[list[str], list[Law], list[dict], list[Law], bool]:
    """(확인을 통과한 문장, 근거로 쓴 법령, 근거로 쓴 문서의 줄, 모델이 고른 적용되지 않는 법령, 문장을 뺐는지)."""
    documents = {"posting": _name_lines(posting, "공"), "contract": _name_lines(contract, "계")}
    lines = documents["posting"] | documents["contract"]
    numbered = {str(number): law for number, law in enumerate(laws, 1)}
    skipped = {number: law for number, law in enumerate(others, len(laws) + 1)}
    user = "\n\n".join(
        [
            f"이 회사에 적용되는 법령\n{_show({n: _show_law(law) for n, law in numbered.items()})}",
            f"이 회사에는 적용되지 않는 법령\n{_show({n: f'{law.name}\n{law.text}' for n, law in skipped.items()})}",
            as_document("채용공고", hide_personal(mark_empty(_show(documents["posting"])))),
            as_document("근로계약서", hide_personal(mark_empty(_show(documents["contract"])))),
            as_document("질문", question),
        ]
    )
    if "임산부" in question and not _EXPECTING.search(question):
        user += f"\n\n{SPLIT_EXPECTING}"
    if _FOUR_INSURANCES.search(question):
        user += f"\n\n{EACH_INSURANCE}"
        if "보험" in posting + contract:
            user += f"\n\n{INSURANCE_IN_DOCUMENT}"
    if _LIMITED_INSURANCE.search(question) and re.search(_SHORT_HOURS, question):
        user += f"\n\n{SHORT_HOURS_EXCEPTION}"
    elif _FOUR_INSURANCES.search(question):
        user += f"\n\n{COMMON_CASE}"
    elif _ONE_INSURANCE.search(question):
        if _LIMITED_INSURANCE.search(question) and not _SPECIAL_JOB.search(question):
            user += f"\n\n{ONE_INSURANCE}"
        if re.search(r"보험|연금", posting + contract):
            user += f"\n\n{ONE_INSURANCE_IN_DOCUMENT}"
    retry, saved, missing = "", [], []
    for _ in range(2):
        reply = llm.ask_json("LLM", _SYSTEM, user + retry, _Reply, think=True)
        for sentence in reply.sentences:
            sentence.text = re.sub(r"\s*(\(?\[(\d+|[공계][a-z]+)\]\)?|\([공계][a-z]+\)|\(\))", "", sentence.text)
            sentence.text = re.sub(r"(공고|계약서)의에", r"\1에", sentence.text)  # "계약서의 [계e]에"에서 이름표를 뺀 자리
            # "네"는 그래도 된다는 판단으로 읽힌다. 뒤의 사실만 남긴다.
            sentence.text = re.sub(r"^\s*(네|예|아니요|아니오)[,.]\s*", "", sentence.text)
            sentence.text = re.sub(r"니다( ?해)?요(?=\.?$)", "니다", sentence.text.strip())
            sentence.text = re.sub(r"본다(고 ?해|어|해| ?해)?요?(?=\.?$)", lambda m: "본다고 해요" if m[1] and "고" in m[1] else "봐요", sentence.text)
            # 제19조제1항에 적힌 말이다. 회사가 법을 어겼다는 판정으로 읽히지 않게 이 말만 뺀다.
            sentence.text = re.sub(r"(명시된 )?근로조건 위반(을 (이유|근거)로|으로) (?=손해)", "", sentence.text)
            # "90% 이하로 줄 수 없다"는 90%도 안 된다는 뜻이 되어 틀린다.
            if "최저임금" in sentence.text:
                sentence.text = re.sub(r"이하로(?=.{0,20}(수 없|안 [돼되된됩]))", "미만으로", sentence.text)
            sentence.refs = [re.sub(r"[\[\]\s]", "", ref) for ref in sentence.refs]
        kept = _keep_supported(reply.sentences, question, numbered, lines, name_document)
        if _ONE_INSURANCE.search(question) and not re.search(_SHORT_HOURS, question):
            by_law = [s for s in kept if any(ref.isdigit() for ref in s.refs)]
            # 가입한다는 문장이 빠지고 제외되는 사람만 남으면, 가입하지 않는 보험처럼 읽힌다.
            if by_law and all(_ONLY_LEFT_OUT.search(s.text.strip()) for s in by_law):
                kept = []
        if saved:  # 두 번째에는 빠졌던 보험의 문장만 하나씩 더한다
            more = [next((s for s in kept if re.search(INSURANCES[name], s.text)), None) for name in missing]
            kept = saved + [s for n, s in enumerate(more) if s and s not in more[:n]]
            kept.sort(key=_insurance_order)
        missing = _missing_insurances(question, kept)
        if (kept and not missing) or (not reply.sentences and any(number in skipped for number in reply.not_applied)):
            break
        if kept:
            saved, retry = kept, RETRY_INSURANCE.format(", ".join(missing))
        else:
            retry = RETRY if reply.sentences else RETRY_EMPTY
    _name_documents(kept, documents)
    refs = list(dict.fromkeys(ref for sentence in kept for ref in sentence.refs))
    quotes = [
        {"kind": kind, "title": title, "text": documents[kind][ref]}
        for kind, title in (("contract", "근로계약서"), ("posting", "채용공고"))
        for ref in refs
        if ref in documents[kind]
    ]
    not_applied = [skipped[number] for number in dict.fromkeys(reply.not_applied) if number in skipped]
    return (
        [sentence.text.strip() for sentence in kept],
        [numbered[ref] for ref in refs if ref in numbered],
        quotes,
        not_applied[:MAX_NOT_APPLIED],
        bool(missing) or len(kept) < len(reply.sentences),
    )


def _result(answer: str, sources: list[dict], warning: str | None = None) -> dict:
    """근거가 없는 답은 돌려주지 않는다."""
    if not answer or not sources:
        return {"answer": None, "sources": [], "warning": warning}
    return {"answer": answer, "sources": sources, "warning": warning}


def answer_question(question: str, posting: str, contract: str, company_size: str) -> dict:
    """질문의 답과 출처. 근거가 없으면 answer는 None, sources는 [].

    company_size가 정해진 값이 아니면 ValueError, 모델이나 벡터 DB를 쓸 수 없으면 그 오류가 난다.
    """
    employees_for(company_size)
    open_store()
    question = hide_personal(question)
    if company_size == "모름" and _SMALL.search(question):
        company_size = SMALL
    employees = employees_for(company_size)

    calculated = calculate(_SMALL.sub("", question), premium=company_size != SMALL)
    if calculated:
        answer, titles = calculated
        laws = [law for law in get_laws(list(titles)) if law.min_employees <= employees]
        return _result(answer, [law.as_source() for law in laws])

    if _MEAL_IN_MINIMUM.search(question):
        laws = get_laws([MINIMUM_WAGE_COUNTED, MINIMUM_WAGE_RATE])
        if len(laws) == 2:  # 부칙이 없는 벡터 DB에서는 근거를 보여 줄 수 없다
            return _result(MEAL_ANSWER, [law.as_source() for law in laws])

    always = get_laws([title for words, titles in ALWAYS_READ if re.search(words, question) for title in titles])
    laws, must_tell, others, warning = _collect_laws(question, company_size, always)
    answer, used, quotes, picked, dropped = _write_answer(
        question, posting, contract, laws, must_tell + others, bool(must_tell)
    )
    related = [law for law in laws if law in always and not _PENALTY_LAW.search(law.heading or "")]
    unseen = [law for law in related if law not in used]
    if unseen and (dropped or not used):
        # 문장을 뺐거나 문서에 적힌 내용만 답했으면 빠진 내용이 있을 수 있어 볼 조항을 알린다.
        used += unseen
        answer.append(SEE_MORE if answer else SEE_SOURCES)
    # 적용되는 법령으로 답했으면 모델이 고른 다른 조항은 덧붙이지 않는다. 관련 없는 조항이 섞인다.
    not_applied = must_tell or ([] if used else picked)
    if not_applied:
        told = _tell_not_applied(not_applied, company_size)
        answer = answer + told if company_size == "모름" else told + answer
        reasons = [
            title
            for name, (minimum, title) in SCOPE_LAWS.items()
            if any(law.title.startswith(f"{name} 제") and law.min_employees == minimum for law in not_applied)
        ]
        used += [law for law in get_laws(reasons) if law not in used]
    about_rate = any(law.title == f"{MINIMUM_WAGE_DECREE} 제3조" for law in used)
    if about_rate and any(_PAY_RATE.search(text) for text in (question, *(quote["text"] for quote in quotes))):
        answer.append(RATE_BASIS)
    if _ASKS_PENALTY.search(question):
        penalties = [law for law in laws if law in always and _PENALTY_LAW.search(law.heading or "")]
        used += [law for law in penalties if law not in used]
        if answer or penalties:
            answer.append(SEE_PENALTY if penalties else NO_PENALTY)
    elif answer and _ASKS_VERDICT.search(question):
        answer.append(NO_VERDICT)
    if company_size == "모름" and used:
        warning = " ".join(filter(None, [UNKNOWN_SIZE_WARNING, warning]))
    return _result("\n".join(answer), [law.as_source() for law in used] + quotes, warning)
