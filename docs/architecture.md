# 아키텍처 v2: 검증 가능한 AI 장애 자동 대응 시스템

- 작성일: 2026-12-01
- 상태: 설계안. 구현한 것과 측정한 것 없음
- 기반: `CLAUDE.md`, `docs/plan.md`, Council 검토(2회, oracle과 reviewer)
- 표기
  - **[C]** Council 검토로 바뀌거나 추가된 부분
  - **[예시]** 출발점으로 둔 숫자. 평가셋으로 보정하기 전에는 자동 반영에 쓰지 않는다
  - **[결정]** 아직 사람이 정해야 하는 부분. 괄호 안은 권장 기본값

---

## 1. 한눈에 보기

이미지
- 전체: `images/arch-overview.png`
- 구간별: `images/seq-a-intake.png`, `images/seq-b-analysis.png`, `images/seq-c-fix-verify.png`, `images/seq-d-decide-apply.png`
- 세부: `images/arch-8-9-sessions.png`, `images/arch-14-gates.png`

```mermaid
flowchart TB
    classDef rule fill:#d9d9d9,stroke:#888,color:#000
    classDef llm fill:#6aa9ec,stroke:#3b7bc0,color:#000
    classDef jev fill:#a99bea,stroke:#6f5fc4,color:#000
    classDef human fill:#f0973a,stroke:#c46a12,color:#000
    classDef ext fill:#fff,stroke:#000,color:#000
    classDef store fill:#eee,stroke:#888,color:#000

    subgraph IN["수신 (1~2)"]
        SVC["대상 서비스"]:::ext --> SLK["Slack 장애 채널"]:::ext
        SLK --> S1["1 알림 수신<br/>FastAPI, 서명 검증, 즉시 응답"]:::rule
        S1 --> S2["2 중복 제거<br/>지문 규칙 (JEV는 3차)"]:::rule
        S2 --> Q[("작업 큐<br/>Redis Streams")]:::store
    end

    subgraph AN["분석 (3~7)"]
        S3["3 정보 수집과 사실 추출<br/>수집기 어댑터, 마스킹, JavaParser"]:::rule
        S4["4 민감 도메인 판단<br/>사실 저장소 + JEV 5문항"]:::jev
        S5["5 자료 검색<br/>확정 검색 + pgvector, 키워드"]:::rule
        S6["6 원인 분석과 가설 판단<br/>고성능 LLM, 가설 2개 이상이면 JEV"]:::llm
        S7["7 기대 동작 확정<br/>고성능 LLM, 문자열 확인, JEV 3문항"]:::jev
        S3 --> S4 --> S5 --> S6 --> S7
    end

    subgraph FX["수정과 검증 (8~13)"]
        S8["8 재현 테스트<br/>세션 A 작성, 실행기로 수정 전 실패 확인, 해시 고정"]:::llm
        S9["9 수정안<br/>세션 B, 테스트 읽기 전용, 최소 diff"]:::llm
        S10["10 영향 범위<br/>호출 그래프"]:::rule
        S11["11 테스트 선별<br/>JaCoCo"]:::rule
        S12["12 샌드박스 실행<br/>Docker 실행기"]:::rule
        S13["13 결과 판정<br/>규칙 먼저 (JEV는 3차)"]:::rule
        S8 --> S9 --> S10 --> S11 --> S12 --> S13
    end

    subgraph DC["결정과 반영 (14~16)"]
        S14["14 자동 처리 판단<br/>관문 5개 모두 통과"]:::jev
        S15["15 전체 테스트, 병합<br/>GitHub Actions, 병합 봇"]:::rule
        S16["16 배포 후 감시<br/>재발, 에러율, 자동 롤백"]:::rule
        S14 --> S15 --> S16
    end

    H["사람에게 넘김<br/>리포트 또는 PR"]:::human

    Q --> S3
    S7 --> S8
    S13 -- "선별 테스트 통과" --> S14

    S8 -. "수정 전에 통과: 원인 오판" .-> S6
    S13 -. "수정 재시도" .-> S9
    S13 -. "원인 재분석" .-> S5

    S3 -- "사실 추출 실패" --> H
    S4 -- "민감 또는 판단 실패" --> H
    S6 -- "원인 특정 실패, 가설 미확정" --> H
    S7 -- "근거 없음, 자료 충돌" --> H
    S13 -- "상한, 예산 초과" --> H
    S14 -- "하나라도 걸림" --> H
    S16 -- "재발 시 롤백 후" --> H
```

