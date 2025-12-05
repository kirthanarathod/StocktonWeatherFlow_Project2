import requests
import json
import os
from datetime import datetime, timedelta
from pymongo import MongoClient
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

MONGO_URI = os.getenv("MONGODB_URI")
DB_NAME = os.getenv("MONGO_DB_NAME")
COLLECTION_NAME = os.getenv("MONGO_COLLECTION_RAW")

# Connect to MongoDB (correct place)
client = MongoClient(MONGO_URI)
db = client[DB_NAME]
collection = db[COLLECTION_NAME]

print("Connected to DB:", DB_NAME, "Collection:", COLLECTION_NAME)

def fetch_nws_data():
    station_id = "KSCK"

    # Prepare dates
    end_date = datetime.utcnow().replace(microsecond=0)
    start_date = end_date - timedelta(days=365)

    end_iso = end_date.strftime("%Y-%m-%dT%H:%M:%SZ")
    start_iso = start_date.strftime("%Y-%m-%dT%H:%M:%SZ")

    url = f"https://api.weather.gov/stations/{station_id}/observations?start={start_iso}&end={end_iso}"

    headers = {"User-Agent": "comp263-project (kirthanabhukya@gmail.com)"}

    print("📡 Fetching weather data from NWS...")
    response = requests.get(url, headers=headers)

    if response.status_code != 200:
        print("❌ API request failed:", response.json())
        return []

    data = response.json()
    records = []

    for item in data.get("features", []):
        props = item.get("properties", {})

        payload = {
            "timestamp": props.get("timestamp"),
            "temperature_C": props.get("temperature", {}).get("value"),
            "rainfall_mm": props.get("precipitationLastHour", {}).get("value"),
            "humidity_%": props.get("relativeHumidity", {}).get("value"),
        }

        metadata = {
            "author": "Keerthana Bhukya",
            "team_name": "StocktonWeatherFlow",
            "ingest_time_utc": datetime.utcnow().isoformat(),
            "record_source": "NWS_API_KSCK",
            "source_timestamp": props.get("timestamp"),
            "data_quality": "raw",
            "api_request_id": item.get("id"),
            "etl_batch_id": f"batch-{int(datetime.utcnow().timestamp())}"
        }

        doc = {
            "payload": payload,
            "metadata": metadata
        }

        records.append(doc)

    return records

def insert_to_mongo(records):
    if not records:
        print("❌ No records to insert.")
        return

    print(f"📥 Inserting {len(records)} records into MongoDB...")
    collection.insert_many(records)
    print("✔ Data inserted successfully!")

if __name__ == "__main__":
    records = fetch_nws_data()
    insert_to_mongo(records)