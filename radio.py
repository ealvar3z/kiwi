#!/usr/bin/env -S uv run --python 3.9
# /// script
# requires-python = ">=3.9,<3.10"
# dependencies = [
#   "numpy>=1.24.0",
#   "scipy>=1.9.0",
#   "soundfile>=0.12.0",
#   "pyaudio>=0.2.13",
#   "lightning-whisper-mlx>=0.0.10",
#   "faster-whisper>=1.0.0",
#   "ollama>=0.3.0",
# ]
# ///
"""
radio.py - Text-mode MW/SW Radio TUI for Web888 SDR

A curses-based radio interface with S-meter, band scanning, and direct tuning.
Connects to a KiwiSDR-compatible Web888 at 192.168.1.169:8073.

Features:
- Live S-meter and band scanning
- Real-time waterfall with zoom/pan
- WAV recording with timestamped filenames
- Quick capture with offline transcription (Whisper) and LLM analysis (Ollama)
- Real-time live transcript (hearing assist, saved to file)

Setup:
    # Install uv if not already installed
    curl -LsSf https://astral.sh/uv/install.sh | sh

    # Install Ollama and pull model
    brew install ollama
    ollama pull qwen3:32b

    # Run (uv handles all Python dependencies automatically via PEP 723)
    chmod +x radio.py
    ./radio.py -f 950 -m am --grid CM98

    # Or explicitly:
    uv run radio.py -f 950 -m am --grid CN88

    # With target area filtering:
    ./radio.py --grid CM98 --targets "PAC,Oc,NAm"

Traditional setup (if not using uv):
    python -m venv venv
    source venv/bin/activate
    pip install numpy soundfile pyaudio lightning-whisper-mlx ollama
    python radio.py -f 810 -m am

Keys:
    Left/Right  Tune down/up by step
    Up/Down     Change step size
    PgUp/PgDn   Tune ±100 kHz
    f           Direct frequency entry
    m           Cycle modulation mode
    b           Band presets menu
    s           Band scan
    v           Voice scan: detect speech on band, save to active list
    a           Show active frequencies menu (from voice scans)
    j           Jump to stations (MW database or SW EiBi database)
    i           Identify MW station (records audio, detects call signs)
    w           Toggle waterfall sweep (uses 2nd SDR channel)
    c           Center waterfall on tuned freq
    [/]         Pan waterfall left/right (if active)
    -/+         Waterfall zoom out/in (if active)
    r           Toggle recording (WAV to recordings/)
    SPACE       Quick capture: press to start, press again to stop & transcribe
    t           Toggle real-time transcript (hearing assist, saved to file)
    l           Toggle monitor (listen on sound card)
    ?           Help screen
    q           Quit
"""

import sys
import os
import curses
import time
import threading
import argparse
import struct
import datetime
from collections import deque
import numpy as np

# Add kiwiclient to path
KIWI_CLIENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'kiwiclient')
sys.path.insert(0, KIWI_CLIENT_DIR)

from kiwi import KiwiSDRStream, KiwiWorker

# Optional: pyaudio for monitor (audio out)
try:
    import pyaudio
    HAS_PYAUDIO = True
except ImportError:
    HAS_PYAUDIO = False

DEFAULT_HOST = '192.168.1.169'
DEFAULT_PORT = 8073

# --- Band presets ---
BANDS = [
    ('MW Americas',  530,  1700,  10),
    ('MW Europe',    531,  1602,   9),
    ('160m (AM)',   1800,  2000,   5),   # Amateur 160m
    ('120m',        2300,  2495,   5),
    ('80m (AM)',    3500,  4000,   5),   # Amateur 80m
    ('60m',         5330,  5405,   5),   # Amateur 60m
    ('49m',         5900,  6200,   5),
    ('40m (AM)',    7000,  7300,   5),   # Amateur 40m
    ('41m',         7200,  7450,   5),
    ('31m',         9400,  9900,   5),
    ('30m (AM)',   10100, 10150,   5),   # Amateur 30m
    ('25m',        11600, 12100,   5),
    ('22m',        13570, 13870,   5),
    ('20m (AM)',   14000, 14350,   5),   # Amateur 20m
    ('19m',        15100, 15800,   5),
    ('17m (AM)',   18068, 18168,   5),   # Amateur 17m
    ('16m',        17480, 17900,   5),
    ('15m (AM)',   21000, 21450,   5),   # Amateur 15m
    ('13m',        21450, 21850,   5),
    ('12m (AM)',   24890, 24990,   5),   # Amateur 12m
    ('11m',        25670, 26100,   5),
    ('10m (AM)',   28000, 29700,   5),   # Amateur 10m
    ('Time Stn',    2500, 15000,2500),  # WWV 2.5/5/10/15, CHU 3.33/7.85/14.67
]

MODES = ['am', 'amn', 'usb', 'lsb', 'cw', 'nbfm']
STEPS = [0.25, 0.5, 1, 5, 9, 10, 25, 50, 100, 500, 1000]

# S-meter: S9 = -73 dBm, each S-unit = 6 dB
S9_DBM = -73.0
S_UNIT_DB = 6.0

# Waterfall constants
WF_BINS = 1024
MAX_FREQ = 30000.0  # kHz (may be updated by server bandwidth message)
MAX_ZOOM = 14
WF_ROWS_MAX = 200

# Waterfall palette: (char, color_pair) from weakest to strongest.
# Color pairs 7-12 are allocated in run().
# Unicode version (default)
WF_PALETTE_UNICODE = [
    (' ',       0),   # below floor - blank
    ('\u2591',  7),   # ░ blue
    ('\u2591',  8),   # ░ cyan
    ('\u2592',  9),   # ▒ green
    ('\u2593', 10),   # ▓ yellow
    ('\u2588', 11),   # █ red
    ('\u2588', 12),   # █ magenta
]

# ASCII fallback version
WF_PALETTE_ASCII = [
    (' ',       0),   # below floor - blank
    ('.',       7),   # . blue
    (':',       8),   # : cyan
    ('+',       9),   # + green
    ('*',      10),   # * yellow
    ('#',      11),   # # red
    ('#',      12),   # # magenta
]

# Target area approximate centroids (lat, lon) for distance estimation
TARGET_CENTROIDS = {
    'NAm': (40.0, -100.0),    # North America
    'WNA': (38.0, -120.0),    # Western North America
    'ENA': (38.0, -80.0),     # Eastern North America
    'SAm': (-15.0, -60.0),    # South America
    'Eu': (50.0, 10.0),       # Europe
    'WEu': (50.0, 0.0),       # Western Europe
    'EEu': (50.0, 30.0),      # Eastern Europe
    'Af': (0.0, 20.0),        # Africa
    'WAf': (10.0, 0.0),       # West Africa
    'EAf': (0.0, 40.0),       # East Africa
    'CAf': (0.0, 20.0),       # Central Africa
    'SAf': (-25.0, 25.0),     # South Africa
    'NAf': (25.0, 10.0),      # North Africa
    'As': (30.0, 80.0),       # Asia
    'SAs': (20.0, 75.0),      # South Asia
    'SEA': (10.0, 105.0),     # Southeast Asia
    'FE': (35.0, 130.0),      # Far East
    'Oc': (-25.0, 140.0),     # Oceania
    'PAC': (-15.0, -160.0),   # Pacific
    'ME': (30.0, 45.0),       # Middle East
    'CAs': (45.0, 65.0),      # Central Asia
    'Sib': (60.0, 100.0),     # Siberia
    'Car': (15.0, -70.0),     # Caribbean
}


def maidenhead_to_latlon(grid):
    """Convert Maidenhead grid square to lat/lon (center of square).

    Examples: CM98 → (38.5, -121.0), CN88 → (48.5, -121.0)
    """
    grid = grid.upper().strip()

    if len(grid) < 4:
        raise ValueError("Grid square must be at least 4 characters (e.g., CM98)")

    # Field (first 2 chars): 20° longitude × 10° latitude
    lon = (ord(grid[0]) - ord('A')) * 20 - 180
    lat = (ord(grid[1]) - ord('A')) * 10 - 90

    # Square (next 2 chars): 2° longitude × 1° latitude
    lon += int(grid[2]) * 2
    lat += int(grid[3]) * 1

    # Subsquare (optional, next 2 chars): 5' longitude × 2.5' latitude
    if len(grid) >= 6:
        lon += (ord(grid[4]) - ord('A')) * (2.0 / 24)
        lat += (ord(grid[5]) - ord('A')) * (1.0 / 24)
        # Center of subsquare
        lon += (2.0 / 24) / 2
        lat += (1.0 / 24) / 2
    else:
        # Center of square
        lon += 1.0  # Center of 2° square
        lat += 0.5  # Center of 1° square

    return (lat, lon)


def haversine_distance(lat1, lon1, lat2, lon2):
    """Calculate great-circle distance in km using Haversine formula."""
    import math

    R = 6371  # Earth radius in km

    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = math.sin(dlat/2)**2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

    return R * c


def estimate_signal_strength(freq_khz, distance_km, is_daytime=True):
    """Estimate received signal strength in dBm.

    Simplified model:
    - Free space path loss + ionospheric absorption
    - Day/night propagation differences
    - Frequency-dependent ionospheric reflection

    Returns estimated S-meter reading in dBm (negative values).
    """
    import math

    # Assumed transmitter power (EIRP): 100 kW = 50 dBm
    tx_power_dbm = 50.0

    # Free space path loss (dB)
    # FSPL = 32.45 + 20*log10(freq_MHz) + 20*log10(dist_km)
    freq_mhz = freq_khz / 1000.0
    fspl_db = 32.45 + 20 * math.log10(freq_mhz) + 20 * math.log10(max(1, distance_km))

    # Ionospheric absorption (frequency and path dependent)
    # Lower frequencies absorb more during day, less at night
    # Rough approximation:
    if freq_khz < 6000:
        absorption_db = 15 if is_daytime else 5  # MW/tropical bands
    elif freq_khz < 10000:
        absorption_db = 10 if is_daytime else 3  # 49m, 41m, 31m
    elif freq_khz < 15000:
        absorption_db = 8 if is_daytime else 5   # 25m, 22m, 19m
    else:
        absorption_db = 5 if is_daytime else 10  # 16m, 13m, 11m (worse at night)

    # Distance penalty (skip distance - too close or too far)
    # Optimal skip: 500-3000 km for single hop
    if distance_km < 300:
        distance_penalty = 20  # Too close for skywave
    elif distance_km > 5000:
        distance_penalty = 10 + (distance_km - 5000) / 500  # Multi-hop losses
    else:
        distance_penalty = 0

    # Total received signal
    rx_signal_dbm = tx_power_dbm - fspl_db - absorption_db - distance_penalty

    # Clamp to reasonable range
    return max(-130.0, min(-30.0, rx_signal_dbm))


# Character sets for UI elements
CHARS_UNICODE = {
    'hline': '\u2500',      # ─
    'endash': '\u2013',     # –
    'light_shade': '\u2591', # ░
    'medium_shade': '\u2592',# ▒
    'dark_shade': '\u2593',  # ▓
    'full_block': '\u2588',  # █
    'left_arrow': '\u2190',  # ←
    'right_arrow': '\u2192', # →
    'up_arrow': '\u2191',    # ↑
    'down_arrow': '\u2193',  # ↓
    'down_tri': '\u25bc',    # ▼
    'left_tri': '\u25c0',    # ◀
    'plusminus': '\u00b1',   # ±
}

CHARS_ASCII = {
    'hline': '-',
    'endash': '-',
    'light_shade': '.',
    'medium_shade': ':',
    'dark_shade': '+',
    'full_block': '#',
    'left_arrow': '<',
    'right_arrow': '>',
    'up_arrow': '^',
    'down_arrow': 'v',
    'down_tri': 'v',
    'left_tri': '<',
    'plusminus': '+/-',
}


def dbm_to_s_unit(dbm):
    """Convert dBm to S-unit string like 'S7' or 'S9+20'."""
    if dbm <= S9_DBM:
        s = max(0, int(round((dbm - S9_DBM) / S_UNIT_DB + 9)))
        return 'S%d' % s
    else:
        over = dbm - S9_DBM
        return 'S9+%d' % int(round(over))


RECORDING_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'recordings')
SAMPLE_RATE = 12000


def make_recording_filename(freq, mode):
    """Generate recording filename: ISO datestamp + freq + mode."""
    ts = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    freq_str = '%.1fkHz' % freq
    return '%s_%s_%s.wav' % (ts, freq_str, mode)


def write_wav_header(fp, sample_rate, num_channels=1, bits_per_sample=16):
    """Write a placeholder WAV header (file size set to max)."""
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    fp.write(struct.pack('<4sI4s', b'RIFF', 0x7FFFFFFF - 8, b'WAVE'))
    fp.write(struct.pack('<4sIHHIIHH', b'fmt ', 16, 1, num_channels,
                         sample_rate, byte_rate, block_align, bits_per_sample))
    fp.write(struct.pack('<4sI', b'data', 0x7FFFFFFF - 44))


