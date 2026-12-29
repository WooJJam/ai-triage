"""측정 B: 느린 DB에서 응답 시간과 응답 코드.

실행: .venv/bin/python scripts/measure/measure_b.py --out b.json (약 9분, 준비와 정리는 harness.py 설명)

지연 방법
- proxy: 앱과 DB 사이 프록시가 작업 종류별로 응답을 늦춘다(connect, select, insert, reset)
- lock: 다른 세션이 raw_alert에 ACCESS EXCLUSIVE 잠금을 잡는다(값은 요청 뒤 잡고 있는 시간)
- trigger: INSERT 앞에서 pg_sleep을 실행한다
"""

import argparse
import asyncio
import json
from collections import Counter
from statistics import median

import asyncpg

from harness import DSN, PG_PORT, RESULTS, Bench, free_port

HANG = 10.0


def every(d: float, **over: float) -> dict[str, float]:
    return {"connect": d, "select": d, "insert": d, "reset": d, "update": d, **over}


# (이름, 구분, 미리 만든 연결 수, 동시 건수(same이면 같은 알림, 아니면 서로 다른 알림), 지연)
SCENARIOS = [
    ("기준: 지연 없음, 연결 있음", "기준", 5, 1, {}),
    ("기준: 지연 없음, 연결 없음", "기준", 0, 1, {}),
    ("쿼리 0.1초, 연결 있음", "안", 5, 1, {"select": 0.1, "insert": 0.1}),
    ("쿼리 0.2초, 연결 있음", "안", 5, 1, {"select": 0.2, "insert": 0.2}),
    ("쿼리 0.25초, 연결 있음", "안", 5, 1, {"select": 0.25, "insert": 0.25}),
    ("쿼리 0.28초, 연결 있음", "안", 5, 1, {"select": 0.28, "insert": 0.28}),
    ("쿼리와 연결 0.28초, 연결 없음", "안", 0, 1, {"connect": 0.28, "select": 0.28, "insert": 0.28}),
    ("모든 왕복 0.1초, 연결 있음", "안", 5, 1, every(0.1)),
    ("모든 왕복 0.2초, 연결 있음", "안", 5, 1, every(0.2)),
    ("모든 왕복 0.25초, 연결 있음", "안", 5, 1, every(0.25)),
    ("모든 왕복 0.28초, 연결 있음", "안", 5, 1, every(0.28)),
    ("모든 왕복 0.2초, 연결 없음", "안", 0, 1, every(0.2)),
    ("연결과 쿼리 0.28초, 정리 0.1초, 연결 없음", "안", 0, 1, every(0.28, reset=0.1)),
    ("INSERT만 0.25초(trigger), 연결 있음", "안", 5, 1, {"trigger": 0.25}),
    ("DB 포트 닫힘", "초과", 0, 1, {"closed": 1}),
    ("연결 무응답", "초과", 0, 1, {"connect": HANG}),
    ("조회 무응답, 연결 있음", "초과", 5, 1, {"select": HANG}),
    ("연결 0.28초 뒤 조회 무응답", "초과", 0, 1, {"connect": 0.28, "select": HANG}),
    ("저장 무응답, 연결 있음", "초과", 5, 1, {"insert": HANG}),
    ("모든 왕복 0.28초, 저장 무응답, 연결 있음", "초과", 5, 1, every(0.28, insert=HANG)),
    ("연결과 조회 0.28초, 정리 0.1초, 저장 무응답, 연결 없음", "초과", 0, 1, every(0.28, reset=0.1, insert=HANG)),
    ("표 잠금 계속(lock), 연결 있음", "초과", 5, 1, {"lock": HANG}),
    ("INSERT 1초(trigger), 연결 있음", "초과", 5, 1, {"trigger": 1.0}),
    ("다른 알림 10건 동시, 모든 왕복 0.1초, 연결 있음", "동시", 5, 10, every(0.1)),
    ("다른 알림 10건 동시, 모든 왕복 0.14초, 연결 있음", "동시", 5, 10, every(0.14)),
    ("다른 알림 10건 동시, 모든 왕복 0.2초, 연결 있음", "동시", 5, 10, every(0.2)),
    ("같은 알림 10건 동시, 모든 왕복 0.1초, 연결 있음", "동시", 5, 10, {**every(0.1), "same": 1}),
    ("같은 알림 10건 동시, DB 포트 닫힘", "동시", 0, 10, {"closed": 1, "same": 1}),
]


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--rounds", type=int, default=20)
    p.add_argument("--slack-delay", type=float, default=0.1)
    p.add_argument("--slack-off", action="store_true", help="대조군: 토큰을 비워 Slack 전송을 끈다")
    p.add_argument("--only", default="", help="이름에 이 글자가 든 상황만")
    p.add_argument("--out", default="b.json")
    a = p.parse_args()
    out = []
    async with Bench(a.slack_delay) as b:
        proxied = await b.start_app(b.proxy_port, slack=not a.slack_off)
        closed = await b.start_app(free_port())
        locker = await asyncpg.connect(DSN.format(PG_PORT))
        await b.pg.execute("""
            CREATE OR REPLACE FUNCTION measure_sleep() RETURNS trigger LANGUAGE plpgsql AS
            $$ BEGIN PERFORM pg_sleep(TG_ARGV[0]::float8); RETURN NEW; END $$""")
        await asyncio.gather(*(proxied.get("/__measure/warmup") for _ in range(10)))
        for name, group, warm, n, delays in SCENARIOS:
            if a.only not in name:
                continue
            delays = dict(delays)
            trigger, lock = delays.pop("trigger", 0), delays.pop("lock", 0)
            same = delays.pop("same", 0)
            client = closed if delays.pop("closed", 0) else proxied
            if trigger:
                await b.pg.execute(f"CREATE TRIGGER measure_slow BEFORE INSERT ON raw_alert FOR EACH ROW EXECUTE FUNCTION measure_sleep('{trigger}')")
            samples, per_round = [], []
            for _ in range(a.rounds):
                await b.prepare(client, warm)
                b.proxy.delays = delays
                reqs = [b.request()] * n if same else [b.request() for _ in range(n)]
                tx = None
                if lock:
                    tx = locker.transaction()
                    await tx.start()
                    await locker.execute("LOCK TABLE raw_alert IN ACCESS EXCLUSIVE MODE")
                res = await asyncio.gather(*(b.post(client, r) for r in reqs))
                ops = dict(Counter(b.proxy.seen))
                if tx:
                    await tx.rollback()
                b.proxy.delays = {}
                await b.settle(client)
                rows, with_ts = await b.rows()
                samples += res
                per_round.append({"rows": rows, "rows_with_ts": with_ts, "parents": len(b.slack.parents), "replies": len(b.slack.replies), "ops": ops})
            if trigger:
                await b.pg.execute("DROP TRIGGER measure_slow ON raw_alert")
            ms = sorted(t * 1000 for _, t in samples)
            rec = {
                "name": name, "group": group, "codes": dict(Counter(str(c) for c, _ in samples)),
                "min_ms": round(ms[0]), "median_ms": round(median(ms)), "max_ms": round(ms[-1]),
                "over_1s": sum(m > 1000 for m in ms), "count": len(ms),
                "samples": [(c, round(t * 1000, 1)) for c, t in samples], "rounds": per_round,
            }
            out.append(rec)
            tot = lambda k: sum(r[k] for r in per_round)  # noqa: E731
            print(f"[{group}] {name}: 응답 {rec['codes']}, ms 최소 {rec['min_ms']} 중앙값 {rec['median_ms']} 최대 {rec['max_ms']}, "
                  f"1초 초과 {rec['over_1s']}/{rec['count']}, 저장 행 {tot('rows')}, 부모 {tot('parents')}, 답글 {tot('replies')}, 첫 회차 작업 {per_round[0]['ops']}", flush=True)
        await locker.close()
        await proxied.aclose()
        await closed.aclose()
    (RESULTS / a.out).write_text(json.dumps({"args": vars(a), "scenarios": out}, ensure_ascii=False, indent=1))


asyncio.run(main())
