"""Strict, bounded ASCII USB record decoder. No GUI dependencies."""
from dataclasses import dataclass

METRICS = (
    ('bus_mv', 'BUS voltage', 'V', 1000),
    ('power_mw', 'Power', 'W', 1000),
    ('ipeak_ma', 'Peak current', 'A', 1000),
    ('energy_mj', 'Energy', 'J', 1000),
    ('bres_mv', 'Residual voltage', 'V', 1000),
    ('vcol_mv', 'Collector ON', 'V', 1000),
    ('vcoff_mv', 'Collector OFF', 'V', 1000),
    ('vin_mv', 'Supply input voltage', 'V', 1000),
    ('iin_ma', 'Supply input current', 'A', 1000),
    ('vout_mv', 'Supply output voltage', 'V', 1000),
    ('iout_ma', 'Supply output current', 'A', 1000),
    ('width_us', 'Reported pulse width', 'µs', 1),
    ('freq_chz', 'Reported frequency', 'Hz', 100),
)
MEAS_KEYS = tuple(m[0] for m in METRICS)
REQUEST_KEYS = ('req_width_us', 'req_freq_chz', 'req_supply_v', 'req_cap_uf')
CONFIG_KEYS = ('cfg_width_us', 'cfg_freq_chz', 'cfg_supply_v', 'cfg_cap_uf')
SNAPSHOT_FIELDS = ('uptime_ms', 'record_seq', 'usb_dropped', 'recent', 'recovering', 'rx_age_ms',
    'hmi_boot', 'main_boot', 'main_uptime_ms', 'valid_mask', 'sim_mask', 'est_mask',
    'pulse_gen', 'pulse_ms', 'supply_gen', 'supply_ms', 'sim_gen', *MEAS_KEYS,
    *REQUEST_KEYS, 'request_id', 'ack', *CONFIG_KEYS, 'output_state', 'fault_mask',
    'drive_count', 'locked')
INFO_FIELDS = ('hmi_major', 'hmi_minor', 'hmi_patch', 'main_major', 'main_minor', 'main_patch',
    'hmi_reset', 'main_reset', 'main_caps', 'main_valid')
COUNTERS = ('valid_rx', 'crc_errors', 'frame_errors', 'type_len_errors', 'loss_events',
    'seq_gaps', 'duplicate_order', 'timeouts')
DIAG_FIELDS = ('uptime_ms', 'usb_dropped', 'telemetry_rate', 'rx_age_ms', 'rx_losses',
    'rx_timeouts', 'peer_changes', 'invalid_bi', 'uart_ore', 'uart_fe', 'uart_ne', 'uart_pe',
    'rx_dma_te', 'tx_dma_te', 'ring_full', *(f'hmi_{k}' for k in COUNTERS),
    *(f'main_{k}' for k in COUNTERS), 'adc_fresh', 'adc_width', 'adc_freq', 'adc_supply')
LEGACY_FIELDS = ('uptime_ms', 'recent', 'frame_bytes', 'req_width_us', 'req_freq_chz',
    'req_supply_v', 'bus_v', 'power_w', 'ipeak_a', 'energy_j', 'bres_v', 'vcol_v')
SCHEMAS = {'HMI2': SNAPSHOT_FIELDS, 'INFO2': INFO_FIELDS, 'DIAG2': DIAG_FIELDS, 'HMI1': LEGACY_FIELDS}
ACK = ('UNKNOWN', 'WAITING', 'PENDING', 'ACK', 'ACK LIMITED', 'REJECTED', 'MISMATCH')
OUTPUT = {0: 'UNKNOWN', 1: 'DISABLED (reported)', 2: 'ENABLED (reported)', 3: 'INHIBITED (reported)'}
COMMANDS = frozenset(('STATUS', 'INFO', 'MEAS', 'CONFIG', 'DIAG', 'HELP', 'STREAM START', 'STREAM STOP'))

class ProtocolError(ValueError):
    pass