def fix_wav_header(fp, sample_rate, num_channels=1, bits_per_sample=16):
    """Rewrite WAV header with correct file size."""
    fp.seek(0, os.SEEK_END)
    filesize = fp.tell()
    if filesize < 44:
        return
    fp.seek(0, os.SEEK_SET)
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    data_size = filesize - 44
    fp.write(struct.pack('<4sI4s', b'RIFF', filesize - 8, b'WAVE'))
    fp.write(struct.pack('<4sIHHIIHH', b'fmt ', 16, 1, num_channels,
                         sample_rate, byte_rate, block_align, bits_per_sample))
    fp.write(struct.pack('<4sI', b'data', data_size))


class OptionsBag:
    """Mimics optparse options object expected by kiwiclient."""
    def __init__(self, **kwargs):
        self.server_host = kwargs.get('host', DEFAULT_HOST)
        self.server_port = kwargs.get('port', DEFAULT_PORT)
        self.password = kwargs.get('password', '')
        self.tlimit_password = ''
        self.ws_timestamp = int(time.time()) & 0xffffffff
        self.socket_timeout = 10
        self.frequency = kwargs.get('freq', 810.0)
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
        self.user = kwargs.get('user', 'radio.py')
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
        self.camp_allow_1ch = False
        self.dx = False
        self.dx_list = None
        self.writer_init = False


class RadioRecorder(KiwiSDRStream):
    """Receives audio frames from KiwiSDR, extracts RSSI only."""

    def __init__(self, options):
        super().__init__()
        self._options = options
        self._type = 'SND'
        self._freq = options.frequency
        self._freq_offset = options.freq_offset
        self._start_ts = None
        self._start_time = None
        self._squelch = None
        self._resampler = None
        self._kiwi_samplerate = False
        self._camp_chan = options.camp_chan

        # Thread-safe RSSI storage
        self._rssi_lock = threading.Lock()
        self._rssi_history = deque(maxlen=24)  # ~1s at 24 frames/s
        self._current_rssi = -127.0

        # Command queue for frequency/mode changes
        self._cmd_queue = deque()

        # Connection state
        self._connected = False

        # Recording state (accessed from worker thread)
        self._rec_lock = threading.Lock()
        self._rec_fp = None
        self._rec_filename = None
        self._rec_samples = 0

        # Monitor (audio out) state
        self._mon_lock = threading.Lock()
        self._mon_stream = None
        self._mon_pyaudio = None
        self._mon_active = False

        # Real-time transcript buffering
        self._transcript_lock = threading.Lock()
        self._transcript_queue = deque(maxlen=10)  # Buffer up to 10 chunks (30 sec)
        self._transcript_enabled = False
        self._transcript_buffer = []  # Accumulate samples for chunking
        self._chunk_size = 36000  # 3 seconds at 12kHz (faster processing, less lag)

    def _setup_rx_params(self):
        self.set_name(self._options.user)
        mod = self._options.modulation
        lp_cut = self._options.lp_cut
        hp_cut = self._options.hp_cut
        if mod in ('am', 'amn', 'amw'):
            lp_cut = -hp_cut if hp_cut is not None else lp_cut
        self.set_mod(mod, lp_cut, hp_cut, self._freq)
        self.set_agc(on=True)
        self._set_snd_comp(False)  # uncompressed for simpler handling
        self._connected = True

    def _process_audio_samples(self, seq, samples, rssi, fmt):
        """Called by kiwiclient for each audio frame."""
        if self._start_time is None:
            self._start_time = time.time()
        with self._rssi_lock:
            self._rssi_history.append(rssi)
            self._current_rssi = rssi

        # Write to recording file if active
        with self._rec_lock:
            if self._rec_fp:
                self._rec_fp.write(samples.tobytes())
                self._rec_samples += len(samples)

        # Write to monitor stream if active
        with self._mon_lock:
            if self._mon_stream and self._mon_active:
                try:
                    self._mon_stream.write(samples.tobytes())
                except Exception:
                    pass

        # Buffer audio for real-time transcription if enabled
        with self._transcript_lock:
            if self._transcript_enabled:
                self._transcript_buffer.extend(samples.tolist())
                # When we have enough samples, queue a chunk
                if len(self._transcript_buffer) >= self._chunk_size:
                    chunk = np.array(self._transcript_buffer[:self._chunk_size], dtype=np.int16)
                    queue_was_full = len(self._transcript_queue) >= 9  # Close to maxlen=10
                    self._transcript_queue.append(chunk)
                    self._transcript_buffer = self._transcript_buffer[self._chunk_size:]
                    # Note: if queue was full, oldest chunk was dropped (deque maxlen behavior)

        # Process any pending tune commands
        while self._cmd_queue:
            try:
                cmd = self._cmd_queue.popleft()
            except IndexError:
                break
            cmd()

    def _process_iq_samples(self, seq, samples, rssi, gps, fmt):
        pass

    def _close_func(self):
        self._connected = False
        if self.is_recording():
            self.stop_recording()
        self.stop_monitor()

    def get_rssi(self):
        with self._rssi_lock:
            return self._current_rssi

    def get_avg_rssi(self):
        with self._rssi_lock:
            if not self._rssi_history:
                return -127.0
            return sum(self._rssi_history) / len(self._rssi_history)

    def clear_rssi_history(self):
        with self._rssi_lock:
            self._rssi_history.clear()

    def start_recording(self, freq, mode):
        """Start recording to a WAV file. Returns filename."""
        os.makedirs(RECORDING_DIR, exist_ok=True)
        filename = make_recording_filename(freq, mode)
        filepath = os.path.join(RECORDING_DIR, filename)
        with self._rec_lock:
            fp = open(filepath, 'wb')
            write_wav_header(fp, SAMPLE_RATE)
            self._rec_fp = fp
            self._rec_filename = filepath
            self._rec_samples = 0
        return filepath

    def stop_recording(self):
        """Stop recording and finalize WAV. Returns (filepath, duration)."""
        with self._rec_lock:
            fp = self._rec_fp
            filepath = self._rec_filename
            nsamples = self._rec_samples
            self._rec_fp = None
            self._rec_filename = None
            self._rec_samples = 0
        if fp:
            fp.flush()
            fp.close()
            with open(filepath, 'r+b') as f:
                fix_wav_header(f, SAMPLE_RATE)
            duration = nsamples / SAMPLE_RATE
            return filepath, duration
        return None, 0

    def is_recording(self):
        with self._rec_lock:
            return self._rec_fp is not None

    def recording_duration(self):
        with self._rec_lock:
            if self._rec_fp:
                return self._rec_samples / SAMPLE_RATE
            return 0

    def start_monitor(self):
        """Start audio monitor (play through sound card)."""
        if not HAS_PYAUDIO:
            return False
        with self._mon_lock:
            if self._mon_stream:
                return True  # already running
            try:
                self._mon_pyaudio = pyaudio.PyAudio()
                self._mon_stream = self._mon_pyaudio.open(
                    format=pyaudio.paInt16,
                    channels=1,
                    rate=SAMPLE_RATE,
                    output=True,
                    frames_per_buffer=1024,
                )
                self._mon_active = True
                return True
            except Exception:
                self._mon_stream = None
                if self._mon_pyaudio:
                    self._mon_pyaudio.terminate()
                    self._mon_pyaudio = None
                return False

    def stop_monitor(self):
        """Stop audio monitor."""
        with self._mon_lock:
            self._mon_active = False
            stream = self._mon_stream
            pa = self._mon_pyaudio
            self._mon_stream = None
            self._mon_pyaudio = None
        if stream:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
        if pa:
            try:
                pa.terminate()
            except Exception:
                pass

    def is_monitoring(self):
        with self._mon_lock:
            return self._mon_active

    def enable_transcript(self):
        """Enable real-time transcript buffering."""
        with self._transcript_lock:
            self._transcript_enabled = True
            self._transcript_buffer = []
            self._transcript_queue.clear()

    def disable_transcript(self):
        """Disable real-time transcript buffering."""
        with self._transcript_lock:
            self._transcript_enabled = False
            self._transcript_buffer = []
            self._transcript_queue.clear()

    def get_transcript_chunk(self):
        """Get next audio chunk for transcription (non-blocking)."""
        with self._transcript_lock:
            if self._transcript_queue:
                chunk = self._transcript_queue.popleft()
                queue_depth = len(self._transcript_queue)
                return chunk, queue_depth
            return None, 0

    def request_tune(self, freq, mode=None):
        """Queue a frequency/mode change to be executed in the worker thread."""
        def do_tune():
            if mode:
                self._options.modulation = mode
            self._options.frequency = freq
            self._freq = freq
            mod = self._options.modulation
            lp_cut = self._options.lp_cut
            hp_cut = self._options.hp_cut
            if mod in ('am', 'amn', 'amw'):
                lp_cut = -hp_cut if hp_cut is not None else lp_cut
            self.set_mod(mod, lp_cut, hp_cut, freq)
        self._cmd_queue.append(do_tune)


class TranscriptWorker:
    """Background worker for real-time transcription."""

    def __init__(self, recorder, output_deque, log_file):
        self.recorder = recorder
        self.output_deque = output_deque  # Where to put transcript lines
        self.log_file = log_file  # File to write transcript to
        self.running = False
        self.model = None

    def start(self):
        """Start the worker thread."""
        self.running = True
        thread = threading.Thread(target=self._worker_loop, daemon=True)
        thread.start()
        return thread

    def stop(self):
        """Stop the worker thread."""
        self.running = False

    def _worker_loop(self):
        """Main worker loop - processes audio chunks."""
        try:
            # Suppress numpy warnings that clutter the display
            import warnings
            warnings.filterwarnings('ignore', category=RuntimeWarning)

            # Load Whisper model (use lightning-whisper-mlx for Apple Silicon speed)
            from lightning_whisper_mlx import LightningWhisperMLX
            import soundfile as sf
            import tempfile
            from scipy import signal as scipy_signal

            self.model = LightningWhisperMLX(
                model="distil-small.en",  # Faster than medium, more accurate than tiny
                batch_size=6,
                quant=None
            )

            chunk_count = 0
            while self.running:
                # Get next audio chunk (non-blocking)
                chunk, queue_depth = self.recorder.get_transcript_chunk()
                if chunk is None:
                    time.sleep(0.05)  # Short wait (50ms instead of 100ms)
                    continue

                # Check if audio has signal (not all zeros)
                if np.all(chunk == 0) or len(chunk) == 0:
                    continue  # Skip empty/silent chunks

                # Convert int16 to float32 normalized to [-1.0, 1.0]
                audio_float = chunk.astype(np.float32) / 32768.0

                # Check RMS level before resampling (skip if too quiet)
                rms = np.sqrt(np.mean(audio_float ** 2))
                if rms < 0.001:  # Very quiet, likely just noise
                    continue

                chunk_count += 1
                t_start = time.time()  # Track processing time

                # Resample from 12kHz to 16kHz (Whisper expects 16kHz)
                num_samples_16k = int(len(audio_float) * 16000 / 12000)
                audio_16k = scipy_signal.resample(audio_float, num_samples_16k)

                # Ensure no NaN or inf values
                audio_16k = np.nan_to_num(audio_16k, nan=0.0, posinf=0.0, neginf=0.0)

                # Clip to valid range and convert to float32
                audio_16k = np.clip(audio_16k, -1.0, 1.0).astype(np.float32)

                # Save to temporary WAV file (faster-whisper works best with files)
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    tmp_path = tmp.name

                try:
                    # Write as standard PCM_16 WAV file
                    audio_int16 = (audio_16k * 32767).astype(np.int16)
                    sf.write(tmp_path, audio_int16, 16000, subtype='PCM_16')

                    # Transcribe using lightning-whisper-mlx (Apple Silicon optimized)
                    result = self.model.transcribe(tmp_path)
                    text = result.get("text", "").strip()

                    t_elapsed = time.time() - t_start

                    if text:
                        # Add to output deque for display
                        timestamp = time.strftime("%H:%M:%S")
                        # Show processing time if slow, or queue depth if backing up
                        suffix = ""
                        if queue_depth > 5:
                            suffix = f" [queue: {queue_depth}]"
                        elif t_elapsed > 1.0:
                            suffix = f" (proc: {t_elapsed:.1f}s)"
                        line = f"[{timestamp}] {text}{suffix}"
                        self.output_deque.append(line)

                        # Write to log file
                        if self.log_file:
                            try:
                                with open(self.log_file, 'a') as f:
                                    f.write(f"{line}\n")
                            except Exception:
                                pass

                finally:
                    # Clean up temp file
                    try:
                        os.unlink(tmp_path)
                    except:
                        pass

        except Exception as e:
            import traceback
            error_msg = f"Transcript error: {str(e)}"
            tb = traceback.format_exc()
            self.output_deque.append(error_msg)
            # Log full traceback to file for debugging
            if self.log_file:
                try:
                    with open(self.log_file, 'a') as f:
                        f.write(f'\n=== ERROR ===\n{tb}\n')
                except Exception:
                    pass


