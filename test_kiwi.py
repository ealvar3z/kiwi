"""End-to-end tests for the kiwi controller using local fixtures."""

import http.server
import io
import json
import os
import pty
import runpy
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from radio_map import (
    WorldMap,
    map_size,
    matches_day,
    project,
    render,
    scheduled_now,
    site_key,
)

KIWI = Path(__file__).with_name("kiwi")
STUB = (
    f"#!{sys.executable}\n"
    + """
import os
from pathlib import Path
import sys
import time

kind = Path(sys.argv[0]).name
with open(os.environ["EVENTS"], "a") as log:
    print(kind, os.getpid(), *sys.argv[1:], file=log)
if kind == "fzf":
    if Path(os.environ["CANCEL"]).exists():
        sys.exit(130)
    print(sys.stdin.readline(), end="")
elif os.environ.get("FAIL") == kind:
    sys.exit(7)
elif kind == "recorder.py" and os.environ.get("EOF"):
    time.sleep(0.15)
elif kind == "aplay" and os.environ.get("EOF"):
    sys.stdin.buffer.read()
else:
    time.sleep(30)
"""
)


class Status(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(self.server.status_code)
        self.end_headers()
        self.wfile.write(self.server.status_body)

    def log_message(self, *_):
        pass


class EndpointTest(unittest.TestCase):
    parse = staticmethod(runpy.run_path(str(KIWI))["endpoint"])

    def test_accepts_hosts_and_ipv6(self):
        for value, host, port in (
            ("localhost", "localhost", 8073),
            ("Radio.Example:08074", "radio.example", 8074),
            ("127.0.0.1:1024", "127.0.0.1", 1024),
            ("[::1]", "::1", 8073),
            ("[fe80::1%Eth0]:65535", "fe80::1%Eth0", 65535),
        ):
            with self.subTest(value=value):
                selected = self.parse(value)
                self.assertEqual((selected.host, selected.port), (host, port))

    def test_rejects_invalid_authorities(self):
        for value in (
            "",
            "host:",
            "host:0",
            "host:65536",
            "host:+80",
            "host:８０",
            "http://host",
            "host/path",
            "host?",
            "host#",
            "user@host",
            "ho\tst",
            "::1",
            "[::1",
            "[::1]suffix:80",
            "prefix[::1]",
            "[127.0.0.1]",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.parse(value)


def directory_entry(name="Nearby", url="http://near.example:8073", gps=None, **fields):
    return dict(
        name=name,
        url=url,
        gps=[0, 0] if gps is None else gps,
        **{"ext_api": 2, "offline": False, **fields},
    )


def fixture_open(entries, location=None, schema=1):
    payloads = {
        "https://ipinfo.io/json": {"loc": "0,179"} if location is None else location,
        "https://cdn.aethersdr.com/kiwi.json": {"schema": schema, "receivers": entries},
    }
    return lambda request, timeout: io.BytesIO(
        json.dumps(payloads[request.full_url]).encode()
    )


class NearbyTest(unittest.TestCase):
    def setUp(self):
        # run_path returns a copy of the namespace used by the functions.
        self.kiwi = runpy.run_path(str(KIWI))["pick"].__globals__

    def test_ranks_across_antimeridian_and_filters_invalid_entries(self):
        entries = [
            directory_entry("Far", gps=[0, 170]),
            directory_entry("Near\t\x1b\nreceiver", "http://[::1]/", [0, -180]),
            directory_entry("Nearest", "http://closest.example", [0, 179]),
            directory_entry("Offline", offline=True),
            directory_entry("Disabled", ext_api=0),
            directory_entry("Invalid API", ext_api=True),
        ]
        entries.extend(
            directory_entry(gps=gps)
            for gps in (
                [91, 0],
                [0, -181],
                [float("nan"), 0],
                [False, 0],
                ["0", 0],
                [0],
            )
        )
        entries.extend(
            directory_entry(url=url)
            for url in (
                "https://example.org",
                "http://",
                "http://user@example.org",
                "http://example.org:65536",
                "http://example.org/path",
                "http://example.org?",
                "http://exa\tmple.org",
                "http://[::1]suffix",
            )
        )
        with patch.dict(self.kiwi, urlopen=fixture_open(entries)):
            choices = list(self.kiwi["nearby_rows"]())
        self.assertEqual(
            [label for label, _ in choices],
            [
                "0 km\tNearest\tclosest.example:80",
                "111 km\tNear   receiver\t[::1]:80",
                "1001 km\tFar\tnear.example:8073",
            ],
        )

    def test_picker_limits_choices_and_keeps_distance_order(self):
        entries = [directory_entry(str(i), gps=[i, 179]) for i in reversed(range(30))]
        picker = MagicMock(return_value=subprocess.CompletedProcess([], 130, ""))
        with (
            patch.dict(self.kiwi, urlopen=fixture_open(entries)),
            patch("subprocess.run", picker),
        ):
            self.assertIsNone(self.kiwi["pick"]("nearby"))
        self.assertEqual(picker.call_args.args[0], ["fzf", "--no-multi", "--no-sort"])
        labels = picker.call_args.kwargs["input"].splitlines()
        self.assertEqual(
            [label.split("\t")[1] for label in labels], list(map(str, range(25)))
        )

    def test_missing_location_unsupported_schema_and_empty_results(self):
        for fixture, error in (
            (fixture_open([], location={"loc": "0,181"}), "valid coordinates"),
            (fixture_open([], location={"loc": "0,1,2"}), "valid coordinates"),
            (fixture_open([], location={}), "valid coordinates"),
            (fixture_open([], schema=2), "unsupported KiwiSDR directory schema"),
            (fixture_open([]), "no eligible public KiwiSDR receivers"),
        ):
            with self.subTest(error=error), patch.dict(self.kiwi, urlopen=fixture):
                with self.assertRaisesRegex(ValueError, error):
                    self.kiwi["pick"]("nearby")

    def test_network_failure_and_response_limits(self):
        for url, size, service in (
            (self.kiwi["IPINFO_URL"], 64 * 1024, "IPinfo"),
            (self.kiwi["DIRECTORY_URL"], 4 * 1024 * 1024, "KiwiSDR directory"),
        ):
            for result, error in (
                (TimeoutError("timed out"), "timed out"),
                (io.BytesIO(b" " * (size + 1)), "response too large"),
                (io.BytesIO(b"{"), "lookup failed"),
            ):

                def open_url(request, timeout):
                    self.assertEqual(timeout, 5)
                    self.assertEqual(request.get_header("User-agent"), "kiwi-tui")
                    if request.full_url != url:
                        return fixture_open([])(request, timeout)
                    if isinstance(result, Exception):
                        raise result
                    return result

                with (
                    self.subTest(service=service, error=error),
                    patch.dict(self.kiwi, urlopen=open_url),
                ):
                    with self.assertRaisesRegex(ValueError, f"{service}.*{error}"):
                        self.kiwi["pick"]("nearby")


class BroadcastTest(unittest.TestCase):
    schedule = (
        "kHz:75;Time(UTC):93;Days:59;ITU:49;Station:201;Lng:49;Target:62;Remarks:135;P:35;Start:60;Stop:60;\r\n"
        "9955;2300-2400;;USA;WRMI Radio Miami Int.;E;Car;o;1;;\r\n"
        "6000.5;1800-1830;Mo-Fr;F;Radio Test\x1b café;F;Eu;;1;;\r\n"
        "1000;0000-2400;;USA;Outside shortwave;E;NAm;;1;;\r\n"
        "7000;0000-2400;;USA;Utility;E;NAm;;91;;\r\n"
        "7050;0000-2400;;USA;Inactive;E;NAm;;8;;\r\n"
        "7100;0060-0000;;USA;Bad time;E;NAm;;1;;\r\n"
        "nan;0000-0000;;USA;Bad frequency;E;NAm;;1;;\r\n"
    ).encode("latin-1")

    def setUp(self):
        self.kiwi = runpy.run_path(str(KIWI))["pick"].__globals__

    def test_eibi_season_rollover(self):
        for day, season in (
            (date(2026, 1, 1), "b25"),
            (date(2026, 3, 28), "b25"),
            (date(2026, 3, 29), "a26"),
            (date(2026, 10, 24), "a26"),
            (date(2026, 10, 25), "b26"),
        ):
            with self.subTest(day=day):
                self.assertEqual(self.kiwi["eibi_season"](day), season)

    def test_picker_parses_eibi_and_returns_tuning(self):
        open_url = MagicMock(return_value=io.BytesIO(self.schedule))
        picker = MagicMock(
            side_effect=lambda command, **kwargs: subprocess.CompletedProcess(
                command, 0, kwargs["input"].splitlines()[0] + "\n"
            )
        )
        with (
            patch.dict(self.kiwi, urlopen=open_url, eibi_season=lambda _: "b26"),
            patch("subprocess.run", picker),
        ):
            self.assertEqual(self.kiwi["pick"]("broadcast").tuning, (9955.0, "am"))
        (request,) = open_url.call_args.args
        self.assertTrue(request.full_url.endswith("/sked-b26.csv"))
        self.assertEqual(open_url.call_args.kwargs["timeout"], 5)
        self.assertEqual(
            picker.call_args.kwargs["input"].splitlines(),
            [
                "WRMI Radio Miami Int.\t9955 kHz\t23:00–24:00 UTC daily\tUSA E Car USA-o",
                "Radio Test  café\t6000.5 kHz\t18:00–18:30 UTC Mo-Fr\tF F Eu F",
            ],
        )

    def test_broadcast_entry_points_keep_receiver_and_tune_only_on_selection(self):
        for fullscreen in (False, True):
            with self.subTest(fullscreen=fullscreen):
                radio = MagicMock()
                radio.playback = None
                receiver = self.kiwi["endpoint"]("example.org")
                radio.selected, radio.dial = receiver, "5000 kHz USB"
                picker = MagicMock(
                    side_effect=[
                        ValueError("schedule unavailable"),
                        None,
                        self.kiwi["Broadcast"](
                            "WRMI",
                            (9955, "am"),
                            "USA-o",
                            (1380, 1440),
                            "",
                            False,
                            ("", ""),
                        ),
                    ]
                )
                messages = deque()
                with patch.dict(self.kiwi, pick=picker, RadioSession=lambda: radio):
                    if fullscreen:
                        screen = MagicMock()
                        screen.getmaxyx.return_value = (24, 80)
                        screen.getch.side_effect = list(map(ord, "bbbq"))
                        with (
                            patch("curses.def_prog_mode"),
                            patch("curses.endwin"),
                            patch("curses.reset_prog_mode"),
                        ):
                            self.kiwi["radio_screen"](
                                screen, radio, receiver, (5000, "usb"), messages
                            )
                        self.assertIn("schedule unavailable", messages)
                        self.assertEqual(
                            radio.tune.call_args_list,
                            [call(receiver, 5000, "usb"), call(receiver, 9955, "am")],
                        )
                    else:
                        with (
                            patch(
                                "builtins.input",
                                side_effect=["broadcast"] * 3 + ["quit"],
                            ),
                            patch("sys.stderr", new_callable=io.StringIO) as stderr,
                            patch("sys.stdout", new_callable=io.StringIO),
                        ):
                            self.kiwi["interactive"]()
                        self.assertIn("schedule unavailable", stderr.getvalue())
                        radio.tune.assert_called_once_with(receiver, 9955, "am")
                self.assertEqual(picker.call_args_list, [call("broadcast")] * 3)


class SignalMeterTest(unittest.TestCase):
    def test_bar_bounds_and_compact_layout(self):
        meter = runpy.run_path(str(KIWI))["meter_status"]
        self.assertEqual(meter("Playing", None, 80), "Playing  S-meter —")
        self.assertTrue(meter("Playing", -130, 80).endswith("[............]"))
        self.assertTrue(meter("Playing", -30, 80).endswith("[############]"))
        self.assertEqual(meter("Playing", -80, 32), "Playing  S-meter -80.0 dBm")
        self.assertTrue(meter("9955 kHz AM Playing", -80, 25).endswith("-80.0 dBm"))

    def test_telemetry_is_separate_from_audio_and_resets_with_new_playback(self):
        playback_type = runpy.run_path(str(KIWI))["Playback"]
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp) / "audio"
            # Use the bundled path argument to activate telemetry while executing a stub.
            recorder = [
                sys.executable,
                str(KIWI.parent / "kiwiclient/kiwirecorder.py"),
            ]
            actual_popen = subprocess.Popen
            send_signal = True

            def spawn(command, **kwargs):
                if command == recorder and not send_signal:
                    command = [sys.executable, "-c", "import time; time.sleep(10)"]
                elif command == recorder:
                    command = [
                        sys.executable,
                        "-c",
                        """
import os, time
fd = int(os.environ['KIWI_RSSI_FD'])
for _ in range(4096):
    try:
        os.write(fd, f'{time.monotonic()} -82.5'.encode())
    except BlockingIOError:
        break
os.write(1, b'RIFFaudio')
time.sleep(10)
""",
                    ]
                return actual_popen(command, **kwargs)

            player = [
                sys.executable,
                "-c",
                "import os,sys; open(sys.argv[1], 'wb').write(os.read(0, 64))",
                str(audio),
            ]
            # Keep the player alive after the read so the monitor leaves it running.
            player[2] += "; import time; time.sleep(10)"
            with patch("subprocess.Popen", side_effect=spawn):
                playback = playback_type(recorder, player, meter=True)
                try:
                    deadline = time.monotonic() + 2
                    while not audio.exists() or audio.read_bytes() != b"RIFFaudio":
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.01)
                    now = time.monotonic()
                    self.assertEqual(playback.signal_level(now), -82.5)
                    self.assertIsNone(playback.signal_level(now + 2))
                finally:
                    playback.stop()
                self.assertIsNone(playback.meter_socket)
                send_signal = False
                replacement = playback_type(recorder, player, meter=True)
                try:
                    self.assertIsNone(replacement.signal_level(time.monotonic()))
                finally:
                    replacement.stop()


