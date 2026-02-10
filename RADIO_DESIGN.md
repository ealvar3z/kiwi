# Radio.py - Design Documentation

## Overview
A text-mode (curses) MW/SW radio TUI for Web888 SDR that provides live tuning, S-meter display, band scanning, recording, audio monitoring, and real-time waterfall visualization.

## Requirements

### Functional Requirements
1. **Live Radio Tuning**
   - Connect to Web888 SDR at 192.168.1.169:8073
   - Tune frequencies 1-30000 kHz
   - Support modulation modes: AM, AMN, USB, LSB, CW, NBFM
   - Variable tuning steps: 1, 5, 9, 10, 25, 50, 100, 500, 1000 kHz

2. **Signal Display**
   - Real-time S-meter (RSSI display in dBm and S-units)
   - Color-coded bar graph (green/yellow/red)
   - S-unit conversion: S9 = -73 dBm, 6 dB per S-unit

3. **Band Management**
   - 23 preset bands including:
     - MW Americas (530-1700 kHz), MW Europe (531-1602 kHz)
     - SW broadcast bands (120m, 90m, 75m, 60m, 49m, 41m, 31m, 25m, 22m, 19m, 16m, 13m, 11m)
     - Amateur radio bands (160m, 80m, 60m, 40m, 30m, 20m, 17m, 15m, 12m, 10m)
     - Time stations (WWV/CHU)
   - Band scanning with progress display
   - Quick band selection menu

4. **Recording & Monitoring**
   - Record to WAV files (12 kHz, 16-bit mono)
   - Filename format: ISO timestamp + frequency + mode (e.g., `20260207T154530_950.0kHz_am.wav`)
   - Save to `recordings/` subdirectory
   - Live audio monitoring through sound card (requires pyaudio)

5. **Quick Capture (SPACE key)**
   - One-button recording + transcription + analysis
   - Press SPACE to start, press again to stop
   - Offline transcription via Whisper (lightning-whisper-mlx for Apple Silicon)
   - LLM analysis via Ollama: station ID, topic, audience, biases, source, facts
   - Saves WAV + TXT with metadata (frequency, mode, duration, signal strength)

6. **Real-time Transcript (t key)**
   - Live speech-to-text for hearing impaired users
   - Processes audio in 5-second chunks
   - Uses faster-whisper with VAD (Voice Activity Detection)
   - Scrolling display at bottom of screen (last ~20 lines)
   - Saves to timestamped log file in `recordings/`
   - ~500ms latency per chunk

7. **Waterfall Display**
   - Real-time spectrum waterfall using W/F connection
   - Interactive zoom (10 levels: 60 kHz to 61440 kHz span)
   - Pan left/right across spectrum
   - Auto-center on band or tuned frequency
   - Adaptive color mapping per display update

8. **Voice Scan (v key)**
   - Intelligently scans band to detect frequencies with speech
   - Records 2-second samples at each frequency
   - Uses Whisper VAD to distinguish speech from music/static
   - Only analyzes strong signals (>-85 dBm)
   - Saves detected frequencies to active list with time-of-day patterns
   - Progress display shows scan status and detection count

9. **Active Frequencies Menu (a key)**
   - Displays list of frequencies detected during voice scans
   - Shows frequency, mode, RSSI, signal type (speech/music), time pattern
   - Time patterns: Morning (M), Afternoon (A), Evening (E), Night (N)
   - Sortable by signal strength
   - Arrow keys to navigate, Enter to tune
   - Persisted to `active_frequencies.json` between sessions
   - Automatically keeps top 50 strongest signals

### Non-Functional Requirements
1. **Performance**
   - 10 Hz UI refresh rate (100ms timeout)
   - Waterfall: 2-4 rows/sec from server
   - Vectorized rendering for smooth display
   - Run-length encoding for efficient curses output

2. **Compatibility**
   - Python 3.x with curses
   - Web888 SDR (32 MHz ADC, 61.44 MHz MAX_FREQ)
   - Standard KiwiSDR protocol compatibility

3. **Usability**
   - Single-key commands (no modifier keys required)
   - Visual feedback for all operations
   - Auto-dismiss transient messages (3-4 seconds)
   - Comprehensive help screen