- 3~15단계는 LangGraph가 상태, 분기, 루프를 관리하고 PostgreSQL 체크포인트에서 재개한다
- 같은 Docker 실행기를 8단계(수정 전 실행)와 12단계(수정 후 실행)가 함께 쓴다 **[C]**

### 판단 주체 원칙

| 판단 성격 | 담당 | 예 |
|---|---|---|
| 사실 확인으로 끝남 | 규칙 | 테스트 통과 여부, diff 크기, 해시 일치, 재시도 횟수 |
| 선택지가 정해지고 글에 드러남 | JEV | 민감 도메인, 근거 구절, 꼼수 흔적 |
| 긴 문서를 읽거나 추론이 필요함 | 고성능 LLM | 원인 분석, 가설 생성, 자료 충돌, 반례 검토 |
| 위 셋이 확정하지 못함 | 사람 | 넘김 리포트 검토 |

---

## 1-1. 구간별 시퀀스

구간마다 누가 누구를 어떤 순서로 부르는지 보여준다. 숫자와 조건의 근거는 2절 단계별 상세에 있다.

### A. 수신 (1~2단계)

```mermaid
sequenceDiagram
    autonumber
    participant SVC as 대상 서비스
    participant SL as Slack
    participant API as FastAPI
    participant FP as 지문 규칙
    participant J as JEV (3차)
    participant PG as PostgreSQL
    participant Q as Redis Streams
    participant W as 워커 (LangGraph)

    SVC->>SL: 장애 알림 게시
    SL->>API: 이벤트 POST
    API->>API: 서명과 타임스탬프(5분) 검증
    alt 검증 실패
        API-->>SL: 401 거절
    else 검증 성공
        API-->>SL: 200 즉시 응답 (3초 이내)
        API->>PG: raw_alert 저장 (데이터로만 취급)
        API->>FP: 비동기 처리 요청
        FP->>FP: 지문 생성 (예외 타입 + 최상단 앱 프레임 시그니처, 줄 번호 제외)
        FP->>PG: 열린 장애 중 같은 지문 조회
        alt 지문 완전 일치
            FP->>PG: 기존 장애에 연결 (분석 안 함)
        else 예외 타입만 같고 위치가 다름 (3차 이후)
            FP->>J: same_defect
            J-->>FP: 확률
            alt 0.95 이상
                FP->>PG: 기존 장애에 연결
            else 미달 또는 호출 실패
                FP->>PG: 새 장애 생성
                FP->>Q: XADD incident_id
            end
        else 일치 없음
            FP->>PG: 새 장애 생성 (지문 UNIQUE 제약)
            FP->>Q: XADD incident_id
        end
    end
    Q->>W: 컨슈머 그룹으로 소비
    W->>PG: 체크포인트 시작, 3단계로
```

- 같은 알림이 동시에 들어와도 열린 장애의 지문 UNIQUE 제약으로 1건만 생긴다. 제약 위반은 "기존 장애에 연결"로 처리한다
- 워커가 죽으면 Redis Streams의 미확인 메시지를 다른 워커가 가져가고, LangGraph 체크포인트에서 재개한다

### B. 분석 (3~7단계)

