# StocktonWeatherFlow – Weather Analytics ETL Pipeline

End-to-end weather analytics pipeline for Stockton, CA built for COMP-263.

**Flow:**  
NWS API → MongoDB (raw + enriched) → ClickHouse (aggregates) → Redis (cache) → FastAPI → Web Dashboard

The project ingests hourly observations from the National Weather Service (station KSCK), stores them with metadata in MongoDB, computes daily aggregates in ClickHouse, caches the latest results in Redis, and exposes them through a FastAPI backend and local dashboard.

---

## 1. Project Structure

```text
StocktonWeatherFlow/
├── etl/
│   ├── fetch_api_to_mongo.py        # NWS API → MongoDB raw_observations
│   ├── mongo_to_clickhouse.py      # MongoDB enriched → ClickHouse tables
│   ├── clickhouse_to_redis.py      # ClickHouse → Redis cache
│   └── __init__.py
├── api/
│   ├── main.py                     # FastAPI app (JSON APIs + dashboard route)
│   ├── templates/
│   │   └── dashboard.html          # Front-end dashboard
│   └── static/                     # (optional) CSS / JS assets
├── requirements.txt
├── .env.example                    # Example environment config (no secrets)
└── README.md
