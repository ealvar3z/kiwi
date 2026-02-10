#!/usr/bin/env python3
import sys
import os
import time
import threading
import numpy as np

KIWI_CLIENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'kiwiclient')
sys.path.insert(0, KIWI_CLIENT_DIR)

from kiwi import KiwiSDRStream, KiwiWorker

class OptionsBag:
    def __init__(self, **kwargs):
        self.server_host = kwargs.get('host', '192.168.1.169')
        self.server_port = kwargs.get('port', 8073)
        self.password = kwargs.get('password', '')
        self.tlimit_password = ''
        self.ws_timestamp = int(time.time()) & 0xffffffff
        self.socket_timeout = 10
        self.frequency = kwargs.get('freq', 950.0)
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
        self.user = kwargs.get('user', 'test-wf')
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

class TestWF(KiwiSDRStream):
    def __init__(self, options, zoom, center):
        super().__init__()
        self._options = options
        self._type = 'W/F'
        self._freq = center
        self._freq_offset = options.freq_offset
        self._start_ts = time.gmtime()
        self._start_time = None
        self._squelch = None
        self._resampler = None
        self._kiwi_samplerate = False
        self._camp_chan = options.camp_chan
        self._init_zoom = zoom
        self._init_center = center
        self._wf_center = center
        self._wf_span = 0
        self._wf_zoom = zoom
        self._count = 0

    def _setup_rx_params(self):
        self.set_name(self._options.user)
        baseband = self._init_center - self._freq_offset
        self._set_zoom_cf(self._init_zoom, baseband)
        self._set_maxdb_mindb(-10, -110)
        self._set_wf_speed(2)
        self._set_wf_comp(False)
        self._start_time = time.time()
        span = self.MAX_FREQ / (2 ** self._init_zoom)
        self._wf_center = self._init_center
        self._wf_span = span
        self._wf_zoom = self._init_zoom
        print('Setup: center=%.1f span=%.1f zoom=%d MAX_FREQ=%.1f' % (
            self._wf_center, self._wf_span, self._wf_zoom, self.MAX_FREQ))

    def _process_waterfall_samples(self, seq, samples):
        row_dbm = samples.astype(np.float32) - 255.0
        self._count += 1
        if self._count <= 3:
            print('\n=== WF row seq=%d ===' % seq)
            print('Center: %.1f kHz, Span: %.1f kHz' % (self._wf_center, self._wf_span))
            wf_start = self._wf_center - self._wf_span / 2
            wf_stop = self._wf_center + self._wf_span / 2
            print('WF covers: %.1f - %.1f kHz' % (wf_start, wf_stop))

            # Find peaks
            peaks = []
            for i in range(2, len(row_dbm)):
                if row_dbm[i] > -100:
                    freq = wf_start + (i / 1024.0) * self._wf_span
                    peaks.append((freq, row_dbm[i], i))
            peaks.sort(key=lambda x: -x[1])

            print('Top 10 peaks:')
            for freq, dbm, idx in peaks[:10]:
                print('  bin %4d: %7.1f kHz = %6.1f dBm' % (idx, freq, dbm))

            # Check 950 specifically
            test_freq = 950.0
            if wf_start <= test_freq <= wf_stop:
                bin_frac = (test_freq - wf_start) / self._wf_span
                bin_idx = int(bin_frac * 1024)
                bin_idx = max(0, min(bin_idx, 1023))
                print('\nTest 950 kHz: bin %d, dBm = %.1f' % (bin_idx, row_dbm[bin_idx]))

        if self._count >= 3:
            raise SystemExit(0)

    def _close_func(self):
        pass

opts = OptionsBag(freq=950.0)
center = 950.0
zoom = 4  # Same as radio.py default
rec = TestWF(opts, zoom, center)
run_event = threading.Event()
run_event.set()
camp_wait = threading.Event()
camp_wait.set()

worker = KiwiWorker(args=(rec, opts, True, False, run_event, camp_wait))
worker.daemon = True
worker.start()

try:
    worker.join(timeout=15)
except:
    pass

print('\nDone')
