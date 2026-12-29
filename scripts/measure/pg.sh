#!/usr/bin/env bash
# 측정 전용 PostgreSQL. 데이터는 tmpfs에 두어 볼륨이 남지 않는다.
# 사용: scripts/measure/pg.sh up|down (포트는 PG_PORT, 기본 25432)
set -euo pipefail
NAME=measure-11-postgres
PORT=${PG_PORT:-25432}
REPO=${REPO:-$(cd "$(dirname "$0")/../.." && pwd)}
case "${1:-}" in
  up)
    docker run -d --rm --name "$NAME" --tmpfs /var/lib/postgresql/data \
      -e POSTGRES_USER=measure -e POSTGRES_PASSWORD=measure -e POSTGRES_DB=measure \
      -v "$REPO/db/init:/docker-entrypoint-initdb.d:ro" \
      -p "127.0.0.1:$PORT:5432" postgres:16 >/dev/null
    # 초기화용 임시 서버는 TCP를 열지 않으므로 TCP로 확인한다
    for _ in $(seq 60); do
      docker exec "$NAME" psql -h 127.0.0.1 -U measure -d measure -qAtc 'SELECT slack_ts FROM raw_alert LIMIT 1' >/dev/null 2>&1 && { echo ready; exit 0; }
      sleep 0.5
    done
    echo "timeout" >&2; exit 1 ;;
  down) docker rm -f "$NAME" ;;
  *) echo "usage: $0 up|down" >&2; exit 2 ;;
esac
