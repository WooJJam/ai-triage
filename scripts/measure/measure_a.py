"""측정 A: 같은 알림 N건 동시 전송. 회차마다 표를 비우고 부모 알림 수, 행 수, 응답 코드를 센다.

실행: .venv/bin/python scripts/measure/measure_a.py --out a.json (준비와 정리는 harness.py 설명)
"""

import argparse
import asyncio
import json
from collections import Counter
from statistics import median

from harness import PG_PORT, RESULTS, Bench


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--rounds", type=int, default=30)
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--slack-delay", type=float, default=0.1)
    p.add_argument("--out", default="a.json")
    a = p.parse_args()
    results = []
    async with Bench(a.slack_delay) as b:
        client = await b.start_app(PG_PORT)
        # 클라이언트 연결을 미리 만들어 연결 수립 차이를 줄인다
        await asyncio.gather(*(client.get("/__measure/warmup") for _ in range(a.n)))
        for label, warm in (("연결 없음", 0), ("연결 5개", 5)):
            for i in range(a.rounds):
                await b.prepare(client, warm)
                req = b.request()
                res = await asyncio.gather(*(b.post(client, req) for _ in range(a.n)))
                arrivals = await b.settle(client)
                rows, with_ts = await b.rows()
                assert len(arrivals) == a.n
                results.append({
                    "pool": label, "round": i + 1, "parents": len(b.slack.parents), "replies": len(b.slack.replies),
                    "updates": len(b.slack.updates), "rows": rows, "rows_with_ts": with_ts,
                    "codes": dict(Counter(str(c) for c, _ in res)), "max_ms": round(max(t for _, t in res) * 1000, 1),
                    "arrival_spread_ms": round((max(arrivals) - min(arrivals)) * 1000, 1),
                })
        await client.aclose()
    (RESULTS / a.out).write_text(json.dumps({"args": vars(a), "rounds": results}, ensure_ascii=False, indent=1))
    for label in ("연결 없음", "연결 5개"):
        rs = [r for r in results if r["pool"] == label]
        ps = [r["parents"] for r in rs]
        codes = sum((Counter(r["codes"]) for r in rs), Counter())
        print(f"[{label}] 회차 {len(rs)}, 동시 {a.n}건")
        print(f"  부모 알림 최소 {min(ps)}, 중앙값 {median(ps)}, 최대 {max(ps)}, 분포 {dict(sorted(Counter(ps).items()))}")
        print(f"  행 수 {dict(Counter(r['rows'] for r in rs))}, ts 저장된 행 {dict(Counter(r['rows_with_ts'] for r in rs))}, 답글 {sum(r['replies'] for r in rs)}, 응답 {dict(codes)}")
        print(f"  최대 응답 ms: 중앙값 {median(r['max_ms'] for r in rs)}, 최대 {max(r['max_ms'] for r in rs)}; 도착 간격 ms 중앙값 {median(r['arrival_spread_ms'] for r in rs)}, 최대 {max(r['arrival_spread_ms'] for r in rs)}")


asyncio.run(main())