## Architecture

### Component Structure
```
RadioApp (main TUI)
├── RadioRecorder (KiwiSDRStream)      # SND connection for audio/RSSI
│   ├── RSSI measurement & S-meter
│   ├── WAV recording
│   └── PyAudio monitoring
│
└── WaterfallReceiver (KiwiSDRStream)  # W/F connection for spectrum
    ├── 1024-bin FFT data at 2-4 fps
    └── Dynamic zoom/pan support

KiwiWorker threads (one per connection)
├── Reader thread: WebSocket receive loop
└── Command queue for live frequency changes
```

### Threading Model
- **Main thread**: Curses UI, keyboard input, display rendering
- **SND worker thread**: Audio stream, RSSI extraction, recording, monitoring
- **W/F worker thread**: Waterfall data stream (when active)
- **Thread-safe**: deque for commands, locks for shared state (RSSI, waterfall rows)

### Data Flow
```
User Input → RadioApp.handle_input()
    ↓
RadioRecorder.request_tune() → command queue
    ↓
KiwiWorker thread → set_mod() WebSocket message
    ↓
Server → audio frames with RSSI
    ↓
RadioRecorder._process_audio_samples()
    ↓
RSSI → S-meter display
Audio → WAV file (if recording)
Audio → PyAudio stream (if monitoring)
```

## Key Design Decisions

### 1. Waterfall Implementation: W/F Protocol vs IQ Sweep

**Decision**: Use native W/F (waterfall) protocol connection

**Alternatives Considered**:
- **IQ Mode + FFT Sweep**: Second SND connection in IQ mode, sweep positions, compute FFT
  - Pros: Same signal path as S-meter (guaranteed accurate)
  - Cons: ~10-20 seconds per sweep row (too slow), 117 positions for MW band
- **RSSI Sweep**: Tune each channel, measure RSSI
  - Pros: Simple, proven correct
  - Cons: Low resolution (one value per channel), extremely slow

**Rationale**:
- W/F protocol delivers 1024-bin spectrum at 2-4 rows/sec (native server capability)
- Server does all FFT work, minimal client processing
- Fast enough for real-time display
- Challenge: Correctly map 1024 bins to frequencies (solved - see below)

### 2. Frequency Mapping for Waterfall

**Challenge**: W/F bins don't directly map to absolute frequencies

**Solution**:
```python
# Server sends MAX_FREQ in 'bandwidth' message (61440 kHz for Web888)
span = MAX_FREQ / (2 ** zoom)
wf_start = center - span / 2
wf_stop = center + span / 2

# Bin i (0-1023) maps to frequency:
freq = wf_start + (i / 1024.0) * span
```

**Critical Issue Discovered**: `MAX_FREQ` is sent AFTER `_setup_rx_params()` runs, so must compute `span` dynamically:
```python
def _get_span(self):
    """Compute span from current MAX_FREQ (updated by bandwidth message)."""
    return self.MAX_FREQ / (2 ** self._wf_zoom)
```

**Calibration Values**:
- Web888: 32 MHz ADC → MAX_FREQ = 61440 kHz (after decimation)
- Standard KiwiSDR: 66.666 MHz ADC → MAX_FREQ = 30000 kHz

### 3. Adaptive Color Mapping

**Challenge**: Fixed dBm thresholds don't work across different signal conditions

**Evolution**:
1. **Initial**: Fixed thresholds -130 to -55 dBm → signals invisible or washed out
2. **Per-row adaptive**: Each row scaled independently → inconsistent colors between rows
3. **Final: Global adaptive per frame**:
   ```python
   # Collect all visible rows
   all_valid = concatenate([row[2:][row[2:] > -190] for row in rows_data])
   floor = 10th_percentile(all_valid)
   ceiling = max(all_valid)
   noise_cut = floor + (ceiling - floor) * 0.10
   ```

**Rationale**: Balance local contrast with temporal consistency

### 4. Rendering Optimization

**Challenge**: Curses `addch()` in Python loop too slow (200 calls/row × 20 rows = 4000 calls)

