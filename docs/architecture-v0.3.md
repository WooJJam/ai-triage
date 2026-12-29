# 아키텍처 v0.3: 검증 가능한 AI 장애 자동 대응 시스템

- 작성일: 2026-12-14
- 상태: 시스템은 설계 단계. 검증 대상 앱(NDGL)의 Sentry SDK 연동, 직전 로그, 릴리스 주입, Sentry → FastAPI 웹훅 실전송까지 확인했다
- 이전 버전: `architecture-v0.2.md`

## v0.3 변경 사항
| 범위 | 변경 |
|---|---|
| 단계 구성 | 16단계로 다시 번호를 매김. 장애 유형 분류와 민감 도메인 선판단(v0.2 4단계)을 없앰 |
| 라벨 없음 | 규칙이든 JEV든 장애 유형 라벨을 달지 않는다. 추측 하나를 결론처럼 확정해 다른 원인을 확인할 기회를 없애기 때문이다. 원인 후보는 모두 가설로 남기고 실행 결과로 가린다 |
| 가설 | 가설마다 `reproducible_in_code`를 붙인다. 코드로 재현할 수 없는 가설(인프라, 드라이버 등)은 건너뛰기만 하고 멈추지 않는다. 증상 규칙(v0.2 6단계)은 삭제 |
| 가설 검증 | 재현 테스트를 한 번 실행하고, 결과물로 전제 단언 → 커버리지 → 예외 비교 순으로 판정한다. "거짓"은 조건을 만들었고 그 줄까지 실행했는데 오류가 안 났을 때만 |
| 민감 판단 | 원인이 확정된 뒤(7단계) 고칠 곳의 코드를 보고 고성능 LLM이 판단한다. 근거 위치는 규칙으로 확인 |
| JEV 위치 | 8단계 근거 구절 판정, 14단계 꼼수 흔적에만 쓴다. 2, 4, 13단계와 민감 판단에서 뺐다 |
| 자료 검색 | 재정렬은 JEV가 아니라 재정렬 전용 모델 |
| LLM 연쇄 제거 | 8단계 자료 충돌 LLM 재확인 삭제(사람에게). v0.2 14단계 반례 검토(LLM)는 숨긴 테스트에 합침 |
| 관문 | 4개를 동시에 실행하고 LangGraph 합류 노드에서 모은다. PoC에서는 막지 않고 결과를 PR에 붙이며, 사람의 병합, 거절과 비교해 자동 반영 판정 정확도를 잰다 |
| 수신 | 원본을 먼저 저장하고, 새로 저장된 알림일 때만 Slack 장애 알림을 보낸다. Slack은 FastAPI가 보낸다 |

- 표기
  - **[예시]** 출발점으로 둔 숫자. 평가셋으로 보정하기 전에는 자동 반영에 쓰지 않는다
  - **[결정]** 아직 사람이 정해야 하는 부분. 괄호 안은 권장 기본값

---

## 1. 한눈에 보기

이미지
- 처리 흐름: `images/v0.3/arch-overview.png`
- 시스템 구성: `images/v0.3/arch-system.png`
- 실행 주체별 시퀀스: `images/v0.3/seq-actors.png`
- 세부: `images/v0.3/verify-hypothesis.png`(6단계 판정), `images/v0.3/gates.png`(14단계 관문)

### 처리 흐름

```mermaid
flowchart LR
    classDef fastapi fill:#05998b,stroke:#03695f,color:#fff
    classDef rule fill:#d9d9d9,stroke:#888,color:#000
    classDef jev fill:#a99bea,stroke:#6f5fc4,color:#000
    classDef llm fill:#6aa9ec,stroke:#3b7bc0,color:#000
    classDef agent fill:#2f4b9a,stroke:#1b2f6b,color:#fff
    classDef human fill:#f0973a,stroke:#c46a12,color:#000
    classDef stop fill:#fde2c4,stroke:#c46a12,color:#000

    subgraph LEG["범례"]
        direction TB
        L1["FastAPI"]:::fastapi
        L2["규칙 (워커의 코드)"]:::rule
        L3["JEV (판단 모델)"]:::jev
        L4["고성능 LLM"]:::llm
        L5["코딩 에이전트"]:::agent
        L6["사람"]:::human
        L7["사람에게 넘김"]:::stop
    end

    subgraph P1["① 받기 (1~3)"]
        direction TB
        A1["1 웹훅 수신, 원본 저장<br/>새 알림이면 Slack 알림"]:::fastapi
        A2["2 같은 이슈 분석 중이면 발생만 기록<br/>예산 확인"]:::fastapi
        A3["3 스택, 직전 로그, 코드 사실 모으기"]:::rule
        A1 --> A2 --> A3
    end

    subgraph P2["② 원인 확정 (4~6)"]
        direction TB
        B0["4 자료 검색"]:::rule
        B1["5 가설 나열<br/>가능성 순, 재현 가능 여부"]:::llm
        B2["6 재현 가능한 가설만 1순위부터<br/>재현 테스트 작성"]:::agent
        B3["6 실행 결과 판정<br/>전제 → 커버리지 → 예외"]:::rule
        B4["참인 가설 = 명제"]:::rule
        B0 --> B1 --> B2 --> B3 --> B4
        B3 -. "거짓: 다음 가설" .-> B2
    end

    subgraph P3["③ 수정 (7~13)"]
        direction TB
        C1["7 고칠 곳이 민감한가"]:::llm
        C2["8 기대 동작 추출"]:::llm
        C3["8 근거 구절 판정"]:::jev
        C4["8 회귀 테스트 고정"]:::agent
        C5["9 코드 수정"]:::agent
        C6["10~13 영향 범위, 테스트 선별,<br/>실행, 판정"]:::rule
        C1 --> C2 --> C3 --> C4 --> C5 --> C6
        C6 -. "실패: 재시도" .-> C5
    end

    subgraph P4["④ 반영 (14~16)"]
        direction TB
        G1["사실 확인"]:::rule
        G2["숨긴 테스트"]:::llm
        G3["민감 재확인"]:::rule
        G4["꼼수 흔적"]:::jev
        G5["14 관문 결과 취합"]:::rule
        D1["15 PR 생성, 관문 결과 첨부"]:::rule
        D2["사람이 병합 또는 거절"]:::human
        D3["판정과 병합 여부 기록"]:::rule
        D4["16 배포 후 감시"]:::rule
        G1 & G2 & G3 & G4 --> G5 --> D1 --> D2 --> D3 --> D4
    end

    P1 --> P2 --> P3 --> P4

    X1["사람에게<br/>근거 부족"]:::stop
    X2["사람에게<br/>참인 가설 없음<br/>미검증 후보 포함"]:::stop
    X3["사람에게<br/>민감한 곳, 문서 근거 없음,<br/>재시도 초과"]:::stop
    P1 -.-> X1
    P2 -.-> X2
    P3 -.-> X3
```

- 회색 "규칙"은 AI를 쓰지 않는 코드다. 워커 프로세스(Python) 안에서 돌고, Java 분석은 JavaParser JAR, 테스트는 Docker 실행기에 맡긴다
- 3~15단계는 LangGraph가 상태, 분기, 루프를 관리하고 PostgreSQL 체크포인트에서 재개한다
- **PoC 기본 모드:** 수정과 PR까지 자동으로 진행하고 병합은 사람이 한다. 관문은 막지 않고 결과만 기록한다. 자동 병합과 롤백은 로컬 시뮬레이션으로만 시험한다

### 시스템 구성

