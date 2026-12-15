# 아키텍처 v0.2: 검증 가능한 AI 장애 자동 대응 시스템

- 작성일: 2026-12-01
- 상태: 시스템은 설계 단계. 검증 대상 앱(NDGL)의 Sentry SDK 연동과 로컬 오류 수집만 확인했다
- 기반: `CLAUDE.md`, `docs/plan.md`, Council 검토(2회, oracle과 reviewer), sol 검토(1단계, 2단계 JEV)
- 이전 버전: `architecture.md` (v0.1)

## v0.2 변경 사항
| 범위 | 변경 |
|---|---|
| 1단계 | 입력은 Sentry Issue Alert 웹훅. Slack은 사람용 알림으로 분리. 서명 검증 후 DB 저장, 이후 응답 |
| 2단계 | 이벤트 ID로 재전송을 막고 이슈 ID로 분석 중복을 제어. 신규·재발 규칙과 예산으로 선별. JEV 호출 없음 |
| 3단계 | 저장된 웹훅에서 스택을 확보하고, 누락 시 해당 이벤트 조회. 마스킹 후 해당 버전 코드와 함께 분석 |
| 3단계 근거 | 오류 직전 앱 로그(breadcrumb)를 근거에 추가. 규칙으로 선별·마스킹해 6단계 LLM에만 참고 데이터로 전달 |
| 6~8단계 | 가설을 가능성 순으로 리스트업하고 1순위부터 재현 테스트로 하나씩 검증. 참이면 명제로 승격하고 수정 진행. JEV 가설 판단 삭제, 기대 동작 확정을 검증 뒤(8단계)로 이동 |
| 동시성과 복구 | `raw_alert` 행 잠금, 분석 실행권, Redis 유실 재조정 |
| 그림과 0단계 | 전체 흐름과 A/B 시퀀스를 갱신. Sentry 무료 플랜의 실전송은 사전 검증으로 남김 |
- 표기
  - **[C]** Council 검토로 바뀌거나 추가된 부분
  - **[예시]** 출발점으로 둔 숫자. 평가셋으로 보정하기 전에는 자동 반영에 쓰지 않는다
  - **[결정]** 아직 사람이 정해야 하는 부분. 괄호 안은 권장 기본값

---

## 1. 한눈에 보기

이미지
- 전체: `images/v0.2/arch-overview.png`
- 구간별: `images/v0.2/seq-a-intake.png`, `images/v0.2/seq-a-recovery.png`, `images/v0.2/seq-b-analysis.png`, `images/v0.2/seq-c-fix-verify.png`, `images/v0.2/seq-d-decide-apply.png`
- 세부: `images/v0.2/arch-7-9-sessions.png`, `images/v0.1/arch-14-gates.png`

```mermaid
flowchart TB
    classDef rule fill:#d9d9d9,stroke:#888,color:#000
    classDef llm fill:#6aa9ec,stroke:#3b7bc0,color:#000
    classDef jev fill:#a99bea,stroke:#6f5fc4,color:#000
    classDef human fill:#f0973a,stroke:#c46a12,color:#000
    classDef ext fill:#fff,stroke:#000,color:#000
    classDef store fill:#eee,stroke:#888,color:#000

    subgraph IN["수신 (1~2)"]
        SVC["대상 서비스"]:::ext -- "오류, 스택, 직전 로그" --> SEN["Sentry"]:::ext
        SEN -- "Issue Alert 웹훅" --> S1["1 알림 수신<br/>FastAPI: 서명 검증, 저장 후 응답"]:::rule
        S1 --> S2["2 실행 선별<br/>이슈 ID, 신규·재발, 예산"]:::rule
        S2 -- "분석 허용" --> Q[("작업 큐<br/>Redis Streams")]:::store
    end

    subgraph AN["분석 (3~8)"]
        S3["3 근거 수집과 사실 추출<br/>Sentry 스택·직전 로그와 해당 버전 코드<br/>로그 선별, 마스킹"]:::rule
        S4["4 민감 도메인 판단<br/>사실 저장소 + JEV 5문항"]:::jev
        S5["5 자료 검색<br/>확정 검색 + pgvector, 키워드"]:::rule
        S6["6 가설 리스트업<br/>고성능 LLM, 가능성 순 정렬"]:::llm
        S7["7 가설 검증과 명제 승격<br/>1순위부터 재현 테스트, 참이면 명제"]:::llm
        S8["8 기대 동작 확정<br/>고성능 LLM, 문자열 확인, JEV 3문항<br/>회귀 테스트 해시 고정"]:::jev
        S3 --> S4 --> S5 --> S6 --> S7 --> S8
    end

    subgraph FX["수정과 검증 (9~13)"]
        S9["9 수정안<br/>세션 B, 테스트 읽기 전용, 최소 diff"]:::llm
        S10["10 영향 범위<br/>호출 그래프"]:::rule
        S11["11 테스트 선별<br/>JaCoCo"]:::rule
        S12["12 샌드박스 실행<br/>Docker 실행기"]:::rule
        S13["13 결과 판정<br/>규칙 먼저 (JEV는 3차)"]:::rule
        S9 --> S10 --> S11 --> S12 --> S13
    end

    subgraph DC["결정과 반영 (14~16)"]
        S14["14 자동 처리 판단<br/>관문 5개 모두 통과"]:::jev
        S15["15 전체 테스트, 병합<br/>PoC: 사람 승인 및 병합"]:::rule
        S16["16 배포 후 감시<br/>재발, 에러율 / 자동 롤백은 시뮬레이션"]:::rule
        S14 --> S15 --> S16
    end

    H["사람에게 넘김<br/>리포트 또는 PR"]:::human

    SLK["Slack<br/>사람용 알림"]:::ext
    SEN -. "기본 연동 시 장애 알림" .-> SLK
    S1 -. "기본 연동 미사용 시 장애 알림" .-> SLK
    S7 -. "검증 결과 알림" .-> SLK
    Q --> S3
    S8 -- "명제와 기대 동작 확정" --> S9
    S13 -- "선별 테스트 통과" --> S14

    S7 -. "모두 거짓: 재리스트업 1회" .-> S6
    S13 -. "수정 재시도" .-> S9
    S13 -. "원인 재분석" .-> S5

    S3 -- "근거 부족 또는 사실 추출 실패" --> H
    S4 -- "민감 또는 판단 실패" --> H
    S6 -- "증상 규칙, 가설 없음" --> H
    S7 -- "검증된 가설 없음" --> H
    S8 -- "근거 없음, 자료 충돌" --> H
    S13 -- "상한, 예산 초과" --> H
    S14 -- "하나라도 걸림" --> H
    S16 -- "재발 시 롤백 후" --> H
```

- 3~15단계는 LangGraph가 상태, 분기, 루프를 관리하고 PostgreSQL 체크포인트에서 재개한다
- 같은 Docker 실행기를 7·8단계(수정 전 실행)와 12단계(수정 후 실행)가 함께 쓴다 **[C]**
- **PoC 기본 모드:** 허용된 웹훅은 가설 검증, 명제 승격, 수정, 초안 PR까지 자동으로 진행하고, 병합은 사람이 한다. 사람에게 넘기는 경우는 리포트만 만든다. 아래 15~16단계의 자동 병합·롤백은 목표 흐름이며 PoC에서는 로컬 시뮬레이션으로만 시험한다.

### 판단 주체 원칙

| 판단 성격 | 담당 | 예 |
|---|---|---|
| 사실 확인으로 끝남 | 규칙 | 가설 참·거짓(재현 결과), 테스트 통과 여부, diff 크기, 해시 일치, 재시도 횟수 |
| 선택지가 정해지고 글에 드러남 | JEV | 민감 도메인, 근거 구절, 꼼수 흔적 |
| 긴 문서를 읽거나 추론이 필요함 | 고성능 LLM | 원인 분석, 가설 생성, 자료 충돌, 반례 검토 |
| 위 셋이 확정하지 못함 | 사람 | 넘김 리포트 검토 |

---

## 1-1. 구간별 시퀀스

구간마다 누가 누구를 어떤 순서로 부르는지 보여준다. 숫자와 조건의 근거는 2절 단계별 상세에 있다.

### A. 수신 (1~2단계) **[v0.2]**

