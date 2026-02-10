#!/usr/bin/env python3
"""
web888.py - Python interface to Web888 SDR (KiwiSDR-compatible)

Usage examples:
    # Record 30 seconds of AM at 810 kHz to a WAV file
    python web888.py record -f 810 -m am -d 30 -o recording.wav

    # Record and transcribe speech
    python web888.py record -f 810 -m am -d 30 -o recording.wav --transcribe

    # Record, transcribe, and save transcript to file
    python web888.py record -f 810 -m am -d 30 -o recording.wav --transcribe --transcript-file transcript.txt

    # Transcribe an existing WAV file
    python web888.py transcribe recording.wav

    # Pipe to stdout
    python web888.py record -f 810 -m am -d 10 -o - | sox - -n stats

    # Interactive mode (change freq/mode, record, transcribe)
    python web888.py interactive

    # Quick test: verify connection to SDR
    python web888.py test
"""

import sys
import os
import argparse
import time
import wave
import struct
import array
import signal
import numpy as np

# Add kiwiclient to path
KIWI_CLIENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'kiwiclient')
sys.path.insert(0, KIWI_CLIENT_DIR)

from kiwi import KiwiSDRStream, KiwiWorker

# Default Web888 connection settings
DEFAULT_HOST = '192.168.1.169'
DEFAULT_PORT = 8073


class OptionsBag:
    """Mimics optparse options object expected by kiwiclient."""
    def __init__(self, **kwargs):
        # Connection
        self.server_host = kwargs.get('host', DEFAULT_HOST)
        self.server_port = kwargs.get('port', DEFAULT_PORT)
        self.password = kwargs.get('password', '')
        self.tlimit_password = ''
        self.ws_timestamp = int(time.time()) & 0xffffffff
        self.socket_timeout = 10

        # Audio
        self.frequency = kwargs.get('freq', 810.0)
        self.modulation = kwargs.get('mode', 'am')
        self.lp_cut = kwargs.get('lp_cut', None)
        self.hp_cut = kwargs.get('hp_cut', None)
        self.freq_offset = 0
        self.freq_pbc = False
        self.compression = not kwargs.get('no_compression', True)
        self.resample = kwargs.get('resample', 0)

        # AGC
        self.agc_gain = kwargs.get('agc_gain', None)
        self.agc_yaml_file = None
        self.agc_yaml = None

        # Squelch
        self.sq_thresh = None
        self.squelch_tail = 1

        # Noise blanker
        self.nb = False
        self.nb_test = False
        self.nb_gate = 100
        self.nb_thresh = 50

        # De-emphasis
        self.de_emp = False

        # Output
        self.dir = kwargs.get('dir', None)
        self.filename = kwargs.get('filename', '')
        self.station = kwargs.get('station', None)
        self.tlimit = kwargs.get('duration', None)
        self.dt = 0
        self.is_kiwi_wav = False
        self.is_kiwi_tdoa = False
        self.test_mode = False

        # Display
        self.S_meter = kwargs.get('s_meter', -1)
        self.sdt = 0
        self.quiet = kwargs.get('quiet', False)
        self.not_quiet = False
        self.tstamp = False
        self.stats = False
        self.log_level = kwargs.get('log_level', 'warn')
        self.ADC_OV = False
        self.sound = False

        # Retry / timeout
        self.connect_retries = 0
        self.connect_timeout = 15
        self.busy_retries = 0
        self.busy_timeout = 15

        # Misc
        self.user = kwargs.get('user', 'web888.py')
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

        # Waterfall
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

        # Scan
        self.scan_yaml = None
        self.scan_yaml_file = None

        # Camp
        self.camp_chan = -1
        self.camp_allow_1ch = False

        # DX
        self.dx = False
        self.dx_list = None