def _number(s):
    if s == 'NA':
        return None
    if not 1 <= len(s) <= 10 or not s.isascii() or not s.isdecimal():
        raise ProtocolError('not an unsigned decimal or NA')
    n = int(s)
    if n > 0xffffffff:
        raise ProtocolError('uint32 overflow')
    return n

@dataclass(frozen=True)
class Record:
    kind: str
    values: dict


def decode(line):
    if len(line) > 512:
        raise ProtocolError('oversized record')
    try:
        fields = line.decode('ascii').rstrip('\r\n').split(',')
    except UnicodeDecodeError as exc:
        raise ProtocolError('non-ASCII record') from exc
    kind = fields[0]
    if kind == 'HELP2':
        return Record(kind, {'commands': ', '.join(fields[1:])})
    if kind not in SCHEMAS or len(fields) != len(SCHEMAS[kind]) + 1:
        raise ProtocolError('unknown schema or wrong field count')
    d = dict(zip(SCHEMAS[kind], map(_number, fields[1:])))
    if kind == 'HMI2':
        required = ('uptime_ms', 'record_seq', 'usb_dropped', 'recent', 'recovering', 'valid_mask',
                    'sim_mask', 'est_mask', *REQUEST_KEYS, 'request_id', 'ack', 'locked')
        if any(d[k] is None for k in required):
            raise ProtocolError('missing required field')
        if any(d[k] not in (0, 1) for k in ('recent', 'recovering', 'locked')) or d['ack'] >= len(ACK):
            raise ProtocolError('invalid status field')
        valid = d['valid_mask']
        if valid > 0x1fff or d['sim_mask'] & ~valid or d['est_mask'] & ~valid:
            raise ProtocolError('invalid provenance masks')
        if not d['recent'] and valid:
            raise ProtocolError('stale record marked valid')
        for i, k in enumerate(MEAS_KEYS):
            if (d[k] is not None) != bool(valid & (1 << i)):
                raise ProtocolError('value/validity mismatch')
        if d['recent'] and any(d[k] is None for k in ('rx_age_ms','hmi_boot','main_boot','main_uptime_ms','pulse_gen','pulse_ms','supply_gen','supply_ms','sim_gen')):
            raise ProtocolError('missing fresh telemetry metadata')
    return Record(kind, d)


class LineDecoder:
    """Recover at LF after invalid/overlong input; bounded memory at all times."""
    def __init__(self):
        self.buffer = bytearray()
        self.discard = False
        self.errors = 0

    def feed(self, data):
        records = []
        for b in data:
            if b == 10:
                if not self.discard and self.buffer:
                    try:
                        records.append(decode(bytes(self.buffer)))
                    except ProtocolError:
                        self.errors += 1
                self.buffer.clear()
                self.discard = False
            elif not self.discard:
                if len(self.buffer) >= 512:
                    self.errors += 1
                    self.buffer.clear()
                    self.discard = True
                else:
                    self.buffer.append(b)
        return records


def encode(kind, d):
    """For simulator and tests; wire fields are ordered by schema."""
    return (kind + ',' + ','.join('NA' if d.get(k) is None else str(d[k]) for k in SCHEMAS[kind]) + '\r\n').encode('ascii')


def sample_key(d, index):
    """One new point per reported acquisition or synthetic generation, per session."""
    if not d['recent'] or not d['valid_mask'] & (1 << index):
        return None
    group = 'sim_gen' if d['sim_mask'] & (1 << index) else 'supply_gen' if 7 <= index <= 10 else 'pulse_gen'
    return d['hmi_boot'], d['main_boot'], group, d[group]


def sample_age_ms(d, index):
    if sample_key(d, index) is None or d['sim_mask'] & (1 << index):
        return None
    stamp = d['supply_ms' if 7 <= index <= 10 else 'pulse_ms']
    delta = (d['main_uptime_ms'] - stamp) & 0xffffffff
    return delta + d['rx_age_ms'] if delta < 0x80000000 else None