```mermaid
sequenceDiagram
    autonumber
    participant LG as LangGraph
    participant COL as 수집기 어댑터
    participant JP as JavaParser
    participant FS as 사실 저장소
    participant J as JEV
    participant RAG as 검색
    participant LLM as 고성능 LLM
    participant H as 사람

    Note over LG,JP: 3단계 정보 수집과 사실 추출
    LG->>COL: 스택, 로그, 커밋 SHA 요청
    COL-->>LG: 원본
    LG->>LG: 마스킹 (이메일, 카드번호, 토큰, 내부 IP)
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

    Note over LG,LLM: 6단계 원인 분석과 가설 판단
    LG->>LG: 증상 규칙 (데드락, 풀 고갈, 외부 시간 초과, OOM)
    alt 증상 규칙 해당
        LG->>H: SYMPTOM_RULE
    end
    LG->>LLM: 원인 가설 최대 3개와 증거 위치
    LLM-->>LG: 가설 목록
    LG->>LG: 증거 위치가 실제 코드에 있는지 확인
    alt 가설 0개
        LG->>H: CAUSE_NOT_FOUND
    else 가설 2개 이상
        LG->>J: single_hypothesis
        J-->>LG: 확률
        alt 0.85 미달
            LG->>H: HYPOTHESIS_UNRESOLVED (가설 목록, 확인 방법)
        end
    end

    Note over LG,LLM: 7단계 기대 동작 확정
    LG->>LLM: 기대 동작과 근거 구절 (병합된 기획 문서, API 명세만)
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
        LG->>LG: 기대 동작 확정, 8단계로
    end
```

### C. 수정과 검증 (8~13단계)

