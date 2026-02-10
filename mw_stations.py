#!/usr/bin/env python3
"""
MW (AM Broadcast) Station Database
Downloads and parses FCC AM station data for North America.
"""

import os
import csv
import json
import urllib.request
import re
from typing import List, Dict, Optional
import math

# FCC AM Query database (updated regularly)
# This is a static export of the FCC AM station database
FCC_AM_URL = "https://www.fcc.gov/media/engineering/am-station-list"

# For now, we'll use a curated list. In production, parse FCC data
# Format: freq, call, city, state, lat, lon, power_day_kw, power_night_kw

def haversine_distance(lat1, lon1, lat2, lon2):
    """Calculate great-circle distance in km."""
    R = 6371  # Earth radius in km
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = math.sin(dlat/2)**2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

    return R * c


def load_mw_database(cache_file="recordings/mw_stations.json"):
    """Load MW station database from cache or create sample data.

    In production, this would download from FCC/IC/IFT databases.
    For now, using sample data for common stations.
    """
    if os.path.exists(cache_file):
        with open(cache_file, 'r') as f:
            return json.load(f)

    # Sample database - in production, download from FCC
    # Format: {freq: [{call, city, state, lat, lon, power_day, power_night}, ...]}
    stations = {
        "540": [
            {"call": "KFLW", "city": "Klamath Falls", "state": "OR", "lat": 42.225, "lon": -121.782,
             "power_day": 1.0, "power_night": 1.0},
        ],
        "560": [
            {"call": "KSFO", "city": "San Francisco", "state": "CA", "lat": 37.7749, "lon": -122.4194,
             "power_day": 5.0, "power_night": 5.0},
            {"call": "WQAM", "city": "Miami", "state": "FL", "lat": 25.7617, "lon": -80.1918,
             "power_day": 5.0, "power_night": 5.0},
        ],
        "640": [
            {"call": "KFI", "city": "Los Angeles", "state": "CA", "lat": 34.0522, "lon": -118.2437,
             "power_day": 50.0, "power_night": 50.0},
        ],
        "680": [
            {"call": "KNBR", "city": "San Francisco", "state": "CA", "lat": 37.7749, "lon": -122.4194,
             "power_day": 50.0, "power_night": 50.0},
        ],
        "710": [
            {"call": "KIRO", "city": "Seattle", "state": "WA", "lat": 47.6062, "lon": -122.3321,
             "power_day": 50.0, "power_night": 50.0},
        ],
        "740": [
            {"call": "KCBS", "city": "San Francisco", "state": "CA", "lat": 37.7749, "lon": -122.4194,
             "power_day": 50.0, "power_night": 50.0},
        ],
        "750": [
            {"call": "KXL", "city": "Portland", "state": "OR", "lat": 45.5152, "lon": -122.6784,
             "power_day": 50.0, "power_night": 50.0},
            {"call": "WSB", "city": "Atlanta", "state": "GA", "lat": 33.7490, "lon": -84.3880,
             "power_day": 50.0, "power_night": 50.0},
        ],
        "770": [
            {"call": "KKOB", "city": "Albuquerque", "state": "NM", "lat": 35.0844, "lon": -106.6504,
             "power_day": 50.0, "power_night": 50.0},
            {"call": "WABC", "city": "New York", "state": "NY", "lat": 40.7128, "lon": -74.0060,
             "power_day": 50.0, "power_night": 50.0},
        ],
        "810": [
            {"call": "KGO", "city": "San Francisco", "state": "CA", "lat": 37.7749, "lon": -122.4194,
             "power_day": 50.0, "power_night": 50.0},
            {"call": "WGY", "city": "Albany", "state": "NY", "lat": 42.6526, "lon": -73.7562,
             "power_day": 50.0, "power_night": 50.0},
        ],
        "880": [
            {"call": "KIXI", "city": "Seattle", "state": "WA", "lat": 47.6062, "lon": -122.3321,
             "power_day": 50.0, "power_night": 10.0},
        ],
        "910": [
            {"call": "KKSN", "city": "Portland", "state": "OR", "lat": 45.5152, "lon": -122.6784,
             "power_day": 5.0, "power_night": 5.0},
        ],
        "1010": [
            {"call": "KXPS", "city": "Thousand Palms", "state": "CA", "lat": 33.8203, "lon": -116.3886,
             "power_day": 50.0, "power_night": 10.0},
        ],
        "1070": [
            {"call": "KNX", "city": "Los Angeles", "state": "CA", "lat": 34.0522, "lon": -118.2437,
             "power_day": 50.0, "power_night": 50.0},
        ],
    }

    # Save to cache
    os.makedirs(os.path.dirname(cache_file) if os.path.dirname(cache_file) else ".", exist_ok=True)
    with open(cache_file, 'w') as f:
        json.dump(stations, f, indent=2)

    return stations


def get_stations_on_frequency(freq_khz, stations_db):
    """Get all stations on a given frequency.

    Args:
        freq_khz: Frequency in kHz
        stations_db: Database dict from load_mw_database()

    Returns:
        List of station dicts
    """
    freq_str = str(int(freq_khz))
    return stations_db.get(freq_str, [])