class Recorder(KiwiSDRStream):
    """Records audio from the Web888/KiwiSDR to a WAV file or stdout."""

    def __init__(self, options, wav_fp=None, on_samples=None):
        super().__init__()
        self._options = options
        self._type = 'SND'
        self._freq = options.frequency
        self._freq_offset = options.freq_offset
        self._start_ts = None
        self._start_time = None
        self._options.writer_init = False
        self._squelch = None
        self._resampler = None
        self._kiwi_samplerate = False
        self._camp_chan = options.camp_chan

        self._wav_fp = wav_fp
        self._on_samples = on_samples
        self._total_samples = 0
        self._output_sample_rate = 12000

    def _setup_rx_params(self):
        self.set_name(self._options.user)
        mod = self._options.modulation
        lp_cut = self._options.lp_cut
        hp_cut = self._options.hp_cut
        if mod in ('am', 'amn', 'amw'):
            lp_cut = -hp_cut if hp_cut is not None else lp_cut
        self.set_mod(mod, lp_cut, hp_cut, self._freq)

        if self._options.agc_gain is not None:
            self.set_agc(on=False, gain=self._options.agc_gain)
        else:
            self.set_agc(on=True)

        if self._options.compression is False:
            self._set_snd_comp(False)

        self._output_sample_rate = self._sample_rate

    def _process_audio_samples(self, seq, samples, rssi, fmt):
        if self._start_time is None:
            self._start_time = time.time()

        if self._on_samples:
            self._on_samples(samples, rssi)
            return

        if self._wav_fp:
            self._wav_fp.write(samples.tobytes())
            self._total_samples += len(samples)

    def _process_iq_samples(self, seq, samples, rssi, gps, fmt):
        s = np.zeros(2 * len(samples), dtype=np.int16)
        s[0::2] = np.real(samples).astype(np.int16)
        s[1::2] = np.imag(samples).astype(np.int16)
        if self._on_samples:
            self._on_samples(s, rssi)
            return
        if self._wav_fp:
            self._wav_fp.write(s.tobytes())
            self._total_samples += len(s)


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


def record(host, port, freq, mode, duration, output, no_compression=True,
           lp_cut=None, hp_cut=None, agc_gain=None, quiet=False):
    """
    Record audio from the Web888 to a WAV file.

    Args:
        host: SDR hostname/IP
        port: SDR port
        freq: Frequency in kHz
        mode: Modulation mode (am, usb, lsb, etc.)
        duration: Recording duration in seconds (None = until Ctrl-C)
        output: Output filename, or '-' for stdout
        no_compression: If True, request uncompressed audio
        lp_cut: Low-pass filter cutoff in Hz
        hp_cut: High-pass filter cutoff in Hz
        agc_gain: Fixed AGC gain (None = AGC on)
        quiet: Suppress progress output
    """
    import threading

    options = OptionsBag(
        host=host, port=port, freq=freq, mode=mode,
        duration=duration, no_compression=no_compression,
        lp_cut=lp_cut, hp_cut=hp_cut, agc_gain=agc_gain,
        quiet=quiet,
    )

    to_stdout = (output == '-')
    num_channels = 2 if mode in ('iq', 'drm', 'sas', 'qam') else 1

    if to_stdout:
        fp = os.fdopen(sys.stdout.fileno(), 'wb', closefd=False)
        write_wav_header(fp, 12000, num_channels)
    else:
        fp = open(output, 'wb')
        write_wav_header(fp, 12000, num_channels)

    recorder = Recorder(options, wav_fp=fp)
    run_event = threading.Event()
    run_event.set()
    camp_wait_event = threading.Event()
    camp_wait_event.set()

    worker = KiwiWorker(args=(recorder, options, True, False, run_event, camp_wait_event))

    stopped = [False]

    def on_signal(sig, frame):
        stopped[0] = True
        run_event.clear()

    old_handler = signal.signal(signal.SIGINT, on_signal)

    try:
        worker.start()
        while run_event.is_set():
            time.sleep(0.1)
    except KeyboardInterrupt:
        run_event.clear()
    finally:
        signal.signal(signal.SIGINT, old_handler)
        worker._event.set()
        worker.join(timeout=5)

    # Fix WAV header with actual file size
    if not to_stdout:
        sample_rate = recorder._output_sample_rate or 12000
        with open(output, 'r+b') as f:
            fix_wav_header(f, int(sample_rate), num_channels)
        total = recorder._total_samples
        dur = total / sample_rate if sample_rate else 0
        if not quiet:
            print(f"\nSaved {dur:.1f}s ({total} samples) at {int(sample_rate)} Hz to {output}")
    else:
        fp.flush()

    recorder._output_file = output if not to_stdout else None
    return recorder