class TerminalLayoutTest(unittest.TestCase):
    def test_screen_line_clips_wide_text_and_preserves_map_whitespace(self):
        kiwi = runpy.run_path(str(KIWI))
        screen = MagicMock()
        screen.getmaxyx.return_value = (24, 12)
        kiwi["screen_line"](screen, 0, "界界界界", column=4)
        kiwi["screen_line"](screen, 1, "  .  ", column=4)
        self.assertEqual(
            screen.addstr.call_args_list, [call(0, 4, "界界界"), call(1, 4, "  .  ")]
        )

    def test_header_controls_and_map_share_alignment_after_resize(self):
        kiwi = runpy.run_path(str(KIWI))
        screen = MagicMock()
        dimensions = (24, 80)

        def resize():
            nonlocal dimensions
            dimensions = (30, 132)
            return kiwi["curses"].KEY_RESIZE

        screen.getmaxyx.side_effect = lambda: dimensions
        keys = iter([resize, lambda: ord("q")])
        screen.getch.side_effect = lambda: next(keys)()
        radio = MagicMock(selected=None, playback=None, dial="untuned")
        world = MagicMock(data={}, sites={}, land=["...."], pending={}, errors={})
        kiwi["radio_screen"](screen, radio, None, (None, "am"), deque(), world)
        rows = [command.args for command in screen.addstr.call_args_list]
        self.assertEqual([column for row, column, _ in rows if row == 0], [7, 21])
        self.assertEqual([column for row, column, _ in rows if row == 4], [7, 21])
        self.assertEqual([column for row, column, _ in rows if row == 8], [7, 21])


