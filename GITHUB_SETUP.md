# GitHub Repository Setup Guide

## Initial Setup

### 1. Initialize Git Repository

```bash
cd /Users/bb/aiwork/web888

# Initialize git
git init

# Add all files
git add .

# Initial commit
git commit -m "Initial commit: Web888 TUI Radio

Features:
- Live S-meter and band scanning
- Real-time waterfall display
- SW/MW station databases (EiBi + FCC)
- AI-powered transcription and analysis
- Recording and monitoring
- Location-aware signal estimation"
```

### 2. Create GitHub Repository

1. Go to https://github.com/new
2. Repository name: `ak6mj-web888-tui-radio`
3. Description: "Text-mode SDR radio interface for Web888 with AI transcription and station databases"
4. Public repository
5. **Do NOT** initialize with README, .gitignore, or license (we already have these)
6. Click "Create repository"

### 3. Push to GitHub

```bash
# Add remote
git remote add origin https://github.com/AK6MJ/ak6mj-web888-tui-radio.git

# Push to main branch
git branch -M main
git push -u origin main
```

### 4. Configure Repository Settings

On GitHub repository page:

**Topics** (Add these tags for discoverability):
- `sdr`
- `radio`
- `ham-radio`
- `shortwave`
- `kiwisdr`
- `tui`
- `curses`
- `whisper`
- `python`
- `ai-transcription`

**About** section:
- Description: "Text-mode SDR radio interface for Web888 with real-time waterfall, station databases, and AI-powered transcription"
- Website: (leave blank or add your website)
- Check: "Use repository description"

## Adding Screenshots

Since the TUI is terminal-based, you'll need to capture terminal screenshots:

### Option 1: Use built-in terminal screenshot

```bash
# macOS Terminal.app: Cmd+Shift+4, then Space, then click terminal window
# iTerm2: Right-click → "Copy Mode" → select area → Cmd+C
```

### Option 2: Use script to capture

```bash
# Install termshot (for high-quality terminal screenshots)
pip install termshot

# Run radio.py and capture
termshot radio.py --output screenshots/main-interface.png
```

### Recommended Screenshots

1. **Main interface with S-meter** - Tuned to active station, showing signal strength
2. **Waterfall display** - Active waterfall with signals visible
3. **SW station selection** - EiBi database with list of active stations
4. **MW station lookup** - Database lookup showing nearby stations
5. **Band scan results** - Completed scan with bar graphs
6. **Quick capture** - Transcription output example
7. **Help screen** - Key bindings reference

Save screenshots to `screenshots/` directory and update README.md with actual images:

```markdown
![Main Interface](screenshots/main-interface.png)
![Waterfall Display](screenshots/waterfall.png)
![Station Selection](screenshots/station-selection.png)
```

## Repository Structure

```
ak6mj-web888-tui-radio/
├── README.md              # Main documentation
├── LICENSE                # MIT License
├── .gitignore            # Git ignore rules
├── radio.py              # Main application
├── eibi.py               # SW station database
├── mw_stations.py        # MW station database
├── web888.py             # Legacy CLI interface
├── RADIO_DESIGN.md       # Architecture documentation
├── GITHUB_SETUP.md       # This file
├── kiwiclient/           # KiwiSDR client library
├── recordings/           # Created at runtime
│   ├── .gitkeep
│   ├── mw_stations.json  # Sample MW database
│   └── eibi_stations.csv # Downloaded on first run
└── screenshots/          # Terminal screenshots (add after setup)
```

## Future Enhancements

Once the basic repository is set up:

1. **GitHub Actions**: CI/CD for testing and releases
2. **Wiki**: Detailed usage guides and tutorials
3. **Discussions**: Community Q&A
4. **Issues**: Bug tracking and feature requests
5. **Releases**: Tagged versions with changelogs

## Updating Repository

After making changes:

```bash
git add .
git commit -m "Description of changes"
git push origin main
```

For new features, use feature branches:

```bash
git checkout -b feature/new-decoder
# Make changes
git commit -m "Add CW decoder support"
git push origin feature/new-decoder
# Create pull request on GitHub
```

## Notes

- The `kiwiclient/` directory is included in the repository (not as a submodule)
- `mlx_models` symlink is ignored - users must download Whisper models themselves
- Recording files (*.wav, *.txt) are excluded via .gitignore
- EiBi database downloads automatically on first run
