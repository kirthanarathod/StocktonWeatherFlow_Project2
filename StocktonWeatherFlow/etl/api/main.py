import os
import json
from pathlib import Path
from typing import List, Optional

from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from pydantic import BaseModel
from dotenv import load_dotenv
from clickhouse_driver import Client as CHClient
import redis

# --------------------------------------------------------------------
# ENV + BASE DIR
# --------------------------------------------------------------------
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

CLICKHOUSE_HOST = os.getenv("CLICKHOUSE_HOST", "localhost")
CLICKHOUSE_PORT = int(os.getenv("CLICKHOUSE_PORT", "9000"))
CLICKHOUSE_DB = os.getenv("CLICKHOUSE_DB", "weather_warehouse")

REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

CACHE_KEY_DAILY = "weather:stockton:daily_agg"

# --------------------------------------------------------------------
# Pydantic models
# --------------------------------------------------------------------


class DailyWeather(BaseModel):
    day: str            # YYYY-MM-DD
    avg_temp_c: float
    total_rain_mm: float
    records: int


class TodayResponse(BaseModel):
    source: str                 # "redis" | "clickhouse" | "none" | "error"
    cache_age_sec: Optional[int]
    data: Optional[DailyWeather]
    error: Optional[str] = None


class AnomalyResponse(BaseModel):
    day: str
    avg_temp_c: float
    baseline_mean: Optional[float]
    baseline_std: Optional[float]
    z_score: Optional[float]
    is_anomaly: bool
    explanation: str


class SummaryResponse(BaseModel):
    status: str                 # "ok" | "no_data" | "error"
    total_days: int
    avg_temp_c: Optional[float]
    min_temp_c: Optional[float]
    max_temp_c: Optional[float]
    total_rain_mm: Optional[float]
    hottest_day: Optional[str]
    wettest_day: Optional[str]
    error: Optional[str] = None


# --------------------------------------------------------------------
# FastAPI app + clients
# --------------------------------------------------------------------

app = FastAPI(
    title="Stockton Weather Analytics",
    description="NWS → MongoDB → ClickHouse → Redis → FastAPI microservice",
    version="1.0.0",
)

# static + templates for dashboard
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# DB clients
ch = CHClient(host=CLICKHOUSE_HOST, port=CLICKHOUSE_PORT, database=CLICKHOUSE_DB)
r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)


# --------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------


def get_today_from_redis() -> Optional[DailyWeather]:
    raw = r.get(CACHE_KEY_DAILY)
    if not raw:
        return None
    payload = json.loads(raw)
    return DailyWeather(**payload)


def get_cache_age_sec() -> Optional[int]:
    ttl = r.ttl(CACHE_KEY_DAILY)
    if ttl is None or ttl < 0:
        return None
    return int(ttl)


def get_daily_history_from_clickhouse(days: int) -> List[DailyWeather]:
    """
    Last N days of aggregates from ClickHouse.
    """
    rows = ch.execute(
        """
        SELECT
            toDate(day) AS d,
            avg_temp_c,
            total_rain_mm,
            records
        FROM weather_daily_agg
        ORDER BY d DESC
        LIMIT %(limit)s
        """,
        {"limit": int(days)},
    )

    result: List[DailyWeather] = []
    for d, avg_t, rain, rec in rows:
        result.append(
            DailyWeather(
                day=str(d),
                avg_temp_c=float(avg_t),
                total_rain_mm=float(rain),
                records=int(rec),
            )
        )
    return result


# --------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------


@app.get("/health")
def health_check():
    try:
        ch.execute("SELECT 1")
        redis_ok = r.ping()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Health check failed: {e}")
    return {"status": "ok", "redis": redis_ok, "clickhouse": "ok"}