```mermaid
sequenceDiagram
    autonumber
    participant LG as LangGraph
    participant A as 세션 A
    participant B as 세션 B
    participant JP as JavaParser
    participant JC as JaCoCo
    participant R as Docker 실행기
    participant H as 사람

    Note over LG,R: 8단계 재현 테스트 (세부는 3절)
    loop 최대 2회
        LG->>A: 원인, 기대 동작, 대상 메서드
        A-->>LG: 테스트 파일 (셸 없음)
        LG->>R: 수정 전 코드로 재현 테스트만 실행
        R-->>LG: 결과
    end
    alt 통과
        LG->>LG: 원인 오판, 6단계로 (재분석 횟수 +1)
    else 상한 초과
        LG->>H: RETRY_LIMIT
    else 기대한 예외와 위치로 실패
        LG->>LG: 테스트 SHA-256 고정
    end

    Note over LG,B: 9단계 수정안
    LG->>B: 원인, 기대 동작, 고정 테스트(읽기 전용), 이전 실패 필드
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
    MON-->>BOT: 같은 지문 재발, 에러율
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

### 1. 알림 수신
- 도구: FastAPI
- 처리
  - Slack 요청 서명(`X-Slack-Signature`, 타임스탬프 5분 이내 **[예시]**) 검증. 실패하면 401
  - 3초 안에 200 응답 후 비동기로 넘긴다
  - 원문은 그대로 저장하되 이후 단계에서 데이터로만 취급
- 출력: `raw_alert`
- 완료 기준: 서명이 틀린 요청 거절, 같은 알림 100건 동시 수신 시 분석 1건

### 2. 중복 제거, 큐 등록
- 도구: 규칙, Redis Streams. JEV는 3차 도입 **[C]**
- 지문: `예외 타입 + 앱 코드 최상단 프레임의 클래스와 메서드 시그니처`. 줄 번호는 넣지 않는다
- 규칙
  - 지문 완전 일치: 기존 장애에 연결(지우지 않음), 분석하지 않음
  - 일치하지 않음: 새 장애로 큐 등록
  - 3차 이후: 예외 타입만 같고 위치가 다르면 JEV `same_defect`. 0.95 이상 **[예시]** 일 때만 합침
- 애매하거나 JEV가 실패하면: **사람이 아니라 새 장애로 처리** **[C]** (잘못 나누면 비용만 들고, 잘못 합치면 장애를 놓친다)
- 출력: `incident_id`, `fingerprint`

### 3. 정보 수집과 사실 추출
- 도구: 수집기 어댑터(기본 Slack 본문, 선택 Sentry) **[C]**, 마스킹 규칙, JavaParser
- 처리
  1. 스택트레이스, 로그, 장애 시점 커밋 SHA 수집
  2. 마스킹: 이메일, 전화번호, 카드번호, 토큰, 비밀번호 패턴, 내부 IP를 치환
  3. 스택트레이스에 찍힌 앱 메서드 본문을 해당 커밋에서 확정적으로 가져옴
  4. 사실 추출(아래 7절 사실 저장소): 진입 엔드포인트, 쓰는 엔티티와 테이블, 외부 클라이언트 호출, 트랜잭션과 권한 어노테이션, 호출처 수
  5. 경량 LLM 로그 요약은 사람용 리포트와 검색 쿼리에만 쓴다. **JEV 입력에는 넣지 않는다** **[C]**
- 다음 경로: 사실 추출 실패(파싱 불가, 리플렉션이나 프록시로 호출 그래프가 끊김)면 사람에게 넘김

### 4. 민감 도메인 판단
- 도구: 사실 저장소, JEV 5문항(`money`, `limited`, `identity`, `irreversible`, `schema`)
- 이 단계에서는 **민감 도메인만** 본다. 가설 검증 판단은 6단계로 옮겼다 **[C]**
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
  - PR과 커밋 메시지는 **믿을 수 없는 데이터**로 표시해 6단계에만 참고로 넣는다. 7단계 근거로는 쓰지 않는다 **[C]**
  - 단계별 컨텍스트 상한 **[예시: 6단계 40k 토큰]**

### 6. 원인 분석과 가설 판단
- 도구: 고성능 LLM, JEV 1문항 **[C: 4단계에서 이동]**
- 처리
  1. 증상 규칙으로 먼저 거름. 아래에 해당하면 바로 사람에게 넘김: 데드락, 락 시간 초과, 커넥션 풀 고갈, 외부 API 시간 초과, 메모리 부족
  2. 고성능 LLM이 원인 가설을 최대 3개 냄. 가설마다 수정할 파일과 메서드, 지지 증거, 반대 증거의 코드 위치를 붙임
  3. 증거 위치가 실제 코드에 있는지 규칙으로 확인
  4. 가설이 1개: 진행
  5. 가설이 2개 이상: JEV `single_hypothesis` ("제시된 증거가 가설 1만 지지하고 나머지와 모순되는가"). 0.85 이상 **[예시]** 이면 진행, 아니면 가설 목록과 확인 방법을 담아 사람에게
- 출력: `root_cause {file, method, hypothesis}`
- 8단계 재현 테스트가 최종 가설 검증 역할을 한다

### 7. 기대 동작 확정
- 도구: 고성능 LLM(추출), 문자열 확인 규칙, JEV 3문항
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

### 8. 재현 테스트 생성 **[C: 세션 분리]**
- 도구: 코딩 에이전트 세션 A(기본 Claude Code 헤드리스) **[결정]**, LangGraph 실행 노드, Docker 실행기
- 세션 A 권한: 파일 읽기, 테스트 디렉터리에만 쓰기. 셸 없음, GitHub 토큰 없음, 네트워크는 모델 API만, 내부 재시도 끔
- 처리: 아래 3절 흐름
- 결과 분류(LangGraph 노드가 실행 결과로 판단)

| 수정 전 실행 결과 | 처리 |
|---|---|
| 컴파일 오류 | 실패로 치지 않음. 오류 로그와 함께 세션 A로 반환, 예산 차감. 상한 2회 **[예시]** |
| 기대한 예외 타입과 위치에서 실패 | 테스트 파일 SHA-256 고정, 9단계로 |
| 다른 이유로 실패 | 세션 A로 반환(상한에 포함) |
| 통과 | 원인 오판. 6단계로 복귀 (원인 재분석 횟수에 포함) |

### 9. 수정안 생성 **[C: 세션 분리]**
- 도구: 코딩 에이전트 세션 B, `Patcher` 인터페이스
- 세션 B 권한: 파일 읽기, `src/main` 아래 쓰기만. 재현 테스트와 기존 테스트는 읽기 전용. 셸 없음, 토큰 없음, 내부 재시도 끔
- 입력: 원인, 기대 동작, 고정된 재현 테스트, 이전 시도 실패 로그(요약 아닌 구조화 필드)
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
  - 감시 창 30분 안에 같은 지문 재발
  - 해당 엔드포인트 에러율이 배포 전 1시간 평균의 2배 초과
- 롤백 후 사람에게 넘기고, 결과를 결과 캐시와 평가셋에 반영
- 롤백 권한은 병합 봇에만 있다

---

## 3. 8~9단계 세션 분리 흐름 **[C]**

```mermaid
sequenceDiagram
    autonumber
    participant LG as LangGraph
    participant A as 세션 A (재현 테스트)
    participant R as Docker 실행기
    participant B as 세션 B (수정)
    participant DB as PostgreSQL

    LG->>A: 원인, 기대 동작, 대상 메서드
    A-->>LG: 테스트 파일 (셸 없이 작성)
    LG->>R: 수정 전 코드 + 재현 테스트 실행
    R-->>LG: 결과
    alt 컴파일 오류 또는 다른 이유로 실패
        LG->>A: 오류 로그 반환 (예산 차감, 상한 2회)
    else 통과
        LG->>LG: 원인 오판, 6단계로
    else 기대한 예외와 위치로 실패
        LG->>DB: 테스트 SHA-256 고정
        LG->>B: 원인, 기대 동작, 고정 테스트(읽기 전용), 이전 실패 로그
        B-->>LG: git diff
        LG->>LG: 10, 11단계
        LG->>R: 수정 후 실행 (12단계)
        R-->>LG: 결과, 13단계 판정
    end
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
| 2 숨긴 테스트 | 분리 세션 | 수정 과정을 보지 않은 세션이 7단계 기대 동작만 보고 다른 입력값 테스트 3개 **[예시]** 생성, 모두 통과. 생성기는 `HiddenTestGenerator` 인터페이스 뒤에 둠. 기본은 같은 고성능 LLM의 분리 세션 **[결정]** |
| 3 민감 재확인 | JEV | 실제 바뀐 메서드의 사실로 4단계 5문항, `p_max < 0.10` **[예시]** |
| 4 꼼수 흔적 | JEV | `special_case`, `weakened_check`, `hides_error`, `unrelated` 모두 0.10 미만 **[예시]**. 입력 diff는 주석과 문자열 리터럴을 뺀 것 **[C]** |
| 5 반례 검토 | 고성능 LLM | 수정 과정 설명 없이 기대 동작과 원본 diff만 봄(diff는 데이터 블록으로 분리). 반례가 하나라도 있으면 사람 |