```mermaid
flowchart LR
    classDef ext fill:#fff,stroke:#000,color:#000
    classDef sentry fill:#362d59,stroke:#1f1a33,color:#fff
    classDef fastapi fill:#05998b,stroke:#03695f,color:#fff
    classDef lg fill:#d9d9d9,stroke:#888,color:#000
    classDef store fill:#eee,stroke:#888,color:#000
    classDef ai fill:#6aa9ec,stroke:#3b7bc0,color:#000
    classDef human fill:#f0973a,stroke:#c46a12,color:#000

    subgraph LEG["범례"]
        direction TB
        L1["Sentry"]:::sentry
        L2["FastAPI"]:::fastapi
        L3["우리 시스템 (워커, 실행기)"]:::lg
        L4["저장소"]:::store
        L5["AI"]:::ai
        L6["사람"]:::human
        L7["외부 서비스"]:::ext
    end

    SVC["대상 서비스<br/>Spring Boot"]:::ext
    SEN["Sentry"]:::sentry
    API["FastAPI<br/>수신, 선별, 재개 요청"]:::fastapi
    RQ[("Redis Streams<br/>작업 큐")]:::store
    WK["워커<br/>LangGraph, 규칙"]:::lg
    JP["JavaParser JAR"]:::lg
    PG[("PostgreSQL<br/>원본, 체크포인트,<br/>사실, 판정 기록")]:::store
    RUN["Docker 실행기<br/>테스트 실행"]:::lg
    AIs["AI<br/>고성능 LLM, JEV,<br/>재정렬 모델, 코딩 에이전트"]:::ai
    GH["GitHub<br/>PR, Actions"]:::ext
    SLK["Slack"]:::ext
    H["개발자"]:::human

    SVC -- "오류 전송" --> SEN
    SEN -- "웹훅" --> API
    API -- "원본 저장" --> PG
    API -- "장애 알림" --> SLK
    API -- "분석, 재개 작업" --> RQ
    RQ --> WK
    WK <-- "상태 저장, 복원" --> PG
    WK <-- "사실 추출, 영향 범위" --> JP
    WK <-- "가설, 판단, 코드 작성" --> AIs
    WK <-- "재현, 수정 테스트" --> RUN
    WK -- "PR" --> GH
    WK -- "결과, 넘김 리포트" --> SLK
    SLK --> H
    H -- "병합 또는 거절" --> GH
    GH -- "PR 이벤트 웹훅" --> API
```

### 판단 주체 원칙

| 판단 성격 | 담당 | 예 |
|---|---|---|
| 사실 확인으로 끝남 | 규칙 | 가설 참, 거짓(재현 결과), 테스트 통과, diff 크기, 해시 일치, 재시도 횟수, 근거 위치 존재 |
| 선택지가 정해지고 글에 드러남 | JEV | 근거 구절, 꼼수 흔적 |
| 추론이 필요함 | 고성능 LLM | 가설 생성, 고칠 곳의 민감 판단, 기대 동작 추출, 숨긴 테스트 생성 |
| 위 셋이 확정하지 못함 | 사람 | 넘김 리포트, PR 리뷰 |

- 확률과 순위는 **순서만** 정한다. 결론은 실행 결과나 규칙으로만 낸다
- LLM의 출력을 다른 LLM의 의견으로 검증하지 않는다. 실행 결과나 규칙으로 검증한다

---

## 1-1. 실행 주체별 시퀀스

누가 누구를 어떤 순서로 부르는지 보여준다. 숫자와 조건은 2절에 있다.

```mermaid
sequenceDiagram
    autonumber
    participant SE as Sentry
    participant API as FastAPI
    participant PG as PostgreSQL
    participant RQ as Redis
    participant W as 워커 (LangGraph, 규칙)
    participant JP as JavaParser JAR
    participant JEV as JEV API
    participant LLM as LLM API
    participant AG as 코딩 에이전트
    participant RUN as Docker 실행기
    participant GH as GitHub
    participant SL as Slack
    actor DEV as 개발자

    Note over SE,RQ: ① 받기
    SE->>API: Issue Alert 웹훅
    API->>API: 서명 검증
    API->>PG: 원본 저장, 커밋 (고유 제약으로 중복 판정)
    API-->>SE: 2xx
    opt 새로 저장된 알림
        API->>SL: 장애 알림 (응답과 따로)
    end
    API->>PG: 중복, 예산 확인, 분석 실행권 등록
    API->>RQ: 분석 작업 등록
    RQ->>W: 작업 전달
    W->>PG: 원본 읽기
    W->>W: 스택 추출, 직전 로그 선별, 마스킹, 커밋 체크아웃
    W->>JP: 스택 메서드 사실 추출
    JP-->>W: 진입점, 쓰는 테이블, 외부 호출, 어노테이션, 호출처

    Note over W,RUN: ② 원인 확정
    W->>W: 자료 검색 (확정 검색, 하이브리드, 재정렬 모델)
    W->>LLM: 스택, 코드, 직전 로그, 자료
    LLM-->>W: 가설 목록 (가능성 순, 예측, 재현 가능 여부)
    W->>W: 예측이 스택과 다르거나 근거 위치가 없는 가설 제외
    loop 재현 가능한 가설, 1순위부터
        W->>AG: 가설로 재현 테스트 작성 (세션 A)
        AG-->>W: 테스트 파일
        W->>W: 실행 전 검사 (전제 단언, 예측 메서드 호출)
        W->>RUN: 수정 전 코드로 1회 실행 (커버리지 켬)
        RUN-->>W: 테스트 결과, 예외, 커버리지
        W->>W: 전제 → 커버리지 → 예외 순 판정, 참이면 명제 승격
    end

    Note over W,RUN: ③ 수정
    W->>LLM: 명제, 고칠 메서드와 호출처 코드, 사실
    LLM-->>W: 민감 여부, 근거 위치
    W->>W: 근거 위치가 코드에 있는지 확인
    opt 민감 또는 근거 확인 실패
        W->>SL: 검증된 원인 리포트, 종료
    end
    W->>LLM: 기대 동작, 근거 구절
    LLM-->>W: 문장, 구절
    W->>W: 구절이 문서에 그대로 있는지 확인
    W->>JEV: 구절별 판정
    JEV-->>W: 확률
    W->>AG: 기대 동작 단언 추가 (세션 A)
    W->>RUN: 수정 전 실패 재확인
    W->>W: 회귀 테스트 해시 고정
    loop 통과할 때까지 (상한)
        W->>AG: 수정 diff 작성 (세션 B)
        AG-->>W: diff
        W->>JP: 영향 범위
        W->>RUN: 선별 테스트 실행
        RUN-->>W: 결과
    end

    Note over W,DEV: ④ 반영
    par 관문 4개 동시에
        W->>W: 사실 확인 (규칙, JavaParser)
    and
        W->>LLM: 숨긴 테스트 생성
        W->>RUN: 숨긴 테스트 실행
    and
        W->>W: 민감 재확인 (범위 밖이면 LLM)
    and
        W->>JEV: 꼼수 흔적
    end
    W->>W: 관문 결과 취합 (합류 노드)
    W->>PG: 판정 기록
    W->>GH: PR 생성 (관문 결과 첨부)
    W->>SL: PR 알림
    W->>PG: 체크포인트 저장, 대기 (interrupt)
    SL->>DEV: 알림
    DEV->>GH: 리뷰, 병합 또는 거절
    GH->>API: PR 이벤트 웹훅
    API->>RQ: 재개 작업
    RQ->>W: 같은 실행 재개
    W->>PG: 병합 여부 기록 (정확도 측정)
```

- **병렬 구간:** 14단계 관문 4개. 1단계 Slack 알림은 원본 저장 뒤 응답과 따로 보낸다
- **반복 구간 2곳:** 6단계 가설 검증, 9~13단계 수정 재시도
- **중간 종료:** 3단계 근거 부족, 6단계 참인 가설 없음, 7단계 민감, 8단계 문서 근거 없음, 13단계 재시도 초과. 모두 Slack 리포트 후 종료
- **사람 대기:** PR을 만든 뒤 워커는 기다리지 않는다. LangGraph `interrupt`로 멈추고, GitHub 웹훅이 오면 FastAPI가 재개 작업을 넣어 같은 `thread_id`로 이어간다

---

## 2. 단계별 상세

각 단계는 `입력 → 처리 → 출력 → 다음 경로` 순으로 적는다.

### 1. 알림 수신
- 담당: FastAPI
- FastAPI를 쓰는 이유

| 이유 | 설명 |
|---|---|
| 워커와 같은 언어 | 워커(LangGraph)가 Python이라 DB 모델, 페이로드 파서, 마스킹 함수를 함께 쓴다 |
| 원본 본문 접근 | Sentry 서명은 받은 바이트 그대로 HMAC을 계산해야 맞는다(0단계에서 확인) |
| 비동기 | Slack 알림을 응답과 따로 백그라운드로 보내기 쉽다 |
| 가벼움 | 받고, 저장하고, 넘기는 일만 한다 |