**Solution**: Vectorized numpy + run-length encoding
```python
# Vectorized color level computation
col_vals = [...map WF bins to screen columns...]
levels = compute_palette_levels(col_vals, floor, ceiling)

# Run-length encode: batch consecutive same-level chars
boundaries = np.where(np.diff(levels) != 0)[0] + 1
for segment in boundaries:
    stdscr.addnstr(row, seg_start, char * length, color)
```

**Performance**: ~200 calls/frame → ~10-20 calls/frame (10-20× speedup)

### 5. Zoom Level Selection

**Auto-zoom logic**:
```python
if span_needed > 1200:  # MW Americas/Europe
    zoom = 5  # 1920 kHz span
else:                    # SW broadcast bands
    zoom = 6  # 960 kHz span
```

**Manual zoom range**: 0-10 (61440 kHz to 60 kHz span)

**Pan step**: 25% of current span per `[` or `]` keypress

### 6. Frequency Axis Labels

**Requirement**: Labels should align to round numbers (not 237.5, 590.3, etc.)

**Solution**: Tick spacing based on span
```python
if span >= 10000:   tick_spacing = 5000
elif span >= 5000:  tick_spacing = 1000
elif span >= 2000:  tick_spacing = 500
elif span >= 1000:  tick_spacing = 200
elif span >= 500:   tick_spacing = 100
elif span >= 200:   tick_spacing = 50
elif span >= 100:   tick_spacing = 20
else:               tick_spacing = 10

first_tick = ceil(start_freq / tick_spacing) * tick_spacing
# Draw labels at first_tick, first_tick + tick_spacing, ...
```

### 7. RSSI Calibration

**Source**: `kiwiclient/kiwi/client.py` line 588
```python
rssi = 0.1 * smeter - 127  # dBm
```

**S-meter conversion**:
```python
S9_DBM = -73.0
S_UNIT_DB = 6.0

if dbm <= S9_DBM:
    s_unit = (dbm - S9_DBM) / S_UNIT_DB + 9  # S0-S9
else:
    s_unit = 'S9+%d' % (dbm - S9_DBM)       # S9+10, S9+20, etc.
```

### 8. State Management

**Connection state**: Two independent KiwiWorker threads
```python
self.recorder     # SND connection (always active)
self.wf_receiver  # W/F connection (only when waterfall active)
```

**UI state**:
```python
self.freq         # Current tuned frequency (for S-meter)
self.wf_center    # Waterfall center (independent, for pan/zoom)
self.wf_zoom      # Waterfall zoom level
```

**Persistence**: Center/zoom preserved across waterfall toggle on/off

### 9. Real-time Transcript Architecture

**Challenge**: Provide live speech-to-text with minimal latency for hearing impaired users

**Solution**: Streaming audio buffering + background transcription worker
```python
# In RadioRecorder._process_audio_samples()
if self._transcript_enabled:
    self._transcript_buffer.extend(samples.tolist())
    if len(self._transcript_buffer) >= self._chunk_size:  # 5 seconds @ 12kHz
        chunk = np.array(self._transcript_buffer[:self._chunk_size], dtype=np.int16)
        self._transcript_queue.append(chunk)
        self._transcript_buffer = self._transcript_buffer[self._chunk_size:]

# TranscriptWorker background thread
while self.running:
    chunk = self.recorder.get_transcript_chunk()
    if chunk is None:
        time.sleep(0.1)
        continue

    # Convert int16 to float32 normalized
    audio_float = chunk.astype(np.float32) / 32768.0

    # Transcribe with VAD
    segments, info = self.model.transcribe(
        audio_file,
        vad_filter=True,
        vad_parameters=dict(threshold=0.3, min_silence_duration_ms=800)
    )
```

**Key design choices**:
- **5-second chunks**: Balance between latency and context (2 sec too short, 10 sec too laggy)
- **faster-whisper + tiny.en**: CPU-only, fast enough for real-time (~500ms per chunk)
- **VAD filtering**: Skips silence/static, reduces nonsense transcription
- **Float32 normalization**: Prevents matmul overflow errors in Whisper feature extraction
- **Lower VAD threshold (0.3)**: AM radio has more noise than clean speech
- **Rolling display**: Last 100 lines in deque, show last N on screen
- **Disk logging**: Append to file immediately for persistence

