#!/usr/bin/env -S uv run --python 3.9
# /// script
# requires-python = ">=3.9,<3.10"
# dependencies = [
#   "numpy>=1.24.0",
#   "soundfile>=0.12.0",
#   "lightning-whisper-mlx>=0.0.10",
#   "ollama>=0.3.0",
# ]
# ///
"""Test the quick capture transcription pipeline."""

import sys
import os
import time

print("=" * 60)
print("Testing Quick Capture Transcription Pipeline")
print("=" * 60)

# Find the most recent WAV file
import glob
wav_files = glob.glob('/Users/bb/aiwork/web888/recordings/*.wav')
if not wav_files:
    print("ERROR: No WAV files found in recordings/")
    sys.exit(1)

# Use the one specified or the most recent
test_wav = '/Users/bb/aiwork/web888/recordings/20260208T112247_1140.0kHz_am.wav'
if not os.path.exists(test_wav):
    wav_files.sort(key=os.path.getmtime, reverse=True)
    test_wav = wav_files[0]

print(f"\nTesting with: {os.path.basename(test_wav)}")
file_size = os.path.getsize(test_wav) / 1024
print(f"File size: {file_size:.1f} KB")

# Parse metadata from filename
basename = os.path.basename(test_wav)
parts = basename.replace('.wav', '').split('_')
freq_khz = 1140.0  # Default
mode_str = 'am'
rssi_dbm = -70.0  # Simulated

print(f"Frequency: {freq_khz} kHz")
print(f"Mode: {mode_str.upper()}")
print(f"Signal: {rssi_dbm} dBm (simulated)")

# Step 1: Test Whisper transcription
print("\n" + "=" * 60)
print("Step 1: Testing Whisper Transcription")
print("=" * 60)

try:
    from lightning_whisper_mlx import LightningWhisperMLX

    print("Loading Whisper model (distil-medium.en)...")
    t_start = time.time()
    whisper = LightningWhisperMLX(
        model="distil-medium.en",
        batch_size=12,
        quant=None,
    )
    print(f"✓ Model loaded in {time.time() - t_start:.1f}s")

    print(f"\nTranscribing {os.path.basename(test_wav)}...")
    t_start = time.time()
    result = whisper.transcribe(test_wav)
    transcript = result.get("text", "").strip()
    print(f"✓ Transcription complete in {time.time() - t_start:.1f}s")

    if not transcript:
        print("✗ ERROR: Transcription is empty!")
        sys.exit(1)

    print(f"\n✓ SUCCESS! Transcript:")
    print(f'  "{transcript}"')
    print(f"  Length: {len(transcript)} characters")

except Exception as e:
    import traceback
    print(f"\n✗ FAILED at Whisper transcription:")
    print(traceback.format_exc())
    sys.exit(1)

# Step 2: Test Ollama analysis
print("\n" + "=" * 60)
print("Step 2: Testing Ollama Analysis")
print("=" * 60)

try:
    from ollama import chat as ollama_chat

    print("Checking Ollama connection...")

    analysis_prompt = f"""Analyze this radio broadcast transcript and provide:

1. **Station Identification**: Extract any call signs, station IDs, or station names mentioned. If none, write "None detected"
2. **Topic**: Main subject(s) discussed (1-2 sentences)
3. **Audience**: Intended audience demographic
4. **Potential Biases**: Any detectable political, cultural, or ideological slant
5. **Source**: Best guess at organization/country of origin based on content, call signs mentioned, or language/accent clues
6. **Facts Gleaned**: A bulleted list of concrete facts, data points, or claims mentioned

Transcript:
{transcript}

Format your response as:
## Analysis
- **Station ID**: ...
- **Topic**: ...
- **Audience**: ...
- **Biases**: ...
- **Source**: ...

## Facts
- [fact 1]
- [fact 2]
- ..."""

    print("Sending to Ollama (qwen3:32b)...")
    t_start = time.time()

    response = ollama_chat(
        model="qwen3:32b",
        messages=[{"role": "user", "content": analysis_prompt}],
        options={"num_predict": 1024, "temperature": 0.3}
    )

    analysis = response["message"]["content"]
    print(f"✓ Analysis complete in {time.time() - t_start:.1f}s")

    print(f"\n✓ SUCCESS! Analysis:")
    print(analysis[:500] + "..." if len(analysis) > 500 else analysis)

except Exception as e:
    import traceback
    print(f"\n✗ FAILED at Ollama analysis:")
    print(traceback.format_exc())
    sys.exit(1)

# Step 3: Save to file
print("\n" + "=" * 60)
print("Step 3: Saving to TXT file")
print("=" * 60)

try:
    txt_file = test_wav.replace('.wav', '_test.txt')

    with open(txt_file, 'w') as f:
        f.write('Radio Broadcast Transcription (TEST)\n')
        f.write('=' * 60 + '\n')
        f.write(f'File: {os.path.basename(test_wav)}\n')
        f.write(f'Frequency: {freq_khz} kHz\n')
        f.write(f'Mode: {mode_str.upper()}\n')
        f.write(f'Signal: {rssi_dbm} dBm (simulated)\n')
        f.write('=' * 60 + '\n\n')
        f.write(f'## Transcript\n{transcript}\n\n')
        f.write(analysis)

    print(f"✓ Saved to: {os.path.basename(txt_file)}")
    print(f"  Full path: {txt_file}")

except Exception as e:
    import traceback
    print(f"\n✗ FAILED saving file:")
    print(traceback.format_exc())
    sys.exit(1)

print("\n" + "=" * 60)
print("✓ ALL TESTS PASSED!")
print("=" * 60)
print("\nThe quick capture transcription pipeline is working correctly.")
print("If the real quick capture failed, check for:")
print("  1. Different error in the background thread")
print("  2. File permission issues")
print("  3. Race conditions")
