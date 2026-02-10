#!/usr/bin/env python3
"""Test location and signal estimation functions."""

from radio import maidenhead_to_latlon, haversine_distance, estimate_signal_strength, TARGET_CENTROIDS

# Test Maidenhead conversion
print('Maidenhead Grid Square Tests:')
print('CM98:', maidenhead_to_latlon('CM98'))
print('CN88:', maidenhead_to_latlon('CN88'))
print()

# Test distance calculation
cm98_lat, cm98_lon = maidenhead_to_latlon('CM98')
print(f'CM98 location: {cm98_lat:.2f}°N, {cm98_lon:.2f}°W')
print()

# Distance to various target areas
print('Distances from CM98 to target areas:')
for target, coords in sorted(TARGET_CENTROIDS.items()):
    dist = haversine_distance(cm98_lat, cm98_lon, coords[0], coords[1])
    print(f'  {target:4s}: {dist:6.0f} km')
print()

# Estimate signal for RNZ on 13755 kHz (Pacific target)
pac_coords = TARGET_CENTROIDS['PAC']
dist_pac = haversine_distance(cm98_lat, cm98_lon, pac_coords[0], pac_coords[1])
signal_day = estimate_signal_strength(13755, dist_pac, is_daytime=True)
signal_night = estimate_signal_strength(13755, dist_pac, is_daytime=False)
print(f'RNZ Pacific 13755 kHz (distance {dist_pac:.0f} km):')
print(f'  Daytime:   {signal_day:.1f} dBm')
print(f'  Nighttime: {signal_night:.1f} dBm')