@app.get("/weather/today", response_model=TodayResponse)
def weather_today():
    """
    Uses Redis cache when available; falls back to ClickHouse.
    """
    try:
        # 1) Redis
        cached = get_today_from_redis()
        if cached:
            return TodayResponse(
                source="redis",
                cache_age_sec=get_cache_age_sec(),
                data=cached,
            )

        # 2) ClickHouse fallback (today's aggregate)
        rows = ch.execute(
            """
            SELECT
                toDate(obs_time) AS d,
                avg(temperature_c) AS avg_temp_c,
                sum(rainfall_mm) AS total_rain_mm,
                count() AS records
            FROM weather_observations
            WHERE d = today()
            GROUP BY d
            """
        )

        if not rows:
            return TodayResponse(source="none", cache_age_sec=None, data=None)

        (d, avg_t, rain, rec) = rows[0]
        dto = DailyWeather(
            day=str(d),
            avg_temp_c=float(avg_t),
            total_rain_mm=float(rain),
            records=int(rec),
        )
        return TodayResponse(source="clickhouse", cache_age_sec=None, data=dto)

    except Exception as e:
        # keep it 200 so UI can show a friendly message
        return TodayResponse(
            source="error",
            cache_age_sec=None,
            data=None,
            error=str(e),
        )


@app.get("/weather/history", response_model=List[DailyWeather])
def weather_history(days: int = 7):
    if days <= 0 or days > 60:
        raise HTTPException(status_code=400, detail="days must be between 1 and 60")
    try:
        # reverse so oldest → newest for charts
        return list(reversed(get_daily_history_from_clickhouse(days)))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"History query failed: {e}")


@app.get("/weather/anomaly", response_model=AnomalyResponse)
def weather_anomaly(days_baseline: int = 7, z_threshold: float = 2.0):
    try:
        history = get_daily_history_from_clickhouse(days_baseline + 1)
    except Exception as e:
        return AnomalyResponse(
            day="N/A",
            avg_temp_c=0.0,
            baseline_mean=None,
            baseline_std=None,
            z_score=None,
            is_anomaly=False,
            explanation=f"Failed to query ClickHouse: {e}",
        )

    if len(history) < 2:
        return AnomalyResponse(
            day="N/A",
            avg_temp_c=0.0,
            baseline_mean=None,
            baseline_std=None,
            z_score=None,
            is_anomaly=False,
            explanation="Not enough history to compute anomaly yet.",
        )

    today = history[0]
    baseline = history[1:]

    temps = [d.avg_temp_c for d in baseline]
    mean = sum(temps) / len(temps)
    var = sum((t - mean) ** 2 for t in temps) / len(temps)
    std = var ** 0.5
    z = 0.0 if std == 0 else (today.avg_temp_c - mean) / std
    is_anom = abs(z) >= z_threshold

    explanation = (
        f"Today's avg temp {today.avg_temp_c:.2f}°C vs "
        f"baseline {mean:.2f}°C (std {std:.2f}), z={z:.2f}. "
        f"{'ANOMALY' if is_anom else 'Within normal range'}."
    )

    return AnomalyResponse(
        day=today.day,
        avg_temp_c=today.avg_temp_c,
        baseline_mean=mean,
        baseline_std=std,
        z_score=z,
        is_anomaly=is_anom,
        explanation=explanation,
    )


@app.get("/weather/summary", response_model=SummaryResponse)
def weather_summary(days: int = 7):
    try:
        history = list(reversed(get_daily_history_from_clickhouse(days)))
    except Exception as e:
        return SummaryResponse(
            status="error",
            total_days=0,
            avg_temp_c=None,
            min_temp_c=None,
            max_temp_c=None,
            total_rain_mm=None,
            hottest_day=None,
            wettest_day=None,
            error=str(e),
        )

    if not history:
        return SummaryResponse(
            status="no_data",
            total_days=0,
            avg_temp_c=None,
            min_temp_c=None,
            max_temp_c=None,
            total_rain_mm=None,
            hottest_day=None,
            wettest_day=None,
        )

    temps = [d.avg_temp_c for d in history]
    rains = [d.total_rain_mm for d in history]

    hottest = max(history, key=lambda d: d.avg_temp_c)
    wettest = max(history, key=lambda d: d.total_rain_mm)

    return SummaryResponse(
        status="ok",
        total_days=len(history),
        avg_temp_c=sum(temps) / len(temps),
        min_temp_c=min(temps),
        max_temp_c=max(temps),
        total_rain_mm=sum(rains),
        hottest_day=hottest.day,
        wettest_day=wettest.day,
    )


# --------------------------------------------------------------------
# Dashboard HTML
# --------------------------------------------------------------------


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    """
    Serves the Tailwind/JS dashboard page.
    """
    return templates.TemplateResponse(
        "dashboard.html",
        {"request": request},
    )


# Optional: make "/" go to dashboard too
@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return await dashboard(request)