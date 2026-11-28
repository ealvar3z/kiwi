# KiwiSDR CLI radio

`kiwi` is a Linux command-line radio for KiwiSDR receivers. It supports AM,
USB, and LSB, with `fzf` pickers for receivers and stations and a foreground
command for scripts. Use `nearby` at the prompt or `n` in the fullscreen
radio to find public receivers near your approximate IP location. Use
`broadcast` or `b` to search shortwave schedules by station name. The controller
uses the Python standard library and pipes WAV audio from the bundled KiwiSDR
recorder into ALSA’s `aplay`.

See [HOW_TO_USE.md](HOW_TO_USE.md) for installation, playback examples, and
instructions for editing the receiver and station lists.

```sh
uv run ./kiwi
uv run ./kiwi ui
uv run ./kiwi listen --receiver HOST[:PORT] --freq 5000 --mode am
uv run ./kiwi receivers
uv run ./kiwi stations
```

Run the local controller tests with `uv run python -m unittest -v test_kiwi`.