class WorldMapTest(unittest.TestCase):
    def test_projection_sizes_and_collisions(self):
        self.assertIsNone(map_size(16, 80))
        self.assertIsNone(map_size(24, 59))
        self.assertEqual(map_size(17, 60), (36, 9))
        self.assertEqual(map_size(24, 80), (64, 16))
        self.assertEqual(project((90, -180), 8, 4), (0, 0))
        self.assertEqual(project((-90, 180), 8, 4), (3, 7))
        point = (0, 0)
        land = ["...."]
        self.assertEqual(
            render(land, 4, 1, [point], [point, (1, 1)], None, None), ["..+."]
        )
        self.assertEqual(render(land, 4, 1, [], [], point, point), ["..*."])

    def test_site_codes_and_unknowns(self):
        world = WorldMap(dict, list)
        self.assertEqual(world.sites[site_key("USA", "o")], (27.45833, -80.93333))
        self.assertEqual(world.sites[site_key("G", "/USA-o")], (27.45833, -80.93333))
        self.assertNotIn(site_key("USA", ""), world.sites)
        self.assertNotIn(site_key("G", "/bad-code"), world.sites)

    def test_utc_schedule_boundaries_and_year_rollover(self):
        broadcast_type = runpy.run_path(str(KIWI))["Broadcast"]
        overnight = broadcast_type(
            "Test", (9955, "am"), "USA-o", (1380, 60), "Th", True, ("3112", "0101")
        )
        for day, hour, minute, expected in (
            (31, 22, 59, False),
            (31, 23, 0, True),
            (1, 0, 59, True),
            (1, 1, 0, False),
        ):
            now = datetime(
                2026 if day == 31 else 2027,
                12 if day == 31 else 1,
                day,
                hour,
                minute,
                tzinfo=timezone.utc,
            )
            self.assertEqual(scheduled_now(overnight, now), expected)
        for rule in ("", "7", "SaSu", "Fr-Mo", "5.Su", "Last7", "29Nov"):
            self.assertTrue(matches_day(rule, date(2026, 11, 29)), rule)
        self.assertFalse(matches_day("irr", date(2026, 11, 29)))

    def test_layers_fail_independently_and_expired_schedule_is_omitted(self):
        def unavailable(_):
            raise ValueError("fixture failure")

        world = WorldMap(lambda: {("localhost", 8073): (0, 0)}, unavailable)
        world.refresh("b26", all_layers=True)
        deadline = time.monotonic() + 2
        while world.pending:
            self.assertLess(time.monotonic(), deadline)
            world.update("b26")
            time.sleep(0.01)
        self.assertIn("Receivers", world.data)
        self.assertEqual(list(world.status("b26")), ["Schedule: unavailable"])
        world.season = "a26"
        world.data["Schedule"] = [None]  # The old entries must not be inspected.
        self.assertEqual(world.on_air(datetime.now(timezone.utc), "b26"), set())


class KiwiTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / "kiwi"
        self.config.mkdir()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Status)
        self.server.status_code = 200
        self.server.status_body = b"ext_api=8\n"
        worker = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        port = self.server.server_port
        self.port = port
        self.address = f"127.0.0.1:{port}"
        (self.config / "receivers.tsv").write_text(
            f"# comment\n\nTest receiver\t127.0.0.1\t{port}\n"
        )
        (self.config / "stations.tsv").write_text("Test station\t5010.5\tUSB\n")
        for name in ("recorder.py", "aplay", "fzf"):
            path = self.root / name
            path.write_text(STUB)
            path.chmod(0o755)
        self.log = self.root / "events"
        self.cancel = self.root / "cancel"
        self.env = dict(
            os.environ,
            PATH=str(self.root),
            XDG_CONFIG_HOME=str(self.root),
            KIWI_RECORDER=str(self.root / "recorder.py"),
            KIWI_ALSA_DEVICE="null",
            EVENTS=str(self.log),
            CANCEL=str(self.cancel),
        )

    def start(self, *args, **env):
        # Use an absolute interpreter so the isolated PATH has only the stub tools.
        process = subprocess.Popen(
            [sys.executable, KIWI, *args],
            env=dict(self.env, **env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.close, process)
        return process

    @staticmethod
    def close(process):
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
        process.communicate(timeout=4)

    def listen(self, **env):
        return self.start("listen", "--receiver", self.address, "--freq", "5000", **env)

    def events(self, count):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            events = self.log.read_text().splitlines() if self.log.exists() else []
            if len(events) >= count:
                return [event.split() for event in events]
            time.sleep(0.01)
        self.fail(f"expected {count} events, got {events}")

    def assert_reaped(self, events):
        for kind, pid, *_ in events:
            if kind != "fzf":
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(pid), 0)

    def test_lists_and_invalid_tsv(self):
        process = self.start("stations")
        self.assertEqual(
            process.communicate(timeout=4)[0], "Test station\t5010.5\tUSB\n"
        )
        process = self.start("receivers")
        self.assertEqual(
            process.communicate(timeout=4)[0],
            f"Test receiver\t127.0.0.1\t{self.port}\n",
        )
        (self.config / "stations.tsv").write_text("Test\tnan\tam\n")
        process = self.start("stations")
        out, err = process.communicate(timeout=4)
        self.assertEqual(out, "")
        self.assertIn("stations.tsv:1: frequency must be positive and finite", err)
        self.assertEqual(process.returncode, 1)

    def test_direct_without_fzf_and_ctrl_c(self):
        (self.root / "fzf").unlink()
        process = self.listen()
        events = self.events(2)
        self.assertIn(
            "-m am", " ".join(next(line for line in events if line[0] == "recorder.py"))
        )
        self.assertIn(
            "-D null", " ".join(next(line for line in events if line[0] == "aplay"))
        )
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=4)
        self.assertEqual(process.returncode, 130)
        self.assert_reaped(events)

    def test_curses_tuning_keys_and_manual_entry(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    KIWI,
                    "ui",
                    "--receiver",
                    self.address,
                    "--freq",
                    "9950",
                ],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                env=dict(self.env, TERM="xterm", LINES="24", COLUMNS="80"),
            )
        finally:
            os.close(slave)
        self.addCleanup(self.close, process)
        initial = self.events(2)
        os.write(master, b"k")
        coarse = self.events(4)
        self.assert_reaped(initial)
        self.assertTrue(any("-f 9955.0 -m am" in " ".join(line) for line in coarse[2:]))
        os.write(master, b"h")
        fine = self.events(6)
        self.assert_reaped(coarse)
        self.assertTrue(any("-f 9954.0 -m am" in " ".join(line) for line in fine[4:]))
        os.write(master, b"t10000 usb\n")
        manual = self.events(8)
        self.assert_reaped(fine)
        self.assertTrue(
            any("-f 10000.0 -m usb" in " ".join(line) for line in manual[6:])
        )
        os.write(master, b"q")
        self.assertEqual(process.wait(timeout=4), 0)
        self.assert_reaped(manual)

    def test_cancel_and_invalid_tune_keep_playing_then_retune(self):
        process = self.start()
        process.stdin.write("receiver\ntune 5000\n")
        process.stdin.flush()
        initial = self.events(3)
        self.cancel.touch()
        process.stdin.write("station\ntune nan\nreceiver\n")
        process.stdin.flush()
        self.assertEqual(sum(line[0] == "recorder.py" for line in self.events(5)), 1)
        for kind, pid, *_ in initial:
            if kind != "fzf":
                os.kill(int(pid), 0)
        self.cancel.unlink()
        process.stdin.write("station\n")
        process.stdin.flush()
        events = self.events(8)
        self.assert_reaped(initial)
        self.assertTrue(any("-f 5010.5 -m usb" in " ".join(line) for line in events))
        stdout, stderr = process.communicate("quit\n", timeout=4)
        self.assertIn("Test receiver | 5010.5 kHz USB", stdout)
        self.assertIn("frequency must be positive", stderr)
        self.assert_reaped(events)

    def test_nearby_entry_points_keep_playback_on_failure_and_switch_selected(self):
        for fullscreen in (False, True):
            with self.subTest(fullscreen=fullscreen):
                self.exercise_nearby_entry_point(fullscreen)

    def exercise_nearby_entry_point(self, fullscreen):
        kiwi = runpy.run_path(str(KIWI))["pick"].__globals__
        messages = deque()
        radio = kiwi["RadioSession"](messages.append)
        original = kiwi["Receiver"]("Original", "localhost", self.port)
        chosen = kiwi["Receiver"]("Chosen", "127.0.0.1", self.port)
        entries = [
            directory_entry("Unchosen", "http://unselected.example", [0, 178]),
            directory_entry(chosen.name, f"http://{chosen.address}", [0, 179]),
        ]
        playback = MagicMock()
        playback.finished.is_set.return_value = False
        replacement = MagicMock()
        replacement.finished.is_set.return_value = False
        status = MagicMock(wraps=kiwi["check_status"])
        config = self.config / "receivers.tsv"
        saved = config.read_bytes()
        attempts = 0

        def pick_result(command, **kwargs):
            nonlocal attempts
            attempts += 1
            self.assertEqual(command, ["fzf", "--no-multi", "--no-sort"])
            self.assertIs(radio.playback, playback)
            self.assertEqual(radio.selected, original)
            playback.stop.assert_not_called()
            if attempts == 1:
                self.assertEqual(status.call_count, 1)
                return subprocess.CompletedProcess(command, 130, "")
            self.assertEqual(status.call_count, attempts - 1)
            self.server.status_body = (
                b"ext_api=0\n" if attempts == 2 else b"ext_api=2\n"
            )
            return subprocess.CompletedProcess(
                command, 0, kwargs["input"].splitlines()[0] + "\n"
            )

        def open_url(request, timeout):
            if attempts == 1 and open_url.fail_once:
                open_url.fail_once = False
                raise TimeoutError("fixture timeout")
            return fixture_open(entries)(request, timeout)

        open_url.fail_once = True
        self.server.status_body = b"ext_api=2\n"
        with (
            patch.dict(
                kiwi,
                RadioSession=lambda: radio,
                Playback=MagicMock(side_effect=[playback, replacement]),
                check_status=status,
                urlopen=open_url,
            ),
            patch.dict(os.environ, self.env),
            patch("subprocess.run", side_effect=pick_result),
        ):
            if fullscreen:
                screen = MagicMock()
                screen.getmaxyx.return_value = (24, 80)
                screen.getch.side_effect = list(map(ord, "nnnnq"))
                with (
                    patch("curses.def_prog_mode"),
                    patch("curses.endwin"),
                    patch("curses.reset_prog_mode"),
                ):
                    kiwi["radio_screen"](
                        screen, radio, original, (5010.5, "usb"), messages
                    )
                output = "\n".join(messages)
            else:
                radio.tune(original, 5010.5, "usb")
                with (
                    patch("builtins.input", side_effect=["nearby"] * 4 + ["quit"]),
                    patch("sys.stderr", new_callable=io.StringIO) as stderr,
                ):
                    kiwi["interactive"]()
                output = stderr.getvalue()
            calls = kiwi["Playback"].call_args_list
        self.assertEqual(attempts, 3)
        self.assertIn("fixture timeout", output)
        self.assertIn("external API disabled", output)
        self.assertEqual(
            status.call_args_list,
            [
                call(original, radio.notify, required=False),
                call(chosen, radio.notify, required=True),
                call(chosen, radio.notify, required=True),
            ],
        )
        self.assertEqual(
            (radio.selected, radio.frequency, radio.mode), (chosen, 5010.5, "usb")
        )
        self.assertIn("-f 5010.5 -m usb", " ".join(calls[-1].args[0]))
        playback.stop.assert_called_once()
        self.assertEqual(config.read_bytes(), saved)

    def test_aplay_failure_reaps_recorder_and_returns_to_prompt(self):
        process = self.start(FAIL="aplay")
        process.stdin.write("receiver\ntune 5000\n")
        process.stdin.flush()
        events = self.events(3)
        deadline = time.monotonic() + 3
        while Path(
            f"/proc/{next(line[1] for line in events if line[0] == 'recorder.py')}"
        ).exists():
            self.assertLess(
                time.monotonic(), deadline, "recorder survived player failure"
            )
            time.sleep(0.01)
        out, err = process.communicate("quit\n", timeout=4)
        self.assertIn("kiwi [Test receiver | 5000 kHz AM]", out)
        self.assertIn("aplay exited with status 7", err)
        self.assert_reaped(events)

    def test_recorder_failure_and_unavailable_status(self):
        self.server.status_code = 503
        process = self.listen(FAIL="recorder.py")
        _, err = process.communicate(timeout=4)
        self.assertEqual(process.returncode, 1)
        self.assertIn("status unavailable (HTTP 503); trying once", err)
        self.assertIn("kiwirecorder.py exited with status 7", err)
        self.assert_reaped(self.events(2))

    def test_disabled_api_skips_connection(self):
        self.server.status_body = b"name=Disabled\r\next_api=0\r\n"
        process = self.listen()
        _, err = process.communicate(timeout=4)
        self.assertEqual(process.returncode, 1)
        self.assertIn("ext_api=0 (external API disabled)", err)
        self.assertFalse(self.log.exists())

    def test_stream_eof(self):
        process = self.listen(EOF="yes")
        process.communicate(timeout=4)
        self.assertEqual(process.returncode, 0)
        self.assert_reaped(self.events(2))


if __name__ == "__main__":
    unittest.main()
