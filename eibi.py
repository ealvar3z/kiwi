#!/usr/bin/env python3
"""
EiBi Shortwave Database Parser
Downloads and parses the EiBi frequency schedule for shortwave stations.
"""

import os
import csv
import json
import datetime
import urllib.request
from typing import List, Dict, Optional

# EiBi URLs (they update seasonally, usually sked-aXX.csv where XX is season)
EIBI_BASE_URL = "http://www.eibispace.de/dx/"
EIBI_FILENAME = "sked-b24.csv"  # B-schedule (current season)
EIBI_URL = EIBI_BASE_URL + EIBI_FILENAME

def download_eibi(cache_dir: str = "recordings") -> str:
    """Download EiBi database if not cached or outdated.

    Returns path to cached CSV file.
    """
    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, "eibi_stations.csv")

    # Check if cache exists and is recent (< 7 days old)
    if os.path.exists(cache_path):
        file_age = datetime.datetime.now() - datetime.datetime.fromtimestamp(
            os.path.getmtime(cache_path)
        )
        if file_age.days < 7:
            return cache_path

    # Download fresh copy
    try:
        print(f"Downloading EiBi database from {EIBI_URL}...")
        with urllib.request.urlopen(EIBI_URL, timeout=10) as response:
            data = response.read()

        with open(cache_path, 'wb') as f:
            f.write(data)

        print(f"✓ Downloaded {len(data)} bytes to {cache_path}")
        return cache_path

    except Exception as e:
        print(f"✗ Failed to download EiBi database: {e}")
        if os.path.exists(cache_path):
            print(f"  Using cached version from {cache_path}")
            return cache_path
        raise


def parse_time_range(time_str: str) -> Optional[tuple]:
    """Parse time range like '0600-0800' to (start_hour, end_hour).

    Returns None if invalid or 24-hour broadcast.
    """
    if not time_str or '-' not in time_str:
        return None

    try:
        start, end = time_str.split('-')
        start_hour = int(start[:2])
        end_hour = int(end[:2])
        return (start_hour, end_hour)
    except (ValueError, IndexError):
        return None


def parse_days(days_str: str) -> List[int]:
    """Parse days string like '1234567' to list of weekday numbers (0=Mon, 6=Sun).

    Returns empty list if all days or invalid.
    """
    if not days_str or days_str == '1234567':
        return list(range(7))  # All days

    try:
        return [int(d) - 1 for d in days_str if d.isdigit()]
    except ValueError:
        return list(range(7))


def is_station_active(station: Dict, utc_time: datetime.datetime) -> bool:
    """Check if station is broadcasting at given UTC time."""
    # Check day of week
    weekday = utc_time.weekday()  # 0=Monday, 6=Sunday
    if weekday not in station.get('days', []):
        return False

    # Check time range
    time_range = station.get('time_range')
    if not time_range:
        return True  # 24-hour broadcast

    start_hour, end_hour = time_range
    current_hour = utc_time.hour

    # Handle time ranges that cross midnight
    if end_hour < start_hour:
        return current_hour >= start_hour or current_hour < end_hour
    else:
        return start_hour <= current_hour < end_hour


def parse_eibi_csv(csv_path: str) -> List[Dict]:
    """Parse EiBi CSV file and return list of station dictionaries.

    CSV format: freq;time;days;itu;station;lng;target;remarks;power;start;end
    """
    stations = []

    try:
        with open(csv_path, 'r', encoding='utf-8', errors='ignore') as f:
            reader = csv.reader(f, delimiter=';')

            for row in reader:
                # Skip header or invalid rows
                if len(row) < 9 or not row[0].strip().isdigit():
                    continue

                try:
                    freq_khz = float(row[0])
                    time_str = row[1].strip()
                    days_str = row[2].strip()
                    country = row[3].strip()
                    station_name = row[4].strip()
                    language = row[5].strip()
                    target = row[6].strip()
                    site = row[7].strip() if len(row) > 7 else ''
                    power_kw = int(row[8]) if len(row) > 8 and row[8].strip().isdigit() else 0

                    # Parse time range
                    time_range = parse_time_range(time_str)

                    # Parse days
                    days = parse_days(days_str)

                    station = {
                        'freq': freq_khz,
                        'time_str': time_str,
                        'time_range': time_range,
                        'days': days,
                        'country': country,
                        'name': station_name,
                        'language': language,
                        'target': target,
                        'site': site,
                        'power_kw': power_kw,
                    }

                    stations.append(station)

                except (ValueError, IndexError) as e:
                    continue  # Skip malformed rows

    except Exception as e:
        print(f"Error parsing EiBi CSV: {e}")
        return []

    return stations


def get_active_stations(stations: List[Dict],
                       utc_time: Optional[datetime.datetime] = None,
                       freq_min: float = 2000,
                       freq_max: float = 30000,
                       target_areas: Optional[List[str]] = None) -> List[Dict]:
    """Filter stations that are currently broadcasting.

    Args:
        stations: List of station dicts from parse_eibi_csv
        utc_time: UTC time to check (default: now)
        freq_min: Minimum frequency in kHz
        freq_max: Maximum frequency in kHz
        target_areas: List of target area codes to filter (e.g., ['PAC', 'SEA', 'Eu'])

    Returns:
        List of active stations, sorted by frequency
    """
    if utc_time is None:
        utc_time = datetime.datetime.now(datetime.timezone.utc)

    active = []
    for station in stations:
        # Filter by frequency range
        if not (freq_min <= station['freq'] <= freq_max):
            continue

        # Filter by target area if specified
        if target_areas and station['target'] not in target_areas:
            continue

        # Check if active now
        if is_station_active(station, utc_time):
            active.append(station)

    # Sort by frequency
    active.sort(key=lambda s: s['freq'])

    return active


if __name__ == '__main__':
    # Test the parser
    csv_path = download_eibi()
    stations = parse_eibi_csv(csv_path)
    print(f"\nParsed {len(stations)} stations from EiBi database")

    # Show active stations now
    active = get_active_stations(stations, freq_min=5000, freq_max=15000)
    print(f"\n{len(active)} SW broadcast stations active now (5-15 MHz):\n")

    for i, s in enumerate(active[:30]):  # Show top 30
        print(f"{i+1:2d}. {s['freq']:7.0f} kHz  "
              f"{s['name'][:35]:35s}  {s['language']:2s}  "
              f"→{s['target']:4s}  [{s['time_str']}]")