한계: 관문 2와 재현 테스트는 둘 다 7단계 기대 동작에서 나온다. 7단계가 틀리면 둘 다 함께 틀린다.

---

## 5. JEV 정책

### 공통 규칙
1. 질문은 조건 하나짜리 `noul`로 좁게 쪼갠다
2. 기준값은 `confidence`가 아니라 확률에 건다
3. 질문마다 위험한 오답 방향을 정한다
4. 세 구간: 안전은 진행, 중간은 고성능 LLM, 위험은 사람
5. 여러 위험 질문은 최댓값으로 결정한다(곱하거나 평균 내지 않음)
6. 호출 실패, 시간 초과, 형식 오류는 사람에게. 예외는 2단계(새 장애로 처리)
7. 입력은 정해진 필드만. 로그 원문, 예외 메시지, 주석, 긴 문자열 리터럴, 경량 LLM 요약은 뺀다 **[C]**
8. `choice`는 선택지 순서를 바꿔 두 번 묻고 일치할 때만 쓴다
9. 버전을 고정하고, 바꾸면 기준값을 다시 정한다
10. 보정 전에는 그림자 모드(판정은 기록만, 흐름은 사람에게)
11. 기준값을 못 정한 질문은 JEV에 맡기지 않고 고성능 LLM으로 보낸다
12. `JevJudge`, `SmallLlmJudge`, `StrongLlmJudge`끼리 기준값을 공유하지 않는다

