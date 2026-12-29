# 프로젝트 컨텍스트: 검증 가능한 AI 장애 자동 대응 시스템

## 기본 정보
- 이력서용 제목: AI 장애 자동 대응 시스템
- 포트폴리오용 제목: 검증 가능한 AI 장애 자동 대응 시스템
- 한 줄 요약: AI가 만든 장애 수정을 스스로 검증하고, 위험도에 따라 자동 반영하거나 사람에게 넘기는 장애 자동 대응 시스템
- 상태: 설계 확정(v0.3), 개발 시작 전. Sentry 연동과 웹훅 실전송만 확인했고 측정한 수치는 없음
- 적용 범위: 특정 도메인 전용이 아니라 어떤 서비스에도 붙일 수 있는 범용 시스템. 검증 대상 앱(NDGL)은 시험용일 뿐이다

## 배경
AI로 서비스를 만드는 속도는 빨라졌지만, 늘어난 서비스에서 생기는 장애 대응은 여전히 사람이 맡고 있어 운영이 새로운 병목이 되고 있다. 원인이 명확한 단순 기능 오류까지 매번 사람이 확인하면 정말 판단이 필요한 장애에 집중하기 어렵다.

그렇다고 AI가 만든 수정을 그대로 반영할 수는 없다. AI는 테스트만 통과하도록 고치거나 기획 의도와 다르게 고칠 수 있기 때문이다.

그래서 이 프로젝트는 AI가 장애를 분석하고 수정하는 데서 그치지 않고, 그 수정이 맞는지 시스템이 스스로 검증하고 자동으로 반영할지 사람에게 넘길지까지 판단하는 구조를 만드는 것을 목표로 한다.

## 간단한 설명
Sentry 장애 알림(웹훅)을 받아 원인 가설을 세우고 재현 테스트로 검증한 뒤, 확정된 원인에 대해서만 코드를 고치고 테스트와 관문으로 수정을 검증하는 장애 자동 대응 시스템이다. 고칠 곳이 민감하거나 근거가 부족하면 분석 결과를 정리해 사람에게 넘긴다. 판단은 실행 결과와 규칙을 우선하고, 추론이 필요한 곳은 고성능 LLM, 글에 드러나는 좁은 분류는 JEV가 맡는다.

## 설계 기준 문서
- **현재 설계: `docs/architecture-v0.3.md` (확정).** 이것만 기준으로 삼는다
- 그림: `docs/images/v0.3/`
- 단계별 개발 진행: `docs/dev-stages.md`
- `docs/architecture.md`(v0.1), `docs/architecture-v0.2.md`는 이전 기록이다. 참고하거나 고치지 않는다
- `docs/plan.md`는 JEV 조사와 평가셋 보정 방법만 유효하다. 단계별 JEV 활용과 구축 순서는 v0.3으로 대체됐다

## 핵심 방향
- 목표는 "모든 장애의 완전 자동화"가 아니라 "단순 기능 오류는 끝까지 자동 처리하고, 사람은 판단이 필요한 장애에만 집중"하는 것
- 장애 유형 라벨을 달지 않는다. 원인 후보는 모두 가설로 남기고, 확률과 순위는 검증 순서만 정한다. 결론은 실행 결과(재현 테스트)나 규칙으로만 낸다
- LLM의 출력을 다른 LLM의 의견으로 검증하지 않는다
- 민감 판단은 원인이 확정되고 고칠 위치가 정해진 뒤(7단계) 고성능 LLM이 하고, 근거 위치는 규칙으로 확인한다. 사람이 경로 목록을 미리 정하지 않는다
- 자동 처리 대상: NPE, 입력 검증 누락, 잘못된 응답 매핑, 처리되지 않은 예외, 경계값 실수처럼 원인이 한 곳에 있고 정답이 분명한 오류
- PoC는 수정과 PR까지 자동, 병합은 사람. 관문은 막지 않고 결과를 PR에 붙여 "자동 반영 판정 정확도"를 잰다

