import os
from datetime import datetime

from dotenv import load_dotenv
from pymongo import MongoClient
from clickhouse_driver import Client

load_dotenv()  # read .env file


# ---------- helper to make timestamps safe ----------
def safe_dt(value):
    """
    Make sure we always send a valid datetime to ClickHouse.
    - If it's already a datetime -> return it.
    - If it's a string ISO timestamp -> parse it.
    - If it's None or bad -> use current UTC time.
    """
    if isinstance(value, datetime):
        return value

    if isinstance(value, str):
        # handle "2025-11-26T03:12:00Z" or "2025-11-26T03:12:00+00:00"
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return datetime.utcnow()

    # None or unknown type
    return datetime.utcnow()


# --- Mongo config ---
mongo_uri = os.getenv("MONGODB_URI")
mongo_db_name = os.getenv("MONGO_DB_NAME")
mongo_collection_name = os.getenv("MONGO_COLLECTION_RAW")

# --- ClickHouse config ---
ch_host = os.getenv("CLICKHOUSE_HOST", "localhost")
ch_port = int(os.getenv("CLICKHOUSE_PORT", "9000"))
ch_db = os.getenv("CLICKHOUSE_DB", "weather_warehouse")


def fetch_from_mongo():
    client = MongoClient(mongo_uri)
    db = client[mongo_db_name]
    coll = db[mongo_collection_name]

    docs = list(coll.find())
    print(f"✓ Fetched {len(docs)} docs from MongoDB")
    return docs


def load_into_clickhouse(docs):
    if not docs:
        print("X No docs to load into ClickHouse.")
        return

    ch = Client(host=ch_host, port=ch_port, database=ch_db)

    rows = []
    for d in docs:
        rows.append((
            d.get("station_id", "unknown"),
            safe_dt(d.get("timestamp_utc")),          # <-- fixed
            float(d.get("temperature_C") or 0),
            float(d.get("precipitation_mm") or 0),
            float(d.get("humidity_percent") or 0),
            safe_dt(d.get("source_timestamp")),       # <-- fixed
            d.get("api_request_id", ""),
            d.get("etl_batch_id", ""),
        ))

    print(f"→ Inserting {len(rows)} rows into ClickHouse...")
    ch.execute(
        """
        INSERT INTO weather_observations (
            station_id,
            obs_time,
            temperature_c,
            rainfall_mm,
            humidity_pct,
            source_timestamp,
            api_request_id,
            etl_batch_id
        ) VALUES
        """,
        rows,
    )
    print("✓ Inserted into ClickHouse successfully.")


if __name__ == "__main__":
    docs = fetch_from_mongo()
    load_into_clickhouse(docs)