**Performance**:
- Latency: ~500-800ms (chunk duration + processing time)
- CPU: Moderate (one core at ~60% with tiny.en)
- Accuracy: Good for clear speech, struggles with music/heavy static

**Trade-offs**:
- Chose faster-whisper over lightning-whisper-mlx for real-time because:
  - Works on any CPU (not just Apple Silicon)
  - Lighter weight, faster startup
  - Better VAD integration
  - Python 3.13 compatible (no numba dependency)
- Still use lightning-whisper-mlx for quick capture (batch mode, better accuracy)

## File Structure
```
radio.py                    # Main TUI application (~1400 lines)
├── Constants & Presets
│   ├── BANDS              # 23 band presets
│   ├── MODES              # 6 modulation modes
│   ├── STEPS              # 9 tuning step sizes
│   └── WF_PALETTE         # 7-level color palette
│
├── Helper Functions
│   ├── dbm_to_s_unit()
│   ├── make_recording_filename()
│   ├── write_wav_header()
│   └── fix_wav_header()
│
├── Classes
│   ├── OptionsBag         # Mimics kiwiclient options
│   ├── RadioRecorder      # SND stream handler
│   ├── WaterfallReceiver  # W/F stream handler
│   └── RadioApp           # Main curses TUI
│
└── main()                 # Entry point with argparse

kiwiclient/                # External KiwiSDR client library
└── kiwi/
    ├── client.py          # KiwiSDRStream base class
    └── worker.py          # KiwiWorker threading

recordings/                # Created on first recording
└── *.wav                  # Timestamped recordings
```

## Key Bindings Reference

### Navigation
- `←` `→` - Tune down/up by step
- `↑` `↓` - Change step size
- `PgUp` `PgDn` - Tune ±100 kHz
- `f` - Direct frequency entry
- `m` - Cycle modulation mode
- `b` - Band presets menu

### Scanning & Analysis
- `s` - Band scan (any key interrupts)
- `w` - Toggle waterfall
- `c` - Center waterfall on tuned frequency
- `[` `]` - Pan waterfall left/right
- `-` `+` - Zoom waterfall out/in

### Recording & Monitoring
- `r` - Toggle recording (manual WAV recording)
- `SPACE` - Quick capture: press to start, press again to stop & transcribe
- `t` - Toggle real-time transcript (hearing assist, saved to file)
- `l` - Toggle monitor (listen)

### Help & Exit
- `?` - Help screen
- `q` - Quit

## Push-to-Talk (PTT) Feature

### Overview
PTT provides one-button broadcast transcription and analysis using fully offline AI:
- **Whisper** (via lightning-whisper-mlx): Apple Silicon-optimized speech-to-text
- **Ollama** (qwen3:32b): Local LLM for content analysis

### Workflow
1. **Press SPACE**: Start recording, capture signal strength
2. **Release SPACE** (or press any key): Stop recording, start processing
3. **Background thread**:
   - Transcribe audio with Whisper (`distil-medium.en` model)
   - Analyze with Ollama for: station ID, topic, audience, biases, source, facts
   - Save to `.txt` file with metadata (frequency, mode, duration, signal strength)

### Output Format
```
Radio Broadcast Transcription
============================================================
File: 20260207T154530_950.0kHz_am.wav
Frequency: 950.0 kHz
Mode: AM
Duration: 12.3 seconds
Signal: -67.3 dBm (S7)
============================================================

## Transcript
[Full verbatim Whisper transcription]

## Analysis
- **Station ID**: KABC Los Angeles (if detected)
- **Topic**: News update on local traffic conditions
- **Audience**: General public, commuters
- **Biases**: None detected
- **Source**: USA, commercial AM station

## Facts
- Interstate 405 northbound closed at Sunset Blvd
- Expected reopening at 3 PM
- Traffic diverted to alternate routes
```

### Performance
- Whisper transcription: ~5-10 seconds for 30-second audio (M-series Mac)
- Ollama analysis: ~2-5 seconds (depends on model and prompt)
- Total: ~7-15 seconds for complete analysis

### Setup