def transcribe(wav_path, model='distil-medium.en', language=None):
    """
    Transcribe a WAV file using Whisper (lightning-whisper-mlx on Apple Silicon).

    Model files are shared with aioc-bot via symlink to avoid duplication.

    Args:
        wav_path: Path to WAV file
        model: Whisper model name (default: distil-medium.en)
        language: Language code or None for auto-detect

    Returns:
        Transcription text string
    """
    from lightning_whisper_mlx import LightningWhisperMLX

    # Ensure we run from the script directory so ./mlx_models/ symlink resolves
    orig_dir = os.getcwd()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(script_dir)

    try:
        whisper = LightningWhisperMLX(model=model, batch_size=12, quant=None)
        wav_path_abs = os.path.join(orig_dir, wav_path) if not os.path.isabs(wav_path) else wav_path
        result = whisper.transcribe(wav_path_abs, language=language)
        text = result.get('text', '').strip()
    finally:
        os.chdir(orig_dir)

    return text


def test_connection(host, port):
    """Quick connection test - tunes to 10 MHz WWV and grabs a few seconds."""
    print(f"Testing connection to {host}:{port}...")
    print("Tuning to 10000 kHz (WWV) in AM mode for 3 seconds...")
    try:
        rec = record(host, port, freq=10000, mode='am', duration=3,
                     output='/dev/null', quiet=True)
        sr = rec._output_sample_rate or 12000
        print(f"  Connected successfully!")
        print(f"  Sample rate: {int(sr)} Hz")
        print(f"  Samples received: {rec._total_samples}")
    except Exception as e:
        print(f"  Connection failed: {e}")
        sys.exit(1)


