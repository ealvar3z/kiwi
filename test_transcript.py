#!/usr/bin/env -S uv run --python 3.9
# /// script
# requires-python = ">=3.9,<3.10"
# dependencies = [
#   "numpy>=1.24.0",
#   "scipy>=1.9.0",
#   "soundfile>=0.12.0",
#   "faster-whisper>=1.0.0",
# ]
# ///
"""Test script to debug transcript audio format issues."""

import sys
import os
import time
import numpy as np
import soundfile as sf
from scipy import signal as scipy_signal

# Add kiwiclient to path
KIWI_CLIENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'kiwiclient')
sys.path.insert(0, KIWI_CLIENT_DIR)

from kiwi import KiwiSDRStream, KiwiWorker
import threading

class OptionsBag:
    """Mimics optparse options object expected by kiwiclient."""
    def __init__(self, **kwargs):
        self.server_host = kwargs.get('host', '192.168.1.169')
        self.server_port = kwargs.get('port', 8073)
        self.password = kwargs.get('password', '')
        self.tlimit_password = ''
        self.ws_timestamp = int(time.time()) & 0xffffffff
        self.socket_timeout = 10
        self.frequency = kwargs.get('freq', 990.0)
        self.modulation = kwargs.get('mode', 'am')
        self.lp_cut = None
        self.hp_cut = None
        self.freq_offset = 0
        self.freq_pbc = False
        self.compression = True
        self.resample = 0
        self.agc_gain = None
        self.agc_yaml_file = None
        self.agc_yaml = None
        self.sq_thresh = None
        self.squelch_tail = 1
        self.nb = False
        self.nb_test = False
        self.nb_gate = 100
        self.nb_thresh = 50
        self.de_emp = False
        self.dir = None
        self.filename = ''
        self.station = None
        self.tlimit = None
        self.dt = 0
        self.is_kiwi_wav = False
        self.is_kiwi_tdoa = False
        self.test_mode = False
        self.S_meter = -1
        self.sdt = 0
        self.quiet = True
        self.not_quiet = False
        self.tstamp = False
        self.stats = False
        self.log_level = 'warn'
        self.ADC_OV = False
        self.sound = False
        self.connect_retries = 0
        self.connect_timeout = 15
        self.busy_retries = 0
        self.busy_timeout = 15
        self.user = kwargs.get('user', 'test-transcript')
        self.idx = 0
        self.multiple_connections = 0
        self.no_api = False
        self.bad_cmd = False
        self.nolocal = False
        self.admin = False
        self.wideband = False
        self.netcat = False
        self.nc_wav = False
        self.progress = False
        self.rev = False
        self.rev_txt = False
        self.rev_bin = False
        self.rev_oob = 0
        self.devel = None
        self.rigctl_enabled = False
        self.waterfall = False
        self.zoom = 0
        self.speed = 0
        self.interp = -1
        self.wf_png = False
        self.wf_peaks = 0
        self.maxdb = -30
        self.mindb = -155
        self.wf_auto = False
        self.wf_cal = None
        self.wf_comp = False
        self.snr = 0
        self.scan_yaml = None
        self.scan_yaml_file = None
        self.camp_chan = -1

class TestRecorder(KiwiSDRStream):
    """Simple recorder to capture audio for testing."""

    def __init__(self, options, freq=990.0):
        super().__init__()
        self._options = options
        self._type = 'SND'
        self._freq = freq
        self._freq_offset = 0
        self._start_ts = None
        self._start_time = None
        self._squelch = None
        self._resampler = None
        self._kiwi_samplerate = False
        self._camp_chan = options.camp_chan

        self.audio_chunks = []
        self.chunk_count = 0
        self.max_chunks = 50  # ~5 seconds worth

    def _setup_rx_params(self):
        self.set_name('test-transcript')
        self.set_mod('am', None, None, self._freq)
        self.set_agc(on=True)
        self._set_snd_comp(False)
        print(f"Connected to SDR, tuned to {self._freq} kHz AM")

    def _process_audio_samples(self, seq, samples, rssi, fmt):
        """Collect audio samples."""
        if self.chunk_count < self.max_chunks:
            self.audio_chunks.append(samples.copy())
            self.chunk_count += 1
            if self.chunk_count % 10 == 0:
                print(f"Captured {self.chunk_count}/{self.max_chunks} chunks...")

    def _close_func(self):
        pass

print("=" * 60)
print("Transcript Audio Format Test")
print("=" * 60)