## 워크플로우 요약 (16단계, 세부는 v0.3 문서)
- ① 받기: 1 알림 수신(FastAPI, 서명 검증, 원본 커밋 후 새 알림만 Slack 알림), 2 중복 확인과 실행 선별(issue_id, DB 고유 제약, 예산), 3 근거 수집과 사실 추출(스택, 직전 로그 선별과 마스킹, JavaParser)
- ② 원인 확정: 4 자료 검색, 5 가설 리스트업(LLM, 재현 가능 여부 포함), 6 가설 검증과 명제 승격(세션 A, 실행기, 전제 단언 → 커버리지 → 예외 비교)
- ③ 수정: 7 수정 가능 판단(LLM 민감 판단), 8 기대 동작과 회귀 테스트 고정(LLM, JEV 구절 판정), 9 수정 diff(세션 B), 10~13 영향 범위, 테스트 선별, 샌드박스 실행, 결과 판정(규칙)
- ④ 반영: 14 관문 4개 병렬(사실 확인, 숨긴 테스트, 민감 재확인, 꼼수 흔적)과 합류, 15 PR과 사람 병합(LangGraph interrupt, GitHub 웹훅으로 재개), 16 배포 후 감시

LangGraph가 3~15단계의 상태, 조건 분기, 루프를 관리하고 PostgreSQL 체크포인트로 재개한다. "규칙"은 워커(Python) 안에서 도는 코드이고, Java 분석은 JavaParser JAR, 테스트는 Docker 실행기에 맡긴다.

## JEV 활용 원칙
- JEV: TypeSafe AI의 판단 전용 모델. 정해진 선택지와 확률을 반환
- 사용 위치는 두 곳뿐: 8단계 근거 구절(`states`, `contradicts`, `same_feature`), 14단계 꼼수 흔적(`special_case`, `weakened_check`, `hides_error`, `unrelated`)
- 장애 유형 분류, 민감 판단, 중복 판단, 실패 처리, 재정렬에는 쓰지 않는다
- JEV는 막을 수만 있고 통과시킬 수는 없다. 확률 기준값은 평가셋으로 보정한다(JEV 확률이 우리 문항에서 그대로 맞는다는 보장이 없음)
- 대체안: 권한을 못 받으면 경량 LLM의 선택지 고정 구조화 출력으로 대체할 수 있게 판단 부분을 인터페이스로 분리

## 기술 스택
- 수신과 에이전트: Python, FastAPI, LangGraph(체크포인트는 PostgreSQL)
- 큐: Redis Streams
- 검색: pgvector와 키워드 검색, 재정렬 전용 모델
- 판단: 고성능 LLM, JEV
- 코딩 에이전트: Claude Code 헤드리스(세션 A 테스트, 세션 B 수정)
- 검증 대상: NDGL(Spring Boot), JaCoCo, JavaParser
- 실행 환경: Docker 실행기(네트워크 차단)

## 평가셋과 측정 지표
- 대상 프로젝트에 버그를 심어 장애 시나리오를 만들고, 시나리오마다 버그 커밋, 스택트레이스와 로그, 정답 수정, 기대 라벨(자동 처리 대상 / 넘길 대상과 이유)을 남김
- 자동 처리 대상과 넘길 대상을 섞고, 일부러 낡거나 서로 충돌하는 기획 문서 샘플도 포함
- 지표
  - 자동 해결률: 사람 개입 없이 끝난 비율
  - 오수정률: 자동 병합 후 롤백되거나 재발한 비율
  - 자동 반영 판정 정확도: 관문 판정과 사람의 병합, 거절 비교
  - 원인 확정: 참인 가설 발견률, 평균 검증 횟수
  - 건당 토큰과 비용: 기준선 대비
  - 테스트 시간 절감: 전체 실행 대비 선별 실행
  - 선별 재현율: 실패해야 할 테스트를 선별이 놓치지 않았는지
  - 처리 시간: 감지부터 반영까지
  - JEV 판정과 사람 판단의 일치율

## 구축 순서
`docs/architecture-v0.3.md` 12절과 `docs/dev-stages.md`를 따른다.

## 작성 원칙
- 이력서와 포트폴리오에는 실제로 구현하고 측정한 범위와 수치만 쓴다
- 단계마다 같은 평가셋으로 다시 측정하고, 수치가 나빠진 경우와 원인, 해결도 기록한다
- 설계 결정의 이유를 남긴다(n8n 제외, 라벨 단계를 없앤 이유, 민감 판단을 원인 확정 뒤로 옮긴 이유, JEV 기준값 결정 방법 등)
- 가운데점 기호를 쓰지 않고 나열은 쉼표나 접속사로 표현한다

