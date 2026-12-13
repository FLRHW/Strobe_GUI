"""Clearly labelled PC-only demonstration data; never opens hardware."""
import math
from .protocol import DIAG_FIELDS, INFO_FIELDS, SNAPSHOT_FIELDS, MEAS_KEYS, encode, decode

class Simulator:
    def __init__(self):
        self.seq = 0

    def snapshot(self):
        self.seq += 1
        n = self.seq
        ms = n * 50
        d = dict.fromkeys(SNAPSHOT_FIELDS, 0)
        d.update(uptime_ms=ms, record_seq=n, recent=1, hmi_boot=1, main_boot=2,
                 main_uptime_ms=ms, valid_mask=0x1fff, sim_mask=0x1fc0, est_mask=0x000a,
                 pulse_gen=n//2, pulse_ms=ms-ms%100, sim_gen=n, supply_gen=0,
                 req_width_us=100, req_freq_chz=1000, req_supply_v=600, req_cap_uf=400,
                 request_id=1, ack=3, cfg_width_us=100, cfg_freq_chz=1000,
                 cfg_supply_v=600, cfg_cap_uf=400, output_state=None, fault_mask=None, drive_count=None)
        wave = math.sin(n//2 / 10)
        v = [600000+int(3000*wave), 120000+int(3000*wave), 45000+int(1000*wave),
             12000+int(300*wave), 547800, 8240, 600000, 230000, 500, 600000, 100, 100, 1000]
        d.update(zip(MEAS_KEYS, v))
        return decode(encode('HMI2', d))

    def info(self):
        d = dict.fromkeys(INFO_FIELDS, 0)
        d.update(hmi_major=2,hmi_minor=1,hmi_patch=3,main_major=2,main_valid=1,main_reset=None)
        return decode(encode('INFO2',d))

    def diag(self):
        d = dict.fromkeys(DIAG_FIELDS,0)
        d.update(uptime_ms=self.seq*50,telemetry_rate=20,adc_fresh=1,invalid_bi=4)
        return decode(encode('DIAG2',d))