### 단계별 승격 규칙 **[C]**

| 단계 | 질문 | 위험한 오답 | 중간 구간 | JEV 실패 | 도입 |
|---|---|---|---|---|---|
| 2 같은 장애 | `same_defect` | 다른 장애를 합침 | 새 장애로 | 새 장애로 | 3차 |
| 4 민감 도메인 | 5문항 | 민감을 놓침 | 고성능 LLM, 이후 사람 | 사람 | 1차 |
| 6 가설 | `single_hypothesis` | 가설이 남았는데 확정 | 사람 | 사람 | 2차 |
| 7 근거 구절 | 3문항 | 근거 없는데 있다고 함 | 고성능 LLM, 이후 사람 | 사람 | 1차 |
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
| PR, 커밋 메시지(5단계) | 6단계 원인 분석 유도 | 믿을 수 없는 데이터 블록으로 분리, 7단계 근거 제외 |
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
| 재현 테스트 작성 재시도(8단계) | 2회 | 사람 |
| 수정 재시도(13 → 9) | 3회 | 사람 |
| 원인 재분석(8 → 6, 13 → 5) | 합쳐서 2회 | 사람 |
| 샌드박스 자체 문제 재실행 | 1회 | 사람 |
| 건당 토큰 | 기준선 측정 후 p90 x 1.5 | 사람 |
| 건당 총 처리 시간 | 60분 | 사람 |

모든 상한은 LangGraph 상태에서만 센다.

---

## 9. LangGraph 상태

