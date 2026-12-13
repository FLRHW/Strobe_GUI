"""Bounded host-side plotting and lossless CSV snapshot logging."""
from collections import deque
import csv
from datetime import datetime, timezone
from .protocol import SNAPSHOT_FIELDS, MEAS_KEYS, sample_key

class History:
    def __init__(self, limit=6000):
        self.data = [deque(maxlen=limit) for _ in MEAS_KEYS]
        self.keys = [None]*len(MEAS_KEYS)

    def gap(self, elapsed):
        for i, data in enumerate(self.data):
            if self.keys[i] is not None:
                data.append((elapsed, float('nan'), False))
                self.keys[i] = None

    def add(self, elapsed, d):
        for i, k in enumerate(MEAS_KEYS):
            key = sample_key(d,i)
            old = self.keys[i]
            if key != old:
                if old is not None and (key is None or key[:3] != old[:3]):
                    self.data[i].append((elapsed, float('nan'), False))
                if key is not None:
                    self.data[i].append((elapsed, d[k], bool(d['sim_mask'] & (1<<i))))
                self.keys[i] = key

class CsvLog:
    def __init__(self, path, source):
        self.file = open(path,'x',newline='',encoding='utf-8')
        self.writer = csv.writer(self.file)
        self.writer.writerow(('pc_utc','source',*SNAPSHOT_FIELDS))
        self.source = source
        self.rows = 0

    def add(self, d):
        self.writer.writerow((datetime.now(timezone.utc).isoformat(), self.source,
                              *('NA' if d[k] is None else d[k] for k in SNAPSHOT_FIELDS)))
        self.rows += 1
        if self.rows % 20 == 0:
            self.file.flush()

    def close(self):
        self.file.close()