## 연결 가능한 본인 경험 (사용 여부는 본인이 판단)
- AIoT 과제를 혼자 진행하며 AI에게 순서만 정하자고 했는데 기능 전체를 만들고 라이브러리까지 추가한 일이 있었고, 의존성 추가 승인 장치와 커밋 전 컨벤션 검사를 만들었다. "규칙은 지켜달라고 부탁하는 것보다 지켜질 수밖에 없는 환경으로 만드는 편이 확실했다"는 배움이 "AI 수정을 그대로 믿을 수 없다"는 문제의식의 근거가 될 수 있다
- 결제 서비스의 장애 시나리오 테스트, 미처리 작업 복구, 중복 실행 제어 경험은 이슈 기반 중복 실행 제어(DB 고유 제약)와 LangGraph 체크포인트 설계로 연결된다
- Swagger MCP 구축 경험은 API 명세를 기대 동작 근거로 쓰는 부분과 연결된다

## 작업 규칙 (사용자 선호)
- 한국어로, 짧게 답한다. 물은 것에만 답하고 곁가지로 새지 않는다
- 설계에 없는 구조(파일 분리, 저장 방식, 디렉터리)는 만들기 전에 먼저 묻는다
- 아키텍처, 시퀀스 다이어그램에는 설정값(줄 수, 초, SDK 설정)을 넣지 않는다. 구성 요소와 흐름만
- 다이어그램은 실행 주체별 색과 범례를 넣는다. 렌더: `npx -y @mermaid-js/mermaid-cli -i X.mmd -o X.png -t redux-color -b white -s 2`
- 단계가 끝나면 v0.3 문서의 해당 단계에 진행 기록(날짜, 확인한 것, 남은 것)을 남긴다

## 개발 환경과 외부 상태
- 경로: 이 저장소 `~/Desktop/projects/ai/ai-triage`(git 아님), 대상 앱 NDGL `~/Desktop/projects/나도갈래/NDGL`
- 비밀값: `ai-triage/.env`에 `SENTRY_CLIENT_SECRET`(64자 hex). Slack 웹훅 URL은 아직 없음(1단계에서 사용자에게 받음)
- 웹훅 샘플: `samples/sentry-webhook/`(`new.json`, `regression-1.json`, `regression-2.json`). 각 파일은 `headers`, `signature`, `body`, 일부는 `raw_body` 포함. 서명 검증, 파싱 테스트에 쓴다
- Sentry: org `woojjam-o7`, project `ndgl`, `sentry` CLI 로그인됨
  - Internal Integration `ai-triage-probe-13219c`(sentryAppId 197376, `event:read`, Alert Rule Action)
  - 알림 규칙 `ai-triage-new`(6446029, 신규), `ai-triage-regression`(6446030, 재발). 기본 이메일 규칙 6440226은 끔
  - Integration 웹훅 URL은 예전 ngrok 주소다. 새 ngrok 주소로 바꿔야 실전송이 온다
  - org 범위 sentry-apps API는 절대 경로(`https://sentry.io/api/0/organizations/woojjam-o7/sentry-apps/`)로 호출
- NDGL(커밋 안 함, 배포 안 함): Sentry SDK, `sentry-logback`(breadcrumb), `SentryConfig`(breadcrumb 마스킹, 로그 이벤트 끔), 릴리스에 커밋 SHA 주입(bootRun, Dockerfile, 배포 워크플로)
- NDGL 로컬 실행: 임시 MySQL `docker run -d --rm --name ndgl-sentry-verify-mysql -e MYSQL_ROOT_PASSWORD=verify -e MYSQL_DATABASE=ndgl -p 13306:3306 mysql:8`, 이후 `SPRING_PROFILES_ACTIVE=local`, `SPRING_DATASOURCE_URL=jdbc:mysql://localhost:13306/ndgl?allowPublicKeyRetrieval=true&useSSL=false`, `SPRING_DATASOURCE_PASSWORD=verify`, `SENTRY_DSN`(`sentry dsn list woojjam-o7/ndgl`), `SENTRY_ENVIRONMENT=local-verification`로 `./gradlew :application:bootRun --args='--server.port=18077'`. 임시 오류 엔드포인트는 `/actuator/**`(permitAll) 아래 두고 끝나면 지운다
- NDGL에는 결제, 재고 도메인이 없다. 금액, 한정 수량 사례는 다른 프로젝트가 필요