# Create options object
options = OptionsBag(host='192.168.1.169', port=8073, freq=1140.0, mode='am', user='test-transcript')

# Step 1: Record audio from SDR
print("\n[Step 1] Recording 5 seconds from SDR at 1140 kHz...")
recorder = TestRecorder(options, freq=1140.0)

run_event = threading.Event()
run_event.set()
camp_wait = threading.Event()
camp_wait.set()

worker = KiwiWorker(args=(recorder, options, True, False, run_event, camp_wait))
worker.daemon = True
worker.start()

# Wait for chunks to collect
while recorder.chunk_count < recorder.max_chunks:
    time.sleep(0.1)

run_event.clear()
time.sleep(0.5)

print(f"✓ Captured {len(recorder.audio_chunks)} chunks")

# Step 2: Combine audio chunks
print("\n[Step 2] Combining audio chunks...")
audio_int16 = np.concatenate(recorder.audio_chunks)
print(f"  Shape: {audio_int16.shape}")
print(f"  Dtype: {audio_int16.dtype}")
print(f"  Min: {audio_int16.min()}, Max: {audio_int16.max()}")
print(f"  Mean: {audio_int16.mean():.2f}")

# Step 3: Convert to float32
print("\n[Step 3] Converting int16 to float32...")
audio_float = audio_int16.astype(np.float32) / 32768.0
print(f"  Min: {audio_float.min():.6f}, Max: {audio_float.max():.6f}")
print(f"  Mean: {audio_float.mean():.6f}")
rms = np.sqrt(np.mean(audio_float ** 2))
print(f"  RMS: {rms:.6f}")

# Save as 12kHz float WAV for inspection
wav_12k = "test_audio_12k.wav"
sf.write(wav_12k, audio_float, 12000, subtype='FLOAT')
print(f"✓ Saved 12kHz audio to {wav_12k}")

# Step 4: Resample to 16kHz
print("\n[Step 4] Resampling 12kHz → 16kHz...")
num_samples_16k = int(len(audio_float) * 16000 / 12000)
print(f"  Original samples: {len(audio_float)} @ 12kHz")
print(f"  Target samples: {num_samples_16k} @ 16kHz")

audio_16k = scipy_signal.resample(audio_float, num_samples_16k)
print(f"  Resampled shape: {audio_16k.shape}")
print(f"  Min: {audio_16k.min():.6f}, Max: {audio_16k.max():.6f}")
print(f"  Mean: {audio_16k.mean():.6f}")

# Clean up
audio_16k = np.nan_to_num(audio_16k, nan=0.0, posinf=0.0, neginf=0.0)
audio_16k = np.clip(audio_16k, -1.0, 1.0)
audio_16k = audio_16k.astype(np.float32)

rms_16k = np.sqrt(np.mean(audio_16k ** 2))
print(f"  RMS (after cleanup): {rms_16k:.6f}")

# Convert back to int16 for standard WAV format
audio_16k_int16 = (audio_16k * 32767).astype(np.int16)

# Save as 16kHz WAV
wav_16k = "test_audio_16k.wav"
sf.write(wav_16k, audio_16k_int16, 16000, subtype='PCM_16')
print(f"✓ Saved 16kHz audio to {wav_16k}")
print(f"  Int16 range: {audio_16k_int16.min()} to {audio_16k_int16.max()}")

# Step 5: Test faster-whisper
print("\n[Step 5] Testing faster-whisper transcription...")
try:
    from faster_whisper import WhisperModel

    print("  Loading Whisper model (tiny.en)...")
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8")

    print("  Transcribing from 16kHz WAV file...")
    segments, info = model.transcribe(
        wav_16k,
        language="en",
        beam_size=1,
        vad_filter=True,
        vad_parameters=dict(threshold=0.3, min_silence_duration_ms=800)
    )

    print("\n  Transcription result:")
    text_parts = []
    for segment in segments:
        print(f"    [{segment.start:.1f}s - {segment.end:.1f}s] {segment.text}")
        text_parts.append(segment.text)

    full_text = " ".join(text_parts).strip()
    if full_text:
        print(f"\n✓ SUCCESS! Transcribed text:\n  \"{full_text}\"")
    else:
        print("\n✗ No text transcribed (likely silence or VAD filtered)")

except Exception as e:
    import traceback
    print(f"\n✗ ERROR during transcription:")
    print(traceback.format_exc())

print("\n" + "=" * 60)
print("Test complete. Check test_audio_12k.wav and test_audio_16k.wav")
print("=" * 60)