**Option 1: Using uv (recommended - PEP 723)**
```bash
# Install uv if needed
curl -LsSf https://astral.sh/uv/install.sh | sh

# Install Ollama and pull model
brew install ollama
ollama pull qwen3:32b

# Run directly (shebang uses uv, auto-installs all Python dependencies)
./radio.py -f 950

# Or explicitly:
uv run radio.py -f 950
```

**Option 2: Traditional venv**
```bash
# Install dependencies
pip install lightning-whisper-mlx soundfile ollama pyaudio

# Install Ollama server
brew install ollama  # macOS
# or download from https://ollama.com/download

# Pull LLM model
ollama pull qwen3:32b

# Run
python radio.py -f 950
```

**Notes**:
- First PTT will download Whisper model (~500MB for distil-medium.en)
- pyaudio is optional (only needed for live audio monitoring with `l` key)

## Known Limitations

1. **Waterfall requires second SDR channel**: Some servers limit concurrent connections
2. **MAX_FREQ detection**: Requires server `bandwidth` message (not all servers send it)
3. **DC offset notch**: First 2 WF bins (bins 0-1) skipped in adaptive scaling
4. **No IQ recording**: Only audio (demodulated) recording supported
5. **No AGC control**: AGC always enabled for simplicity
6. **Terminal size**: Minimum 40×10 characters required

## Future Enhancements (Not Implemented)

- [ ] Persistent waterfall history (save/restore sessions)
- [ ] Signal strength log to CSV
- [ ] Multiple simultaneous recordings (different frequencies)
- [ ] Bookmark/favorite frequency list
- [ ] Audio DSP filters (notch, bandpass)
- [ ] Automated station ID detection (RDS/DRM)
- [ ] Remote control via TCP socket
- [ ] Configuration file for default settings

## Testing Notes

**Verified on**:
- Web888 SDR (32 MHz ADC, 61.44 MHz MAX_FREQ)
- Python 3.13
- macOS with curses
- Bands tested: MW Americas, 40m AM, 20m AM

**Test procedure**:
1. Start: `python radio.py -f 950`
2. Verify S-meter tracks signal strength
3. Press `w` to start waterfall
4. Verify 950 kHz signal appears at correct position
5. Press `[` `]` to pan - verify frequency axis updates
6. Press `-` `+` to zoom - verify span changes appropriately
7. Press `r` to record - verify WAV file created in recordings/
8. Press `l` to monitor - verify audio plays through speakers

## Performance Metrics

- UI refresh: 10 Hz (100ms timeout)
- Waterfall rows: 2-4 per second from server
- S-meter updates: ~24 per second (audio frame rate)
- Band scan: ~0.4s dwell per frequency
- Rendering: <10ms per frame (vectorized)

## Dependencies

**Required**:
- Python 3.x
- numpy
- scipy (for audio resampling)
- soundfile
- curses (standard library on Unix)
- kiwiclient (included in repo)

**Optional**:
- pyaudio (for live audio monitoring)
- faster-whisper (for real-time transcript and voice scan)
- lightning-whisper-mlx (for quick capture offline transcription, Apple Silicon)
- ollama + qwen3:32b model (for quick capture broadcast analysis)

## Version History

- v1.0 - Initial release: S-meter, tuning, band scan
- v1.1 - Added recording and monitoring
- v1.2 - Added help screen (`?` key)
- v1.3 - Added waterfall (W/F protocol)
- v1.4 - Fixed MAX_FREQ dynamic detection
- v1.5 - Added zoom/pan controls
- v1.6 - Added amateur bands
- v1.7 - Improved frequency axis labels (round numbers)
- v1.8 - Optimized rendering (vectorized + run-length encoding)
- v1.9 - Added quick capture (SPACE) with offline transcription (Whisper) and LLM analysis (Ollama)
- v2.0 - Added real-time transcript (t key) for hearing impaired users, uses faster-whisper with VAD
- v2.0.1 - Fixed audio format for transcription (int16 → float32 normalized), increased chunk size to 5s
- v2.1 - Added voice scan (v key) to detect speech on band, active frequencies menu (a key) with time-of-day patterns

## References

- KiwiSDR Protocol: https://github.com/jks-prv/kiwiclient
- S-meter Standard: IARU Region 1 Technical Recommendation R.1
- WAV Format: http://soundfile.sapp.org/doc/WaveFormat/