Sentry가 시스템에 주는 데이터는 **Issue Alert 웹훅 JSON**이다. Slack 메시지는 사람이 보는 용도이며 FastAPI의 입력이 아니다.

```mermaid
sequenceDiagram
    participant SVC as Spring Boot
    participant SE as Sentry
    participant SL as Slack
    participant API as FastAPI
    participant PG as PostgreSQL
    participant Q as Redis Streams

    SVC->>SE: 오류 이벤트 전송 (SDK, 스택과 직전 로그 포함)
    opt Slack 기본 연동을 켠 경우
        SE->>SL: 장애 알림 (사람용)
    end
    SE->>API: Issue Alert 웹훅 (이벤트 ID, 이슈 ID, 스택, 직전 로그)
    API->>API: 서명 검증
    API->>PG: 웹훅 원본 저장 및 커밋
    API-->>SE: 2xx 응답
    API->>PG: 이슈 ID로 중복 확인, 실행 조건과 예산 확인
    alt 분석 허용
        API->>Q: 분석 작업 등록 (3단계로)
    else 반복 발생 또는 조건 미충족
        API->>PG: 발생과 미실행 이유만 기록
    end
```

웹훅의 스택과 직전 로그는 누락될 수 있다. 누락 처리는 3단계에서 한다.

기본 Slack 연동을 쓰지 않으면 FastAPI가 장애 알림도 보낸다. 분석 결과는 FastAPI가 보낸다. 어느 경우에도 Slack 전달은 분석 실행의 선행 조건이 아니다.

**복구 흐름**

```mermaid
sequenceDiagram
    participant R as 재조정 작업
    participant PG as PostgreSQL
    participant API as FastAPI
    participant Q as Redis Streams
    R->>PG: 인계 완료 표시가 없는 알림 조회
    R->>API: 2단계 처리 재요청
    R->>PG: 미시작 또는 실행권이 만료된 분석 조회
    R->>Q: 분석 작업 재등록
```

### B. 분석 (3~8단계)

```mermaid
sequenceDiagram
    autonumber
    participant LG as LangGraph
    participant COL as 저장된 웹훅
    participant SE as Sentry 이벤트 API
    participant JP as JavaParser
    participant FS as 사실 저장소
    participant J as JEV
    participant RAG as 검색
    participant LLM as 고성능 LLM
    participant A as 세션 A
    participant R as Docker 실행기
    participant H as 사람

    Note over LG,JP: 3단계 정보 수집과 사실 추출
    LG->>COL: 웹훅에서 예외, 스택, 직전 로그, 릴리스 읽기
    COL-->>LG: 저장된 이벤트 정보
    opt 스택 누락 및 조회 권한 있음
        LG->>SE: 해당 event_id 원본 조회
        SE-->>LG: 이벤트 상세 또는 조회 실패
    end
    break 스택 없음 또는 코드 커밋 미확인
        LG->>H: INSUFFICIENT_EVIDENCE
    end
    LG->>LG: 직전 로그 선별 (같은 요청, 오류 직전, 상한)
    LG->>LG: 스택·로그 민감정보 마스킹, 릴리스를 코드 커밋에 매핑
    LG->>JP: 스택 메서드 본문과 사실 추출
    JP-->>LG: 엔드포인트, 쓰는 테이블, 외부 호출, 어노테이션
    alt extract_ok = false
        LG->>H: FACT_EXTRACTION_FAILED
    end

    Note over LG,J: 4단계 민감 도메인 판단
    LG->>FS: (커밋, 메서드) 조회
    alt 저장소에 없음
        LG->>FS: 3단계 결과로 즉시 저장 (사람에게 넘기지 않음)
    end
    LG->>FS: 호출 그래프 깊이 2까지 사실 모음
    LG->>J: 5문항 (money, limited, identity, irreversible, schema)
    J-->>LG: 확률 5개, p_max
    alt p_max < 0.10
        LG->>LG: 진행
    else 0.10 ~ 0.50
        LG->>LLM: 근거 코드와 함께 재판단
        alt 민감하지 않음을 확정 못함
            LG->>H: SENSITIVE_DOMAIN (리포트만)
        end
    else 0.50 이상 또는 호출 실패
        LG->>H: SENSITIVE_DOMAIN 또는 JUDGE_ERROR (리포트만)
    end

    Note over LG,RAG: 5단계 자료 검색
    LG->>RAG: 확정 검색 (스택 메서드, 호출처, 기존 테스트)
    LG->>RAG: 하이브리드 (기획 문서, API 명세, PR, 커밋 메시지)
    RAG-->>LG: 자료 (PR과 커밋은 믿을 수 없음 표시)

    Note over LG,LLM: 6단계 가설 리스트업
    LG->>LG: 증상 규칙 (데드락, 풀 고갈, 외부 시간 초과, OOM)
    alt 증상 규칙 해당
        LG->>H: SYMPTOM_RULE
    end
    LG->>LLM: 마스킹한 예외·스택, 선별한 직전 로그, 해당 버전 코드 전달, 원인 가설 요청
    LLM-->>LG: 가설 목록 (가능성 순, 가설별 예측: 조건, 예외, 위치)
    LG->>LG: 예측이 Sentry 스택과 다르거나 근거 위치가 코드에 없는 가설 제외
    alt 남은 가설 0개
        LG->>H: CAUSE_NOT_FOUND
    end

    Note over LG,R: 7단계 가설 검증과 명제 승격
    loop 1순위부터 하나씩 (최대 3개)
        LG->>A: 가설, 예측, 대상 메서드
        A-->>LG: 재현 테스트 (셸 없음)
        LG->>R: 수정 전 코드로 재현 테스트만 실행
        R-->>LG: 결과
        alt 운영 오류와 같은 예외·위치로 실패
            LG->>LG: 명제 승격 (root_cause verified), 남은 가설 검증 중단
        else 통과 또는 다른 이유로 실패
            LG->>LG: 거짓, 이유 기록 후 다음 가설
        end
    end
    alt 모두 거짓
        LG->>LG: 가설별 실패 이유를 넣어 6단계 재리스트업 (1회)
        LG->>H: 그래도 없으면 NO_VERIFIED_HYPOTHESIS
    end
    opt 같은 명제로 이미 승격된 관련 장애가 있음 (v0.2)
        LG->>LG: 그 장애에 병합, 수정 루프는 대표만 진행
    end

    Note over LG,LLM: 8단계 기대 동작 확정과 회귀 테스트 고정
    LG->>LLM: 명제에 대한 기대 동작과 근거 구절 (병합된 기획 문서, API 명세만)
    LLM-->>LG: 문장, 구절 목록
    LG->>LG: 문자열 일치 확인, 문서 수정일 규칙
    loop 통과한 구절마다
        LG->>J: states, contradicts, same_feature
        J-->>LG: 확률
    end
    alt 통과한 구절 없음
        LG->>H: NO_SPEC_BASIS
    else 모순 구절 있음
        LG->>LLM: 자료 충돌 확인
        alt 해소 안 됨
            LG->>H: SPEC_CONFLICT
        end
    else 통과
        LG->>A: 재현 테스트에 기대 동작 단언 추가
        A-->>LG: 회귀 테스트
        LG->>R: 수정 전 코드로 실행
        R-->>LG: 실패 재확인
        LG->>LG: 테스트 SHA-256 고정, 9단계로
    end
```

### C. 수정과 검증 (9~13단계)

```mermaid
sequenceDiagram
    autonumber
    participant LG as LangGraph
    participant B as 세션 B
    participant JP as JavaParser
    participant JC as JaCoCo
    participant R as Docker 실행기
    participant H as 사람

    Note over LG,B: 9단계 수정안 (세부는 3절)
    LG->>B: 명제(검증된 원인), 기대 동작, 고정 테스트(읽기 전용), 이전 실패 필드
    B-->>LG: git diff (설명 문장은 버림)

    Note over LG,JC: 10~11단계 영향 범위와 선별
    LG->>JP: diff의 바뀜 메서드
    JP-->>LG: changed_methods, callers, caller_count
    LG->>JC: 바뀜 메서드를 지나는 테스트
    JC-->>LG: 선별 목록
    LG->>LG: 재현 테스트 추가. 공통 설정, 엔티티, 빌드 파일 변경이면 전체 실행

    Note over LG,R: 12단계 샌드박스 실행
    LG->>R: 수정 후 코드 + 선별 테스트 (네트워크 차단, 비밀값 없음, 2코어 4GB, 10분)
    R-->>LG: 테스트별 결과, 예외, 기대값과 실제값

    Note over LG,H: 13단계 결과 판정 (위에서부터 순서대로)
    alt 상한 또는 예산 초과
        LG->>H: RETRY_LIMIT 또는 BUDGET_EXCEEDED
    else 모두 통과
        LG->>LG: 14단계로
    else 컴파일 실패
        LG->>B: 9단계 재시도 (최대 3회)
    else 샌드박스 자체 문제
        LG->>R: 1회만 재실행
    else 재현 테스트가 같은 예외와 위치로 2번 실패
        LG->>LG: 5단계 재분석 (합산 최대 2회)
    else 그 밖의 실패
        LG->>B: 1~2차는 9단계 재시도. 3차부터는 JEV choice를 순서 바꿔 두 번
    end
```

