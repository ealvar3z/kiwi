# Test the KiwiSDR radio

Open a terminal in the checkout:

```sh
cd /home/eax/src/kiwi-tui
```

On Ubuntu, install the system audio player and picker. Then let uv create the
project environment and install NumPy from the lockfile.

```sh
sudo apt install alsa-utils fzf
uv sync --locked
```

## Try direct playback

These examples use the K4JK public receiver that was used for the live smoke
test. You can substitute your own KiwiSDR host and port.

```sh
KIWI_ALSA_DEVICE=null uv run ./kiwi listen --receiver k4jk-1.proxy.kiwisdr.com:8073 --freq 5000
```

This sends audio to ALSA’s silent test device. Let it run for a few seconds,
then press Ctrl+C. If it exits early, check the error printed in the terminal.
Repeat with your default audio device:

```sh
uv run ./kiwi listen --receiver k4jk-1.proxy.kiwisdr.com:8073 --freq 5000
```

Port 8073 and AM are the defaults. Try `--freq 10000` for another WWV/WWVH
frequency, or use `--mode usb` or `--mode lsb` for a sideband signal. Reception
depends on the receiver and propagation. The `listen` command runs without
`fzf`.

## Try the interactive prompt

Copy the presets into your config directory. Existing lists are preserved.

```sh
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/kiwi"
mkdir -p "$config_dir"
cp -n presets/receivers.tsv presets/stations.tsv "$config_dir/"
```

The bundled receiver list starts with localhost. To add the public test
receiver, run this once:

```sh
printf 'K4JK\tk4jk-1.proxy.kiwisdr.com\t8073\n' >> "$config_dir/receivers.tsv"
uv run ./kiwi
```

At the prompt, run these commands in order:

1. Enter `receiver`, highlight **K4JK**, and press Enter.
2. Enter `tune 5000 am` and give the stream a moment to start.
3. Enter `station` and press Escape. Playback should continue.
4. Enter `station` again and select **WWV / WWVH 10 MHz**. Expect a brief
   interruption as the receiver retunes. The prompt should show `10000 kHz AM`.
5. Enter `stop` to stop the audio, then `quit` to exit.

For a silent interactive test, start the prompt with `KIWI_ALSA_DEVICE=null uv run ./kiwi`.
A `tune` command without a mode keeps the current mode.

## Tune with Vim-style keys

Start the fullscreen radio with `uv run ./kiwi ui`. Press `r` to choose a
receiver, then `t` to enter a frequency such as `9955 am` or `s` to pick a
station. You can also start tuned:

```sh
uv run ./kiwi ui --receiver k4jk-1.proxy.kiwisdr.com:8073 --freq 9955 --mode am
```

- `h` lowers the frequency by 1 kHz and `l` raises it by 1 kHz.
- `j` lowers the frequency by 5 kHz and `k` raises it by 5 kHz.
- `x` stops playback and `q` quits.

The tuning keys keep the current mode. Each retune briefly restarts playback.
Run `uv run ./kiwi` to use the original command prompt.

## Find nearby public receivers

Enter `nearby` at the interactive prompt or press `n` in the fullscreen radio.
The picker lists up to 25 public KiwiSDRs from the AetherSDR directory, closest
first, with distances in kilometers. Press Enter to switch receivers and keep
your current frequency and mode. Press Escape to close the picker and keep
listening. The radio checks the chosen receiver's live status before switching.
Your saved receiver list stays as it was.

Each search exposes your public IP to IPinfo to estimate your location.
Distances may reflect the location of your VPN or ISP exit point.
[IPinfo legacy API reference](https://support.ipinfo.io/hc/en-us/articles/34121895556242-Legacy-Free-API-vs-IPinfo-Lite)

## Find shortwave broadcasts

Enter `broadcast` at the prompt or press `b` in the fullscreen radio. Type a
station name or call sign such as `WRMI` in the picker. Rows show frequency,
scheduled UTC hours and days, and EiBi's country, language, and target-area
codes. Press Enter to tune the current receiver in AM, or Escape to keep
listening. If you have yet to choose a receiver, the radio sets the frequency
for when you select one.

The picker downloads the current seasonal [EiBi schedule](https://www.eibispace.de/)
from the [SkyWave HTTPS mirror](https://github.com/cdburgess75/SkyWave/tree/data).
Schedules include broadcasts at other times, and reception depends on
propagation and where the KiwiSDR is located. Your saved station presets are
still available with `station` or `s`.

## Read the S-meter

While the fullscreen radio is playing, the S-meter shows the selected KiwiSDR’s
received power in dBm. A less negative number means more power in the tuned
passband, which can include noise and interference. The bar spans −120 to
−40 dBm. A dash means a fresh reading is unavailable. The bundled recorder
provides readings through the same connection as the audio.

## Read the world map

The fullscreen radio shows the map at 60 columns by 17 rows or larger.
`r` marks public receivers and `t` marks transmitters that EiBi schedules to
be on air at the displayed UTC time. `+` marks both in one cell. `R` and `T`
highlight the selected receiver and broadcast transmitter, with `*` if they
share a cell. Selecting a broadcast highlights its transmitter even outside
its scheduled hours. Press `m` to refresh both layers during playback.

Map downloads run in the background and use the AetherSDR directory and the
EiBi schedule. The map does not request your IP location. Missing or ambiguous
sites and irregular schedules may be absent. The schedule describes planned
transmissions. The land mask is from [Natural Earth](https://www.naturalearthdata.com/downloads/110m-physical-vectors/110m-land/)
and transmitter coordinates are from [EiBi](http://www.eibispace.de/dx/README.TXT).

## Edit your lists and check failures

In `$config_dir/receivers.tsv`, each row contains a name, host, and port. In
`$config_dir/stations.tsv`, each row contains a name, frequency in kHz, and mode.
Separate the fields with tabs. Blank lines and lines beginning with `#` are ignored.

```sh
uv run ./kiwi receivers
uv run ./kiwi stations
uv run python -m unittest -v test_kiwi
```

The automated tests use local stubs and run without a public receiver. If a
live command reports `ext_api=0`, the receiver has disabled external clients.
Choose an API-enabled receiver and try again. If `/status` is unavailable, nearby selection keeps the current receiver and
playback. Direct playback and saved receiver selection report the issue and
attempt playback once. If the null device works
and the default device fails, run `aplay -L` to list ALSA devices and set
`KIWI_ALSA_DEVICE` to the name of the output you want. To use a different
recorder, set `KIWI_RECORDER=/path/to/kiwirecorder.py`.