FastAPI여야만 하는 이유는 없고, Python이면 된다. 그중 가장 단순한 선택이다.

- 입력: Spring Boot Sentry SDK → Sentry Issue Alert 웹훅 → `POST /webhooks/sentry`. Slack 메시지는 입력이 아니다
- 처리
  1. 원시 본문의 HMAC-SHA256을 Client Secret으로 계산해 `Sentry-Hook-Signature`와 상수 시간 비교. 불일치나 누락은 401
  2. 허용한 프로젝트와 Issue Alert만 후보로 받는다
  3. **원본을 먼저 커밋**하고, 그 결과에 따라 Slack 장애 알림을 백그라운드로 시작한다. 응답 전 DB 작업은 저장 하나이고, 응답은 Slack을 기다리지 않는다
     - 새 행으로 커밋: 2xx. 부모 알림을 보내고 ts를 `raw_alert.slack_ts`에 저장한다. 답글은 달지 않는다("[1/4] 받기 완료"는 받기 묶음이 끝나는 3단계 뒤에 단다)
     - 중복(고유 제약에 걸림): 2xx. Slack을 다시 보내지 않는다. 동시에 온 같은 알림도 저장한 요청만 알린다
     - 커밋 실패: 503. 중복을 가릴 수 없어도 부모 알림을 보내고 그 스레드에 "[1/4] 받기 실패" 답글을 단다. 제한 시간 초과와 작업 중 연결 끊김은 커밋됐을 수 있어 "저장됐는지 확인하지 못했다"고 적는다
     - 메시지 형식은 `docs/slack/message-format.md`를 따른다
     - Slack 실패: 응답과 분석에 영향 없음. 지표로 남긴다. 부모 알림이 실패하면 답글도 달지 않는다
  4. Sentry의 1초 응답 제한 안에서 끝낸다. 외부 API 조회는 하지 않는다

| 입력 | 의미와 사용처 |
|---|---|
| `data.event.event_id` | 오류 발생 한 건. 재전송 중복 저장을 막는다 |
| `data.event.issue_id` | Sentry의 이슈 묶음. 프로젝트, 환경과 함께 분석 중복을 막는다 |
| `data.triggered_rule` | 발동한 알림 규칙 이름. 신규(`ai-triage-new`)와 재발(`ai-triage-regression`)을 구분한다 |
| `data.event.exception.values[].stacktrace.frames[]` | 스택. 원형대로 저장하고 3단계에서 쓴다 |
| `data.event.breadcrumbs.values[]` | 오류 직전 앱 로그와 HTTP 기록. 3단계에서 선별한다 |
| `data.event.release`, `environment` | 커밋 SHA와 실행 환경 |

- 원본 저장: `raw_alert(id, source, source_project, event_id, trigger_kind, raw_body BYTEA, received_at, handed_off_at, next_attempt_at, last_error_code, slack_ts)`, 고유 제약 `(source, source_project, event_id, trigger_kind)`. 식별 정보가 없으면 자동 실행 대상에서 빼고 사유를 남긴다
- 원본에는 개인정보가 있을 수 있다. 접근 권한과 보관 기간을 제한하고, 로그, Slack, 모델에 원본을 그대로 보내지 않는다
- 로그: 수신, 서명 실패, 저장 실패, Slack 실패를 구조화 로그로 남기고 `docker compose logs`로 본다
- Slack 진행 스레드
  - 장애 1건은 Slack 메시지 하나(부모 알림)에서 추적한다. 진행 상황은 그 스레드 답글로 남기고, 답글을 달 때 부모의 "처리 상태" 칸을 고친다. 채널에는 장애마다 한 줄만 남아 여러 장애가 섞여도 읽기 쉽다
  - 나중 단계(워커, LangGraph)는 `raw_alert.slack_ts`로 같은 스레드에 답글을 단다
  - 답글 단위는 단계 묶음 4개(받기, 원인 확정, 수정, 반영)가 끝날 때와 실패, 사람에게 넘길 때뿐이다. 16단계마다 달면 소음이 되어 정작 실패와 넘김을 놓친다. 실패 답글에는 어느 단계에서 왜 실패했는지 넣는다
  - 전송은 Incoming Webhook 대신 Bot Token(`chat.postMessage`, `chat.update`)을 쓴다. Incoming Webhook은 메시지 ts를 돌려주지 않아 스레드 답글, 부모 수정, 삭제를 못 하고, 채널도 URL마다 고정된다
  - Slack에는 요약만 보낸다(프로젝트, 환경, 예외 이름, 길이를 자른 예외 메시지, 오류 위치, 이벤트, Sentry 링크). 앱이 보낸 값은 mrkdwn 제어 문자를 이스케이프한다