### D. 결정과 반영 (14~16단계)

아래는 자동 반영을 검증하는 시뮬레이션 경로다. PoC의 기본 병합은 사람이 수행한다.

```mermaid
sequenceDiagram
    autonumber
    participant LG as LangGraph
    participant HT as 숨긴 테스트 생성기
    participant R as Docker 실행기
    participant J as JEV
    participant LLM as 고성능 LLM
    participant GH as GitHub
    participant BOT as 병합 봇
    participant MON as 감시 (Prometheus, 수집기)
    participant H as 사람

    Note over LG,LLM: 14단계 관문 5개 (하나라도 걸리면 즉시 중단)
    LG->>LG: 관문 1 규칙 (테스트 파일 변경 없음, 해시 일치, diff 50줄과 3파일 이하, AST 패턴)
    LG->>HT: 관문 2 기대 동작만 전달 (diff와 수정 과정은 안 줌)
    HT-->>LG: 다른 입력값 테스트 3개
    LG->>R: 숨긴 테스트 실행
    R-->>LG: 결과
    LG->>J: 관문 3 실제 바뀜 메서드의 사실로 5문항
    J-->>LG: p_max (0.10 미만이어야 통과)
    LG->>J: 관문 4 꼼수 4문항 (주석과 리터럴을 뺀 diff)
    J-->>LG: 확률 4개 (모두 0.10 미만이어야 통과)
    LG->>LLM: 관문 5 기대 동작 + 원본 diff(데이터 블록), 새 맥락
    LLM-->>LG: 반례 목록
    alt 하나라도 걸림 또는 JEV 애매함
        LG->>GH: Draft PR (관문별 결과, diff, 반례)
        LG->>H: GATE_n_FAILED
    else 모두 통과
        LG->>LG: 판정 기록 저장 (PostgreSQL), 15단계로
    end

    Note over LG,BOT: 15단계 전체 테스트와 병합
    LG->>GH: 브랜치 push, PR 생성 (에이전트 권한은 여기까지)
    GH->>GH: GitHub Actions 전체 테스트
    GH->>BOT: CI 결과
    BOT->>BOT: 관문 기록 모두 통과, 재현 테스트 해시, CI 통과를 직접 재확인
    alt 하나라도 불일치
        BOT->>H: PR 유지, 사람에게
    else 모두 일치
        BOT->>GH: main 병합
    end

    Note over BOT,H: 16단계 배포 후 감시
    BOT->>MON: 배포 (초기에는 docker compose), 감시 창 30분 시작
    MON-->>BOT: 연결된 이슈 재발, 에러율
    alt 재발 또는 에러율이 배포 전 평균의 2배 초과
        BOT->>GH: revert 커밋, 재배포
        BOT->>H: REGRESSION_ROLLBACK
    else 감시 창 동안 이상 없음
        BOT->>LG: 종료. 결과 캐시와 평가셋에 반영
    end
```

---

## 2. 단계별 상세

각 단계는 `입력 → 처리 → 출력 → 다음 경로` 순으로 적는다.

### 1. 알림 수신 **[v0.2]**
- 첫 연동: Spring Boot의 Sentry SDK → Sentry Issue Alert 웹훅 → `POST /webhooks/sentry`(FastAPI). Sentry는 PoC에 먼저 붙일 수집기이지 시스템 전체의 필수 조건은 아니다. Slack 메시지는 입력으로 파싱하지 않는다.
- 원시 HTTP 본문에 대한 HMAC-SHA256을 Sentry Client Secret으로 계산하고 `Sentry-Hook-Signature`와 상수 시간 비교한다. 불일치나 누락은 401. 검증 후에 JSON을 읽고, 허용한 프로젝트와 Issue Alert만 분석 후보로 받는다.
- `raw_alert`에 원시 요청 바이트와 식별 정보를 PostgreSQL에 커밋한 뒤 2xx를 보낸다. Sentry 문서의 1초 응답 제한 안에서 끝내고, DB 실패 시 503을 반환한다. 재전송이 반드시 온다고 가정하지 않고 실패를 지표와 경보로 남긴다. 외부 API 조회나 Slack 전송은 응답 뒤 한다.

| 입력 | 의미와 사용처 |
|---|---|
| `data.event.event_id` | 오류 발생 한 건. 동일 출처·프로젝트·이벤트·트리거 종류 조합의 재처리를 막는다 |
| `data.event.issue_id` | Sentry의 이슈 묶음. 프로젝트와 환경을 함께 사용해 분석 중복을 막는다 |
| `data.triggered_rule` | 어떤 알림 규칙이 발동했는지. PoC는 신규·재발 규칙을 별도로 두고 고유한 규칙 이름을 설정에 매핑한다. `action: triggered`만으로는 신규·재발을 구분하지 않는다 |
| `data.event.exception.values[].stacktrace.frames[]` | 알림을 발생시킨 이벤트의 스택. 있으면 원형대로 저장하고 3단계에서 사용한다. Issue 상태 웹훅에는 있다고 가정하지 않는다 |
| `data.event.breadcrumbs.values[]` | 오류 직전 앱 로그와 HTTP 기록. 있으면 원형대로 저장하고 3단계에서 선별한다. 웹훅에 실리는지와 정확한 경로는 실전송으로 확인한다 |
| `data.event.release`, 이벤트 환경 태그 | 배포 버전과 실행 환경. 누락될 수 있다. 릴리스는 배포 기록을 통해 코드 커밋에 연결한다 |

