# Web888 TUI Radio

A full-featured text-mode (curses) radio interface for the **Web888 SDR** receiver. Turn your terminal into a powerful shortwave and medium wave radio with real-time waterfall, band scanning, station databases, and AI-powered transcription.

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.9-blue.svg)

## Features

### 🎛️ Core Radio Features
- **Live S-Meter**: Real-time signal strength with color-coded bar graph (S1-S9, S9+)
- **Band Scanning**: Automated scanning of broadcast bands with signal strength visualization
- **Voice Scanning**: Intelligent speech detection to find active frequencies
- **Direct Tuning**: Jump to any frequency with decimal kHz precision (0.25/0.5/1 kHz steps)
- **Mode Selection**: AM, AM-Narrow, USB, LSB, CW, NBFM
- **Band Presets**: 16 preset bands including MW (Americas/Europe) and all SW broadcast bands

### 📊 Real-Time Waterfall
- **Dual-Channel Operation**: Waterfall on 2nd SDR channel while listening on 1st
- **Zoom & Pan**: Adjustable bandwidth and frequency centering
- **Color Scaling**: Adaptive or fixed color mapping
- **Auto-Recenter**: Waterfall follows tuning automatically

### 🗄️ Station Databases
- **Shortwave (EiBi)**: 9,859 international broadcast stations
  - Time-of-day scheduling (shows what's on-air NOW)
  - Target area filtering (PAC, NAm, Eu, etc.)
  - Distance-based signal strength estimation
  - Live signal sampling to verify propagation predictions
- **Medium Wave**: North American AM broadcast stations
  - FCC/IC/IFT station data with power and location
  - Day/night propagation modeling (groundwave/skywave)
  - Automatic call sign identification via speech recognition

### 🎙️ Recording & Transcription
- **WAV Recording**: Timestamped recordings to `recordings/` directory
- **Quick Capture**: Press SPACE to record, press again to auto-transcribe with Whisper
- **Real-Time Transcript**: Live hearing-assist mode (saved to `transcripts/`)
- **LLM Analysis**: Automatic content summarization with Ollama (qwen3:32b)
- **MW Station ID**: 60-second listen → transcribe → extract call signs → match database

### 📍 Location-Aware
- **Maidenhead Grid Squares**: CM98, CN88, etc.
- **Lat/Lon Support**: Direct coordinate entry
- **Signal Estimation**: Distance-based propagation modeling
- **Multi-QTH**: Switch between multiple receiver locations

### 🖥️ Terminal Interface
- **Curses-based TUI**: Runs in any terminal (local or SSH)
- **Responsive Layout**: Adapts to terminal size
- **Visual Feedback**: Color-coded status, error messages, progress indicators
- **Low Latency**: 10Hz UI refresh for smooth S-meter response

## Screenshots

### Main Interface with S-Meter
```
 Web888 Radio ─────────────────────────────────────────────────────
 Freq: 13755.0 kHz   Mode: AM   Step: 5 kHz   [Connected]   CM98

 S: ████████████████████░░░░░░░░░░░░░░░░░░░░  -73.2 dBm  S9

 ←→ Tune  ↑↓ Step  f Freq  m Mode  b Band  s Scan  j Jump  i ID  ? Help  q Quit
 w Waterfall  c Center  [/] Pan  +/- Zoom  r Record  SPACE Capture  t Transcript
```

### Waterfall Display
```
 Waterfall: 13750.0 kHz ± 5.0 kHz  [Zoom: 4x]  Scale: Max
╭─────────────────────────────────────────────────────────────────╮
│                    ██████████                                   │
│                  ████████████████                               │
│                ██████████████████████                           │
│              ████████████████████████████                       │
│            ██████████████████████████████████                   │
│          ████████████████████████████████████████               │
│        ██████████████████████████████████████████████           │
│      ████████████████████████████████████████████████████       │
│    ██████████████████████████████████████████████████████████   │
│  ████████████████████████████████████████████████████████████   │
╰─────────────────────────────────────────────────────────────────╯
```

### SW Station Selection (EiBi Database)
```
 Active SW Stations (Now: 0345 UTC) ─────────────────────────────

  1. 13755 kHz  Radio New Zealand Pacific      E  →PAC  6780 km  -84 dBm  [Sample: -82]  ████
  2. 11580 kHz  BBC World Service              E  →SEA  9445 km  -96 dBm  [Not sampled]   ░░░
  3.  9580 kHz  Radio Australia                E  →PAC  7830 km  -89 dBm  [Sample: -91]  ███
  4.  7285 kHz  Voice of America               E  →EAs  8920 km  -102 dBm [Sample: -105] ░░
  5.  5960 kHz  Radio Japan NHK World          E  →NAm  8340 km  -96 dBm  [Sample: -99]  ██

 Press number to tune, SPACE to sample top-N, ESC to return
```

### MW Station Lookup
```
 MW Stations on 810 kHz ──────────────────────────────────────────

 Call   City            State  Distance  Power    Est.Signal
 ──────────────────────────────────────────────────────────────────
 KGO    San Francisco   CA       80 km    50 kW   -67 dBm  ████████
 WGY    Albany          NY     4160 km    50 kW   -95 dBm  ██

 [ID: KGO] - Identified at 2026-02-07 03:42 UTC (confidence: high)

 Press 'i' to identify station, ESC to return
```

### Band Scan Results
```
 ── Band Scan: MW Americas (530-1700 kHz) ────────────────────────
  530 ██░░░░░░░░░░░░  -95     590 ████░░░░░░░░░░  -82
  600 ███░░░░░░░░░░░  -88     610 ░░░░░░░░░░░░░░  -120
  ...
  810 █████████████░  -67 ◀   [KGO San Francisco]
  880 ████████░░░░░░  -75     [KIXI Seattle]
  910 ███░░░░░░░░░░░  -89
  ...
 1700 ████░░░░░░░░░░  -88

 Scan complete. Found 47 active channels.
```

## Installation

### Quick Start (with `uv`)

The easiest way to run Web888 TUI Radio is with [uv](https://docs.astral.sh/uv/), which handles all dependencies automatically via PEP 723:

```bash
# Install uv if not already installed
curl -LsSf https://astral.sh/uv/install.sh | sh

# Install Ollama for LLM features
brew install ollama
ollama pull qwen3:32b

# Run (uv downloads dependencies automatically)
chmod +x radio.py
./radio.py --grid CM98

# Or explicitly:
uv run radio.py -f 950 -m am --grid CN88 --targets "PAC,Oc,NAm"
```

### Traditional Setup

```bash
# Create virtual environment
python3.9 -m venv venv
source venv/bin/activate

# Install dependencies
pip install numpy scipy soundfile pyaudio lightning-whisper-mlx ollama

# Run
python radio.py -f 810 -m am --grid CM98
```

### System Requirements
- Python 3.9 (required for lightning-whisper-mlx compatibility)
- macOS or Linux
- Terminal with color support (256 colors recommended)
- Network connection to Web888 SDR at `192.168.1.169:8073` (configurable)
- Optional: PortAudio for audio monitoring (`brew install portaudio`)

## Usage

### Command Line Options

```
usage: radio.py [-h] [-s SERVER] [-p PORT] [-f FREQ] [-m MODE]
                [--grid GRID] [--lat LAT] [--lon LON]
                [--targets TARGETS]

optional arguments:
  -h, --help            show this help message and exit
  -s SERVER, --server SERVER
                        Web888 server hostname/IP (default: 192.168.1.169)
  -p PORT, --port PORT  Web888 server port (default: 8073)
  -f FREQ, --freq FREQ  Initial frequency in kHz (default: 810)
  -m MODE, --mode MODE  Initial mode (am/amn/usb/lsb/cw/nbfm, default: am)
  --grid GRID           Your Maidenhead grid square (e.g., CM98, CN88)
  --lat LAT             Your latitude (alternative to --grid)
  --lon LON             Your longitude (alternative to --grid)
  --targets TARGETS     Preferred target areas, comma-separated (e.g., PAC,NAm,Eu)
```

### Key Bindings

| Key | Action | Description |
|-----|--------|-------------|
| **Navigation** | | |
| ←/→ | Tune down/up | Step by current step size |
| ↑/↓ | Change step | Cycle through 0.25/0.5/1/5/9/10/25/50/100/500/1000 kHz |
| PgUp/PgDn | Large steps | Tune ±100 kHz |
| **f** | Frequency entry | Type frequency directly |
| **m** | Mode | Cycle AM→AMN→USB→LSB→CW→NBFM |
| **b** | Band menu | Select from 16 preset bands |
| **Scanning** | | |
| **s** | Band scan | Scan entire band, any key to stop |
| **v** | Voice scan | Detect speech, build active frequency list |
| **a** | Active list | Show frequencies found by voice scan |
| **Database** | | |
| **j** | Jump to station | MW database or SW EiBi lookup |
| **i** | Identify MW | Record 60s, detect call signs (MW only) |
| **Waterfall** | | |
| **w** | Toggle waterfall | Enable/disable 2nd channel sweep |
| **c** | Center | Center waterfall on tuned frequency |
| **[** / **]** | Pan | Move waterfall left/right |
| **-** / **+** | Zoom | Wider/narrower bandwidth |
| **x** | Scale mode | Toggle 95th percentile / max scaling |
| **Recording** | | |
| **r** | Record WAV | Toggle timestamped recording |
| **SPACE** | Quick capture | Record snippet → transcribe → analyze |
| **t** | Live transcript | Real-time hearing assist (saved to file) |
| **l** | Monitor | Listen on sound card |
| **Other** | | |
| **?** | Help | Show detailed help screen |
| **q** | Quit | Exit program |

### Examples

**Listen to local MW station:**
```bash
./radio.py -f 810 -m am --grid CM98
```

**Scan SW broadcast bands from CN88:**
```bash
./radio.py -f 13755 --grid CN88 --targets "PAC,Oc"
```

**Record and transcribe a broadcast:**
1. Tune to frequency: `f` → type `9580` → Enter
2. Start quick capture: `SPACE`
3. Wait for content (recording indicator shows)
4. Stop and transcribe: `SPACE` again
5. Results appear in `recordings/` directory with `.txt` summary

**Identify MW station:**
1. Tune to MW frequency: `f` → type `810` → Enter
2. Press `i` to start 60-second identification
3. Wait for transcription and database lookup
4. Call sign and match confidence displayed

**Find active SW stations:**
1. Press `j` for station database
2. Optionally press `SPACE` to sample top-N (enter number, e.g., 15)
3. Press number key (1-9) to tune to that station
4. ESC to return

## Station Databases

### Shortwave (EiBi)

The [EiBi (European international Broadcasting interest)](http://www.eibispace.de/) database contains comprehensive shortwave broadcast schedules:

- **9,859+ stations** from 120+ countries
- **Frequency schedules** with start/end times (UTC)
- **Target areas**: PAC (Pacific), NAm (North America), Eu (Europe), SEA (Southeast Asia), etc.
- **Languages** and transmitter sites
- **Auto-updates**: Downloads fresh data weekly

**Signal Estimation:**
- Uses your location (Maidenhead grid or lat/lon)
- Calculates great-circle distance to target area centroid
- Applies frequency-dependent path loss
- Models ionospheric absorption (day vs. night)
- Ranks stations by predicted signal strength

**Signal Sampling:**
- Actually tunes to top-N stations
- Measures real RSSI for 2 seconds each
- Compares prediction vs. measurement
- Visual indicators: █ (strong), ▒ (weak), ░ (very weak), ? (not sampled)

### Medium Wave (AM Broadcast)

FCC/IC/IFT database of North American AM stations:

- **Station information**: Call signs, power, location
- **Frequency reuse**: Multiple stations share frequencies
- **Propagation modeling**:
  - **Daytime**: Groundwave propagation (<200 km typical)
  - **Nighttime**: Skywave propagation (500-3000 km possible)
- **Automatic identification**:
  - Records 60 seconds of audio
  - Transcribes with Whisper STT
  - Extracts call signs with regex (K/W, C, XE/XH patterns)
  - Matches against database

**Current coverage:**
- Sample database with ~17 major stations
- Production: Download full FCC database (TODO)

## File Structure

```
web888/
├── radio.py              # Main TUI application
├── eibi.py              # EiBi shortwave database parser
├── mw_stations.py       # MW/AM station database
├── web888.py            # Web888 SDR interface (legacy CLI)
├── kiwiclient/          # KiwiSDR client library
│   ├── kiwi/
│   │   ├── client.py    # WebSocket client
│   │   ├── worker.py    # Worker thread
│   │   └── ...
├── recordings/          # WAV recordings and transcripts
│   ├── mw_stations.json # Cached MW database
│   └── eibi_stations.csv # Cached EiBi database
├── transcripts/         # Real-time transcript logs
└── README.md            # This file
```

## Configuration Files

### Location Presets

Edit `radio.py` to add your frequent QTHs:

```python
# Default locations
DEFAULT_GRID = "CM98"  # San Francisco area
ALTERNATE_GRID = "CN88"  # Seattle area
```

### Target Areas

Common target area codes (case-insensitive):
- `NAm` - North America
- `PAC` - Pacific
- `Eu` - Europe
- `SEA` - Southeast Asia
- `EAs` - East Asia
- `Oc` - Oceania
- `SAm` - South America
- `Af` - Africa
- `ME` - Middle East

## Technical Details

### S-Meter Calibration

```
RSSI (dBm) = 0.1 × smeter - 127
```

S-units (6 dB per S-unit):
- S9 = -73 dBm
- S8 = -79 dBm
- S7 = -85 dBm
- ...
- S1 = -121 dBm
- S9+10 = -63 dBm
- S9+20 = -53 dBm

### Propagation Models

**Shortwave (3-30 MHz):**
- Free-space path loss: `L = 32.45 + 20×log₁₀(f_MHz) + 20×log₁₀(d_km)`
- Ionospheric absorption: 5-15 dB (frequency and time dependent)
- Skip distance: 300-3000 km optimal for single-hop skywave
- D-layer absorption: Higher during daytime

**Medium Wave (530-1700 kHz):**
- **Daytime**: Groundwave only
  - Path loss: `L = 95 + 20×log₁₀(d_km)`
  - Ground absorption: ~5 dB
  - Typical range: <200 km
- **Nighttime**: Skywave reflection
  - Optimal range: 500-2000 km
  - Path loss: `L = 100 + 10×log₁₀(d_km)` (skywave)
  - E/F-layer reflection enables DX

### Maidenhead Grid Squares

Format: `AAnnaa` (e.g., `CM98jh`)
- First pair (AA): Field (18° lon × 10° lat)
- Second pair (nn): Square (2° lon × 1° lat)
- Third pair (aa): Subsquare (5' lon × 2.5' lat)

Conversion to lat/lon uses field/square center point.

## TODO / Roadmap

### High Priority
- [ ] **Full FCC AM database**: Download complete station list
- [ ] **VOACAP integration**: True HF propagation prediction
- [ ] **Screenshot capture**: Built-in terminal screenshot tool
- [ ] **Multi-SDR support**: Connect to multiple Web888s simultaneously
- [ ] **Preset memories**: Save favorite frequencies with notes
- [ ] **Logging**: Reception reports with signal strength over time

### Medium Priority
- [ ] **AGC control**: Adjust automatic gain control
- [ ] **Notch filter**: Narrow notch for interference reduction
- [ ] **Noise blanker**: Impulse noise reduction
- [ ] **Squelch**: Mute when signal below threshold
- [ ] **Recording scheduler**: Time-based automatic recordings
- [ ] **SSTV/FAX decode**: Weather fax and SSTV image reception
- [ ] **Export to ADIF**: Amateur radio logging format
- [ ] **DX Cluster**: Integration with spotting networks

### Low Priority
- [ ] **CW decode**: Morse code to text
- [ ] **RTTY decode**: Radioteletype
- [ ] **PSK decode**: Digital mode decoding
- [ ] **APRS decode**: Automatic packet reporting
- [ ] **Web interface**: Browser-based alternative to TUI
- [ ] **Mobile app**: iOS/Android companion

### Research/Experimental
- [ ] **AI station recognition**: Train model on station characteristics
- [ ] **Automatic language detection**: Identify broadcast language
- [ ] **Content classification**: News, music, talk, etc.
- [ ] **Propagation learning**: ML model for signal prediction
- [ ] **Spectrum occupancy analysis**: Statistical band usage patterns

## Troubleshooting

### "Cannot connect to Web888"
- Verify Web888 is powered on and network connected
- Check IP address: `ping 192.168.1.169`
- Try alternate port: `./radio.py -p 8074`
- Check firewall settings

### "No audio / Silent recording"
- Check Web888 RF gain setting (web interface)
- Verify antenna connection
- Try different frequency known to be active
- Check mode (AM for broadcast, USB for ham bands)

### "Whisper transcription fails"
- Ensure `lightning-whisper-mlx` is installed
- Verify Python 3.9 (not 3.10+)
- Check recording file exists in `recordings/`
- Try shorter recording (< 2 minutes)

### "Ollama analysis fails"
- Verify Ollama is running: `ollama list`
- Pull model: `ollama pull qwen3:32b`
- Check disk space (models are large)

### "Station database empty"
- Check internet connection (first run downloads EiBi)
- Verify `recordings/` directory writable
- Manually download: `curl http://www.eibispace.de/dx/sked-b24.csv > recordings/eibi_stations.csv`

### "Terminal display garbled"
- Ensure terminal supports 256 colors
- Try resizing terminal (minimum 80×24)
- Check `TERM` environment variable: `echo $TERM`

## Contributing

Contributions welcome! Areas of interest:
- Additional station databases (e.g., full FCC AM, utility stations)
- Improved propagation models (VOACAP integration)
- Digital mode decoders (CW, RTTY, PSK31)
- UI enhancements (color schemes, layouts)
- Documentation and tutorials

## License

MIT License - See LICENSE file for details

## Credits

- **KiwiSDR Client**: Based on kiwiclient library
- **EiBi Database**: http://www.eibispace.de/
- **Whisper STT**: OpenAI Whisper via lightning-whisper-mlx
- **LLM Analysis**: Ollama with qwen3:32b

## Author

**AK6MJ** - Amateur Radio Operator
Grid squares: CM98 (San Francisco area), CN88 (Seattle area)

## Acknowledgments

Special thanks to:
- KiwiSDR project for the excellent SDR platform
- EiBi team for maintaining the broadcast database
- Web888 developers for creating an affordable SDR receiver
- OpenAI for Whisper speech recognition
- Anthropic for Claude Code development assistance

---

**73 de AK6MJ**
*Good DX!*