def estimate_mw_signal(distance_km, power_kw, is_daytime=True):
    """Estimate MW signal strength in dBm.

    Simplified groundwave/skywave propagation model.
    """
    # Assumed frequency: 1 MHz (middle of MW band)
    # EIRP from transmitter power
    tx_power_dbm = 10 * math.log10(power_kw * 1000)  # Convert kW to dBm

    if is_daytime:
        # Daytime: groundwave only, limited range
        if distance_km > 200:
            # Beyond groundwave range during day
            return -127.0
        # Groundwave path loss (rough approximation)
        path_loss_db = 95 + 20 * math.log10(distance_km)
        absorption_db = 5  # Ground absorption
    else:
        # Nighttime: skywave propagation possible
        if distance_km < 100:
            # Local groundwave
            path_loss_db = 95 + 20 * math.log10(distance_km)
            absorption_db = 3
        else:
            # Skywave (single hop ~500-2000 km optimal)
            if 300 < distance_km < 3000:
                # Good skywave range
                path_loss_db = 100 + 10 * math.log10(distance_km)
                absorption_db = 8
            else:
                # Multi-hop or too close/far
                path_loss_db = 110 + 15 * math.log10(max(100, distance_km))
                absorption_db = 15

    rx_signal_dbm = tx_power_dbm - path_loss_db - absorption_db

    return max(-130.0, min(-30.0, rx_signal_dbm))


def find_likely_stations(freq_khz, user_lat, user_lon, stations_db, is_daytime=True, max_results=10):
    """Find likely stations on frequency, sorted by estimated signal strength.

    Args:
        freq_khz: Tuned frequency
        user_lat, user_lon: Receiver location
        stations_db: Database from load_mw_database()
        is_daytime: Day/night propagation
        max_results: Maximum stations to return

    Returns:
        List of station dicts with added 'distance_km' and 'est_signal_dbm' fields
    """
    stations = get_stations_on_frequency(freq_khz, stations_db)

    if not stations:
        return []

    # Calculate distance and signal for each
    results = []
    for station in stations:
        distance = haversine_distance(
            user_lat, user_lon,
            station['lat'], station['lon']
        )

        # Use night power at night, day power during day
        power = station['power_night'] if not is_daytime else station['power_day']

        est_signal = estimate_mw_signal(distance, power, is_daytime)

        station_copy = station.copy()
        station_copy['distance_km'] = distance
        station_copy['est_signal_dbm'] = est_signal

        results.append(station_copy)

    # Sort by estimated signal strength (strongest first)
    results.sort(key=lambda s: s['est_signal_dbm'], reverse=True)

    return results[:max_results]


def extract_call_signs(text):
    """Extract North American call signs from text.

    Patterns:
    - US: W/K + 2-4 letters (e.g., KGO, WABC, KRLD)
    - Canada: C + 2-5 letters (e.g., CBL, CFRB, CKNW)
    - Mexico: XE/XH + 1-4 letters (e.g., XEW, XERF)

    Returns:
        List of found call signs (uppercase)
    """
    patterns = [
        r'\b[KW][A-Z]{2,4}\b',      # US AM stations
        r'\bC[A-Z]{2,5}\b',         # Canadian stations
        r'\bXE[A-Z]{1,4}\b',        # Mexican stations
        r'\bXH[A-Z]{1,4}\b',        # Mexican stations
    ]

    call_signs = []
    text_upper = text.upper()

    for pattern in patterns:
        matches = re.findall(pattern, text_upper)
        call_signs.extend(matches)

    # Remove duplicates while preserving order
    seen = set()
    unique_calls = []
    for call in call_signs:
        if call not in seen:
            seen.add(call)
            unique_calls.append(call)

    return unique_calls


if __name__ == '__main__':
    # Test the module
    print("Loading MW station database...")
    db = load_mw_database()
    print(f"Loaded {sum(len(v) for v in db.values())} stations on {len(db)} frequencies")
    print()

    # Test lookup
    print("Stations on 810 kHz:")
    stations = get_stations_on_frequency(810, db)
    for s in stations:
        print(f"  {s['call']:6s} {s['city']:20s} {s['state']:2s}  "
              f"{s['power_day']:4.0f}kW day / {s['power_night']:4.0f}kW night")
    print()

    # Test signal estimation from San Francisco area
    print("Likely stations from CM98 (San Francisco area) at night:")
    likely = find_likely_stations(810, 38.5, -121.0, db, is_daytime=False)
    for s in likely:
        print(f"  {s['call']:6s} {s['city']:15s} {s['state']:2s}  "
              f"{s['distance_km']:6.0f}km  {s['est_signal_dbm']:5.0f}dBm")
    print()

    # Test call sign extraction
    test_text = "You're listening to KGO San Francisco, news and talk at 810 on your AM dial"
    print(f"Test text: {test_text}")
    print(f"Found call signs: {extract_call_signs(test_text)}")