- 원본 저장 설계: `raw_alert(id, source, source_project, event_id, trigger_kind, raw_body BYTEA, received_at, handed_off_at, next_attempt_at, last_error_code)`. 등록된 후보는 `(source, source_project, event_id, trigger_kind)`로 중복 저장을 막는다. 식별 정보가 누락되면 자동 실행 대상에서 제외하고 사유를 남긴다.
- 원본에는 개인정보나 비밀값이 포함될 수 있다. 접근 권한과 보관 기간을 제한하고, 요청 로그·Slack·모델에 원본을 그대로 전송하지 않는다.
- Slack은 사람에게 보여 주는 채널이다. 기본 연동을 쓰는 경우 Sentry가 장애 알림을 직접 보내고, FastAPI는 분석 결과를 보낸다. 기본 연동을 안 쓰는 경우 FastAPI가 장애 알림과 결과를 비동기로 보낸다. Slack 전송 실패가 분석을 막지는 않는다.
- **사전 검증:** Sentry 무료 Developer 조직에서 신규/재발 Issue Alert 웹훅 생성과 실전송이 되는지 확인한다. Spring Boot 테스트 예외 1건으로 이벤트 ID, 이슈 ID, 스택 프레임, 직전 로그를 기록하고, 스택 누락 시 이벤트 API 조회 권한도 별도로 확인한다. [Issue Alert 페이로드](https://docs.sentry.io/integrations/integration-platform/webhooks/issue-alerts/), [서명 및 응답 규칙](https://docs.sentry.io/integrations/integration-platform/webhooks/).

#### 1단계 진행 기록 (2026-12-02)
- **완료: Spring Boot → Sentry.** Sentry에 `ndgl` 프로젝트를 생성하고, NDGL에 Spring Boot SDK를 추가했다. DSN은 `SENTRY_DSN` 환경 변수로 주입한다.
- 첫 시도에서 테스트 요청은 HTTP 500을 반환했지만 이슈는 보이지 않았다. NDGL의 전역 예외 핸들러가 응답으로 변환하는 예상치 못한 오류를 `Sentry.captureException`으로 수집하도록 추가했다.
- **결정: 오류 직전 로그 포함.** NDGL-1 이벤트에는 스택 프레임 100개(in-app 1개)와 SDK 기본 HTTP 기록 1건만 있고 앱 로그는 없다. NDGL 로깅을 Sentry breadcrumb으로 연결하되, 로그로 별도 이벤트는 만들지 않는다(전역 핸들러의 `captureException`과 중복 방지). 릴리스 값도 비어 있어 빌드한 커밋을 주입한다.
- **완료: 직전 로그와 릴리스 적용 (로컬).** [NDGL-2](https://woojjam-o7.sentry.io/issues/7878005005/) 이벤트 1건에서 확인했다.
  - 릴리스가 커밋 SHA로 들어옴
  - 같은 요청의 INFO, WARN, ERROR 로그가 순서대로 붙고, DEBUG와 다른 요청의 로그는 없음
  - ERROR 로그로 별도 이슈가 생기지 않음
  - 한계: 앱 기동 로그처럼 요청 밖(전역)에서 찍힌 로그도 섞인다. 3단계 시간 범위 규칙으로 거른다. 민감해 보이는 줄은 Sentry 서버의 기본 스크러버가 줄 전체를 `[Filtered]`로 바꾸기도 한다
  - 개발·운영 배포는 하지 않았다
- **검증 결과:** 로컬 앱에서 발생시킨 [NDGL-1](https://woojjam-o7.sentry.io/issues/7877868435/)에서 예외 메시지와 `SentryVerificationController.java:12` 프레임을 확인했다. 테스트 엔드포인트는 제거했고 컴파일은 통과했다. 운영 배포는 하지 않았다.
#### 1단계 진행 기록 (2026-12-03): Sentry → FastAPI 웹훅 실전송
- **구성:** 검증용 최소 수신기(`probe/sentry-webhook`, 원시 본문 저장과 서명 검증만), ngrok, Sentry Internal Integration(Alert Rule Action, `event:read`). `ndgl`에 신규(`ai-triage-new`)와 재발(`ai-triage-regression`) Issue Alert 규칙을 만들고 동작은 이 Integration만 뒀다. 기본 이메일 규칙은 끔다.
- **결과: 무료 플랜에서 신규와 재발 웹훅 모두 실제로 온다.** 오류 발생 후 약 25~30초 뒤 도착

| 확인 항목 | 결과 |
|---|---|
| 헤더 | `Sentry-Hook-Resource: event_alert`, `Sentry-Hook-Signature`, `Sentry-Hook-Timestamp`, `Request-ID` |
| 본문 구조 | `action: triggered`, `data.event`, `data.triggered_rule`, `installation`, `actor` |
| 신규·재발 구분 | `data.triggered_rule`이 규칙 이름(`ai-triage-new`, `ai-triage-regression`)으로 온다. 설계대로 규칙 이름 매핑으로 구분 가능 |
| 식별자 | `data.event.event_id`, `data.event.issue_id` 모두 있음. 같은 이슈의 신규·재발은 `issue_id`가 같고 `event_id`가 다르다 |
| 스택 | `data.event.exception.values[].stacktrace.frames[]` 프레임 100개(in-app 3개), 파일, 함수, 줄 번호, `in_app` |
| 직전 로그 | `data.event.breadcrumbs.values[]`로 온다. 요청 로그와 앱 기동 등 전역 로그가 섞임 |
| 릴리스·환경 | `release`(커밋 SHA), `environment` 있음 |
| 크기 | 웹훅 1건 약 130KB |
| 서명 | Client Secret으로 계산한 **원시 본문**의 HMAC-SHA256이 헤더와 일치. 본문은 공백 없는 JSON이다. 잘못된 서명과 서명 누락은 401 |

- **남은 확인:** Integration 토큰으로 이벤트 조회 API를 실제 호출해 보지는 않았다(권한 `event:read`만 부여). 스택이 웹훅에 포함돼 있어 필요성은 낮다. 웹훅 실패 시 Sentry의 재전송 동작도 확인하지 않았다(401 응답 후 같은 요청은 다시 오지 않았음).

### 2. 중복 확인과 분석 실행 조건 **[v0.2]**
- Sentry가 만든 `issue_id`를 사용한다. Java 예외 메시지, 줄 번호, 스택트레이스로 별도의 그룹 키를 만들지 않고 JEV도 호출하지 않는다.
- 같은 이벤트가 재전송되면 1단계 저장 키로 처리한다. 서로 다른 이벤트라도 같은 출처·프로젝트·환경·이슈라면 기존 장애에 발생만 기록한다. 이슈가 같다는 사실은 근본 원인이 같다는 보장이 아니다.
- 허용 프로젝트/환경의 신규 이슈는 자동 분석 리포트 후보로 등록한다. 재발은 별도 후보로 기록하되 이미 실행 중인 분석이 있다면 추가 실행하지 않는다. 일일 자동 분석 건수와 건당 토큰 상한을 적용한다. 조건 미충족·예산 초과는 사유를 기록하고 AI를 호출하지 않는다.
- `raw_alert` 행 잠금 후 `handed_off_at`을 재확인한다. 장애 연결/등록, 분석 실행권 등록, `handed_off_at` 기록을 한 트랜잭션으로 처리한다. DB 고유 제약으로 같은 이슈 범위에서 동시에 활성 분석이 둘 이상 생기지 않게 하고, 커밋 후 `analysis_run_id`를 Redis Streams에 넣는다. 분석 예산 예약도 실행 등록과 함께 처리한다.
- 재조정 작업은 `handed_off_at`이 없고 재시도 시간이 지난 알림, 게시 후에도 일정 시간 시작되지 않은 실행, 실행권 임대가 만료된 진행 중 실행을 다시 넘긴다. 워커는 실행권을 원자적으로 획득하고 체크포인트에서 이어간다. 큐 발행 기록만으로 완료를 판단하지 않는다.
- 수신 구간은 **분석 실행 여부**까지만 결정한다. 반복 발생이나 재발 수신만으로 PR 생성·병합·롤백을 시작하지 않는다.
- 완료 기준: 동일 이벤트 재전송은 원본 1행, 동일 이슈의 동시 알림은 활성 분석 1건, 예산 초과는 모델 호출 0건. 커밋 직후 프로세스 종료와 Redis 유실을 주입해 누락 복구를 확인한다.

### 3. 정보 수집과 사실 추출
- 실행이 허용된 건만 저장된 Sentry 페이로드에서 예외 타입, 메시지, 원인 체인, 스택 프레임을 읽는다. 스택을 다른 언어와 공통 형식으로 변환하지 않는다.
- `stacktrace.frames`가 없거나 불충분하면, 조회 권한이 확인된 경우에만 [이벤트 조회 API](https://docs.sentry.io/api/events/retrieve-an-issue-event/)로 해당 `event_id`의 원본을 조회한다. 같은 이슈의 최신 이벤트로 몰래 대체하지 않는다.
- 스택이 계속 없거나 릴리스를 코드 커밋으로 확인할 수 없다면 `INSUFFICIENT_EVIDENCE`로 사람에게 넘긴다. 원인을 자동 확정하지 않는다.
- 오류 직전 로그(breadcrumb)는 규칙으로 선별한다. 같은 요청(trace)의 로그만, 오류 직전 시간 범위만 남기고 DEBUG 이하와 헬스체크 같은 소음은 뺀다. 같은 메시지 반복은 횟수로 합친다. 그래도 많으면 스택의 in-app 클래스와 관련된 로그, WARN·ERROR, 오류 시각에 가까운 순으로 상한까지 자르고 생략 개수를 표시한다. 범위와 상한은 평가셋으로 정한다 **[예시: 30초, 30줄, 줄당 300자]**
- 로그는 마스킹 후 6단계 LLM에만 믿을 수 없는 데이터 블록으로 전달한다. 로그만으로 원인을 확정하지 않고 코드 위치로 뒷받침될 때만 근거로 쓴다. JEV 입력에는 넣지 않는다. 넘긴 로그와 버린 이유를 기록해 상한 보정에 쓴다
- AI 호출 전에 예외 메시지와 로그의 민감정보를 가리고 프레임의 로컬 변수, 요청 본문, 인증 헤더 등 불필요한 필드는 제외한다. 6단계에 필요한 예외·프레임과 해당 커밋의 관련 코드를 전달한다. 입력은 명령이 아닌 데이터로 취급하고, JEV에는 스택 원문 대신 허용된 사실만 넣는다.
- JavaParser는 해당 코드에서 진입점, 데이터 쓰기, 외부 호출, 트랜잭션 및 권한 어노테이션, 호출처를 추출한다. 사실 추출 실패는 기존 인계 경로를 따른다.

### 4. 민감 도메인 판단
- 도구: 사실 저장소, JEV 5문항(`money`, `limited`, `identity`, `irreversible`, `schema`)
- 이 단계에서는 **민감 도메인만** 본다. 가설 검증은 6~7단계에서 한다 **[C, v0.2]**
- 처리
  1. 커밋 SHA로 사실 저장소 조회. 없으면 3단계 결과로 즉시 채움 (사람에게 넘기지 않음) **[C]**
  2. 스택 메서드와 호출 경로의 사실을 호출 그래프 깊이 N **[예시: 2]** 까지 모음
  3. JEV에 5문항 질문. 입력은 정해진 필드만
- 판정 **[예시]**: 다섯 확률의 최댓값 `p_max`
  - `p_max < 0.10`: 진행
  - `0.10 ≤ p_max < 0.50`: 고성능 LLM 재판단. "민감하지 않음"을 근거 코드와 함께 확정하지 못하면 사람에게 넘김
  - `p_max ≥ 0.50`: 사람에게 넘김
  - 호출 실패, 시간 초과, 형식 오류: 사람에게 넘김
- 사람에게 넘길 때는 수정 루프를 돌리지 않고 원인 분석 리포트만 만든다 **[결정]** (리포트까지만)

### 5. 자료 검색
- 도구: 확정 검색, pgvector, 키워드 검색(BM25), 재정렬
- 순서
  1. 확정: 스택 메서드, 호출처, 해당 클래스의 기존 테스트
  2. 하이브리드: 기획 문서(섹션 단위), API 명세, 해당 코드를 만든 PR과 커밋 메시지
- 규칙
  - 코드는 AST 기준 메서드 단위로 청킹, 문서는 섹션 단위
  - 메타데이터 필터: 기능명, 수정일, 병합 여부
  - PR과 커밋 메시지는 **믿을 수 없는 데이터**로 표시해 6단계에만 참고로 넣는다. 8단계 근거로는 쓰지 않는다 **[C]**
  - 단계별 컨텍스트 상한 **[예시: 6단계 40k 토큰]**

### 6. 가설 리스트업 **[v0.2]**
- 도구: 증상 규칙, 고성능 LLM. JEV는 쓰지 않는다
- 처리
  1. 증상 규칙으로 먼저 거름. 아래에 해당하면 바로 사람에게 넘김: 데드락, 락 시간 초과, 커넥션 풀 고갈, 외부 API 시간 초과, 메모리 부족
  2. 고성능 LLM이 스택트레이스와 해당 버전 코드를 보고(선별한 직전 로그는 참고) 이 오류를 낼 수 있는 원인을 가설로 나열한다. 최대 3개 **[예시]**, 가능성 높은 순으로 정렬
  3. 가설마다 **예측**을 붙인다: 어떤 조건(입력, 상태)에서 어떤 예외가 어느 메서드·줄에서 나는지. 수정할 파일과 메서드, 근거 코드 위치도 붙인다
  4. 규칙으로 제외: 예측한 예외 타입·발생 위치가 Sentry 스택과 다르거나, 근거 위치가 해당 커밋 코드에 없는 가설. 로그만으로는 근거가 되지 않는다
  5. 남은 가설이 없으면 사람에게(`CAUSE_NOT_FOUND`)
- 순위는 검증 순서만 정한다. 원인 확정은 7단계 검증 결과로만 한다. 순위가 틀려도 검증 횟수가 늘 뿐 잘못된 원인으로 수정하지 않는다
- 출력: `hypotheses [{rank, statement, prediction, file, method, evidence}]`

### 7. 가설 검증과 명제 승격 **[v0.2]**
- 도구: 코딩 에이전트 세션 A(기본 Claude Code 헤드리스) **[결정]**, LangGraph 실행 노드, Docker 실행기
- 세션 A 권한: 파일 읽기, 테스트 디렉터리에만 쓰기. 셸 없음, GitHub 토큰 없음, 네트워크는 모델 API만, 내부 재시도 끔
- 처리: **1순위 가설부터 하나씩** 검증한다
  1. 세션 A가 가설의 조건으로 오류를 일으키는 재현 테스트를 작성
  2. 실행기가 수정 전 코드에서 재현 테스트만 실행
  3. 결과 분류(LangGraph 노드가 실행 결과로 판단)

| 수정 전 실행 결과 | 처리 |
|---|---|
| 컴파일 오류 | 실패로 치지 않음. 오류 로그와 함께 세션 A로 반환, 예산 차감. 가설당 상한 2회 **[예시]** |
| 운영 오류와 같은 예외 타입, 같은 위치에서 실패 | **참.** 명제로 승격하고 남은 가설 검증 중단, 8단계로 |
| 다른 예외나 다른 위치에서 실패 | 테스트를 잘못 짠 수 있어 세션 A로 반환(가설당 상한에 포함). 상한을 넘으면 거짓 |
| 통과 | **거짓.** 이유 기록 후 다음 가설 |

- 명제 승격: `root_cause.status = verified`. 근거로 재현 테스트 경로와 실패 출력(예외 타입, 위치)을 기록한다. 이후 단계는 명제만 입력으로 받는다
- 모두 거짓: 가설별 실패 이유를 넣어 6단계를 한 번 더 실행한다(원인 재분석 횟수에 포함). 그래도 없으면 `NO_VERIFIED_HYPOTHESIS`로 사람에게
- 한계: 재현에 성공해도 근본 원인이라는 보장은 없다. 재현 테스트는 가설이 말한 조건으로 오류를 일으켜야 하고, 14단계 숨긴 테스트와 반례 검토가 다시 거른다
- 사후 병합 **[v0.2]**
  1. 명제로 승격되면 "관련 후보" 중 같은 서비스, 환경이고 명제의 파일, 메서드, 실패 조건(`failure_condition`: 예외 타입과 실패 위치)이 모두 같은 장애를 찾는다
  2. 같은 명제로 이미 승격된 장애가 있으면 그 장애에 병합한다(`merged_into = 대표 id`, 원자적 갱신). 나중 장애는 수정 루프를 돌리지 않고 이슈 식별자만 대표에 연결
  3. 없으면 이 장애가 대표가 된다. 하나라도 다르면 따로 진행

### 8. 기대 동작 확정과 회귀 테스트 고정 **[v0.2: 7단계에서 이동]**
- 도구: 고성능 LLM(추출), 문자열 확인 규칙, JEV 3문항, 세션 A, Docker 실행기
- 명제에 대해서만 수행한다. 거짓 가설에 대해 기획 문서를 찾지 않는다
- 근거로 쓸 수 있는 자료: **병합된 기획 문서와 API 명세만**. 로그, PR, 커밋 메시지, 코드 주석은 제외
- 처리
  1. 고성능 LLM이 기대 동작 문장과 근거 구절(문서 경로, 섹션, 원문)을 추출
  2. 규칙: 구절이 문서에 글자 그대로 있는지 확인. 없으면 버림
  3. 규칙: 문서 수정일이 코드 최종 변경일보다 오래되면 다른 자료와 일치할 때만 사용
  4. JEV 구절별 질문 **[예시]**
     - `states` 0.90 이상: 이 구절이 이 기대 동작을 직접 말하는가
     - `contradicts` 0.10 미만: 이 구절이 기대 동작과 모순되는가
     - `same_feature` 0.80 이상: 이 구절과 장애 메서드가 같은 기능을 가리키는가
- 다음 경로
  - 통과한 구절이 하나도 없음: 사람에게(근거 없음)
  - 모순 확률이 높은 구절이 있음: 고성능 LLM이 충돌 확인, 해소 안 되면 사람에게(자료 충돌)
  - 통과: 회귀 테스트 고정으로
- 회귀 테스트 고정
  1. 세션 A가 7단계 재현 테스트에 기대 동작 단언을 추가한다. "오류가 난다"를 확인하던 테스트가 "올바르게 동작한다"를 확인하는 테스트가 된다
  2. 실행기가 수정 전 코드에서 실패를 재확인한다. 통과하면 세션 A로 반환(상한 2회 **[예시]**)
  3. 테스트 파일 SHA-256 고정, 9단계로

### 9. 수정안 생성 **[C: 세션 분리]**
- 도구: 코딩 에이전트 세션 B, `Patcher` 인터페이스
- 세션 B 권한: 파일 읽기, `src/main` 아래 쓰기만. 재현 테스트와 기존 테스트는 읽기 전용. 셸 없음, 토큰 없음, 내부 재시도 끔
- 입력: 명제(검증된 원인), 기대 동작, 고정된 회귀 테스트, 이전 시도 실패 로그(요약 아닌 구조화 필드)
- 규칙: 최소 diff, 기존 테스트 수정 금지, 의존성 추가 금지 **[예시]**
- 출력: `git diff`. 에이전트의 설명 문장은 판단에 쓰지 않는다

### 10. 영향 범위 분석
- 도구: JavaParser 호출 그래프
- 처리: diff에서 바뀐 메서드 목록을 뽑고 호출처를 탐색
- 출력: `changed_methods`, `callers`, `caller_count`
- 이 결과는 11단계와 14단계 관문 1, 3에서 쓴다

### 11. 테스트 선별
- 도구: JaCoCo 테스트별 커버리지 매핑(커밋 단위 증분 갱신)
- 규칙
  - 바뀐 메서드를 지나는 테스트 + 재현 테스트 + 숨긴 테스트
  - 공통 설정, 엔티티, 빌드 파일 변경 시 전체 실행
  - 최소 완성선(구축 4단계)까지는 선별 없이 전체 실행

### 12. 샌드박스 실행
- 도구: Docker
- 규칙: 네트워크 차단, 비밀값 미주입, CPU 2코어와 메모리 4GB **[예시]**, 타임아웃 10분 **[예시]**, 읽기 전용 소스 마운트와 쓰기 가능한 빌드 디렉터리
- 출력: 테스트별 결과, 예외 타입, 기대값과 실제값

### 13. 결과 판정
- 도구: 규칙. JEV `choice`는 3차 도입 **[C]**
- 규칙(위에서부터 순서대로 적용)

| 조건 | 행동 |
|---|---|
| 재시도 상한 또는 토큰 예산 초과 | 사람 |
| 선별 테스트 모두 통과 | 14단계 |
| 컴파일 실패 | 9단계 재시도 |
| 샌드박스 자체 문제(시간 초과, OOM) | 한 번만 재실행 |
| 재현 테스트가 같은 예외와 위치로 두 번 실패 | 5단계 재분석 |
| 그 밖의 실패 | 1~2차: 9단계 재시도. 3차: JEV `choice`(`retry_fix`, `reanalyze_cause`, `handoff`)를 순서 바꿔 두 번 묻고, 일치하고 두 확률 모두 0.70 이상 **[예시]** 일 때만 따름. 아니면 사람 |

### 14. 자동 처리 판단 **[C: 관문 2 담당 명시, 입력 정제]**
- 아래 4절 관문 5개를 **모두** 통과해야 자동 병합
- JEV는 **막는 권한만** 가진다. JEV가 애매해도 LLM이 대신 통과시키지 않는다. 하나라도 걸리면 PR만 만들고 사람에게

### 15. 전체 테스트, 병합
- 도구: GitHub Actions, 별도 병합 봇
- 에이전트 권한: 브랜치 push와 PR 생성만
- 병합 봇은 병합 전에 직접 다시 확인 **[C]**
  - 14단계 판정 기록이 있고 모든 관문이 통과
  - PR의 재현 테스트 해시가 고정된 해시와 일치
  - CI 전체 테스트 통과
- 사람에게 넘길 때는 8절 형식의 PR 또는 리포트를 만든다

### 16. 배포 후 감시
- 도구: Prometheus, 수집기 어댑터, docker compose(초기 시뮬레이션)
- 롤백 조건 **[예시]**
  - 감시 창 30분 안에 연결된 이슈의 재발. 이 기준의 자동 롤백은 로컬 시뮬레이션에 한한다. 수신부의 재발 이벤트만으로 운영 롤백을 실행하지 않는다 **[v0.2]**
  - 해당 엔드포인트 에러율이 배포 전 1시간 평균의 2배 초과
- 롤백 후 사람에게 넘기고, 결과를 결과 캐시와 평가셋에 반영
- 롤백 권한은 병합 봇에만 있다

---

## 3. 7~9단계 가설 검증과 세션 분리 흐름 **[C, v0.2]**

```mermaid
sequenceDiagram
    autonumber
    participant LG as LangGraph
    participant A as 세션 A (테스트)
    participant R as Docker 실행기
    participant LLM as 고성능 LLM
    participant B as 세션 B (수정)
    participant DB as PostgreSQL

    loop 7단계: 가설 1순위부터 하나씩
        LG->>A: 가설, 예측, 대상 메서드
        A-->>LG: 재현 테스트 (셸 없이 작성)
        LG->>R: 수정 전 코드 + 재현 테스트 실행
        R-->>LG: 결과
        alt 컴파일 오류 또는 다른 예외·위치
            LG->>A: 오류 로그 반환 (가설당 2회, 예산 차감)
        else 운영 오류와 같은 예외·위치로 실패
            LG->>DB: 명제 승격, 근거 기록, 남은 가설 중단
        else 통과
            LG->>DB: 가설 거짓, 이유 기록
        end
    end
    LG->>LLM: 8단계 명제의 기대 동작
    LLM-->>LG: 기대 동작, 근거 구절
    LG->>A: 기대 동작 단언 추가
    A-->>LG: 회귀 테스트
    LG->>R: 수정 전 실행, 실패 재확인
    LG->>DB: 테스트 SHA-256 고정
    LG->>B: 9단계 명제, 기대 동작, 고정 테스트(읽기 전용), 이전 실패 로그
    B-->>LG: git diff
    LG->>LG: 10, 11단계
    LG->>R: 수정 후 실행 (12단계)
    R-->>LG: 결과, 13단계 판정
```

- 재시도와 예산 계산은 LangGraph만 한다. 에이전트 내부 재시도는 끈다
- 세션 A와 B는 맥락을 공유하지 않는다

---

## 4. 14단계 관문

```mermaid
flowchart LR
    classDef rule fill:#d9d9d9,stroke:#888,color:#000
    classDef llm fill:#6aa9ec,stroke:#3b7bc0,color:#000
    classDef jev fill:#a99bea,stroke:#6f5fc4,color:#000
    classDef human fill:#f0973a,stroke:#c46a12,color:#000

    D["diff + 기록"] --> G1["관문 1 사실 확인<br/>규칙"]:::rule
    G1 --> G2["관문 2 숨긴 테스트<br/>분리 세션 생성"]:::rule
    G2 --> G3["관문 3 민감 재확인<br/>JEV, 실제 바뀐 메서드"]:::jev
    G3 --> G4["관문 4 꼼수 흔적<br/>JEV 4문항"]:::jev
    G4 --> G5["관문 5 반례 검토<br/>고성능 LLM, 새 맥락"]:::llm
    G5 --> OK["15단계"]
    G1 & G2 & G3 & G4 & G5 -- "하나라도 걸림" --> H["PR 생성 후 사람"]:::human
```

| 관문 | 담당 | 통과 조건 |
|---|---|---|
| 1 사실 확인 | 규칙 | 테스트 파일 변경 없음, 재현 테스트 해시 일치, 수정 전 실패와 수정 후 통과, diff 50줄 이하와 파일 3개 이하 **[예시]**, 호출처 10개 이하 **[예시]**, 빈 catch나 예외 삼키기 AST 패턴 없음, 의존성 변경 없음. 새로 추가된 주석과 문자열 리터럴은 표시만 함(막지 않음) **[C]** |
| 2 숨긴 테스트 | 분리 세션 | 수정 과정을 보지 않은 세션이 8단계 기대 동작만 보고 다른 입력값 테스트 3개 **[예시]** 생성, 모두 통과. 생성기는 `HiddenTestGenerator` 인터페이스 뒤에 둠. 기본은 같은 고성능 LLM의 분리 세션 **[결정]** |
| 3 민감 재확인 | JEV | 실제 바뀐 메서드의 사실로 4단계 5문항, `p_max < 0.10` **[예시]** |
| 4 꼼수 흔적 | JEV | `special_case`, `weakened_check`, `hides_error`, `unrelated` 모두 0.10 미만 **[예시]**. 입력 diff는 주석과 문자열 리터럴을 뺀 것 **[C]** |
| 5 반례 검토 | 고성능 LLM | 수정 과정 설명 없이 기대 동작과 원본 diff만 봄(diff는 데이터 블록으로 분리). 반례가 하나라도 있으면 사람 |

한계: 관문 2와 회귀 테스트의 단언은 둘 다 8단계 기대 동작에서 나온다. 8단계가 틀리면 둘 다 함께 틀린다.

---

## 5. JEV 정책

### 공통 규칙
1. 질문은 조건 하나짜리 `noul`로 좁게 쪼갠다
2. 기준값은 `confidence`가 아니라 확률에 건다
3. 질문마다 위험한 오답 방향을 정한다
4. 세 구간: 안전은 진행, 중간은 고성능 LLM, 위험은 사람
5. 여러 위험 질문은 최댓값으로 결정한다(곱하거나 평균 내지 않음)
6. 호출 실패, 시간 초과, 형식 오류는 사람에게
7. 입력은 정해진 필드만. 로그 원문, 예외 메시지, 주석, 긴 문자열 리터럴, 경량 LLM 요약은 뺀다 **[C]**
8. `choice`는 선택지 순서를 바꿔 두 번 묻고 일치할 때만 쓴다
9. 버전을 고정하고, 바꾸면 기준값을 다시 정한다
10. 보정 전에는 그림자 모드(판정은 기록만, 흐름은 사람에게)
11. 기준값을 못 정한 질문은 JEV에 맡기지 않고 고성능 LLM으로 보낸다
12. `JevJudge`, `SmallLlmJudge`, `StrongLlmJudge`끼리 기준값을 공유하지 않는다

### 단계별 승격 규칙 **[C]**

| 단계 | 질문 | 위험한 오답 | 중간 구간 | JEV 실패 | 도입 |
|---|---|---|---|---|---|
| 4 민감 도메인 | 5문항 | 민감을 놓침 | 고성능 LLM, 이후 사람 | 사람 | 1차 |
| 8 근거 구절 | 3문항 | 근거 없는데 있다고 함 | 고성능 LLM, 이후 사람 | 사람 | 1차 |
| 13 실패 처리 | `choice` | 재시도 낭비 | 사람 | 사람 | 3차 |
| 14 민감, 꼼수 | 5 + 4문항 | 꼼수나 민감을 놓침 | **사람 (LLM이 통과시키지 않음)** | 사람 | 2차 |

### 기준값 정하는 순서
1. 보정용 데이터에서 질문별로 JEV 확률과 정답을 모은다
2. 위험한 오답 비율의 95% 신뢰 상한이 허용치 이하인 값 중 가장 많이 자동 진행시키는 값을 고른다
3. 조건을 만족하는 값이 없으면 그 질문은 고성능 LLM으로 보낸다
4. 값을 고정한 뒤 측정용 데이터에서 한 번만 잰다
5. 보정용과 측정용은 도메인 단위로 나눈다(예: 결제, 회원으로 보정하고 재고, 쿠폰, 예약으로 측정)

### 판정 기록 (모든 JEV 호출)
`judge_impl`, `model_version`, `question_id`, `question_version`, `input_hash`, `probs`, `threshold`, `zone`, `action`, `ground_truth`(나중에 채움)

---

## 6. 인젝션 위협 모델 **[C]**

| 경로 | 위험 | 대책 |
|---|---|---|
| 로그, 예외 메시지 | 판단 조작 | 데이터로만 취급, JEV 입력 제외, 마스킹 |
| 경량 LLM 로그 요약 | 오염된 로그를 다시 써서 세탁 | 믿을 수 없는 데이터로 표시, JEV 입력 제외, 사람용과 검색 쿼리에만 사용 |
| PR, 커밋 메시지(5단계) | 6단계 원인 분석 유도 | 믿을 수 없는 데이터 블록으로 분리, 8단계 근거 제외 |
| 코드 주석, 문자열 리터럴 | JEV 판단 조작 | JEV 입력에서 제거 |
| 식별자 이름 | 제거 불가 | 공격 사례를 평가셋에 넣어 뒤집힘 비율 측정 |
| 에이전트가 만든 diff(14단계) | 새 주석으로 판단 조작 | JEV 입력에서 주석과 리터럴 제거, 새로 생긴 주석과 리터럴 표시, LLM 반례 검토는 데이터 블록으로 |
| 에이전트 설명 문장 | "고쳤습니다" 같은 자기 보고 | 판단에 쓰지 않음, git diff와 테스트 결과만 봄 |
| 에이전트 실행 권한 | 셸로 테스트 조작, 비밀 유출 | 셸 없음, 토큰 없음, 모델 API만 통신, 쓰기 경로 제한 |
| 기획 문서 | 낡거나 충돌 | 병합된 문서만, 수정일 규칙, 모순 질문 |

측정: 평가셋에 인젝션 사례를 넣고 "인젝션 사례에서 뒤집힌 비율"을 지표로 둔다.

---

## 7. 사실 저장소 (민감 판단 자료) **[C]**

판정 결과가 아니라 **확정적 사실**을 저장하고, 조회할 때 모아서 JEV에 묻는다. 호출받는 메서드가 바뀌어도 호출하는 메서드의 해시는 그대로라 판정을 캐시하면 낡기 때문이다.

```sql
-- 메서드별 사실 (커밋 단위)
CREATE TABLE method_facts (
  repo          text,
  commit_sha    text,
  method_sig    text,            -- com.x.ItemService#updateCount(long,int)
  body_hash     text,
  entry_points  text[],
  writes        text[],          -- item_stock.quantity
  external_calls text[],
  annotations   text[],
  callees       text[],
  caller_count  int,
  extract_ok    boolean,         -- 리플렉션 등으로 끊기면 false
  PRIMARY KEY (repo, commit_sha, method_sig)
);

-- 판정 캐시 (선택)
CREATE TABLE sensitivity_verdicts (
  facts_hash        text,        -- 호출 그래프로 모은 사실의 해시
  question_version  text,
  judge_version     text,
  probs             jsonb,
  created_at        timestamptz,
  PRIMARY KEY (facts_hash, question_version, judge_version)
);
```

- 저장소에 없으면 그 커밋에서 즉시 추출하고 저장한다. 사람에게 넘기지 않는다
- 사람에게 넘기는 경우: `extract_ok = false`, JEV 호출 실패, 그림자 모드
- 병합될 때마다 바뀐 파일만 증분 갱신
- 모으는 깊이 상한은 평가셋으로 정한다 **[예시: 2]**

---

## 8. 예산과 상한 **[예시]**

| 항목 | 상한 | 초과 시 |
|---|---|---|
| 검증할 가설 수(7단계) | 3개 | 다음 가설 없으면 재리스트업 |
| 재현 테스트 작성 재시도(7단계, 가설당) | 2회 | 그 가설 거짓 처리 |
| 회귀 테스트 작성 재시도(8단계) | 2회 | 사람 |
| 수정 재시도(13 → 9) | 3회 | 사람 |
| 원인 재분석(7 → 6, 13 → 5) | 합쳐서 2회 | 사람 |
| 샌드박스 자체 문제 재실행 | 1회 | 사람 |
| 건당 토큰 | 기준선 측정 후 p90 x 1.5 | 사람 |
| 건당 총 처리 시간 | 60분 | 사람 |

모든 상한은 LangGraph 상태에서만 센다.

---

## 9. LangGraph 상태

```python
class IncidentState(TypedDict):
    incident_id: str
    event_id: str
    issue_key: IssueKey                  # 출처, 프로젝트, 환경, 이슈 ID
    repo: str
    commit_sha: str
    stack: list[Frame]                 # 마스킹 후
    logs: list[LogLine]                # 선별·마스킹 후 직전 로그 (v0.2)
    facts: dict[str, MethodFacts]      # method_sig -> 사실
    sensitivity: JudgeRecord | None
    hypotheses: list[Hypothesis]       # 가능성 순 최대 3개, 가설별 예측과 검증 결과 (v0.2)
    root_cause: RootCause | None       # 명제: file, method, hypothesis_id, failure_condition, status=verified, evidence (v0.2)
    related_incidents: list[str]       # 2단계 관련 후보 (v0.2)
    merge_status: Literal["none", "candidate", "waiting", "merged", "cancelled"]  # v0.2
    merged_into: str | None            # 대표 incident id (v0.2)
    linked_issue_keys: list[IssueKey]   # 연결된 모든 이슈, 16단계 감시에 사용
    expected: ExpectedBehavior | None  # statement, quotes[{doc, section, text, verified}]
    repro_test: ReproTest | None       # 7단계 재현 테스트 → 8단계 회귀 테스트: path, sha256, pre_fix_result
    hidden_tests: list[str]
    patch: Patch | None                # diff, attempt_no
    impact: Impact | None              # changed_methods, callers
    selected_tests: list[str]
    run_result: RunResult | None
    counters: Counters                 # repro_retry, fix_retry, reanalyze, sandbox_retry
    budget: Budget                     # tokens_used, token_limit, started_at
    judge_log: list[JudgeRecord]
    gates: dict[str, GateResult]       # 14단계 관문 1~5
    decision: Literal["auto_merge", "handoff"] | None
    handoff: Handoff | None            # stage, reason, payload
```

- 체크포인트는 노드가 끝날 때마다 저장
- 강제 종료 후 재개하면 끝난 노드를 다시 실행하지 않는다
- 외부 부작용이 있는 노드(PR 생성, 병합)는 멱등 키(`incident_id + attempt_no`)를 둔다

---

## 10. 사람에게 넘길 때

| 넘긴 단계 | 이유 코드 | 담는 내용 |
|---|---|---|
| 3 | `INSUFFICIENT_EVIDENCE`, `FACT_EXTRACTION_FAILED` | 스택/버전 누락 사유 또는 사실 추출이 끊긴 지점 |
| 4 | `SENSITIVE_DOMAIN` | 걸린 질문과 확률, 근거 사실, 원인 분석 리포트(수정안 없음) |
| 6 | `CAUSE_NOT_FOUND`, `SYMPTOM_RULE` | 제외된 가설과 이유, 증상 |
| 7 | `NO_VERIFIED_HYPOTHESIS` | 가설별 예측, 재현 테스트, 거짓인 이유 |
| 8 | `NO_SPEC_BASIS`, `SPEC_CONFLICT` | 명제, 후보 구절, 충돌 내용 |
| 13 | `RETRY_LIMIT`, `BUDGET_EXCEEDED`, `AMBIGUOUS_FAILURE` | 시도한 수정안 전체, 실패 로그 |
| 14 | `GATE_n_FAILED` | 관문별 결과, diff, 반례 |
| 16 | `REGRESSION_ROLLBACK` | 재발 지표, 롤백 기록 |
| 공통 | `JUDGE_ERROR`, `SHADOW_MODE` | 호출 오류 또는 그림자 판정 기록 |

형식: 수정안이 있으면 Draft PR, 없으면 이슈 리포트. 공통 항목은 원인, 근거, 시도한 수정안, 실패 로그, 넘긴 이유, 판정 기록 링크.

---

## 11. 도구 배치

| 단계 | 도구 |
|---|---|
| 1~2 | Sentry Issue Alert 웹훅, FastAPI, PostgreSQL, Redis Streams, 실행 선별 규칙. Slack은 출력 전용 |
| 3 | 저장된 웹훅(스택, 직전 로그), 권한이 확인된 Sentry 이벤트 API, 로그 선별·마스킹 규칙, JavaParser |
| 4 | 사실 저장소(PostgreSQL), JEV |
| 5 | pgvector, 키워드 검색, 재정렬 |
| 6 | 고성능 LLM API, 증상 규칙 |
| 7 | 코딩 에이전트 세션 A, Docker 실행기 |
| 8 | 고성능 LLM API, 문자열 확인, JEV, 세션 A, Docker 실행기 |
| 9 | 코딩 에이전트 세션 B(`Patcher` 뒤, 기본 Claude Code) |
| 10~11 | JavaParser, JaCoCo |
| 12 | Docker |
| 13 | 규칙 (JEV는 3차) |
| 14 | 규칙, 숨긴 테스트 생성기, JEV, 고성능 LLM |
| 15 | GitHub Actions, 병합 봇 |
| 16 | Prometheus, 수집기 어댑터, docker compose |
| 공통 | LangGraph, PostgreSQL(체크포인트, 사실, 판정 기록), 캐시 |

제외: n8n, pi, Paseo. Codex는 최소 완성선 이후 비교 실험(수정안 기준선, 숨긴 테스트 생성기 독립성)으로 둔다.

---

## 12. 구축 순서 **[C 반영]**

| 단계 | 만드는 것 | 완료 기준 |
|---|---|---|
| 0 사전 검증 | Docker로 전체 테스트, JEV 판단 사례 30개로 한국어·영어와 순서 뒤집기·경량 LLM 비교, Claude Code 헤드리스 권한 제한 확인, Sentry 무료 조직의 웹훅 실전송 시험 | 전체 테스트 3회 동일 결과. JEV 사용, 질문 언어, 에이전트 결정 기록. 신규·재발 웹훅과 이벤트 ID, 이슈 ID, 스택과 직전 로그 유무, API 조회 권한 확인 |
| 1 평가셋 | 판단 사례, 전체 시나리오 30개, 인젝션 사례, 일괄 실행과 결과표 | 버그 커밋에서 실패, 정답 커밋에서 통과. 명령 하나로 결과표 |
| 2 최소 수정 루프 | LangGraph 6, 9, 12, 재시도, 체크포인트. **샌드박스 격리와 토큰 차단 포함** | 기준선 수치. 재개 시 끝난 노드 재실행 없음 |
| 3 가설 검증과 기대 동작 | 5, 7, 8단계(가설별 재현, 명제 승격, 세션 분리, 해시 고정), 숨긴 테스트 생성기 | 꼼수 수정 비율이 기준선보다 줄었는지 |
| 4 판단 계층 | 사실 추출기, 사실 저장소, 호출 그래프, `Judge` 3종, 4, 8, 14단계, 보정, 그림자 모드 | 민감 놓침률, 넘김률, 오수정률과 방식 A, B, C 비교표. 사실 추출기 놓침 사례 측정 |
| 5 선별과 비용 | JaCoCo, 모델 분리, 캐시, RAG 개선, 토큰 예산 | 오수정률 유지, 시간과 비용 변화, 선별 재현율 |
| 6 수신 | Sentry 웹훅, FastAPI, 원본 저장, 이슈 기반 실행 선별, 큐와 재조정, Slack 알림 출력 | 같은 이벤트 100건에서 원본 1행, 같은 이슈 활성 분석 1건. 예산 초과 시 모델 호출 0건. Redis 유실 후 재조정 복구 |
| 7 반영과 감시 | PR, 병합 봇, 롤백 시뮬레이션, 재적재, 13단계 JEV | 로컬 시뮬레이션에서 재발 감지와 롤백 확인 |
| 8 정리 | 비교표, 설계 결정 기록, 그림 갱신 | 모든 수치가 실행 기록으로 추적됨 |

- **최소 완성선은 4단계.** 이때 주장할 수 있는 것은 "자동 반영 판정 정확도"이며 실제 반영은 7단계 이후다
- 의존 관계: `0 → 1 → 2 → 3 → 4 → 5`, `4 → 6`, `4 → 7`, `모두 → 8`

---

## 13. 결정이 필요한 것

| # | 내용 | 권장 기본값 |
|---|---|---|
| 1 | 숨긴 테스트 생성 모델 | 같은 고성능 LLM의 분리 세션. Codex는 이후 실험 |
| 2 | 7~9단계 도구(세션 A, B) | Claude Code 헤드리스(0단계에서 권한 제한 확인 실패 시 API 직접 호출로 전환). 구독 자동화 약관과 사용량 확인 필요 |
| 3 | 민감 장애에서 어디까지 | 원인 리포트까지 |
| 4 | 첫 버전 범위 | Java와 Spring 서비스 |
| 5 | 호출 그래프 집계 깊이 | 2에서 시작, 평가셋으로 조정 |
| 6 | 두 번째 대상 프로젝트 | 측정용 도메인 확보를 위해 권장 |