class WaterfallReceiver(KiwiSDRStream):
    """W/F connection for fast waterfall data (4 rows/sec from server)."""

    def __init__(self, options, zoom, center_freq):
        super().__init__()
        self._options = options
        self._type = 'W/F'
        self._freq = center_freq
        self._freq_offset = options.freq_offset
        self._start_ts = time.gmtime()
        self._start_time = None
        self._squelch = None
        self._resampler = None
        self._kiwi_samplerate = False
        self._camp_chan = options.camp_chan

        self._init_zoom = zoom
        self._init_center = center_freq

        # Waterfall data (thread-safe)
        self._wf_lock = threading.Lock()
        self._wf_rows = deque(maxlen=WF_ROWS_MAX)
        self._wf_center = center_freq
        self._wf_zoom = zoom
        self._connected = False

    def _setup_rx_params(self):
        self.set_name(self._options.user)
        baseband = self._init_center - self._freq_offset
        self._set_zoom_cf(self._init_zoom, baseband)
        self._set_maxdb_mindb(-10, -110)
        self._set_wf_speed(2)
        self._set_wf_comp(False)
        self._start_time = time.time()
        with self._wf_lock:
            self._wf_center = self._init_center
            self._wf_zoom = self._init_zoom
        self._connected = True

    def _get_span(self):
        """Compute span from current MAX_FREQ (updated by bandwidth message)."""
        return self.MAX_FREQ / (2 ** self._wf_zoom)

    def _process_waterfall_samples(self, seq, samples):
        # samples: numpy uint8 array, 1024 bins
        # Convert to dBm: int(s) - 255 → range ~-200 to 0
        row_dbm = samples.astype(np.float32) - 255.0
        with self._wf_lock:
            self._wf_rows.append(row_dbm)

    def _close_func(self):
        self._connected = False

    def get_rows(self, n):
        """Get the last n waterfall rows as dBm arrays."""
        with self._wf_lock:
            rows = list(self._wf_rows)
        return rows[-n:] if len(rows) > n else rows

    def get_wf_info(self):
        """Return (center_kHz, span_kHz, zoom, connected)."""
        with self._wf_lock:
            center = self._wf_center
            zoom = self._wf_zoom
            connected = self._connected
        span = self._get_span()
        return (center, span, zoom, connected)