#### 1단계 진행 기록 (2026-12-02)
- **완료: Spring Boot → Sentry.** Sentry에 `ndgl` 프로젝트를 만들고 NDGL에 Spring Boot SDK를 추가했다. DSN은 `SENTRY_DSN` 환경 변수로 주입한다
- 전역 예외 핸들러가 응답으로 바꾸는 예상치 못한 오류를 `Sentry.captureException`으로 수집하도록 추가했다
- **완료: 직전 로그와 릴리스 (로컬).** [NDGL-2](https://woojjam-o7.sentry.io/issues/7878005005/)에서 확인
  - 릴리스가 커밋 SHA로 들어옴
  - 같은 요청의 INFO, WARN, ERROR 로그가 순서대로 붙고, DEBUG와 다른 요청 로그는 없음
  - ERROR 로그로 별도 이슈가 생기지 않음
  - 한계: 앱 기동 같은 전역 로그가 섞인다(3단계 시간 범위 규칙으로 거름). Sentry 서버 스크러버가 줄 전체를 `[Filtered]`로 바꾸기도 한다
  - 개발, 운영 배포는 하지 않았다

#### 1단계 진행 기록 (2026-12-03): Sentry → FastAPI 웹훅 실전송
- **구성:** 검증용 최소 수신기, ngrok, Sentry Internal Integration(Alert Rule Action, `event:read`). 신규(`ai-triage-new`)와 재발(`ai-triage-regression`) Issue Alert 규칙의 동작은 이 Integration만 둔다. 기본 이메일 규칙은 껐다
- **결과: 무료 플랜에서 신규와 재발 웹훅 모두 온다.** 오류 후 약 25~30초 뒤 도착

| 확인 항목 | 결과 |
|---|---|
| 헤더 | `Sentry-Hook-Resource: event_alert`, `Sentry-Hook-Signature`, `Sentry-Hook-Timestamp`, `Request-ID` |
| 본문 구조 | `action: triggered`, `data.event`, `data.triggered_rule`, `installation`, `actor` |
| 신규, 재발 구분 | `data.triggered_rule`이 규칙 이름으로 온다 |
| 식별자 | `event_id`, `issue_id` 모두 있음. 같은 이슈의 신규, 재발은 `issue_id`가 같고 `event_id`가 다르다 |
| 스택 | 프레임 100개(in-app 3개), 파일, 함수, 줄 번호, `in_app` |
| 직전 로그 | `data.event.breadcrumbs.values[]`. 요청 로그와 전역 로그가 섞임 |
| 릴리스, 환경 | `release`(커밋 SHA), `environment` 있음 |
| 크기 | 약 130KB |
| 서명 | 원시 본문(공백 없는 JSON)의 HMAC-SHA256이 헤더와 일치. 잘못된 서명과 누락은 401 |

- **남은 확인:** Integration 토큰으로 이벤트 조회 API 호출. 웹훅 실패 시 Sentry 재전송 동작(401 후 같은 요청은 다시 오지 않았음)

#### 1단계 진행 기록 (2026-12-29): 저장 후 Slack 알림 ([#11](https://github.com/WooJJam/ai-triage/issues/11))
- **바꾼 것:** 이전 알림 조회 뒤 원본 저장과 Slack을 동시에 시작하던 흐름을, 저장을 먼저 하고 새 행일 때만 부모 알림을 보내는 흐름으로 바꿨다. 중복은 고유 제약으로만 판정한다. 제한 시간 초과와 작업 중 연결 끊김은 저장 실패 답글에서 "저장됐는지 확인하지 못했다"고 알린다. 명세서: `docs/specs/1-receive/store-first.md`
- **확인한 것:** 가짜 Slack과 측정 전용 DB로 재었다
  - 같은 알림 10건 동시 전송 60회: 부모 알림 중앙값 10개 → 매회 1개. 행 1개, 응답 모두 200
  - 느린 DB: 1초를 넘긴 응답이 있던 상황 7개(단건 6개, 동시 1개)가 모두 1초 안으로 들어왔다. 최댓값 1.31초 → 0.73초
  - 테스트 143개 통과
- **남은 것:** 저장 뒤 프로세스가 죽거나 Slack 전송이 실패한 알림의 재전송. DB가 느릴 때 동시에 많이 오면 일부가 503이 되는 것(연결 풀 크기와 제한 시간은 그대로 둠)

### 2. 중복 확인과 실행 선별
- 담당: FastAPI. AI를 호출하지 않는다
- Sentry `issue_id`를 그대로 쓴다. 예외 메시지나 스택으로 별도 그룹 키를 만들지 않는다. 이슈가 같다고 원인이 같다는 보장은 없다(6단계 사후 병합에서 다시 본다)
- 같은 이슈를 분석 중인지는 **DB 고유 제약**으로 막는다. 앱 코드에서 조회 후 판단하지 않는다

```sql
CREATE UNIQUE INDEX one_active_run
  ON analysis_run (source, project, environment, issue_id)
  WHERE status IN ('queued', 'running', 'waiting');
```

- 한 트랜잭션으로 처리
  1. `raw_alert` 행을 잠그고 `handed_off_at`을 다시 확인
  2. `incident` 조회 또는 생성, 발생 기록
  3. 허용 프로젝트, 환경, 일일 건수, 건당 토큰 예산 확인 후 `analysis_run` INSERT와 예산 예약
     - 성공: 커밋 후 `analysis_run_id`를 Redis Streams에 넣는다
     - 고유 제약 위반: 이미 분석 중. 발생만 기록
     - 조건 미충족, 예산 초과: 사유만 기록
  4. `handed_off_at` 기록
- 재조정 작업: `handed_off_at`이 없고 재시도 시간이 지난 알림, 등록 후 시작되지 않은 실행, 실행권 임대가 만료된 실행을 다시 넘긴다. 워커는 실행권을 원자적으로 얻고 체크포인트에서 이어간다
- 수신 구간은 **분석 실행 여부**까지만 정한다. 재발 수신만으로 PR, 병합, 롤백을 시작하지 않는다
- 완료 기준: 같은 이벤트 재전송은 원본 1행, 같은 이슈의 동시 알림은 활성 분석 1건, 예산 초과는 모델 호출 0건. 커밋 직후 종료와 Redis 유실을 주입해 복구 확인

### 3. 근거 수집과 사실 추출
- 담당: 워커(규칙), JavaParser JAR. AI를 호출하지 않는다. **라벨을 달지 않는다**

| 순서 | 하는 일 | 방법 |
|---|---|---|
| 1 | 스택 추출 | `raw_alert`에서 예외 타입, 메시지, 원인 체인, 프레임을 읽는다. 프레임이 없을 때만 권한이 확인된 경우 [이벤트 조회 API](https://docs.sentry.io/api/events/retrieve-an-issue-event/)로 같은 `event_id`를 조회. 최신 이벤트로 대체하지 않는다 |
| 2 | 코드 준비 | `release`(커밋 SHA)로 대상 저장소를 `git worktree` 체크아웃 |
| 3 | 직전 로그 선별 | 같은 trace, 오류 직전 시간 범위만. DEBUG 이하와 헬스체크 제외, 반복은 횟수로 합침. 많으면 in-app 클래스 관련, WARN, ERROR, 오류 시각에 가까운 순으로 상한까지 자르고 생략 개수 표시 **[예시: 30초, 30줄, 줄당 300자]** |
| 4 | 마스킹 | 예외 메시지와 로그의 민감정보를 가리고, 로컬 변수, 요청 본문, 인증 헤더는 뺀다 |
| 5 | 코드 사실 추출 | in-app 프레임 메서드마다 JavaParser: 진입점, 쓰는 테이블, 외부 호출, 트랜잭션, 권한 어노테이션, 호출처 |
| 6 | 저장 | State와 PostgreSQL(사실 저장소) |

```json
{"exception": {"type": "NullPointerException", "at": "AuthService.java:42"},
 "frames": [...], "logs": [...], "commit": "d98f4f5",
 "facts": [{"method": "AuthService.check", "writes": [], "external_calls": [],
            "annotations": ["@Transactional"], "callers": ["AuthController.login"]}]}
```

- 사람에게: 스택이 없거나 릴리스를 커밋으로 확인할 수 없으면 `INSUFFICIENT_EVIDENCE`, 사실 추출이 끊기면 `FACT_EXTRACTION_FAILED`
- 로그는 믿을 수 없는 데이터다. 5단계 LLM에만 데이터 블록으로 넘기고 JEV에는 넣지 않는다. 로그만으로 원인을 확정하지 않는다. 넘긴 로그와 버린 이유를 기록해 상한 보정에 쓴다

### 4. 자료 검색
- 담당: 워커(규칙), 재정렬 전용 모델
- 순서
  1. 확정 검색: 스택 메서드, 호출처, 해당 클래스의 기존 테스트
  2. 하이브리드 검색(pgvector + 키워드): 기획 문서(섹션 단위), API 명세, 해당 코드를 만든 PR과 커밋 메시지
  3. 재정렬: 하이브리드 후보만 재정렬 모델로 순서를 다시 매긴다. JEV는 쓰지 않는다
- PR과 커밋 메시지는 **믿을 수 없는 데이터**로 표시해 5단계 참고로만 넣는다. 8단계 근거로는 쓰지 않는다
- 단계별 컨텍스트 상한 **[예시: 5단계 40k 토큰]**

### 5. 가설 리스트업
- 담당: 고성능 LLM
- 입력: 마스킹한 예외, 스택, 해당 버전 코드, 사실, 4단계 자료, 선별한 직전 로그(데이터 블록)
- 처리
  1. 이 오류를 낼 수 있는 원인을 가설로 나열, 가능성 순 정렬. 최대 개수 **[예시: 3]**
  2. 가설마다 붙이는 것
     - **예측:** 어떤 조건(입력, 상태)에서 어떤 예외가 어느 메서드, 줄에서 나는지
     - 수정할 파일과 메서드, 근거 코드 위치
     - `reproducible_in_code`: 코드 테스트로 재현할 수 있는가. 인프라, 드라이버, 외부 서비스 장애처럼 코드 밖의 원인이면 `false`
  3. 규칙으로 제외: 예측한 예외, 위치가 Sentry 스택과 다르거나, 근거 위치가 해당 커밋 코드에 없는 가설
  4. 남은 가설이 0개면 `CAUSE_NOT_FOUND`
- 인프라, 외부 원인을 따로 분류하는 단계는 없다. 그런 원인도 가설 하나로 남는다
- 출력: `hypotheses [{rank, statement, prediction, file, method, evidence, reproducible_in_code}]`

### 6. 가설 검증과 명제 승격
- 담당: 코딩 에이전트 세션 A(테스트 작성), Docker 실행기(실행), 워커(판정)
- 세션 A 권한: 파일 읽기, 테스트 디렉터리에만 쓰기. 셸 없음, 토큰 없음, 네트워크는 모델 API만, 내부 재시도 끔
- 순서: `reproducible_in_code = true`인 가설만 순위대로 하나씩. `false`인 가설은 건너뛰고 "미검증"으로 남긴다. **멈추지 않는다**
- 가설 하나의 검증

| 순서 | 담당 | 하는 일 |
|---|---|---|
| 1 | 세션 A | 재현 테스트 작성. **가설의 전제를 확인하는 단언**과 오류가 날 호출을 반드시 넣는다 |
| 2 | 워커 | 실행 전 검사: 전제 단언이 있는지, 예측한 메서드를 호출하는지. 없으면 다시 작성 |
| 3 | 실행기 | 수정 전 코드로 **한 번** 실행(JaCoCo 켬). 결과물: JUnit 결과, 예외와 스택, 커버리지 리포트 |
| 4 | 워커 | 결과물로 판정(아래) |

- 판정 순서(규칙). ①②는 테스트가 믿을 만한지, ③이 가설이 참인지 본다

| 순서 | 검사 | 결과 |
|---|---|---|
| ① | 전제 단언이 실패했나 | 실패 → 테스트를 잘못 짬 → 다시 작성 |
| ② | 예측한 줄이 실행됐나(커버리지) | 실행 안 됨 → 테스트를 잘못 짬 → 다시 작성 |
| ③ | 예외 타입과 위치를 Sentry 스택과 비교 | 같음 → **참**. 예외 없음 → **거짓**. 다름 → 다시 작성, 상한을 넘으면 거짓 |

- 컴파일 오류는 가설 판정에 넣지 않고 다시 작성한다. 실행기 문제(시간 초과, 메모리)는 1회 재실행하고 판정에 넣지 않는다
- 명제 승격: 처음으로 참인 가설에서 멈춘다. `root_cause.status = verified`, 근거로 재현 테스트 경로와 실패 출력(예외, 위치)을 기록. 이후 단계는 명제만 입력으로 받는다
- 재현 가능한 가설이 모두 거짓: 가설별 실패 이유를 넣어 5단계를 한 번 더 실행. 그래도 없으면 `NO_VERIFIED_HYPOTHESIS`. 리포트에 거짓인 가설과 이유, **미검증 후보**(재현 불가 가설과 순위)를 담는다
- 한계: 재현에 성공해도 근본 원인이라는 보장은 없다. 14단계 숨긴 테스트가 다시 거른다
- 사후 병합: 같은 서비스, 환경에서 명제의 파일, 메서드, 실패 조건(예외, 위치)이 모두 같은 장애가 이미 승격돼 있으면 그 장애에 병합한다(`merged_into`). 나중 장애는 수정 루프를 돌리지 않는다
- 루프 관리는 3절

### 7. 수정 가능 판단 (민감 판단)
- 담당: 고성능 LLM, 워커(근거 확인)
- 원인이 확정되고 고칠 위치가 정해진 뒤에야 판단한다. 같은 NPE라도 로그 줄인지 권한 검사인지에 따라 다르기 때문이다
- 입력: 명제, 고칠 메서드와 호출처 코드(주석 제거), 3단계 사실
- 질문: 이 위치를 고치면 금액, 재고, 한정 수량, 인증, 권한, 외부 발송, 되돌릴 수 없는 동작, 스키마, 일괄 데이터 변경에 영향을 주는가
- 출력: `{sensitive, area, evidence: [{file, line, reason}]}`
- 처리
  1. 규칙: `evidence`의 파일과 줄이 해당 커밋 코드에 실제로 있는지 확인
  2. 민감하지 않음 + 근거 확인됨: 8단계로
  3. 민감: `SENSITIVE_FIX`. 수정하지 않고 **검증된 원인**과 재현 테스트를 담은 리포트
  4. 근거 확인 실패, 형식 오류, 호출 실패: `SENSITIVITY_UNVERIFIED`로 사람에게
- 판단 범위(고칠 메서드와 줄)를 State에 저장해 14단계 민감 재확인에서 쓴다

### 8. 기대 동작 확정과 회귀 테스트 고정
- 담당: 고성능 LLM(추출 1회), 워커(문자열 확인), JEV(구절 판정), 세션 A, 실행기
- 근거 자료: **병합된 기획 문서와 API 명세만**. 로그, PR, 커밋 메시지, 주석은 제외
- 처리
  1. LLM이 기대 동작 문장과 근거 구절(문서 경로, 섹션, 원문) 추출
  2. 규칙: 구절이 문서에 글자 그대로 있는지 확인. 없으면 버림
  3. 규칙: 문서 수정일이 코드 최종 변경일보다 오래되면 다른 자료와 일치할 때만 사용
  4. JEV 구절별 질문 **[예시]**
     - `states` 0.90 이상: 이 구절이 이 기대 동작을 직접 말하는가
     - `contradicts` 0.10 미만: 이 구절이 기대 동작과 모순되는가
     - `same_feature` 0.80 이상: 이 구절과 장애 메서드가 같은 기능을 가리키는가
- 다음 경로
  - 통과한 구절 없음: `NO_SPEC_BASIS`
  - 모순 구절 있음: `SPEC_CONFLICT`. LLM으로 다시 판단하지 않는다
  - JEV 호출 실패: `JUDGE_ERROR`
  - 통과: 회귀 테스트 고정
- 회귀 테스트 고정
  1. 세션 A가 6단계 재현 테스트에 기대 동작 단언을 추가. "오류가 난다"에서 "올바르게 동작한다"를 확인하는 테스트가 된다
  2. 실행기가 수정 전 코드에서 실패를 재확인. 통과하면 세션 A로 반환(상한 **[예시: 2회]**)
  3. 테스트 파일 SHA-256 고정, 9단계로

### 9. 수정안 생성
- 담당: 코딩 에이전트 세션 B(`Patcher` 인터페이스)
- 권한: 파일 읽기, `src/main` 아래 쓰기만. 테스트는 읽기 전용. 셸 없음, 토큰 없음, 내부 재시도 끔
- 입력: 명제, 기대 동작, 고정된 회귀 테스트, 이전 시도 실패(구조화 필드)
- 규칙: 최소 diff, 기존 테스트 수정 금지, 의존성 추가 금지
- 출력: `git diff`. 에이전트의 설명 문장은 판단에 쓰지 않는다
- 세션 A와 B는 맥락을 공유하지 않는다

### 10. 영향 범위 분석
- 담당: JavaParser 호출 그래프
- 출력: `changed_methods`, `callers`, `caller_count`. 11단계와 14단계 사실 확인, 민감 재확인에서 쓴다

### 11. 테스트 선별
- 담당: JaCoCo 테스트별 커버리지 매핑(커밋 단위 증분 갱신)
- 바뀐 메서드를 지나는 테스트 + 회귀 테스트. 공통 설정, 엔티티, 빌드 파일 변경 시 전체 실행
- 최소 완성선(구축 4단계)까지는 선별 없이 전체 실행

### 12. 샌드박스 실행
- 담당: Docker 실행기(6, 8, 12, 14단계 공용)
- 네트워크 차단, 비밀값 미주입, CPU 2코어와 메모리 4GB **[예시]**, 타임아웃 10분 **[예시]**, 읽기 전용 소스 마운트와 쓰기 가능한 빌드 디렉터리
- 출력: 테스트별 결과, 예외, 기대값과 실제값, 커버리지(요청 시)

### 13. 결과 판정
- 담당: 규칙(위에서부터 순서대로). JEV를 쓰지 않는다

| 조건 | 행동 |
|---|---|
| 재시도 상한, 토큰 예산, 시간 초과 | `RETRY_LIMIT` 또는 `BUDGET_EXCEEDED` |
| 선별 테스트 모두 통과 | 14단계 |
| 컴파일 실패 | 9단계 재시도 |
| 샌드박스 자체 문제 | 1회만 재실행 |
| 회귀 테스트가 같은 예외와 위치로 2번 실패 | 명제가 틀렸을 수 있음. 5단계 재분석(재분석 합산 상한) |
| 그 밖의 실패 | 9단계 재시도(실패 필드 포함) |

### 14. 자동 처리 관문
- 목적: AI가 고친 코드를 사람이 안 보고 병합해도 되는지 확인한다. 테스트도 수정도 AI가 만들기 때문에, 테스트만 통과하는 틀린 수정이 나올 수 있다
- 관문 4개를 **동시에** 실행하고 합류 노드에서 모은다. 세부는 4절
- PoC: 막지 않는다. 결과를 PR에 붙이고 사람의 병합, 거절과 비교해 **자동 반영 판정 정확도**를 잰다
- 목표 모드: 4개 모두 `pass`일 때만 자동 병합

### 15. PR과 병합
- PoC
  1. 브랜치 push, PR 생성(관문 결과, 명제, 기대 동작, 재현 테스트 포함). 에이전트 권한은 여기까지. 멱등 키 `incident_id + attempt_no`
  2. Slack 알림 후 LangGraph `interrupt`로 대기. 워커는 점유하지 않는다
  3. 사람이 리뷰 후 병합 또는 거절
  4. GitHub PR 이벤트 웹훅 → FastAPI(서명 검증) → Redis 재개 작업 → 워커가 같은 `thread_id`로 재개
  5. 관문 결과와 병합 여부를 함께 기록
- 목표 모드: 병합 봇이 관문 기록 전부 `pass`, 회귀 테스트 해시 일치, CI 전체 테스트 통과를 직접 다시 확인하고 병합

### 16. 배포 후 감시
- 담당: Prometheus, 수집기 어댑터, docker compose(초기 시뮬레이션)
- 롤백 조건 **[예시]**: 감시 창 30분 안에 연결된 이슈 재발, 해당 엔드포인트 에러율이 배포 전 1시간 평균의 2배 초과
- 자동 롤백은 로컬 시뮬레이션에 한한다. 재발 이벤트만으로 운영 롤백을 실행하지 않는다
- 롤백 권한은 병합 봇에만. 결과를 결과 캐시와 평가셋에 반영

---

## 3. 가설 검증 루프 관리

6단계는 API를 여러 번 부르며 도는 루프라 비용과 정확도가 루프 관리에 달려 있다.

```mermaid
flowchart TB
    classDef rule fill:#d9d9d9,stroke:#888,color:#000
    classDef agent fill:#2f4b9a,stroke:#1b2f6b,color:#fff
    classDef llm fill:#6aa9ec,stroke:#3b7bc0,color:#000
    classDef stop fill:#fde2c4,stroke:#c46a12,color:#000

    N["다음 가설 선택"]:::rule
    SK["재현 불가: 미검증으로 남기고 건너뜀"]:::rule
    W1["재현 테스트 작성<br/>전제 단언 + 오류 날 호출"]:::agent
    PRE["실행 전 검사<br/>전제 단언, 예측 메서드 호출"]:::rule
    RUN["수정 전 코드로 1회 실행<br/>커버리지 켬"]:::rule
    C1{"① 전제 단언 성립?"}:::rule
    C2{"② 예측한 줄 실행?"}:::rule
    C3{"③ 예외, 위치가<br/>Sentry 스택과 같음?"}:::rule
    T["참: 명제 승격, 중단"]:::rule
    F["거짓: 이유 기록"]:::rule
    RW["테스트를 잘못 짬<br/>다시 작성"]:::rule
    RL["5단계 재리스트업<br/>실패 이유 포함"]:::llm
    H["사람에게<br/>참인 가설 없음, 미검증 후보"]:::stop

    N -- "재현 불가" --> SK --> N
    N -- "재현 가능" --> W1 --> PRE
    PRE -- "없음" --> W1
    PRE -- "있음" --> RUN --> C1
    C1 -- "아니오" --> RW
    C1 -- "예" --> C2
    C2 -- "아니오" --> RW
    C2 -- "예" --> C3
    C3 -- "같음" --> T
    C3 -- "예외 없음" --> F
    C3 -- "다름" --> RW
    RW -- "가설당 상한 안" --> W1
    RW -- "상한 초과" --> F
    F --> N
    N -- "가설 소진, 재리스트업 전" --> RL --> N
    N -- "가설 소진, 재리스트업 후" --> H
```

### 종료 조건
| 상황 | 처리 |
|---|---|
| 참인 가설 발견 | 즉시 멈춤 → 명제 승격 |
| 재현 가능한 가설 소진 | 실패 이유를 넣어 재리스트업 1회 |
| 다시 소진 | `NO_VERIFIED_HYPOTHESIS`, 미검증 후보 포함 |
| 예산(토큰, 시간) 초과 | 그 자리에서 멈춤, `BUDGET_EXCEEDED` |

### 실패 구분
테스트가 실패했다고 다 "가설이 거짓"은 아니다. 잘못 구분하면 맞는 가설을 버린다.

| 실패 종류 | 예 | 처리 | 가설당 카운터 |
|---|---|---|---|
| 가설이 거짓 | 전제 성립, 그 줄 실행, 예외 없음 | 다음 가설 | - |
| 테스트를 잘못 짬 | 전제 단언 실패, 그 줄 미실행, 다른 예외, 컴파일 오류 | 같은 가설로 다시 작성 | 포함 |
| 실행기 문제 | 시간 초과, 메모리 부족 | 1회 재실행 | 미포함 |
| API 오류 | LLM, JEV, 에이전트 429, 5xx | 백오프 재시도 | 미포함 |

### LangGraph 구성
Python `while`문이 아니라 LangGraph 조건 분기로 돌린다. 가설 하나를 검증할 때마다 체크포인트가 남아, 워커가 죽어도 끝난 가설은 다시 검증하지 않는다.

```python
g.add_conditional_edges("verify_hypothesis", next_step)

def next_step(state):
    if state["root_cause"]:                          return "check_fixability"
    if state["budget"].exceeded:                     return "handoff"
    if has_next_reproducible(state["hypotheses"]):   return "verify_hypothesis"
    if state["counters"].relist < 1:                 return "list_hypotheses"
    return "handoff"
```

### 기록
가설마다 State에 남긴다. 재리스트업 때 LLM에 넘겨 같은 가설을 다시 내지 않게 하고, 예측이 같은 가설은 규칙으로도 제외한다.

```json
{"rank": 1, "statement": "...", "reproducible_in_code": true,
 "status": "false", "attempts": 2, "reason": "전제 성립, 42줄 실행, 예외 없음",
 "test_path": "..."}
```

`status`: `pending`, `true`, `false`, `unverified`(재현 불가). 평가셋에서 "1순위가 참인 비율", "평균 몇 번째에 찾았나"를 재서 상한을 조정한다.

수정 재시도 루프(9~13단계)도 같은 방식으로 관리한다.

---

## 4. 14단계 관문

```mermaid
flowchart LR
    classDef rule fill:#d9d9d9,stroke:#888,color:#000
    classDef llm fill:#6aa9ec,stroke:#3b7bc0,color:#000
    classDef jev fill:#a99bea,stroke:#6f5fc4,color:#000
    classDef human fill:#f0973a,stroke:#c46a12,color:#000

    IN["13단계 통과<br/>diff, 명제, 기대 동작"]:::rule
    G1["사실 확인<br/>규칙, JavaParser"]:::rule
    G2["숨긴 테스트<br/>LLM 생성, 실행기 판정"]:::llm
    G3["민감 재확인<br/>규칙, 범위 밖이면 LLM"]:::rule
    G4["꼼수 흔적<br/>JEV"]:::jev
    J["관문 결과 취합<br/>LangGraph 합류 노드"]:::rule
    PR["PR 생성<br/>관문 결과 첨부"]:::rule
    H["사람이 병합 또는 거절"]:::human
    REC["판정과 병합 여부 기록<br/>정확도 측정"]:::rule

    IN --> G1 & G2 & G3 & G4 --> J --> PR --> H --> REC
```

### 병렬 실행과 합류
LangGraph의 fan-out, fan-in을 쓴다. 따로 큐나 작업 관리자를 두지 않는다.

```python
class IncidentState(TypedDict):
    ...
    gates: Annotated[dict[str, GateResult], merge_dict]   # 병렬 결과 합치기

for gate in ["gate_facts", "gate_hidden", "gate_sensitive", "gate_trick"]:
    g.add_edge("judge_result", gate)                      # 동시에 갈라짐
g.add_edge(["gate_facts", "gate_hidden",
            "gate_sensitive", "gate_trick"], "collect_gates")  # 모두 끝나야 실행
```

- 각 관문은 `gates["trick"]`처럼 자기 키만 쓴다. `merge_dict`가 합쳐서 서로 덮어쓰지 않는다
- 병렬 구간도 체크포인트가 남는다. 워커가 죽으면 끝난 관문은 다시 돌리지 않는다
- `collect_gates`: 결과를 PR 본문 표로 정리, 오류, 시간 초과는 `error`로 표시(PR은 그대로 생성), 판정 기록 저장, PR 생성으로

### 결과 형식 (4개 공통)
```json
{"gate": "trick", "status": "pass | warn | fail | error", "summary": "한 줄 요약", "details": {}}
```

### 관문별 판정
| 관문 | 입력 | 판정 | 결과 |
|---|---|---|---|
| 사실 확인 (규칙) | diff, 회귀 테스트, 고정 해시 | 테스트 파일 변경 없음(`src/test/` 경로), 회귀 테스트 SHA-256 일치, 바뀐 줄 50개, 파일 3개 이하 **[예시]**, 외부 호출 변경 없음(JavaParser 전후 비교), 빈 catch, 예외 삼키기 AST 패턴 없음, 의존성 변경 없음 | 하나라도 걸리면 `fail`, 항목 기록 |
| 숨긴 테스트 (LLM + 실행기) | 8단계 기대 동작 문장만. diff와 수정 과정은 주지 않는다 | 수정 세션과 분리된 새 세션이 다른 입력값과 반례 테스트 3개 **[예시]** 작성 → 실행기가 수정 후 코드로 실행. 컴파일 안 되면 1회 재생성 | 모두 통과 `pass`, 하나라도 실패 `fail`(기대값, 실제값 기록), 재생성 실패 `error` |
| 민감 재확인 (규칙 → LLM) | diff, 7단계 판단 범위 | 규칙: 바뀐 메서드가 7단계 범위 안이면 7단계 결과 사용. 범위 밖을 바꿨을 때만 LLM이 7단계와 같은 질문, 근거 위치는 규칙으로 확인 | 범위 안 또는 범위 밖이 민감하지 않음 `pass`, 민감 `fail`, 근거 확인 실패 `warn` |
| 꼼수 흔적 (JEV) | 주석과 문자열 리터럴을 뺀 diff | `special_case`(특정 입력값만 따로 처리), `weakened_check`(검사 약화), `hides_error`(오류 숨김), `unrelated`(무관한 변경) | 모두 0.10 미만 **[예시]** `pass`, 넘으면 `warn`(문항, 확률), 호출 실패 `error` |

- JEV는 막을 수만 있고 통과시킬 수는 없다. 애매하면 LLM이 대신 통과시키지 않는다
- 한계: 숨긴 테스트와 회귀 테스트의 단언은 둘 다 8단계 기대 동작에서 나온다. 8단계가 틀리면 함께 틀린다

### PR 본문 예시
```
## 자동 처리 관문 결과
| 관문 | 결과 | 내용 |
|---|---|---|
| 사실 확인 | ✅ 통과 | 테스트 파일 변경 없음, diff 12줄, 파일 1개 |
| 숨긴 테스트 | ✅ 통과 | 다른 입력값 3개 모두 통과 (0원, 5000원, 할인 > 가격) |
| 민감 재확인 | ✅ 통과 | 고친 곳: DiscountCalculator.calc (7단계 판단 범위 안) |
| 꼼수 흔적 | ⚠️ 의심 | special_case 0.34: "price == 10000" 조건이 새로 생김 |

→ 자동 병합 불가. 꼼수 흔적을 확인해 주세요.
```

### 정확도 측정
- 사람에게: ⚠️ 표시된 부분만 집중해서 리뷰한다
- 측정: 관문 판정과 사람의 병합, 거절을 비교한다. 예: "관문이 모두 통과시킨 PR 중 사람이 거절한 비율", "관문이 걸었는데 사람이 그대로 병합한 비율"
- 정확도가 충분히 확인되면 목표 모드에서 관문이 실제로 병합을 막는다

---

## 5. JEV 정책

### 사용 위치
| 단계 | 질문 | 위험한 오답 | JEV 실패 시 |
|---|---|---|---|
| 8 근거 구절 | `states`, `contradicts`, `same_feature` | 근거가 없는데 있다고 함 | 사람 |
| 14 꼼수 흔적 | `special_case`, `weakened_check`, `hides_error`, `unrelated` | 꼼수를 놓침 | `error` 표시 |

장애 유형 분류, 민감 판단, 중복 판단, 실패 처리, 재정렬에는 쓰지 않는다.

### 공통 규칙
1. 질문은 조건 하나짜리 `noul`로 좁게 쪼갠다
2. 기준값은 `confidence`가 아니라 확률에 건다
3. 여러 위험 질문은 최댓값으로 결정한다
4. 호출 실패, 시간 초과, 형식 오류는 통과로 처리하지 않는다
5. 입력은 정해진 필드만. 로그 원문, 예외 메시지, 주석, 긴 문자열 리터럴은 뺀다
6. 버전을 고정하고, 바꾸면 기준값을 다시 정한다
7. 보정 전에는 그림자 모드(기록만, 흐름은 사람에게)

### 기준값 보정
JEV가 내는 확률은 JEV가 학습한 데이터 기준의 확신도다. 우리 문항과 데이터에서도 그 숫자가 그대로 맞는다는 보장이 없다. 그래서 기준값은 평가셋으로 정한다.
1. 보정용 데이터에서 문항별로 JEV 확률과 정답을 모은다
2. 위험한 오답 비율의 95% 신뢰 상한이 허용치 이하인 값 중 가장 많이 진행시키는 값을 고른다
3. 조건을 만족하는 값이 없으면 그 문항은 JEV에 맡기지 않는다
4. 값을 고정한 뒤 측정용 데이터에서 한 번만 잰다
5. 보정용과 측정용은 도메인 단위로 나눈다

### 판정 기록 (모든 JEV 호출)
`model_version`, `question_id`, `question_version`, `input_hash`, `probs`, `threshold`, `zone`, `action`, `ground_truth`(나중에 채움)

---

## 6. 인젝션 위협 모델

| 경로 | 위험 | 대책 |
|---|---|---|
| 로그, 예외 메시지 | 판단 조작 | 데이터 블록으로만, JEV 입력 제외, 마스킹 |
| PR, 커밋 메시지(4단계) | 5단계 가설 유도 | 믿을 수 없는 데이터 블록, 8단계 근거 제외 |
| 코드 주석, 문자열 리터럴 | 판단 조작 | 7단계 LLM, JEV 입력에서 제거 |
| 식별자 이름 | 제거 불가 | 공격 사례를 평가셋에 넣어 뒤집힘 비율 측정 |
| 에이전트가 만든 diff | 새 주석으로 판단 조작 | JEV 입력에서 주석과 리터럴 제거, 숨긴 테스트는 diff를 보지 않음 |
| 에이전트 설명 문장 | 자기 보고 | 판단에 쓰지 않음, diff와 테스트 결과만 봄 |
| 에이전트 실행 권한 | 셸로 테스트 조작, 비밀 유출 | 셸 없음, 토큰 없음, 모델 API만 통신, 쓰기 경로 제한 |
| 기획 문서 | 낡거나 충돌 | 병합된 문서만, 수정일 규칙, 모순 질문 |

---

## 7. 사실 저장소

판정이 아니라 **확정적 사실**을 저장한다. 7단계 LLM 입력, 10단계 영향 범위, 14단계 사실 확인과 민감 재확인에서 쓴다.

```sql
CREATE TABLE method_facts (
  repo           text,
  commit_sha     text,
  method_sig     text,            -- com.x.ItemService#updateCount(long,int)
  body_hash      text,
  entry_points   text[],
  writes         text[],          -- item_stock.quantity
  external_calls text[],
  annotations    text[],
  callees        text[],
  caller_count   int,
  extract_ok     boolean,         -- 리플렉션 등으로 끊기면 false
  PRIMARY KEY (repo, commit_sha, method_sig)
);
```

- 저장소에 없으면 그 커밋에서 즉시 추출해 저장한다
- 병합될 때마다 바뀐 파일만 증분 갱신

---

## 8. 예산과 상한 **[예시]**

| 항목 | 상한 | 초과 시 |
|---|---|---|
| 가설 수(5단계) | 3개 | - |
| 재현 테스트 작성 재시도(6단계, 가설당) | 2회 | 그 가설 거짓 |
| 재리스트업(6 → 5) | 1회 | `NO_VERIFIED_HYPOTHESIS` |
| 회귀 테스트 작성 재시도(8단계) | 2회 | 사람 |
| 수정 재시도(13 → 9) | 3회 | `RETRY_LIMIT` |
| 원인 재분석(13 → 5) | 재리스트업과 합쳐 2회 | 사람 |
| 샌드박스 자체 문제 재실행 | 1회 | 사람 |
| 숨긴 테스트 재생성 | 1회 | `error` |
| 건당 토큰 | 기준선 측정 후 p90 × 1.5 | `BUDGET_EXCEEDED` |
| 건당 총 처리 시간(사람 대기 제외) | 60분 | `BUDGET_EXCEEDED` |

모든 상한은 LangGraph 상태에서만 센다. API 오류 재시도는 카운터에 넣지 않는다.

---

## 9. LangGraph 상태

```python
class IncidentState(TypedDict):
    incident_id: str
    analysis_run_id: str                # thread_id
    event_id: str
    issue_key: IssueKey                 # 출처, 프로젝트, 환경, 이슈 ID
    repo: str
    commit_sha: str
    stack: list[Frame]                  # 마스킹 후
    logs: list[LogLine]                 # 선별, 마스킹 후 직전 로그
    facts: dict[str, MethodFacts]
    retrieved: list[Doc]                # 4단계 자료
    hypotheses: list[Hypothesis]        # rank, prediction, reproducible_in_code, status, attempts, reason
    root_cause: RootCause | None        # 명제: file, method, failure_condition, evidence
    fixability: Fixability | None       # sensitive, area, evidence, scope(메서드와 줄)
    merged_into: str | None
    linked_issue_keys: list[IssueKey]
    expected: ExpectedBehavior | None   # statement, quotes[{doc, section, text, verified}]
    repro_test: ReproTest | None        # path, sha256, pre_fix_result
    patch: Patch | None                 # diff, attempt_no
    impact: Impact | None               # changed_methods, callers
    run_result: RunResult | None
    gates: Annotated[dict[str, GateResult], merge_dict]
    pr: PullRequest | None
    merge_decision: Literal["merged", "rejected"] | None
    counters: Counters                  # repro_retry, relist, fix_retry, reanalyze, sandbox_retry
    budget: Budget                      # tokens_used, token_limit, started_at
    judge_log: list[JudgeRecord]
    handoff: Handoff | None             # stage, reason, payload
```

- 체크포인트는 노드가 끝날 때마다 저장
- 재개하면 끝난 노드를 다시 실행하지 않는다
- 외부 부작용이 있는 노드(PR 생성, 병합)는 멱등 키(`incident_id + attempt_no`)

---

## 10. 사람에게 넘길 때

| 단계 | 이유 코드 | 담는 내용 |
|---|---|---|
| 3 | `INSUFFICIENT_EVIDENCE`, `FACT_EXTRACTION_FAILED` | 스택, 버전 누락 사유, 추출이 끊긴 지점 |
| 5 | `CAUSE_NOT_FOUND` | 제외된 가설과 이유 |
| 6 | `NO_VERIFIED_HYPOTHESIS` | 거짓인 가설, 재현 테스트, 이유, 미검증 후보와 순위 |
| 7 | `SENSITIVE_FIX`, `SENSITIVITY_UNVERIFIED` | 검증된 원인, 재현 테스트, 민감 영역과 근거 위치 |
| 8 | `NO_SPEC_BASIS`, `SPEC_CONFLICT` | 명제, 후보 구절, 충돌 내용 |
| 13 | `RETRY_LIMIT`, `BUDGET_EXCEEDED` | 시도한 수정안 전체, 실패 로그 |
| 16 | `REGRESSION_ROLLBACK` | 재발 지표, 롤백 기록 |
| 공통 | `JUDGE_ERROR`, `SHADOW_MODE` | 호출 오류 또는 그림자 판정 기록 |

- 형식: 수정안이 있으면 PR, 없으면 Slack 리포트. 공통 항목은 원인, 근거, 시도한 수정안, 실패 로그, 넘긴 이유
- 14단계 관문은 PoC에서 넘김 사유가 아니라 PR 본문의 결과로 남는다

---

## 11. 도구 배치

| 단계 | 도구 |
|---|---|
| 1~2 | Sentry Issue Alert 웹훅, FastAPI, PostgreSQL, Redis Streams. Slack은 출력 전용 |
| 3 | 워커, 저장된 웹훅, Sentry 이벤트 API(권한 확인 시), git worktree, JavaParser JAR |
| 4 | pgvector, 키워드 검색, 재정렬 모델 |
| 5 | 고성능 LLM API |
| 6 | 코딩 에이전트 세션 A, Docker 실행기, JaCoCo |
| 7 | 고성능 LLM API, 사실 저장소 |
| 8 | 고성능 LLM API, JEV, 세션 A, Docker 실행기 |
| 9 | 코딩 에이전트 세션 B(`Patcher` 뒤, 기본 Claude Code) |
| 10~11 | JavaParser, JaCoCo |
| 12~13 | Docker 실행기, 규칙 |
| 14 | 규칙, JavaParser, 고성능 LLM(숨긴 테스트), Docker 실행기, JEV |
| 15 | GitHub, FastAPI(PR 이벤트 수신), 목표 모드는 병합 봇 |
| 16 | Prometheus, 수집기 어댑터, docker compose |
| 공통 | LangGraph, PostgreSQL(체크포인트, 사실, 판정 기록) |

제외: n8n. Codex는 최소 완성선 이후 비교 실험(수정안 기준선, 숨긴 테스트 생성기 독립성)으로 둔다.

---

## 12. 구축 순서

| 단계 | 만드는 것 | 완료 기준 |
|---|---|---|
| 0 사전 검증 | Sentry 웹훅 실전송(완료), Docker 전체 테스트, JEV 판단 사례 30개, Claude Code 헤드리스 권한 제한 확인 | 전체 테스트 3회 동일 결과. JEV 사용, 에이전트 결정 기록 |
| 1 수신 | docker compose(FastAPI, PostgreSQL, ngrok), `raw_alert`, 서명 검증, 저장 후 Slack 알림 | 서명 실패 401, DB 실패 503, 같은 이벤트 재전송 원본 1행 |
| 2 평가셋 | 전체 시나리오 30개, 인젝션 사례, 일괄 실행과 결과표 | 버그 커밋에서 실패, 정답 커밋에서 통과. 명령 하나로 결과표 |
| 3 원인 확정 | 3~6단계: 사실 추출, 가설 리스트업, 재현 테스트 3단 판정, 루프 관리, 체크포인트 | 참인 가설 발견률, 평균 검증 횟수. 재개 시 끝난 노드 재실행 없음 |
| 4 수정과 관문 | 7~15단계: 민감 판단, 기대 동작, 세션 분리, 수정 루프, 관문 4개, PR, 재개 | 관문 판정과 병합 여부 비교표(자동 반영 판정 정확도), 꼼수 수정 비율 |
| 5 선별과 비용 | JaCoCo 선별, 재정렬 모델, 캐시, 토큰 예산 | 정확도 유지, 시간과 비용 변화 |
| 6 수신 확장 | 실행 선별, 큐와 재조정 | 같은 이슈 활성 분석 1건, 예산 초과 시 모델 호출 0건, Redis 유실 복구 |
| 7 반영과 감시 | 병합 봇, 롤백 시뮬레이션, 재적재 | 로컬 시뮬레이션에서 재발 감지와 롤백 |
| 8 정리 | 비교표, 설계 결정 기록, 그림 갱신 | 모든 수치가 실행 기록으로 추적됨 |

- **최소 완성선은 4단계.** 주장할 수 있는 것은 "자동 반영 판정 정확도"이며 실제 자동 반영은 7단계 이후다

---

## 13. 결정이 필요한 것

| # | 내용 | 권장 기본값 |
|---|---|---|
| 1 | 숨긴 테스트 생성 모델 | 같은 고성능 LLM의 분리 세션. Codex는 이후 실험 |
| 2 | 세션 A, B 도구 | Claude Code 헤드리스(권한 제한 확인 실패 시 API 직접 호출) |
| 3 | 첫 버전 범위 | Java와 Spring 서비스 |
| 4 | 재정렬 모델 | 오픈 재정렬 모델로 시작, JEV 비교는 실험으로 |
| 5 | 두 번째 대상 프로젝트 | 금액, 재고 사례 확보를 위해 권장(NDGL에는 없음) |
