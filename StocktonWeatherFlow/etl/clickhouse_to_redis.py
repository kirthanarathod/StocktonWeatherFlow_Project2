import os
import json
from datetime import datetime, timezone

from dotenv import load_dotenv
from clickhouse_driver import Client
import redis

load_dotenv()

# ClickHouse config
CH_HOST = os.getenv("CLICKHOUSE_HOST", "localhost")
CH_PORT = int(os.getenv("CLICKHOUSE_PORT", "9000"))
CH_DB   = os.getenv("CLICKHOUSE_DB", "weather_warehouse")

# Redis config
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_TTL  = int(os.getenv("REDIS_TTL_SEC", "300"))

KEY_DATA  = "weather:stockton:daily_agg"
KEY_META  = "weather:stockton:cache_meta"


def fetch_daily_from_clickhouse():
    client = Client(host=CH_HOST, port=CH_PORT, database=CH_DB)

    rows = client.execute("""
        SELECT
            day,
            avg_temp_c,
            total_rain_mm,
            records
        FROM weather_daily_agg
        ORDER BY day
    """)

    result = []
    for day, avg_temp_c, total_rain_mm, records in rows:
        result.append({
            "day": day.isoformat(),
            "avg_temp_c": float(avg_temp_c),
            "total_rain_mm": float(total_rain_mm),
            "records": int(records),
        })

    return result


def write_to_redis(data):
    r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)

    now_utc = datetime.now(timezone.utc).isoformat()

    r.set(KEY_DATA, json.dumps(data), ex=REDIS_TTL)

    meta = {
        "cache_timestamp": now_utc,
        "data_version": now_utc,
        "refresh_interval_sec": REDIS_TTL,
        "sync_status": "full",
    }
    r.set(KEY_META, json.dumps(meta))

    print(f"✓ Cached {len(data)} days into Redis with TTL={REDIS_TTL}s")


if __name__ == "__main__":
    daily = fetch_daily_from_clickhouse()
    print(f"Fetched {len(daily)} daily rows from ClickHouse")
    write_to_redis(daily)