class RadioApp:
    """Curses-based radio TUI."""

    def __init__(self, host, port, freq, mode, ascii_mode=False, user_grid=None, user_lat=None, user_lon=None):
        self.host = host
        self.port = port
        self.freq = float(freq)
        self.mode = mode
        self.ascii_mode = ascii_mode

        # Set user location from grid or lat/lon
        if user_grid:
            try:
                self.user_lat, self.user_lon = maidenhead_to_latlon(user_grid)
            except ValueError:
                # Fall back to default
                self.user_lat = 37.7749
                self.user_lon = -122.4194
        elif user_lat is not None and user_lon is not None:
            self.user_lat = user_lat
            self.user_lon = user_lon
        else:
            # Default: San Francisco area
            self.user_lat = 37.7749
            self.user_lon = -122.4194
        self.step_idx = STEPS.index(10) if 10 in STEPS else 3
        self.step = STEPS[self.step_idx]
        self.band_idx = 0
        self.running = True
        self.error_msg = ''
        self.error_time = 0

        # Select character set and waterfall palette based on mode
        self.chars = CHARS_ASCII if ascii_mode else CHARS_UNICODE
        self.wf_palette = WF_PALETTE_ASCII if ascii_mode else WF_PALETTE_UNICODE

        # Scan state
        self.scan_results = []  # list of (freq, rssi)
        self.scan_active = False
        self.scan_band = None

        # Recording/monitor display state
        self.rec_filepath = None
        self.info_msg = ''
        self.info_time = 0
        self.info_persist = False  # If True, message persists (doesn't auto-dismiss)
        self.capture_active = False  # Quick capture & transcribe
        self.capture_filepath = None
        self.capture_start_rssi = None  # Signal strength when capture started
        self.capture_transcribing = False  # Background transcription in progress

        # Real-time transcript state
        self.transcript_active = False
        self.transcript_lines = deque(maxlen=100)  # Rolling buffer of transcript lines
        self.transcript_worker = None
        self.transcript_thread = None
        self.transcript_file = None

        # Active frequencies (speech-detected stations)
        self.active_frequencies = []  # List of {freq, mode, rssi, last_seen, time_pattern, type}
        self.active_freqs_file = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            'recordings',
            'active_frequencies.json'
        )
        self.load_active_frequencies()

        # EiBi station database (shortwave broadcasters)
        self.eibi_stations = []
        self.eibi_last_load = 0
        self.eibi_sampled_signals = {}  # {freq: (actual_rssi, timestamp)}

        # MW station database (AM broadcast)
        self.mw_stations_db = None
        self.mw_identified = {}  # {freq: (call_sign, confidence, timestamp)}

        # Preferred target areas (empty = show all)
        # Common codes: NAm, WNA, ENA, SAm, Eu, WEu, EEu, Af, WAf, EAf,
        #               As, SAs, SEA, FE, Oc, PAC, ME, CAs
        self.preferred_targets = []  # e.g., ['PAC', 'Oc', 'NAm', 'WNA']

        # Waterfall state
        self.wf_active = False
        self.wf_receiver = None
        self.wf_worker = None
        self.wf_run_event = None
        self.wf_zoom = 6  # Good default for most bands
        self.wf_center = self.freq  # Center frequency for waterfall
        self.wf_use_percentile = True  # True = 95th percentile ceiling, False = max ceiling

        # Connection
        self.recorder = None
        self.worker = None
        self.run_event = None

    def start_connection(self):
        """Start the KiwiWorker thread."""
        options = OptionsBag(
            host=self.host, port=self.port,
            freq=self.freq, mode=self.mode,
        )
        self.recorder = RadioRecorder(options)
        self.run_event = threading.Event()
        self.run_event.set()
        camp_wait_event = threading.Event()
        camp_wait_event.set()
        self.worker = KiwiWorker(
            args=(self.recorder, options, True, False, self.run_event, camp_wait_event)
        )
        self.worker.daemon = True
        self.worker.start()

    def stop_connection(self):
        """Stop the KiwiWorker thread."""
        self.stop_waterfall()
        if self.recorder:
            if self.recorder.is_recording():
                self.recorder.stop_recording()
            self.recorder.stop_monitor()
        if self.run_event:
            self.run_event.clear()
        if self.worker:
            self.worker._event.set()
            self.worker.join(timeout=3)
        # Save active frequencies on exit
        self.save_active_frequencies()

    def load_active_frequencies(self):
        """Load active frequencies from JSON file."""
        try:
            if os.path.exists(self.active_freqs_file):
                import json
                with open(self.active_freqs_file, 'r') as f:
                    self.active_frequencies = json.load(f)
        except Exception:
            self.active_frequencies = []

    def save_active_frequencies(self):
        """Save active frequencies to JSON file."""
        try:
            import json
            os.makedirs(os.path.dirname(self.active_freqs_file), exist_ok=True)
            with open(self.active_freqs_file, 'w') as f:
                json.dump(self.active_frequencies, f, indent=2)
        except Exception:
            pass

    def get_time_period(self):
        """Get current time period: morning, afternoon, evening, night."""
        hour = datetime.datetime.now().hour
        if 6 <= hour < 12:
            return 'morning'
        elif 12 <= hour < 18:
            return 'afternoon'
        elif 18 <= hour < 24:
            return 'evening'
        else:
            return 'night'

    def add_active_frequency(self, freq, mode, rssi, signal_type='speech'):
        """Add or update an active frequency with time pattern."""
        # Check if already exists
        for entry in self.active_frequencies:
            if abs(entry['freq'] - freq) < 0.5 and entry['mode'] == mode:
                # Update existing
                entry['rssi'] = rssi
                entry['last_seen'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                entry['time_pattern'][self.get_time_period()] = True
                entry['type'] = signal_type
                return

        # Add new
        self.active_frequencies.append({
            'freq': freq,
            'mode': mode,
            'rssi': rssi,
            'last_seen': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'time_pattern': {
                'morning': self.get_time_period() == 'morning',
                'afternoon': self.get_time_period() == 'afternoon',
                'evening': self.get_time_period() == 'evening',
                'night': self.get_time_period() == 'night'
            },
            'type': signal_type
        })

        # Keep only top 50 by signal strength
        self.active_frequencies.sort(key=lambda x: x['rssi'], reverse=True)
        self.active_frequencies = self.active_frequencies[:50]

        self.save_active_frequencies()

    def tune(self, freq, mode=None):
        """Change frequency (and optionally mode)."""
        freq = max(1.0, min(30000.0, freq))
        self.freq = freq
        if mode:
            self.mode = mode
        if self.recorder:
            self.recorder.request_tune(freq, mode)

        # Auto-recenter waterfall if tuned frequency is outside visible range
        if self.wf_active and self.wf_receiver:
            center, span, zoom, connected = self.wf_receiver.get_wf_info()
            if span > 0:
                start_freq = center - span / 2
                stop_freq = center + span / 2

                # Check if new frequency is outside waterfall range
                if freq < start_freq or freq > stop_freq:
                    # Recenter waterfall on new frequency
                    self.wf_center = freq
                    self.stop_waterfall()
                    self.start_waterfall()

    def cycle_mode(self):
        """Cycle through modulation modes."""
        try:
            idx = MODES.index(self.mode)
        except ValueError:
            idx = 0
        idx = (idx + 1) % len(MODES)
        self.mode = MODES[idx]
        self.tune(self.freq, self.mode)

    def set_error(self, msg):
        self.error_msg = msg
        self.error_time = time.time()
        self.info_persist = False  # Clear any persistent info

    def set_info(self, msg, persist=False):
        self.info_msg = msg
        self.info_time = time.time()
        self.info_persist = persist

    def run(self, stdscr):
        """Main curses loop."""
        self.stdscr = stdscr
        curses.curs_set(0)
        stdscr.timeout(100)  # 100ms = ~10Hz refresh
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_YELLOW, -1)
        curses.init_pair(3, curses.COLOR_RED, -1)
        curses.init_pair(4, curses.COLOR_CYAN, -1)
        curses.init_pair(5, curses.COLOR_WHITE, curses.COLOR_BLUE)
        curses.init_pair(6, curses.COLOR_BLACK, curses.COLOR_WHITE)
        # Waterfall color pairs (7-12)
        curses.init_pair(7, curses.COLOR_BLUE, -1)
        curses.init_pair(8, curses.COLOR_CYAN, -1)
        curses.init_pair(9, curses.COLOR_GREEN, -1)
        curses.init_pair(10, curses.COLOR_YELLOW, -1)
        curses.init_pair(11, curses.COLOR_RED, -1)
        curses.init_pair(12, curses.COLOR_MAGENTA, -1)

        self.start_connection()

        try:
            while self.running:
                self.draw(stdscr)
                self.handle_input(stdscr)
        finally:
            self.stop_connection()

    def _find_band(self, freq):
        """Find the band preset containing the given frequency."""
        for band in BANDS:
            name, lo, hi, step = band
            if lo <= freq <= hi:
                return band
        return None

    def draw(self, stdscr):
        """Draw the full screen."""
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        if h < 10 or w < 40:
            stdscr.addstr(0, 0, 'Terminal too small')
            stdscr.refresh()
            return

        row = 0

        # Help lines at top (always visible)
        help_line1 = ' %s%s Tune  %s%s Step  PgUp/PgDn %s100kHz  f Freq  m Mode  b Band  s Scan  v Voice  a Active  j Jump  i ID  ? Help  q Quit ' % (
            self.chars['left_arrow'], self.chars['right_arrow'],
            self.chars['up_arrow'], self.chars['down_arrow'],
            self.chars['plusminus'])
        help_line2 = ' w Waterfall  c Center  [/] Pan  +/- Zoom  x Scale  r Record  SPACE Capture  t Transcript  l Monitor '
        try:
            stdscr.addnstr(row, 0, help_line1.center(w), w, curses.color_pair(6))
            stdscr.addnstr(row + 1, 0, help_line2.center(w), w, curses.color_pair(6))
        except curses.error:
            pass
        row += 2

        # Status line
        connected = self.recorder and self.recorder._connected
        status = '[Connected]' if connected else '[Connecting...]'
        status_color = curses.color_pair(1) if connected else curses.color_pair(3)
        freq_str = self.format_freq(self.freq)
        # Format step nicely (remove trailing zeros for cleaner display)
        step_str = ('%.2f' % self.step).rstrip('0').rstrip('.')
        info = ' Freq: %s   Mode: %s   Step: %s kHz   ' % (
            freq_str, self.mode.upper(), step_str)
        try:
            stdscr.addnstr(row, 0, info, w)
            sx = min(len(info), w - len(status) - 1)
            if sx > 0 and sx + len(status) <= w:
                stdscr.addnstr(row, sx, status, w - sx, status_color | curses.A_BOLD)
        except curses.error:
            pass
        row += 1

        # Recording / monitor indicators (left side)
        indicators = ''
        if self.recorder and self.recorder.is_recording():
            dur = self.recorder.recording_duration()
            if self.capture_active:
                indicators += ' [CAPTURE %d:%02d]' % (int(dur) // 60, int(dur) % 60)
            else:
                indicators += ' [REC %d:%02d]' % (int(dur) // 60, int(dur) % 60)
        if self.capture_transcribing:
            indicators += ' [TRANSCRIBING...]'
        if self.recorder and self.recorder.is_monitoring():
            indicators += ' [MON]'
        if self.transcript_active:
            indicators += ' [TRANSCRIPT]'

        # Clocks (right side)
        import datetime
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        now_local = datetime.datetime.now()
        # Get timezone abbreviation (e.g., PST, EST)
        tz_name = now_local.astimezone().tzname()
        clocks = 'UTC %s  %s %s' % (
            now_utc.strftime('%H:%M:%S'),
            tz_name,
            now_local.strftime('%H:%M:%S')
        )

        try:
            if indicators:
                stdscr.addnstr(row, 0, indicators, w - len(clocks) - 2, curses.color_pair(3) | curses.A_BOLD)
            # Always show clocks on right side
            clock_x = max(0, w - len(clocks) - 1)
            stdscr.addnstr(row, clock_x, clocks, w - clock_x, curses.color_pair(6))
        except curses.error:
            pass
        row += 1

        # S-meter
        rssi = self.recorder.get_avg_rssi() if self.recorder else -127.0
        s_str = dbm_to_s_unit(rssi)
        bar_width = min(40, w - 20)
        if bar_width > 0:
            self.draw_smeter(stdscr, row, 1, bar_width, rssi, s_str)
        row += 2

        # Error message (auto-dismiss after 3s)
        if self.error_msg and time.time() - self.error_time < 3:
            try:
                stdscr.addnstr(row, 1, self.error_msg, w - 2, curses.color_pair(3))
            except curses.error:
                pass
            row += 1

        # Info message (auto-dismiss after 4s, or persist if flagged)
        if self.info_msg and (self.info_persist or time.time() - self.info_time < 4):
            try:
                stdscr.addnstr(row, 1, self.info_msg, w - 2, curses.color_pair(4))
            except curses.error:
                pass
            row += 1

        # Waterfall (if both waterfall and transcript active, limit waterfall to save space)
        if self.wf_active and self.wf_receiver:
            max_wf_height = 12 if self.transcript_active else None
            row = self.draw_waterfall(stdscr, row, w, h, max_wf_height)

        # Scan results
        if self.scan_results and not self.wf_active:
            row += 1
            row = self.draw_scan_results(stdscr, row, w, h)

        # Real-time transcript (if active)
        if self.transcript_active:
            row = self.draw_transcript(stdscr, row, w, h)

        stdscr.refresh()

    def draw_smeter(self, stdscr, row, col, bar_width, rssi, s_str):
        """Draw the S-meter bar with color coding."""
        # Map RSSI to bar fill: -127 dBm = 0, -33 dBm (S9+40) = full
        fill = (rssi + 127.0) / 94.0
        fill = max(0.0, min(1.0, fill))
        filled = int(fill * bar_width)

        try:
            stdscr.addstr(row, col, 'S: ')
            for i in range(bar_width):
                if i < filled:
                    # Green up to S5, yellow S5-S9, red above S9
                    threshold_s5 = int(bar_width * (127 - 73 - 24) / 94)  # S5 position
                    threshold_s9 = int(bar_width * (127 - 73) / 94)       # S9 position
                    if i < threshold_s5:
                        color = curses.color_pair(1)
                    elif i < threshold_s9:
                        color = curses.color_pair(2)
                    else:
                        color = curses.color_pair(3)
                    stdscr.addch(row, col + 3 + i, self.chars['full_block'], color)
                else:
                    stdscr.addch(row, col + 3 + i, self.chars['light_shade'])

            dbm_str = ' %6.1f dBm  %s' % (rssi, s_str)
            stdscr.addnstr(row, col + 3 + bar_width, dbm_str,
                           stdscr.getmaxyx()[1] - col - 3 - bar_width - 1)
        except curses.error:
            pass

    def draw_scan_results(self, stdscr, row, w, h):
        """Draw band scan results."""
        if not self.scan_band:
            return row
        band_name = self.scan_band[0]
        hline = self.chars['hline']
        header = '%s%s Band Scan: %s (%d-%d kHz) ' % (
            hline, hline, band_name, self.scan_band[1], self.scan_band[2])
        header = header + hline * max(0, w - len(header) - 1)
        try:
            stdscr.addnstr(row, 0, header, w, curses.A_BOLD)
        except curses.error:
            pass
        row += 1

        bar_max = 14
        max_rows = h - row - 2  # leave room for help line

        # Two-column layout if width allows
        col2_start = w // 2 if w >= 60 else 0
        use_two_cols = col2_start > 0

        entries = self.scan_results
        if use_two_cols:
            rows_needed = (len(entries) + 1) // 2
        else:
            rows_needed = len(entries)

        start_entry = 0
        if rows_needed > max_rows:
            # Find the current frequency's position
            cur_idx = -1
            for i, (f, r) in enumerate(entries):
                if abs(f - self.freq) < 0.5:
                    cur_idx = i
                    break
            if cur_idx >= 0:
                if use_two_cols:
                    cur_row = cur_idx // 2
                else:
                    cur_row = cur_idx
                start_row = max(0, cur_row - max_rows // 2)
                start_entry = start_row * 2 if use_two_cols else start_row
            # Just truncate
            rows_needed = max_rows

        for display_row in range(rows_needed):
            for col_num in range(2 if use_two_cols else 1):
                idx = start_entry + display_row * (2 if use_two_cols else 1) + col_num
                if idx >= len(entries):
                    break
                freq_val, rssi_val = entries[idx]
                fill = (rssi_val + 127.0) / 94.0
                fill = max(0.0, min(1.0, fill))
                filled = int(fill * bar_max)
                bar = self.chars['full_block'] * filled + self.chars['light_shade'] * (bar_max - filled)
                marker = ' ' + self.chars['left_tri'] if abs(freq_val - self.freq) < 0.5 else '  '

                x = 1 + col_num * col2_start
                entry_str = '%5.0f %s %4.0f%s' % (freq_val, bar, rssi_val, marker)
                try:
                    is_current = abs(freq_val - self.freq) < 0.5
                    attr = curses.A_BOLD if is_current else 0
                    stdscr.addnstr(row + display_row, x, entry_str, w - x - 1, attr)
                except curses.error:
                    pass

        return row + rows_needed

    def format_freq(self, freq):
        """Format frequency for display."""
        if freq >= 1000:
            return '%.1f kHz' % freq
        else:
            return '%.1f kHz' % freq

    def draw_transcript(self, stdscr, row, w, h):
        """Draw real-time transcript pane."""
        max_rows = h - row - 1  # Use remaining space

        # Header
        hline = self.chars['hline']
        header = '%s%s Real-time Transcript ' % (hline, hline)
        if self.transcript_file:
            filename = os.path.basename(self.transcript_file)
            header += f'(saving to recordings/{filename}) '
        header += hline * max(0, w - len(header) - 1)
        try:
            stdscr.addnstr(row, 0, header, w, curses.A_BOLD | curses.color_pair(4))
        except curses.error:
            pass
        row += 1

        # Show last N lines of transcript
        if not self.transcript_lines:
            try:
                stdscr.addnstr(row, 1, '(listening...)', w - 2, curses.color_pair(4))
            except curses.error:
                pass
            return row + 1

        # Display transcript lines (most recent at bottom)
        lines_to_show = list(self.transcript_lines)[-max_rows:]
        for line in lines_to_show:
            try:
                stdscr.addnstr(row, 1, line, w - 2)
            except curses.error:
                pass
            row += 1
            if row >= h - 1:
                break

        return row

    def handle_input(self, stdscr):
        """Handle keyboard input."""
        try:
            key = stdscr.getch()
        except curses.error:
            return

        if key == -1:
            return

        # Handle space bar - toggle quick capture & transcribe
        if key == ord(' '):
            if self.capture_active:
                # Stop capture and transcribe
                self.stop_capture_and_transcribe()
            else:
                # Start capture
                if not self.recorder:
                    self.set_error('Not connected')
                    return
                if self.recorder.is_recording():
                    self.set_error('Already recording (press r to stop)')
                    return
                # Capture current signal strength
                self.capture_start_rssi = self.recorder.get_avg_rssi()
                filepath = self.recorder.start_recording(self.freq, self.mode)
                self.capture_filepath = filepath
                self.capture_active = True
                self.set_info('Capture: Recording... (press SPACE again to stop & transcribe)')
            return

        if key == ord('q') or key == ord('Q'):
            self.running = False
        elif key == curses.KEY_RIGHT:
            self.tune(self.freq + self.step)
        elif key == curses.KEY_LEFT:
            self.tune(self.freq - self.step)
        elif key == curses.KEY_UP:
            # Increase step size (skip 9 kHz unless in EU MW band)
            while True:
                self.step_idx = min(self.step_idx + 1, len(STEPS) - 1)
                self.step = STEPS[self.step_idx]
                # Skip 9 kHz unless in European MW range (531-1602 kHz)
                if self.step != 9 or (531 <= self.freq <= 1602):
                    break
                # If we hit the end, stop
                if self.step_idx >= len(STEPS) - 1:
                    break
        elif key == curses.KEY_DOWN:
            # Decrease step size (skip 9 kHz unless in EU MW band)
            while True:
                self.step_idx = max(self.step_idx - 1, 0)
                self.step = STEPS[self.step_idx]
                # Skip 9 kHz unless in European MW range (531-1602 kHz)
                if self.step != 9 or (531 <= self.freq <= 1602):
                    break
                # If we hit the beginning, stop
                if self.step_idx <= 0:
                    break
        elif key == curses.KEY_NPAGE:  # PgDn
            self.tune(self.freq + 100)
        elif key == curses.KEY_PPAGE:  # PgUp
            self.tune(self.freq - 100)
        elif key == ord('m') or key == ord('M'):
            self.cycle_mode()
        elif key == ord('f') or key == ord('F'):
            self.prompt_frequency(stdscr)
        elif key == ord('b') or key == ord('B'):
            self.show_band_menu(stdscr)
        elif key == ord('s') or key == ord('S'):
            self.run_band_scan(stdscr)
        elif key == ord('v') or key == ord('V'):
            self.run_voice_scan(stdscr)
        elif key == ord('a') or key == ord('A'):
            self.show_active_frequencies(stdscr)
        elif key == ord('j') or key == ord('J'):
            # Jump to station: MW for AM band, SW for others
            if 530 <= self.freq <= 1700:
                self.show_mw_stations(stdscr)
            else:
                self.show_eibi_stations(stdscr)
        elif key == ord('i') or key == ord('I'):
            # Identify MW station (listen for call sign)
            if 530 <= self.freq <= 1700:
                self.identify_mw_station(stdscr)
            else:
                self.set_info('Station ID only works on MW/AM band (530-1700 kHz)')
        elif key == ord('r') or key == ord('R'):
            self.toggle_recording()
        elif key == ord('l') or key == ord('L'):
            self.toggle_monitor()
        elif key == ord('t') or key == ord('T'):
            self.toggle_transcript()
        elif key == ord('w') or key == ord('W'):
            self.toggle_waterfall()
        elif key == ord('c') or key == ord('C'):
            self.wf_recenter()
        elif key == ord('['):
            self.wf_pan_left()
        elif key == ord(']'):
            self.wf_pan_right()
        elif key == ord('-') or key == ord('_'):
            self.wf_zoom_out()
        elif key == ord('+') or key == ord('='):
            self.wf_zoom_in()
        elif key == ord('x') or key == ord('X'):
            self.wf_toggle_scaling()
        elif key == ord('?'):
            self.show_help(stdscr)

    def draw_waterfall(self, stdscr, row, w, h, max_height=None):
        """Draw W/F waterfall display.

        Args:
            max_height: If provided, limit waterfall to this many data rows
        """
        center, span, zoom, connected = self.wf_receiver.get_wf_info()
        if span <= 0:
            return row

        start_freq = center - span / 2
        stop_freq = center + span / 2

        # Header
        state = 'connected' if connected else 'connecting...'
        scale_mode = 'p95' if self.wf_use_percentile else 'MAX'
        hline = self.chars['hline']
        endash = self.chars['endash']
        header = '%s%s Waterfall (%.0f%s%.0f kHz, zoom %d, %s) %s ' % (
            hline, hline, start_freq, endash, stop_freq, zoom, scale_mode, state)
        header += hline * max(0, w - len(header) - 1)
        try:
            stdscr.addnstr(row, 0, header, w, curses.A_BOLD)
        except curses.error:
            pass
        row += 1

        # Frequency axis with nice round numbers
        wf_cols = w - 1
        if wf_cols < 10:
            return row

        # Choose tick spacing based on span
        if span >= 10000:
            tick_spacing = 5000
        elif span >= 5000:
            tick_spacing = 1000
        elif span >= 2000:
            tick_spacing = 500
        elif span >= 1000:
            tick_spacing = 200
        elif span >= 500:
            tick_spacing = 100
        elif span >= 200:
            tick_spacing = 50
        elif span >= 100:
            tick_spacing = 20
        else:
            tick_spacing = 10

        # Find first tick at or above start_freq
        first_tick = int((start_freq / tick_spacing)) * tick_spacing
        if first_tick < start_freq:
            first_tick += tick_spacing

        axis = [' '] * wf_cols
        freq = first_tick
        while freq <= stop_freq:
            # Position on screen
            frac = (freq - start_freq) / span
            col = int(frac * (wf_cols - 1))
            if 0 <= col < wf_cols:
                label = '%.0f' % freq
                lstart = max(0, col - len(label) // 2)
                lstart = min(lstart, wf_cols - len(label))
                for ci, ch in enumerate(label):
                    if 0 <= lstart + ci < wf_cols:
                        axis[lstart + ci] = ch
            freq += tick_spacing

        try:
            stdscr.addnstr(row, 0, ''.join(axis), w)
        except curses.error:
            pass
        row += 1

        # Cursor marker
        if start_freq <= self.freq <= stop_freq:
            cursor_pos = int((self.freq - start_freq) / span * (wf_cols - 1))
            cursor_pos = max(0, min(cursor_pos, wf_cols - 1))
            cursor_line = ' ' * cursor_pos + self.chars['down_tri']
            try:
                stdscr.addnstr(row, 0, cursor_line, w,
                               curses.color_pair(4) | curses.A_BOLD)
            except curses.error:
                pass
        row += 1

        # Waterfall rows
        available_rows = h - row - 2
        if max_height is not None:
            max_wf_rows = min(max_height, available_rows)
        else:
            max_wf_rows = available_rows
        if max_wf_rows < 1:
            return row

        rows_data = self.wf_receiver.get_rows(max_wf_rows)
        if not rows_data:
            return row

        n_levels = len(self.wf_palette) - 1
        pal_chars = [p[0] for p in self.wf_palette]
        pal_pairs = [curses.color_pair(p[1]) if p[1] else 0
                     for p in self.wf_palette]

        # WF bins cover center ± span/2
        wf_start = center - span / 2
        wf_stop = center + span / 2

        # Global adaptive scaling across all visible rows for consistency
        all_valid = []
        for wf_row in rows_data:
            valid = wf_row[2:][wf_row[2:] > -190]
            if len(valid) > 0:
                all_valid.append(valid)

        if all_valid:
            combined = np.concatenate(all_valid)
            sorted_vals = np.sort(combined)
            global_floor = float(sorted_vals[len(sorted_vals) // 10])  # 10th percentile
            # Ceiling: either 95th percentile (adaptive) or max (extreme)
            if self.wf_use_percentile:
                ceiling_idx = min(len(sorted_vals) - 1, int(len(sorted_vals) * 0.95))
                global_ceiling = float(sorted_vals[ceiling_idx])
            else:
                global_ceiling = float(sorted_vals[-1])  # Maximum signal
        else:
            global_floor = -120.0
            global_ceiling = -60.0

        dyn_range = global_ceiling - global_floor
        if dyn_range < 10:
            dyn_range = 10
        noise_cut = global_floor + dyn_range * 0.10
        inv_range = 1.0 / max(1, global_ceiling - noise_cut)

        for wf_row in rows_data:
            if row >= h - 1:
                break

            # Map screen columns to WF bins
            # Column covers [start_freq + col/wf_cols * span]
            col_vals = np.full(wf_cols, -200.0, dtype=np.float32)
            for col in range(wf_cols):
                # Frequency at this column
                col_freq = start_freq + (col / max(1, wf_cols - 1)) * (stop_freq - start_freq)
                # Map to WF bin
                if wf_start <= col_freq <= wf_stop:
                    bin_frac = (col_freq - wf_start) / span
                    bin_idx = int(bin_frac * WF_BINS)
                    bin_idx = max(0, min(bin_idx, WF_BINS - 1))
                    col_vals[col] = float(wf_row[bin_idx])

            # Compute palette levels
            levels = np.zeros(wf_cols, dtype=np.int32)
            above = (col_vals > noise_cut) & (col_vals > -190)
            frac = (col_vals[above] - noise_cut) * inv_range
            levels[above] = (1 + frac * (n_levels - 1)).astype(np.int32)
            np.clip(levels, 0, n_levels, out=levels)

            # Run-length batch render
            boundaries = np.concatenate(
                ([0], np.where(np.diff(levels) != 0)[0] + 1, [wf_cols]))
            for j in range(len(boundaries) - 1):
                seg_s = int(boundaries[j])
                seg_e = int(boundaries[j + 1])
                lv = int(levels[seg_s])
                seg = pal_chars[lv] * (seg_e - seg_s)
                try:
                    stdscr.addnstr(row, seg_s, seg, seg_e - seg_s,
                                   pal_pairs[lv])
                except curses.error:
                    pass
            row += 1

        return row

    def start_waterfall(self):
        """Start the W/F waterfall connection."""
        if self.wf_receiver:
            return

        # Use saved center/zoom if available, otherwise auto-detect from band
        if not hasattr(self, 'wf_center') or self.wf_center == 0:
            # Find band containing current frequency and center on it
            band = self._find_band(self.freq)
            if band:
                name, lo, hi, step = band
                center = (lo + hi) / 2.0
                # For Web888 with 61.44 MHz MAX_FREQ:
                # zoom 5 → 1920 kHz span (good for MW)
                # zoom 6 → 960 kHz span (good for SW broadcast bands)
                span_needed = hi - lo
                if span_needed > 1200:
                    zoom = 5  # MW Americas/Europe
                else:
                    zoom = 6  # Most SW bands
            else:
                # No band found, center on current frequency
                center = self.freq
                zoom = 6
            self.wf_zoom = zoom
            self.wf_center = center
        else:
            # Use saved center/zoom from pan/zoom operations
            center = self.wf_center
            zoom = self.wf_zoom
        wf_opts = OptionsBag(
            host=self.host, port=self.port,
            freq=center, mode='am',
            user='radio-wf',
        )
        self.wf_receiver = WaterfallReceiver(wf_opts, zoom, center)
        self.wf_run_event = threading.Event()
        self.wf_run_event.set()
        camp_wait = threading.Event()
        camp_wait.set()
        self.wf_worker = KiwiWorker(
            args=(self.wf_receiver, wf_opts, True, False,
                  self.wf_run_event, camp_wait)
        )
        self.wf_worker.daemon = True
        self.wf_worker.start()

    def stop_waterfall(self):
        """Stop the waterfall connection."""
        if self.wf_run_event:
            self.wf_run_event.clear()
        if self.wf_worker:
            self.wf_worker._event.set()
            self.wf_worker.join(timeout=3)
            self.wf_worker = None
        self.wf_receiver = None
        self.wf_run_event = None

    def toggle_waterfall(self):
        """Toggle waterfall on/off."""
        if self.wf_active:
            self.stop_waterfall()
            self.wf_active = False
            self.set_info('Waterfall OFF')
        else:
            self.start_waterfall()
            self.wf_active = True
            self.set_info('Waterfall ON (zoom %d)' % self.wf_zoom)

    def wf_recenter(self):
        """Recenter waterfall on current frequency."""
        if not self.wf_active:
            return
        self.wf_center = self.freq
        self.stop_waterfall()
        self.start_waterfall()
        self.set_info('Waterfall centered on %.0f kHz' % self.freq)

    def wf_pan_left(self):
        """Pan waterfall left (lower frequencies)."""
        if not self.wf_active or not self.wf_receiver:
            return
        # Pan by 25% of span
        _, span, _, _ = self.wf_receiver.get_wf_info()
        pan_step = span * 0.25
        self.wf_center = max(span / 2, self.wf_center - pan_step)
        self.stop_waterfall()
        self.start_waterfall()
        self.set_info('Waterfall pan %.0f kHz' % self.wf_center)

    def wf_pan_right(self):
        """Pan waterfall right (higher frequencies)."""
        if not self.wf_active or not self.wf_receiver:
            return
        # Pan by 25% of span
        _, span, _, _ = self.wf_receiver.get_wf_info()
        pan_step = span * 0.25
        self.wf_center = min(30000 - span / 2, self.wf_center + pan_step)
        self.stop_waterfall()
        self.start_waterfall()
        self.set_info('Waterfall pan %.0f kHz' % self.wf_center)

    def wf_zoom_in(self):
        """Zoom in waterfall (narrower span, more detail)."""
        if not self.wf_active:
            return
        if self.wf_zoom < 10:
            self.wf_zoom += 1
            self.stop_waterfall()
            self.start_waterfall()
            _, span, _, _ = self.wf_receiver.get_wf_info() if self.wf_receiver else (0, 0, 0, 0)
            self.set_info('Zoom in: %.0f kHz span (zoom %d)' % (span, self.wf_zoom))

    def wf_zoom_out(self):
        """Zoom out waterfall (wider span, less detail)."""
        if not self.wf_active:
            return
        if self.wf_zoom > 0:
            self.wf_zoom -= 1
            self.stop_waterfall()
            self.start_waterfall()
            _, span, _, _ = self.wf_receiver.get_wf_info() if self.wf_receiver else (0, 0, 0, 0)
            self.set_info('Zoom out: %.0f kHz span (zoom %d)' % (span, self.wf_zoom))

    def wf_toggle_scaling(self):
        """Toggle waterfall color scaling: 95th percentile vs max signal."""
        self.wf_use_percentile = not self.wf_use_percentile
        mode = "95th percentile (adaptive)" if self.wf_use_percentile else "max signal (extreme)"
        self.set_info('Waterfall scaling: %s' % mode)

    def stop_capture_and_transcribe(self):
        """Stop capture recording and transcribe/summarize in background."""
        if not self.capture_active:
            return

        filepath, duration = self.recorder.stop_recording()
        rssi_dbm = self.capture_start_rssi  # Capture RSSI before clearing state
        freq_khz = self.freq
        mode_str = self.mode
        self.capture_active = False

        if not filepath or duration < 1.0:
            self.set_info('Capture: Too short to transcribe (min 1 sec)')
            self.capture_filepath = None
            self.capture_start_rssi = None
            return

        basename = os.path.basename(filepath)
        self.capture_transcribing = True
        self.set_info('Capture: Transcribing %s...' % basename, persist=True)

        # Start transcription in background thread
        def transcribe_worker():
            error_log = filepath.replace('.wav', '_error.log')
            try:
                # Use offline STT (lightning-whisper-mlx) for transcription
                # Apple Silicon optimized, much faster than faster-whisper
                from lightning_whisper_mlx import LightningWhisperMLX

                # Transcribe with Whisper
                self.set_info('Capture: Running Whisper STT...', persist=True)
                whisper = LightningWhisperMLX(
                    model="distil-medium.en",
                    batch_size=12,
                    quant=None,
                )
                result = whisper.transcribe(filepath)
                transcript = result.get("text", "").strip()

                if not transcript:
                    self.capture_transcribing = False
                    self.set_error('Transcription empty')
                    return

                # Use Ollama for analysis
                self.set_info('Capture: Analyzing with LLM...', persist=True)
                from ollama import chat as ollama_chat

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

                response = ollama_chat(
                    model="qwen3:32b",
                    messages=[{"role": "user", "content": analysis_prompt}],
                    options={"num_predict": 1024, "temperature": 0.3}
                )

                analysis = response["message"]["content"]

                # Combine transcript and analysis
                summary = f"""## Transcript
{transcript}

{analysis}"""

                # Save to file
                txt_file = filepath.replace('.wav', '.txt')
                with open(txt_file, 'w') as f:
                    f.write('Radio Broadcast Transcription\n')
                    f.write('=' * 60 + '\n')
                    f.write('File: %s\n' % basename)
                    f.write('Frequency: %.1f kHz\n' % freq_khz)
                    f.write('Mode: %s\n' % mode_str.upper())
                    f.write('Duration: %.1f seconds\n' % duration)

                    # Add signal strength info
                    if rssi_dbm is not None:
                        s_unit = dbm_to_s_unit(rssi_dbm)
                        f.write('Signal: %.1f dBm (%s)\n' % (rssi_dbm, s_unit))
                    else:
                        f.write('Signal: N/A\n')

                    f.write('=' * 60 + '\n\n')
                    f.write(summary)

                # Show full path to help user find the file
                self.capture_transcribing = False
                self.set_info('✓ Saved: recordings/%s' % os.path.basename(txt_file))

            except ImportError as e:
                missing = str(e).split("'")[1] if "'" in str(e) else str(e)
                self.capture_transcribing = False
                error_msg = f'Missing dependency: {missing}'
                self.set_error(error_msg)
                # Log to file
                try:
                    with open(error_log, 'w') as f:
                        f.write(f'{error_msg}\n')
                        f.write('Install: pip install lightning-whisper-mlx soundfile ollama\n')
                except:
                    pass
            except Exception as e:
                import traceback
                self.capture_transcribing = False
                self.set_error('Transcription failed: %s' % str(e))
                # Log full error to file
                try:
                    with open(error_log, 'w') as f:
                        f.write(traceback.format_exc())
                except:
                    pass

        thread = threading.Thread(target=transcribe_worker, daemon=True)
        thread.start()
        self.capture_filepath = None
        self.capture_start_rssi = None

    def toggle_recording(self):
        """Toggle recording on/off."""
        if not self.recorder:
            self.set_error('Not connected')
            return
        if self.capture_active:
            self.set_error('Capture active - press SPACE to stop first')
            return
        if self.recorder.is_recording():
            filepath, duration = self.recorder.stop_recording()
            if filepath:
                basename = os.path.basename(filepath)
                self.set_info('Saved %s (%.1fs)' % (basename, duration))
        else:
            filepath = self.recorder.start_recording(self.freq, self.mode)
            self.rec_filepath = filepath
            self.set_info('Recording to %s' % os.path.basename(filepath))

    def toggle_monitor(self):
        """Toggle audio monitor on/off."""
        if not self.recorder:
            self.set_error('Not connected')
            return
        if self.recorder.is_monitoring():
            self.recorder.stop_monitor()
            self.set_info('Monitor OFF')
        else:
            if not HAS_PYAUDIO:
                self.set_error('pyaudio not installed (pip install pyaudio)')
                return
            if self.recorder.start_monitor():
                self.set_info('Monitor ON')
            else:
                self.set_error('Failed to open audio device')

    def toggle_transcript(self):
        """Toggle real-time transcript on/off."""
        if not self.recorder:
            self.set_error('Not connected')
            return

        if self.transcript_active:
            # Stop transcript
            self.transcript_active = False
            self.recorder.disable_transcript()
            if self.transcript_worker:
                self.transcript_worker.stop()
            self.set_info('Transcript OFF')
        else:
            # Start transcript
            # Create log file
            timestamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S')
            freq_str = '%.1f' % self.freq
            mode_str = self.mode
            filename = f"{timestamp}_{freq_str}kHz_{mode_str}_transcript.txt"

            # Ensure recordings directory exists
            rec_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'recordings')
            os.makedirs(rec_dir, exist_ok=True)
            self.transcript_file = os.path.join(rec_dir, filename)

            # Write header to file
            with open(self.transcript_file, 'w') as f:
                f.write(f'Real-time Transcript\n')
                f.write(f'=' * 60 + '\n')
                f.write(f'Frequency: {self.freq} kHz\n')
                f.write(f'Mode: {self.mode.upper()}\n')
                f.write(f'Started: {timestamp}\n')
                f.write(f'=' * 60 + '\n\n')

            # Clear transcript display
            self.transcript_lines.clear()

            # Start worker
            self.transcript_worker = TranscriptWorker(
                self.recorder,
                self.transcript_lines,
                self.transcript_file
            )
            self.transcript_thread = self.transcript_worker.start()

            # Enable buffering in recorder
            self.recorder.enable_transcript()
            self.transcript_active = True
            self.set_info(f'Transcript ON (saving to recordings/{filename})')

    def show_help(self, stdscr):
        """Show key bindings help screen."""
        h, w = stdscr.getmaxyx()
        stdscr.erase()
        try:
            stdscr.addnstr(0, 0, ' Key Bindings ', w, curses.A_BOLD | curses.color_pair(5))
            stdscr.addstr(0, 15, ' ' * max(0, w - 15), curses.color_pair(5))
        except curses.error:
            pass

        bindings = [
            ('Left / Right', 'Tune down / up by step'),
            ('Up / Down', 'Change step size'),
            ('PgUp / PgDn', 'Tune +/- 100 kHz'),
            ('f', 'Enter frequency directly'),
            ('m', 'Cycle modulation mode (AM/AMN/USB/LSB/CW/NBFM)'),
            ('b', 'Band presets menu'),
            ('s', 'Band scan (any key interrupts)'),
            ('v', 'Voice scan: detect speech on band, save to active list'),
            ('a', 'Show active frequencies menu (from voice scans)'),
            ('j', 'Jump to stations (MW database or SW EiBi database)'),
            ('i', 'Identify MW station (records audio, detects call signs)'),
            ('w', 'Toggle waterfall sweep (uses 2nd SDR channel)'),
            ('c', 'Center waterfall on tuned frequency'),
            ('[ / ]', 'Pan waterfall left / right'),
            ('- / +', 'Zoom waterfall out / in (wider / narrower)'),
            ('x', 'Toggle waterfall color scaling (95th percentile / max)'),
            ('r', 'Toggle recording (WAV to recordings/)'),
            ('SPACE', 'Quick capture: press to start, press again to stop & transcribe'),
            ('t', 'Toggle real-time transcript (hearing assist, saved to file)'),
            ('l', 'Toggle monitor (listen on sound card)'),
            ('?', 'This help screen'),
            ('q', 'Quit'),
        ]
        for i, (key, desc) in enumerate(bindings):
            try:
                stdscr.addnstr(i + 2, 2, '%-14s' % key, 14, curses.A_BOLD)
                stdscr.addnstr(i + 2, 17, desc, w - 18)
            except curses.error:
                pass

        try:
            stdscr.addnstr(len(bindings) + 3, 2, 'Press any key to return',
                           w - 3, curses.color_pair(4))
        except curses.error:
            pass
        stdscr.refresh()

        stdscr.timeout(-1)
        try:
            stdscr.getch()
        except curses.error:
            pass
        stdscr.timeout(100)

    def prompt_frequency(self, stdscr):
        """Prompt user for direct frequency entry."""
        h, w = stdscr.getmaxyx()
        prompt = 'Enter frequency (kHz): '
        try:
            stdscr.addnstr(h - 2, 0, prompt, w, curses.A_BOLD)
            stdscr.clrtoeol()
        except curses.error:
            pass
        stdscr.refresh()
        curses.echo()
        curses.curs_set(1)
        stdscr.timeout(-1)  # blocking input
        try:
            inp = stdscr.getstr(h - 2, len(prompt), 10).decode('utf-8').strip()
            if inp:
                freq = float(inp)
                if 1 <= freq <= 30000:
                    self.tune(freq)
                else:
                    self.set_error('Frequency must be 1-30000 kHz')
        except (ValueError, curses.error):
            self.set_error('Invalid frequency')
        finally:
            curses.noecho()
            curses.curs_set(0)
            stdscr.timeout(100)

    def show_band_menu(self, stdscr):
        """Show band selection menu."""
        h, w = stdscr.getmaxyx()
        stdscr.erase()

        try:
            stdscr.addnstr(0, 0, ' Select Band ', w, curses.A_BOLD | curses.color_pair(5))
            stdscr.addstr(0, 14, ' ' * max(0, w - 14), curses.color_pair(5))
        except curses.error:
            pass

        for i, (name, lo, hi, step) in enumerate(BANDS):
            line = ' %s) %-14s %5d - %5d kHz  (step %d)' % (
                chr(ord('a') + i) if i < 26 else str(i),
                name, lo, hi, step)
            try:
                stdscr.addnstr(i + 2, 1, line, w - 2)
            except curses.error:
                pass

        try:
            stdscr.addnstr(len(BANDS) + 3, 1, 'Press letter to select, ESC to cancel', w - 2,
                           curses.color_pair(4))
        except curses.error:
            pass
        stdscr.refresh()

        stdscr.timeout(-1)
        try:
            key = stdscr.getch()
        except curses.error:
            key = -1
        stdscr.timeout(100)

        if key == 27:  # ESC
            return

        idx = -1
        if ord('a') <= key <= ord('z'):
            idx = key - ord('a')
        elif ord('A') <= key <= ord('Z'):
            idx = key - ord('A')

        if 0 <= idx < len(BANDS):
            name, lo, hi, step = BANDS[idx]
            self.band_idx = idx
            self.freq = float(lo)
            self.step = step
            # Find closest step in STEPS
            for i, s in enumerate(STEPS):
                if s >= step:
                    self.step_idx = i
                    self.step = s
                    break
            self.tune(self.freq)
            # Recenter waterfall for new band
            if self.wf_active:
                self.wf_recenter()

    def run_band_scan(self, stdscr):
        """Scan the current band and display signal levels."""
        # Determine band to scan - find band containing current freq, or use MW Americas
        band = None
        for b in BANDS:
            name, lo, hi, step = b
            if lo <= self.freq <= hi:
                band = b
                break
        if band is None:
            band = BANDS[self.band_idx]

        name, lo, hi, step = band
        self.scan_band = band
        self.scan_results = []
        self.scan_active = True
        original_freq = self.freq

        freqs = []
        f = float(lo)
        while f <= hi:
            freqs.append(f)
            f += step

        stdscr.timeout(50)  # faster polling during scan

        for i, freq_val in enumerate(freqs):
            # Check for keypress to interrupt
            try:
                key = stdscr.getch()
                if key != -1:
                    break
            except curses.error:
                pass

            self.tune(freq_val)
            if self.recorder:
                self.recorder.clear_rssi_history()

            # Dwell for 0.4 seconds, keep checking for interrupt
            dwell_start = time.time()
            while time.time() - dwell_start < 0.4:
                try:
                    key = stdscr.getch()
                    if key != -1:
                        # Interrupted
                        self.scan_active = False
                        stdscr.timeout(100)
                        self.tune(original_freq)
                        return
                except curses.error:
                    pass
                time.sleep(0.02)

            rssi = self.recorder.get_avg_rssi() if self.recorder else -127.0
            self.scan_results.append((freq_val, rssi))

            # Redraw with progress
            self.draw(stdscr)

        self.scan_active = False
        stdscr.timeout(100)

        # Restore original frequency
        self.tune(original_freq)

    def run_voice_scan(self, stdscr):
        """Scan the band, detect speech/music on strong signals, and save to active list."""
        # Determine band to scan
        band = None
        for b in BANDS:
            name, lo, hi, step = b
            if lo <= self.freq <= hi:
                band = b
                break
        if band is None:
            band = BANDS[self.band_idx]

        name, lo, hi, step = band
        original_freq = self.freq

        # Build frequency list
        freqs = []
        f = float(lo)
        while f <= hi:
            freqs.append(f)
            f += step

        # Calculate estimated time
        total_freqs = len(freqs)
        estimated_seconds = total_freqs * 2.5  # ~2.5s per frequency (2s dwell + processing)
        estimated_mins = int(estimated_seconds / 60)

        self.set_info('Voice scan: %s - %d frequencies (~%dm %ds)' %
                     (name, total_freqs, estimated_mins, int(estimated_seconds % 60)), persist=True)
        self.draw(stdscr)  # Show initial estimate
        stdscr.timeout(50)

        # Import VAD dependencies
        try:
            from faster_whisper import WhisperModel
            import soundfile as sf
            from scipy import signal as scipy_signal
            import tempfile
        except ImportError as e:
            self.set_info('Voice scan failed: missing dependency (%s)' % str(e))
            stdscr.timeout(100)
            return

        # Load Whisper model for VAD
        self.set_info('Voice scan: loading Whisper model...', persist=True)
        stdscr.nodelay(True)
        self.draw(stdscr)
        stdscr.nodelay(False)

        try:
            model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
        except Exception as e:
            self.set_info('Voice scan failed: %s' % str(e))
            stdscr.timeout(100)
            return

        detected_count = 0
        scan_start_time = time.time()

        for i, freq_val in enumerate(freqs):
            # Check for keypress to interrupt
            try:
                key = stdscr.getch()
                if key != -1:
                    break
            except curses.error:
                pass

            # Calculate progress and ETA
            progress_pct = int((i + 1) * 100.0 / len(freqs))
            if i > 0:
                elapsed = time.time() - scan_start_time
                avg_time_per_freq = elapsed / i
                remaining_freqs = len(freqs) - i
                eta_seconds = int(avg_time_per_freq * remaining_freqs)
                eta_str = '%dm %ds' % (eta_seconds // 60, eta_seconds % 60) if eta_seconds >= 60 else '%ds' % eta_seconds
                self.set_info('Voice scan: %.1f kHz [%d%%] %d/%d - %d speech detected - ETA %s' %
                             (freq_val, progress_pct, i + 1, len(freqs), detected_count, eta_str), persist=True)
            else:
                self.set_info('Voice scan: %.1f kHz [%d%%] %d/%d - %d speech detected' %
                             (freq_val, progress_pct, i + 1, len(freqs), detected_count), persist=True)

            self.tune(freq_val)
            if self.recorder:
                self.recorder.clear_rssi_history()

            # Start a temporary recording to capture 2 seconds of audio
            temp_filepath = None
            try:
                temp_filepath = self.recorder.start_recording(freq_val, self.mode)
            except:
                pass

            # Dwell for 2 seconds
            dwell_start = time.time()
            while time.time() - dwell_start < 2.0:
                # Check for interrupt
                try:
                    key = stdscr.getch()
                    if key != -1:
                        if temp_filepath:
                            try:
                                self.recorder.stop_recording()
                                os.unlink(temp_filepath)
                            except:
                                pass
                        stdscr.timeout(100)
                        self.tune(original_freq)
                        self.set_info('Voice scan interrupted.')
                        return
                except curses.error:
                    pass

                time.sleep(0.05)
                self.draw(stdscr)

            # Stop recording
            if temp_filepath:
                try:
                    self.recorder.stop_recording()
                except:
                    pass

            rssi = self.recorder.get_avg_rssi() if self.recorder else -127.0

            # Only analyze strong signals (better than -85 dBm)
            if rssi > -85.0 and temp_filepath and os.path.exists(temp_filepath):
                resampled_path = None
                try:
                    # Read 12kHz WAV file
                    audio_12k, sr = sf.read(temp_filepath)

                    # Ensure float32
                    if audio_12k.dtype != np.float32:
                        audio_12k = audio_12k.astype(np.float32)

                    # Resample 12kHz → 16kHz
                    num_samples_16k = int(len(audio_12k) * 16000 / 12000)
                    audio_16k = scipy_signal.resample(audio_12k, num_samples_16k)

                    # Cleanup
                    audio_16k = np.nan_to_num(audio_16k, nan=0.0, posinf=0.0, neginf=0.0)
                    audio_16k = np.clip(audio_16k, -1.0, 1.0)
                    audio_16k = audio_16k.astype(np.float32)

                    # Convert to int16 for standard WAV
                    audio_16k_int16 = (audio_16k * 32767).astype(np.int16)

                    # Save resampled audio
                    with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as tmp:
                        resampled_path = tmp.name
                    sf.write(resampled_path, audio_16k_int16, 16000, subtype='PCM_16')

                    # Use Whisper VAD to detect speech
                    segments, info = model.transcribe(
                        resampled_path,
                        language="en",
                        beam_size=1,
                        vad_filter=True,
                        vad_parameters=dict(threshold=0.4, min_silence_duration_ms=800)
                    )

                    # Check if any speech detected
                    has_speech = False
                    for segment in segments:
                        if len(segment.text.strip()) > 10:  # At least 10 chars
                            has_speech = True
                            break

                    if has_speech:
                        # Add to active frequencies
                        self.add_active_frequency(freq_val, self.mode, rssi, signal_type='speech')
                        detected_count += 1

                except Exception as e:
                    pass  # Ignore transcription errors

                # Clean up temp files
                try:
                    os.unlink(temp_filepath)
                except:
                    pass
                if resampled_path:
                    try:
                        os.unlink(resampled_path)
                    except:
                        pass

        stdscr.timeout(100)
        self.tune(original_freq)
        self.set_info('Voice scan complete: %d frequencies with speech' % detected_count)

    def show_active_frequencies(self, stdscr):
        """Show menu of detected active frequencies and allow selection."""
        if not self.active_frequencies:
            self.set_info('No active frequencies yet. Press v to scan.')
            return

        # Sort by RSSI
        sorted_freqs = sorted(self.active_frequencies, key=lambda x: x['rssi'], reverse=True)

        h, w = stdscr.getmaxyx()
        selection = 0
        scroll = 0

        stdscr.nodelay(False)

        while True:
            stdscr.clear()

            # Title
            title = 'Active Frequencies (%d) - Use %s%s to select, Enter to tune, q to cancel' % (
                len(sorted_freqs), self.chars['up_arrow'], self.chars['down_arrow'])
            try:
                stdscr.addnstr(0, 0, title, w, curses.A_BOLD)
            except curses.error:
                pass

            # Table header
            header = ' Freq (kHz)  Mode  RSSI    Type    Time Pattern        Last Seen'
            try:
                stdscr.addnstr(2, 0, header, w, curses.A_REVERSE)
            except curses.error:
                pass

            # Calculate visible range
            visible_lines = h - 4
            if selection < scroll:
                scroll = selection
            if selection >= scroll + visible_lines:
                scroll = selection - visible_lines + 1

            # Display frequencies
            for idx in range(scroll, min(scroll + visible_lines, len(sorted_freqs))):
                entry = sorted_freqs[idx]
                freq_str = '%8.1f' % entry['freq']
                mode_str = '%4s' % entry['mode'].upper()
                rssi_str = '%6.1f' % entry['rssi']
                type_str = '%8s' % entry['type']

                # Time pattern abbreviation
                tp = entry.get('time_pattern', {})
                pattern_chars = []
                if tp.get('morning'): pattern_chars.append('M')
                if tp.get('afternoon'): pattern_chars.append('A')
                if tp.get('evening'): pattern_chars.append('E')
                if tp.get('night'): pattern_chars.append('N')
                pattern_str = ''.join(pattern_chars) if pattern_chars else '?'
                pattern_str = '%4s' % pattern_str

                # Last seen timestamp (just date+time)
                last_seen = entry.get('last_seen', '')
                if last_seen:
                    try:
                        dt = datetime.datetime.fromisoformat(last_seen.replace('Z', '+00:00'))
                        last_seen_str = dt.strftime('%Y-%m-%d %H:%M')
                    except:
                        last_seen_str = last_seen[:16]
                else:
                    last_seen_str = 'unknown'

                line = ' %s  %s  %s  %s  %s  %s' % (
                    freq_str, mode_str, rssi_str, type_str, pattern_str, last_seen_str
                )

                row = 3 + (idx - scroll)
                attr = curses.A_REVERSE if idx == selection else curses.A_NORMAL

                try:
                    stdscr.addnstr(row, 0, line, w, attr)
                except curses.error:
                    pass

            stdscr.refresh()

            # Handle input
            key = stdscr.getch()

            if key == curses.KEY_UP and selection > 0:
                selection -= 1
            elif key == curses.KEY_DOWN and selection < len(sorted_freqs) - 1:
                selection += 1
            elif key == ord('\n') or key == ord('\r'):
                # Tune to selected frequency
                selected = sorted_freqs[selection]
                self.tune(selected['freq'], selected['mode'])
                self.set_info('Tuned to %.1f kHz %s (%s)' %
                             (selected['freq'], selected['mode'].upper(), selected['type']))
                break
            elif key == ord('q') or key == ord('Q'):
                break

        stdscr.nodelay(True)

    def sample_eibi_signals(self, stdscr, stations, max_samples=15):
        """Sample actual signal strength for top N stations.

        Args:
            stations: List of station dicts to sample
            max_samples: Maximum number to sample

        Returns:
            Updated stations list with 'actual_rssi' field added
        """
        if not self.recorder:
            self.set_error('Not connected to SDR')
            return stations

        original_freq = self.freq
        original_mode = self.mode
        sample_count = min(max_samples, len(stations))

        self.set_info('Sampling top %d stations...' % sample_count, persist=True)
        stdscr.timeout(50)

        for i, station in enumerate(stations[:sample_count]):
            freq = station['freq']

            # Check for interrupt
            try:
                key = stdscr.getch()
                if key != -1:
                    self.set_info('Sampling interrupted at %d/%d' % (i, sample_count))
                    break
            except curses.error:
                pass

            # Show progress
            self.set_info('Sampling %d/%d: %.0f kHz %s...' %
                         (i + 1, sample_count, freq, station['name'][:20]), persist=True)
            self.draw(stdscr)

            # Tune to frequency (use AM for SW broadcasts)
            mode = 'am'
            self.tune(freq, mode)

            # Clear RSSI history
            if self.recorder:
                self.recorder.clear_rssi_history()

            # Dwell for 2 seconds to measure signal
            dwell_start = time.time()
            while time.time() - dwell_start < 2.0:
                # Check for interrupt
                try:
                    key = stdscr.getch()
                    if key != -1:
                        self.tune(original_freq, original_mode)
                        stdscr.timeout(100)
                        self.set_info('Sampling interrupted.')
                        return stations
                except curses.error:
                    pass

                time.sleep(0.05)
                self.draw(stdscr)

            # Measure actual RSSI
            actual_rssi = self.recorder.get_avg_rssi() if self.recorder else -127.0

            # Store measurement
            station['actual_rssi'] = actual_rssi
            self.eibi_sampled_signals[freq] = (actual_rssi, time.time())

        # Restore original frequency
        self.tune(original_freq, original_mode)
        stdscr.timeout(100)

        # Re-sort by actual signal strength (for sampled ones)
        def sort_key(s):
            if 'actual_rssi' in s:
                return s['actual_rssi']
            else:
                return s.get('est_signal_dbm', -130)

        stations.sort(key=sort_key, reverse=True)

        sampled_count = sum(1 for s in stations if 'actual_rssi' in s)
        self.set_info('✓ Sampled %d stations. Sorted by actual signal.' % sampled_count)

        return stations

    def show_mw_stations(self, stdscr):
        """Show likely MW stations on current frequency."""
        # Load MW database if not loaded
        if self.mw_stations_db is None:
            try:
                import mw_stations
                self.mw_stations_db = mw_stations.load_mw_database()
            except Exception as e:
                self.set_error('Failed to load MW database: %s' % str(e))
                return

        # Get likely stations
        try:
            import mw_stations
            import datetime

            # Determine if daytime
            utc_now = datetime.datetime.now(datetime.timezone.utc)
            local_hour_offset = self.user_lon / 15.0
            local_hour = (utc_now.hour + local_hour_offset) % 24
            is_daytime = 6 <= local_hour < 18

            likely = mw_stations.find_likely_stations(
                self.freq, self.user_lat, self.user_lon,
                self.mw_stations_db, is_daytime=is_daytime, max_results=20
            )

            if not likely:
                self.set_info('No MW stations found on %.0f kHz' % self.freq)
                return

        except Exception as e:
            self.set_error('Error finding stations: %s' % str(e))
            return

        # Show menu
        h, w = stdscr.getmaxyx()
        selection = 0

        stdscr.nodelay(False)

        while True:
            stdscr.clear()

            # Title
            time_str = 'Day' if is_daytime else 'Night'
            identified = self.mw_identified.get(int(self.freq))
            id_str = ' [ID: %s]' % identified[0] if identified else ''
            title = 'MW Stations on %.0f kHz (%s%s) - %s%s select, i identify, q cancel' % (
                self.freq, time_str, id_str,
                self.chars['up_arrow'], self.chars['down_arrow'])
            try:
                stdscr.addnstr(0, 0, title, w, curses.A_BOLD)
            except curses.error:
                pass

            # Table header
            header = ' Call    City                   State  Distance   Power      Est.Signal  '
            try:
                stdscr.addnstr(2, 0, header, w, curses.A_REVERSE)
            except curses.error:
                pass

            # Display stations
            visible_lines = h - 4
            for idx in range(min(visible_lines, len(likely))):
                s = likely[idx]
                call_str = '%6s' % s['call']
                city_str = '%-23s' % s['city'][:23]
                state_str = '%5s' % s['state']
                dist_str = '%7.0fkm' % s['distance_km']
                power = s['power_night'] if not is_daytime else s['power_day']
                power_str = '%5.0fkW' % power
                est_dbm = s['est_signal_dbm']
                s_unit = dbm_to_s_unit(est_dbm)
                signal_str = '%5.0fdBm %3s' % (est_dbm, s_unit)

                line = ' %s  %s  %s  %s  %s  %s' % (
                    call_str, city_str, state_str, dist_str, power_str, signal_str
                )

                row = 3 + idx
                attr = curses.A_REVERSE if idx == selection else curses.A_NORMAL

                try:
                    stdscr.addnstr(row, 0, line, w, attr)
                except curses.error:
                    pass

            stdscr.refresh()

            # Handle input
            key = stdscr.getch()

            if key == curses.KEY_UP and selection > 0:
                selection -= 1
            elif key == curses.KEY_DOWN and selection < len(likely) - 1:
                selection += 1
            elif key == ord('i') or key == ord('I'):
                # Identify station
                stdscr.nodelay(True)
                self.identify_mw_station(stdscr)
                stdscr.nodelay(False)
            elif key == ord('q') or key == ord('Q'):
                break

        stdscr.nodelay(True)

    def identify_mw_station(self, stdscr):
        """Listen to current MW frequency and identify call sign."""
        if not (530 <= self.freq <= 1700):
            self.set_error('Not on MW band')
            return

        if not self.recorder:
            self.set_error('Not connected to SDR')
            return

        # Load MW database if needed
        if self.mw_stations_db is None:
            try:
                import mw_stations
                self.mw_stations_db = mw_stations.load_mw_database()
            except Exception as e:
                self.set_error('Failed to load MW database: %s' % str(e))
                return

        self.set_info('Listening for station ID... (60 sec, press any key to stop)', persist=True)
        stdscr.timeout(50)

        # Record for 60 seconds
        filepath = self.recorder.start_recording(self.freq, self.mode)

        record_start = time.time()
        while time.time() - record_start < 60:
            # Check for interrupt
            try:
                key = stdscr.getch()
                if key != -1:
                    break
            except curses.error:
                pass

            elapsed = int(time.time() - record_start)
            self.set_info('Listening for station ID... (%d/60 sec)' % elapsed, persist=True)
            time.sleep(0.05)
            self.draw(stdscr)

        # Stop recording
        filepath, duration = self.recorder.stop_recording()

        if not filepath or duration < 5:
            self.set_info('Recording too short for ID')
            stdscr.timeout(100)
            return

        self.set_info('Transcribing audio...', persist=True)
        stdscr.nodelay(True)
        self.draw(stdscr)
        stdscr.nodelay(False)

        # Transcribe using Whisper
        try:
            from lightning_whisper_mlx import LightningWhisperMLX

            whisper = LightningWhisperMLX(
                model="distil-small.en",
                batch_size=6,
                quant=None
            )

            result = whisper.transcribe(filepath)
            transcript = result.get("text", "").strip()

            if not transcript:
                self.set_info('No audio detected')
                stdscr.timeout(100)
                return

            # Extract call signs
            import mw_stations
            call_signs = mw_stations.extract_call_signs(transcript)

            if not call_signs:
                self.set_info('No call signs detected. Transcript: %s...' % transcript[:50])
                stdscr.timeout(100)
                return

            # Check if call sign matches a station on this frequency
            stations = mw_stations.get_stations_on_frequency(self.freq, self.mw_stations_db)
            station_calls = [s['call'] for s in stations]

            matched = [c for c in call_signs if c in station_calls]

            if matched:
                # Found a match!
                call_sign = matched[0]
                self.mw_identified[int(self.freq)] = (call_sign, 'high', time.time())

                # Get station info
                station = next(s for s in stations if s['call'] == call_sign)
                self.set_info('✓ Identified: %s %s, %s' %
                             (call_sign, station['city'], station['state']))
            else:
                # Call sign detected but not in database for this freq
                self.set_info('Detected call sign(s): %s (not in DB for %.0f kHz)' %
                             (', '.join(call_signs), self.freq))

        except Exception as e:
            import traceback
            self.set_error('ID failed: %s' % str(e))
            print(traceback.format_exc())

        stdscr.timeout(100)

    def show_eibi_stations(self, stdscr):
        """Show menu of active SW broadcast stations from EiBi database."""
        # Load EiBi database if not loaded or stale (> 1 hour)
        if not self.eibi_stations or (time.time() - self.eibi_last_load) > 3600:
            try:
                import eibi
                self.set_info('Loading EiBi station database...', persist=True)
                stdscr.nodelay(True)
                self.draw(stdscr)
                stdscr.nodelay(False)

                csv_path = eibi.download_eibi()
                self.eibi_stations = eibi.parse_eibi_csv(csv_path)
                self.eibi_last_load = time.time()
                self.set_info('✓ Loaded %d stations from EiBi' % len(self.eibi_stations))
            except Exception as e:
                self.set_error('Failed to load EiBi database: %s' % str(e))
                return

        if not self.eibi_stations:
            self.set_error('EiBi database not available')
            return

        # Get active broadcast stations now
        try:
            import eibi
            import datetime

            # Apply target area filter if preferred targets are set
            target_filter = self.preferred_targets if self.preferred_targets else None

            active = eibi.get_active_stations(
                self.eibi_stations,
                freq_min=3000,
                freq_max=30000,
                target_areas=target_filter
            )

            # Filter for major broadcasters (exclude utility/military)
            broadcasters = []
            keywords = ['bbc', 'voa', 'voice of america', 'rnz', 'radio new zealand',
                       'china radio int', 'deutsche welle', 'radio france int',
                       'radio romania int', 'radio japan', 'nhk', 'radio nikkei',
                       'kbs world radio', 'wru', 'wrmi', 'wwcr', 'awr']

            # Determine if it's daytime at user location (rough approximation)
            utc_now = datetime.datetime.now(datetime.timezone.utc)
            # Estimate local hour from longitude (very rough)
            local_hour_offset = self.user_lon / 15.0  # 15 degrees per hour
            local_hour = (utc_now.hour + local_hour_offset) % 24
            is_daytime = 6 <= local_hour < 18

            for s in active:
                name_lower = s['name'].lower()
                # Include if matches broadcaster keywords
                if any(kw in name_lower for kw in keywords):
                    # Estimate signal strength
                    target = s.get('target', '')
                    target_coords = TARGET_CENTROIDS.get(target, (0, 0))

                    # Calculate distance from user to target area
                    distance = haversine_distance(
                        self.user_lat, self.user_lon,
                        target_coords[0], target_coords[1]
                    )

                    # Estimate received signal strength
                    est_signal = estimate_signal_strength(
                        s['freq'], distance, is_daytime
                    )

                    # Add estimated signal to station dict
                    s['est_signal_dbm'] = est_signal
                    s['distance_km'] = distance

                    broadcasters.append(s)

            # Sort by estimated signal strength (strongest first)
            broadcasters.sort(key=lambda s: s.get('est_signal_dbm', -130), reverse=True)

            if not broadcasters:
                self.set_info('No major broadcasters active now (UTC %s)' %
                             datetime.datetime.now(datetime.timezone.utc).strftime('%H:%M'))
                return

        except Exception as e:
            self.set_error('Error filtering stations: %s' % str(e))
            return

        # Show menu
        h, w = stdscr.getmaxyx()
        selection = 0
        scroll = 0

        stdscr.nodelay(False)

        while True:
            stdscr.clear()

            # Title
            import datetime
            utc_now = datetime.datetime.now(datetime.timezone.utc)
            sampled_count = sum(1 for s in broadcasters if 'actual_rssi' in s)
            sample_status = ' [%d sampled]' % sampled_count if sampled_count > 0 else ''
            title = 'SW Stations (%d active%s, UTC %s) - %s%s select, Enter tune, s sample top-N, q cancel' % (
                len(broadcasters), sample_status, utc_now.strftime('%H:%M'),
                self.chars['up_arrow'], self.chars['down_arrow'])
            try:
                stdscr.addnstr(0, 0, title, w, curses.A_BOLD)
            except curses.error:
                pass

            # Table header
            header = '   Freq (kHz)  Signal (Est./Actual)  Station                    Lang  Target  Time     '
            try:
                stdscr.addnstr(2, 0, header, w, curses.A_REVERSE)
            except curses.error:
                pass

            # Calculate visible range
            visible_lines = h - 4
            if selection < scroll:
                scroll = selection
            if selection >= scroll + visible_lines:
                scroll = selection - visible_lines + 1

            # Display stations
            for idx in range(scroll, min(scroll + visible_lines, len(broadcasters))):
                s = broadcasters[idx]
                freq_str = '%9.0f' % s['freq']

                # Signal strength display: show actual if available, else estimated
                if 'actual_rssi' in s:
                    actual_dbm = s['actual_rssi']
                    actual_s = dbm_to_s_unit(actual_dbm)
                    # Quality indicator
                    if actual_dbm > -80:
                        quality = self.chars['full_block']  # Strong: █ or #
                    elif actual_dbm > -100:
                        quality = self.chars['medium_shade']  # Weak: ▒ or :
                    else:
                        quality = self.chars['light_shade']  # Very weak: ░ or .
                    signal_str = '%c %4.0f/%3s' % (quality, actual_dbm, actual_s)
                else:
                    est_dbm = s.get('est_signal_dbm', -130)
                    est_s = dbm_to_s_unit(est_dbm)
                    signal_str = '? %4.0f/%3s' % (est_dbm, est_s)

                name_str = '%-27s' % s['name'][:27]
                lang_str = '%4s' % s['language'][:4]
                target_str = '%6s' % s['target'][:6]
                time_str = '%9s' % s['time_str'][:9]

                line = ' %s  %-12s  %s  %s  %s  %s' % (
                    freq_str, signal_str, name_str, lang_str, target_str, time_str
                )

                row = 3 + (idx - scroll)
                attr = curses.A_REVERSE if idx == selection else curses.A_NORMAL

                try:
                    stdscr.addnstr(row, 0, line, w, attr)
                except curses.error:
                    pass

            stdscr.refresh()

            # Handle input
            key = stdscr.getch()

            if key == curses.KEY_UP and selection > 0:
                selection -= 1
            elif key == curses.KEY_DOWN and selection < len(broadcasters) - 1:
                selection += 1
            elif key == ord('s') or key == ord('S'):
                # Prompt for number of stations to sample
                h_temp, w_temp = stdscr.getmaxyx()
                prompt = 'Sample how many stations? [1-%d] (Enter for 15): ' % min(50, len(broadcasters))
                try:
                    stdscr.addnstr(h_temp - 1, 0, prompt, w_temp, curses.A_BOLD)
                    stdscr.clrtoeol()
                except curses.error:
                    pass
                stdscr.refresh()
                curses.echo()
                curses.curs_set(1)
                stdscr.timeout(-1)  # blocking input

                try:
                    inp = stdscr.getstr(h_temp - 1, len(prompt), 3).decode('utf-8').strip()
                    if inp:
                        num_samples = int(inp)
                        num_samples = max(1, min(50, num_samples))
                    else:
                        num_samples = 15  # Default
                except (ValueError, curses.error):
                    num_samples = 15  # Default on error
                finally:
                    curses.noecho()
                    curses.curs_set(0)
                    stdscr.timeout(100)

                # Sample stations
                broadcasters = self.sample_eibi_signals(stdscr, broadcasters, max_samples=num_samples)
                selection = 0  # Reset to top after re-sorting
                scroll = 0
            elif key == ord('\n') or key == ord('\r'):
                # Tune to selected frequency
                selected = broadcasters[selection]
                # Determine mode: AM for most SW broadcasts
                mode = 'am' if selected['freq'] < 10000 else 'am'
                self.tune(selected['freq'], mode)
                self.set_info('Tuned to %.0f kHz: %s (%s → %s)' %
                             (selected['freq'], selected['name'][:30],
                              selected['language'], selected['target']))
                break
            elif key == ord('q') or key == ord('Q'):
                break

        stdscr.nodelay(True)


def main():
    parser = argparse.ArgumentParser(description='Web888 Radio TUI')
    parser.add_argument('--host', default=DEFAULT_HOST, help='SDR host')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT, help='SDR port')
    parser.add_argument('-f', '--freq', type=float, default=810.0, help='Initial frequency (kHz)')
    parser.add_argument('-m', '--mode', default='am', choices=MODES, help='Modulation mode')
    parser.add_argument('--ascii', action='store_true', help='Use ASCII characters instead of Unicode')
    parser.add_argument('--grid', type=str, help='Your Maidenhead grid square (e.g., CM98, CN88)')
    parser.add_argument('--lat', type=float, help='Your latitude (alternative to --grid)')
    parser.add_argument('--lon', type=float, help='Your longitude (alternative to --grid)')
    parser.add_argument('--targets', type=str, help='Preferred target areas, comma-separated (e.g., PAC,Oc,NAm)')
    args = parser.parse_args()

    # Parse preferred targets
    preferred_targets = []
    if args.targets:
        preferred_targets = [t.strip() for t in args.targets.split(',')]

    app = RadioApp(
        args.host, args.port, args.freq, args.mode,
        ascii_mode=args.ascii,
        user_grid=args.grid,
        user_lat=args.lat,
        user_lon=args.lon
    )

    # Set preferred targets if specified
    if preferred_targets:
        app.preferred_targets = preferred_targets
    try:
        curses.wrapper(app.run)
    except KeyboardInterrupt:
        pass
    finally:
        app.stop_connection()


if __name__ == '__main__':
    main()