```python
class IncidentState(TypedDict):
    incident_id: str
    fingerprint: str
    repo: str
    commit_sha: str
    stack: list[Frame]                 # 마스킹 후
    facts: dict[str, MethodFacts]      # method_sig -> 사실
    sensitivity: JudgeRecord | None
    hypotheses: list[Hypothesis]       # 최대 3개
    root_cause: RootCause | None       # file, method, hypothesis_id
    expected: ExpectedBehavior | None  # statement, quotes[{doc, section, text, verified}]
    repro_test: ReproTest | None       # path, sha256, pre_fix_result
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
| 3 | `FACT_EXTRACTION_FAILED` | 스택, 끊긴 지점 |
| 4 | `SENSITIVE_DOMAIN` | 걸린 질문과 확률, 근거 사실, 원인 분석 리포트(수정안 없음) |
| 6 | `CAUSE_NOT_FOUND`, `HYPOTHESIS_UNRESOLVED`, `SYMPTOM_RULE` | 가설 목록, 증거, 확인 방법 |
| 7 | `NO_SPEC_BASIS`, `SPEC_CONFLICT` | 후보 구절, 충돌 내용 |
| 13 | `RETRY_LIMIT`, `BUDGET_EXCEEDED`, `AMBIGUOUS_FAILURE` | 시도한 수정안 전체, 실패 로그 |
| 14 | `GATE_n_FAILED` | 관문별 결과, diff, 반례 |
| 16 | `REGRESSION_ROLLBACK` | 재발 지표, 롤백 기록 |
| 공통 | `JUDGE_ERROR`, `SHADOW_MODE` | 호출 오류 또는 그림자 판정 기록 |

형식: 수정안이 있으면 Draft PR, 없으면 이슈 리포트. 공통 항목은 원인, 근거, 시도한 수정안, 실패 로그, 넘긴 이유, 판정 기록 링크.

---

## 11. 도구 배치

| 단계 | 도구 |
|---|---|
| 1~2 | FastAPI, Redis Streams, 지문 규칙 (JEV는 3차) |
| 3 | 수집기 어댑터(Slack 기본, Sentry 선택), 마스킹 규칙, JavaParser, 경량 LLM(사람용 요약) |
| 4 | 사실 저장소(PostgreSQL), JEV |
| 5 | pgvector, 키워드 검색, 재정렬 |
| 6 | 고성능 LLM API, 증상 규칙, JEV |
| 7 | 고성능 LLM API, 문자열 확인, JEV |
| 8~9 | 코딩 에이전트 세션 A, B(`Patcher` 뒤, 기본 Claude Code), Docker 실행기 |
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
| 0 사전 검증 | Docker 명령 하나로 전체 테스트, JEV 호출, 판단 사례 30개로 한국어와 영어, 순서 뒤집기, 경량 LLM 비교, Claude Code 헤드리스 권한 제한 확인 | 전체 테스트 3회 연속 같은 결과. JEV 사용 여부, 질문 언어, 에이전트 사용 여부 결정 기록 |
| 1 평가셋 | 판단 사례, 전체 시나리오 30개, 인젝션 사례, 일괄 실행과 결과표 | 버그 커밋에서 실패, 정답 커밋에서 통과. 명령 하나로 결과표 |
| 2 최소 수정 루프 | LangGraph 6, 9, 12, 재시도, 체크포인트. **샌드박스 격리와 토큰 차단 포함** | 기준선 수치. 재개 시 끝난 노드 재실행 없음 |
| 3 기대 동작과 재현 테스트 | 5, 7, 8단계(세션 분리, 해시 고정), 숨긴 테스트 생성기 | 꼼수 수정 비율이 기준선보다 줄었는지 |
| 4 판단 계층 | 사실 추출기, 사실 저장소, 호출 그래프, `Judge` 3종, 4, 6, 7, 14단계, 보정, 그림자 모드 | 민감 놓침률, 넘김률, 오수정률과 방식 A, B, C 비교표. 사실 추출기 놓침 사례 측정 |
| 5 선별과 비용 | JaCoCo, 모델 분리, 캐시, RAG 개선, 토큰 예산 | 오수정률 유지, 시간과 비용 변화, 선별 재현율 |
| 6 수신 | Slack, FastAPI, 지문, 큐, 마스킹 | 같은 알림 100건에 분석 1건. 서명 불일치 거절 |
| 7 반영과 감시 | PR, 병합 봇, 롤백 시뮬레이션, 재적재, 2단계와 13단계 JEV | 나쁜 수정 배포 시 재발 감지와 롤백 |
| 8 정리 | 비교표, 설계 결정 기록, 그림 갱신 | 모든 수치가 실행 기록으로 추적됨 |

- **최소 완성선은 4단계.** 이때 주장할 수 있는 것은 "자동 반영 판정 정확도"이며 실제 반영은 7단계 이후다
- 의존 관계: `0 → 1 → 2 → 3 → 4 → 5`, `4 → 6`, `4 → 7`, `모두 → 8`

---

## 13. 결정이 필요한 것

| # | 내용 | 권장 기본값 |
|---|---|---|
| 1 | 숨긴 테스트 생성 모델 | 같은 고성능 LLM의 분리 세션. Codex는 이후 실험 |
| 2 | 8~9단계 도구 | Claude Code 헤드리스(0단계에서 권한 제한 확인 실패 시 API 직접 호출로 전환). 구독 자동화 약관과 사용량 확인 필요 |
| 3 | 민감 장애에서 어디까지 | 원인 리포트까지 |
| 4 | 첫 버전 범위 | Java와 Spring 서비스 |
| 5 | 호출 그래프 집계 깊이 | 2에서 시작, 평가셋으로 조정 |
| 6 | 두 번째 대상 프로젝트 | 측정용 도메인 확보를 위해 권장 |