def interactive(host, port):
    """Interactive mode - change frequency, record clips on demand."""
    print(f"Web888 Interactive Mode - connected to {host}:{port}")
    print("Commands:")
    print("  freq <kHz>            - set frequency (e.g., freq 810)")
    print("  mode <mode>           - set mode (am, amn, usb, lsb, cw, nbfm, iq)")
    print("  rec <seconds> <file>  - record to file (e.g., rec 10 test.wav)")
    print("  rec <seconds> -       - record to stdout")
    print("  transcribe <file>     - transcribe a WAV file with Whisper")
    print("  rect <seconds> <file> - record then transcribe")
    print("  quit                  - exit")
    print()

    freq = 810.0
    mode = 'am'

    while True:
        try:
            line = input(f"[{freq:.0f} kHz {mode}] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not line:
            continue

        parts = line.split()
        cmd = parts[0].lower()

        if cmd == 'quit' or cmd == 'exit' or cmd == 'q':
            break
        elif cmd == 'freq' and len(parts) >= 2:
            try:
                freq = float(parts[1])
                print(f"Frequency set to {freq} kHz")
            except ValueError:
                print("Invalid frequency")
        elif cmd == 'mode' and len(parts) >= 2:
            valid = ['am', 'amn', 'amw', 'sam', 'sal', 'sau', 'sas', 'qam',
                     'drm', 'lsb', 'lsn', 'usb', 'usn', 'cw', 'cwn',
                     'nbfm', 'nnfm', 'iq']
            m = parts[1].lower()
            if m in valid:
                mode = m
                print(f"Mode set to {mode}")
            else:
                print(f"Invalid mode. Choose from: {', '.join(valid)}")
        elif cmd == 'rec' and len(parts) >= 3:
            try:
                dur = float(parts[1])
                outfile = parts[2]
                print(f"Recording {dur}s of {mode} at {freq} kHz...")
                record(host, port, freq, mode, dur, outfile)
            except ValueError:
                print("Invalid duration")
            except Exception as e:
                print(f"Recording error: {e}")
        elif cmd == 'rect' and len(parts) >= 3:
            try:
                dur = float(parts[1])
                outfile = parts[2]
                print(f"Recording {dur}s of {mode} at {freq} kHz...")
                record(host, port, freq, mode, dur, outfile)
                print("Transcribing...")
                text = transcribe(outfile)
                print(f"\n--- Transcript ---\n{text}\n------------------")
            except ValueError:
                print("Invalid duration")
            except Exception as e:
                print(f"Error: {e}")
        elif cmd == 'transcribe' and len(parts) >= 2:
            try:
                text = transcribe(parts[1])
                print(f"\n--- Transcript ---\n{text}\n------------------")
            except Exception as e:
                print(f"Transcription error: {e}")
        elif cmd == 'help' or cmd == '?':
            print("Commands: freq <kHz>, mode <mode>, rec <sec> <file>,")
            print("          transcribe <file>, rect <sec> <file>, quit")
        else:
            print("Unknown command. Type 'help' for usage.")


def main():
    parser = argparse.ArgumentParser(
        description='Web888 SDR Python Interface',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )
    parser.add_argument('--host', default=DEFAULT_HOST,
                        help=f'SDR hostname/IP (default: {DEFAULT_HOST})')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT,
                        help=f'SDR port (default: {DEFAULT_PORT})')

    sub = parser.add_subparsers(dest='command')

    # record subcommand
    p_rec = sub.add_parser('record', help='Record audio to WAV file')
    p_rec.add_argument('-f', '--freq', type=float, required=True,
                       help='Frequency in kHz')
    p_rec.add_argument('-m', '--mode', default='am',
                       help='Modulation mode (default: am)')
    p_rec.add_argument('-d', '--duration', type=float, default=None,
                       help='Duration in seconds (default: until Ctrl-C)')
    p_rec.add_argument('-o', '--output', default='recording.wav',
                       help='Output WAV file, or "-" for stdout')
    p_rec.add_argument('--compressed', action='store_true',
                       help='Use ADPCM compression (default: uncompressed)')
    p_rec.add_argument('-g', '--gain', type=float, default=None,
                       help='Fixed AGC gain in dB (default: AGC on)')
    p_rec.add_argument('-q', '--quiet', action='store_true',
                       help='Suppress progress output')
    p_rec.add_argument('--transcribe', action='store_true',
                       help='Transcribe the recording using Whisper after saving')
    p_rec.add_argument('--transcript-file', default=None,
                       help='Save transcript to this file (implies --transcribe)')
    p_rec.add_argument('--whisper-model', default='distil-medium.en',
                       help='Whisper model (default: distil-medium.en)')

    # transcribe subcommand
    p_tr = sub.add_parser('transcribe', help='Transcribe an existing WAV file')
    p_tr.add_argument('wav_file', help='Path to WAV file')
    p_tr.add_argument('--model', default='distil-medium.en',
                      help='Whisper model (default: distil-medium.en)')
    p_tr.add_argument('-o', '--output', default=None,
                      help='Save transcript to file')
    p_tr.add_argument('--language', default=None,
                      help='Language code (default: auto-detect)')

    # test subcommand
    sub.add_parser('test', help='Test connection to SDR')

    # interactive subcommand
    sub.add_parser('interactive', help='Interactive frequency/record control')

    args = parser.parse_args()

    if args.command == 'record':
        rec = record(
            host=args.host, port=args.port,
            freq=args.freq, mode=args.mode,
            duration=args.duration, output=args.output,
            no_compression=not args.compressed,
            agc_gain=args.gain, quiet=args.quiet,
        )
        do_transcribe = args.transcribe or args.transcript_file
        if do_transcribe and rec._output_file:
            print("Transcribing...")
            text = transcribe(rec._output_file, model=args.whisper_model)
            print(f"\n--- Transcript ---\n{text}\n------------------")
            if args.transcript_file:
                with open(args.transcript_file, 'w') as f:
                    f.write(text + '\n')
                print(f"Transcript saved to {args.transcript_file}")
    elif args.command == 'transcribe':
        print("Transcribing...")
        text = transcribe(args.wav_file, model=args.model, language=args.language)
        print(f"\n--- Transcript ---\n{text}\n------------------")
        if args.output:
            with open(args.output, 'w') as f:
                f.write(text + '\n')
            print(f"Transcript saved to {args.output}")
    elif args.command == 'test':
        test_connection(args.host, args.port)
    elif args.command == 'interactive':
        interactive(args.host, args.port)
    else:
        parser.print_help()


if __name__ == '__main__':
    main()
