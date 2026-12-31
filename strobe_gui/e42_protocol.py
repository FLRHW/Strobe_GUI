"""E42/E43 binary CDC, report model and explicit reduction/DISARM transport."""
import binascii
import json
import os
import struct
import termios
import time
import tty
from collections import deque

MAIN, USB, MAGIC = 0xe1710001, 0xe1710002, 0x38314c45
LENS = {0x33:40, 0x34:64, 0x35:18, 0x36:110, 0x37:100, 0x38:104, 0x39:110, 0x3a:80, 0x3c:104}
HMI_VERSION, MAIN_VERSION = 0x02011b, 0x020015
STATES = ('WAIT', 'INHIBITED', 'ARMED', 'RUNNING', 'STOPPING', 'FAULT')
REASONS = ('valid', 'context', 'warmup', 'bad sample', 'overflow', 'epoch', 'count', 'negative', 'empty')

def decode(encoded):
    raw = bytearray()
    i = 0
    while i < len(encoded):
        code = encoded[i]
        i += 1
        if not code or i + code - 1 > len(encoded):
            raise ValueError('COBS')
        raw.extend(encoded[i:i+code-1])
        i += code-1
        if i < len(encoded) and code != 255:
            raw.append(0)
    if len(raw) < 14:
        raise ValueError('short frame')
    typ, n, seq, uptime, boot = struct.unpack_from('<BBHII', raw)
    if LENS.get(typ) != n or len(raw) != n+14:
        raise ValueError('length/type')
    if binascii.crc_hqx(raw[:-2], 0xffff) != struct.unpack_from('<H', raw, len(raw)-2)[0]:
        raise ValueError('CRC')
    return typ, seq, uptime, boot, bytes(raw[12:-2])

def version(n):
    return '.'.join(str((n>>i)&255) for i in (16,8,0)) if n is not None else '—'

def capture_chunk(p):
    cid,pid,anchor,off,n,rise,pre,count=struct.unpack_from('<IIIHBBHH',p)
    if not cid or not pid or count!=128 or pre!=32 or rise>1 or off>=count or off%15 or n!=min(15,count-off):
        raise ValueError('capture metadata')
    samples=list(struct.iter_unpack('<3H',p[20:20+6*n]))
    if any(v>4095 for row in samples for v in row):
        raise ValueError('capture ADC range')
    return dict(capture_id=cid,pulse_id=pid,anchor_scan=anchor,offset=off,rising=bool(rise),
                pre_scans=pre,total_scans=count,samples=samples)

def complete_edges(chunks):
    """Return only complete, internally consistent edge windows; never interpolate gaps."""
    groups={}
    for c in chunks:
        key=(c.get('peer'),c['pulse_id'],c['capture_id'],c['rising'])
        groups.setdefault(key,[]).append(c)
    edges=[]
    for k, cs in groups.items():
        if k[0] is None: continue
        samples={}
        anchor=cs[0]['anchor_scan']
        bad=False
        for c in cs:
            if c['anchor_scan']!=anchor or c['pre_scans']!=32 or c['total_scans']!=128:
                bad=True;break
            for i,row in enumerate(c['samples'],c['offset']):
                if i in samples or not 0<=i<128 or len(row)!=3 or any(not isinstance(v,int) or not 0<=v<=4095 for v in row):
                    bad=True;break
                samples[i]=row
        if not bad and len(samples)==128:
            edges.append((k,[samples[i] for i in range(128)]))
    return edges

def unpack_limits(w):
    d=dict(zip('energy_mj power_dw policy storage active latched unknown invalid_active invalid_latched trip'.split(),w[4:14]))
    d.update(peer=w[2],slots=w[3],pulse_queue_peak=w[14],control_deferred=w[15])
    d.update(col_dv=(d['policy']&0x7fffffff)>>3,blank_us=d['storage']>>2)
    d['policy']=(d['policy']&7)|((d['policy']>>28)&8)
    d['storage']&=3
    return d

def limit_rows(d):
    if not d: return []
    p=d['policy']
    rows=[]
    for name,threshold,scale,unit,bit,action in (
        ('Measured energy',d['energy_mj'],1000,'J',1,'DISARM' if p&1 else 'WARN'),
        ('Predicted energy',d['energy_mj'],1000,'J',4,'DISARM' if p&1 else 'WARN'),
        ('Measured power',d['power_dw'],10,'W',2,'DISARM' if p&2 else 'WARN'),
        ('Collector ON',d['col_dv'],10,'V',16,'DISARM' if p&4 else 'WARN' if p&8 else 'LIMIT')):
        flags=[label for field,label in [('active','ACTIVE'),('latched','LATCHED'),('unknown','UNKNOWN'),('invalid_active','INVALID'),('invalid_latched','INVALID LATCHED'),('trip','TRIP')] if d[field]&bit]
        rows.append((name,f'{threshold/scale:g} {unit}' if threshold else 'OFF',action if threshold else 'OFF',', '.join(flags) or ('Clear' if threshold else '—')))
    return rows

# group, label, word offset, validity word/bit, divisor, units
FIELDS = (
    (25,'BUS pre',6,5,1,10,'V'), (25,'BUS post',7,5,2,10,'V'),
    (25,'Peak current',8,5,4,10,'A'), (25,'Cap ΔE',9,5,8,1000,'J'),
    (26,'Lamp E',6,5,1,1000,'J'), (26,'Next E',15,5,128,1000,'J'),
    (26,'Cap power',14,5,16,10,'W'), (28,'Lamp power',5,4,1,10,'W'),
    (28,'VCE ON',4,4,8,10,'V'), (28,'VCOL OFF',7,4,4,10,'V'))

def values(messages):
    out={}
    for op,name,i,f,bit,div,unit in FIELDS:
        w=messages.get(op)
        valid=w is not None and bool(w[f]&bit) and (w[3]!=0 or name in ('Next E','Cap power','Lamp power'))
        v=(w[i]>>16 if name=='VCE ON' else w[i])/div if valid else None
        out[name]=(v,unit,w[3] if w else None)
    return out

OP_FIELDS={
    16:('status','state result op configured pending fault scans pulses rises falls pin_low epoch'),
    19:('metrics','adc_status block_cycles process_cycles dma_lag edge_errors rx_losses tx_errors dropped wave_samples capture_edges commits changes'),
    20:('nv','cap mask generation zero_mask preview_mask preview_id scale_mask scaled_bus scaled_col slots save_result pin_bad'),
    30:('timing','stage flags cndtr frontier timer block_cycles last_comm_cycles max_comm_cycles max_entry_lag_scans fault_entry_lag_scans last_comm_stage max_block_cycles'),
    31:('transport','chain_starts idle_starts dma_done tx_bytes high_peak wave_peak cap_peak dropped_high dropped_pulse dropped_wave dropped_capture pipe_used'),
    39:('hmi_dma','te empty both phase snapshot ring crc frame type loss gaps timeout'),
    40:('usb_flow','capacity used peak offered dropped dropped_bytes accepted busy fail stall_ms blockers denied'),
    41:('main_uart','ore fe ne pe te empty both phase snapshot ring cause_ms arm_blockers'),
    42:('hmi_detail','rx_ok duplicate ore fe ne pe tx_dma reset recovery recovery_ms blocker denied'),
    43:('hmi_overview','sessions invalid_bi telemetry_hz rx_age_ms hmi_reason encoder_fresh encoder_width encoder_freq encoder_supply cap generation saved_mask')}

class CalibrationRecord:
    """Assemble saved point chunks; previews never become capture calibration."""
    def __init__(self):
        self.parts={};self.fits={};self.current=None
    def feed(self,w):
        op,peer,generation=w[1:4]
        if op==23:
            self.current=(peer,w[4],dict(zip(('izero','ihigh','iref'),w[13:16])))
            return
        flags,n,gain,err=w[4:8]
        if flags&8:return
        bit=flags&5;chunk=flags>>5
        count=min(4,max(0,n-4*chunk))
        if bit not in (1,4) or n>10 or chunk>2 or (chunk and not count):
            raise ValueError('calibration chunk layout')
        meta=(peer,generation,bool(flags&16),n,gain,err)
        points=[list(w[8+2*j:10+2*j]) for j in range(count)]
        if chunk==0:self.parts[bit]=(meta,points)
        elif bit in self.parts and self.parts[bit][0]==meta and len(self.parts[bit][1])==4*chunk:
            self.parts[bit][1].extend(points)
        else:return
        if len(self.parts[bit][1])==n:
            self.fits[bit]=(meta,self.parts.pop(bit)[1])
    def record(self,nv):
        if not nv:return None
        key=nv['peer'],nv['generation']
        if not self.current or self.current[:2]!=key:return None
        fits={}
        for bit,name in ((1,'bus'),(4,'col')):
            if bit not in self.fits:return None
            meta,points=self.fits[bit]
            if meta[:2]!=key or meta[2]!=bool(nv['mask']&bit):return None
            if meta[2] and (len(points)<2 or any(a[0]>=b[0] or a[1]>=b[1] for a,b in zip(points,points[1:]))):return None
            fits[name]=dict(valid=meta[2],points=points,gain_q20=meta[4],max_residual_mv=meta[5])
        return dict(fits=fits,current=self.current[2],cap=nv['cap'],mask=nv['mask'],generation=nv['generation'])

def capture_key(c):
    return (c.get('peer'),c['pulse_id'],c['capture_id'],c['rising'])

def edge_generations(chunks):
    """A complete capture must have one known calibration generation across chunks."""
    groups={}
    for c in chunks:groups.setdefault(capture_key(c),set()).add(c.get('cal_generation'))
    return {key:next(iter(g)) for key,g in groups.items() if len(g)==1 and None not in g}

def calibration_for_edge(records,generations,key):
    generation=generations.get(key)
    if generation is None:return None
    cal=records.get((key[0],generation))
    return cal if cal and cal.get('mask')==7 else None

class Model:
    def __init__(self):
        self.buf=bytearray();self.sync=False;self.discard=False
        self.errors=self.gaps=self.frames=0
        self.seq=self.uptime=self.peer=None;self.session_changes=0
        self.data={};self.at={};self.messages={};self.chunks=deque(maxlen=900)
        self.events=deque(maxlen=5000);self.transitions=deque(maxlen=5000);self.new_capture=False
        self.calibration=CalibrationRecord();self.cal_records={}
    def clear_data(self):
        self.session_changes+=1
        self.data.clear();self.at.clear();self.messages.clear();self.chunks.clear()
        self.events.clear();self.new_capture=True
        self.calibration=CalibrationRecord();self.cal_records.clear()
    def fresh(self,key,now):
        return now-self.at.get(key,-1e9)<2.5
    def compatible(self, now):
        return (self.fresh('diag',now) and self.fresh('hmi_dma',now) and
                self.data['diag']['version'] in (MAIN_VERSION,0x020016) and self.data['diag']['caps']==255 and self.data['diag']['contract']==0x3901 and
                (self.data['diag']['version'],self.data['hmi_dma']['version']) in ((MAIN_VERSION,HMI_VERSION),(0x020016,0x02011c)) and self.data['hmi_dma']['peer']==self.peer)
    def feed(self,data,now):
        for b in data:
            if b:
                if self.sync and not self.discard:
                    if len(self.buf)>=127:
                        self.errors+=1;self.buf.clear();self.discard=True
                    else:self.buf.append(b)
            else:
                if self.sync and self.buf and not self.discard:
                    try:self.frame(*decode(self.buf),now)
                    except (ValueError,struct.error):self.errors+=1
                self.buf.clear();self.discard=False;self.sync=True
    def frame(self,typ,seq,uptime,boot,p,now):
        if boot not in (MAIN,USB):return
        if boot==MAIN:
            if self.uptime is not None and (uptime-self.uptime)&0xffffffff>=0x80000000:
                self.clear_data();self.peer=None;self.seq=None;self.gaps+=1
            if self.seq is not None and seq!=(self.seq+1)&65535:
                # A sequence gap does not invalidate already complete captures.
                # Missing chunks are independently detected by complete_edges().
                self.gaps+=1
            self.seq,self.uptime=seq,uptime
        self.frames+=1
        if typ==0x36 and boot==MAIN:
            if self.peer is None:return
            v=struct.unpack_from('<H',p,26)[0]
            self.data['tele']=dict(width=struct.unpack_from('<I',p,12)[0],freq=struct.unpack_from('<H',p,16)[0],accepted=bool(p[23]&128),
                bus_mv=struct.unpack_from('<I',p,52)[0] if v&1 else None,
                measured_width=struct.unpack_from('<I',p,96)[0] if v&(1<<11) else None,
                measured_freq=struct.unpack_from('<I',p,100)[0] if v&(1<<12) else None)
            self.at['tele']=now
        elif typ==0x39 and boot==MAIN and self.peer is not None and self.fresh('status',now):
            c=capture_chunk(p);c.update(peer=self.peer,uptime_ms=uptime,sequence=seq,host_s=now)
            nv=self.data.get('nv')
            c['cal_generation']=nv['generation'] if nv and self.fresh('nv',now) else None
            self.chunks.append(c);self.new_capture=True
            return dict(capture=c)
        elif typ==0x34:
            w=struct.unpack('<16I',p)
            if w[0]!=MAGIC:raise ValueError('magic')
            op,peer,ident=w[1:4]
            if boot==MAIN:
                if op==16 and peer!=self.peer:
                    self.clear_data();self.peer=peer
                if peer!=self.peer:return
            elif op not in (39,40,42,43,45) or peer!=self.peer:return
            if boot==USB and op==45:
                self.data['ack']=dict(peer=peer,tag=w[4],op=w[5],result=w[6],f=w[7],w=w[8])
                self.at['ack']=now
                return
            if boot==MAIN and op in (22,23):
                self.calibration.feed(w);self.update_calibration(now);return
            if op in OP_FIELDS and ((boot==USB)==(op in (39,40,42,43))):
                key,names=OP_FIELDS[op]
                d=dict(zip(names.split(),w[4:]),peer=peer,uptime=uptime)
                if boot==USB:d['version']=ident
                if op==41:d.update(cause=ident&65535,first_cause=ident>>16,stop_cause=d['arm_blockers']>>16);d['arm_blockers']&=65535
            elif boot==MAIN and op==29:
                key='diag';d=dict(zip('valid crc frame type_len loss seq_gap dup_order timeout'.split(),w[4:12]),reason=ident,version=w[12]&0xffffff,caps=w[12]>>24,reset=w[13]&65535,contract=w[13]>>16,stop_ms=w[14],stop_pulses=w[15],peer=peer)
            elif boot==MAIN and op==37:key='limits';d=unpack_limits(w)
            elif boot==MAIN and op in (25,26,28):
                if self.messages.get(op)!=w:
                    self.events.append(dict(op=op,words=list(w),uptime_ms=uptime,host_s=now))
                self.messages[op]=w;self.at[op]=now;return
            else:return
            if key in ('status','limits','main_uart','hmi_detail'):
                keys={'status':('peer','state','fault','configured','pending'),
                      'limits':('peer','energy_mj','power_dw','col_dv','blank_us','policy','storage','active','latched','unknown','invalid_active','invalid_latched','trip'),
                      'main_uart':('peer','arm_blockers','stop_cause','cause'),
                      'hmi_detail':('peer','blocker','denied')}[key]
                state={k:d.get(k) for k in keys}
                if state!={k:(self.data.get(key) or {}).get(k) for k in keys}:
                    self.transitions.append(dict(host_s=now,kind=key,**state))
            self.data[key]=d;self.at[key]=now
            if key=='nv':self.update_calibration(now)
    def update_calibration(self,now):
        if not self.fresh('nv',now):return
        nv=self.data.get('nv')
        cal=self.calibration.record(nv)
        if cal:
            key=(nv['peer'],nv['generation'])
            if self.cal_records.get(key)!=cal:
                self.cal_records[key]=cal;self.new_capture=True
    def snapshot(self,now):
        return dict(self.data, measurements={str(k):dict(id=w[3],peer=w[2],words=list(w[4:])) for k,w in self.messages.items()},
                    calibration_records=[dict(peer=peer,generation=gen,record=record) for (peer,gen),record in self.cal_records.items()],
                    decode_errors=self.errors,stream_errors=self.gaps,main_frames=self.frames,
                    stale=[k for k in self.at if not self.fresh(k,now)])

class Port:
    # command bytes are constants; no generic send API.
    def __init__(self,path):
        self.fd=os.open(path,os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK)
        try:
            import fcntl
            fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.old=termios.tcgetattr(self.fd);tty.setraw(self.fd)
            termios.tcflush(self.fd,termios.TCIFLUSH)
            self.start()
        except BaseException:
            os.close(self.fd);raise
    def start(self):
        command=b'!\nSTREAM START\n'
        if os.write(self.fd,command)!=len(command):raise OSError('short stream start')
    def control(self,tag,target=None):
        from .e44_control import command_bytes
        command=b'!\n'+command_bytes(tag,target)
        if os.write(self.fd,command)!=len(command):raise OSError('short command write')
    def poll(self):
        try:return os.read(self.fd,65536)
        except BlockingIOError:return None
    def close(self):
        try:os.write(self.fd,b'!\nSTREAM STOP\n')
        except OSError:pass
        # Avoid echoing binary residual traffic: keep tty raw on close.
        os.close(self.fd)

def read_report(path):
    if str(path).lower().endswith('.jsonl'):
        r=dict(complete=False,measurements=[],capture_chunks=[],snapshots=[],transitions=[],commands=[],calibration_records=[])
        records={};conflicts=set()
        with open(path) as f:
            for line in f:
                d=json.loads(line)
                r['final']=d['telemetry']
                nv=d['telemetry'].get('nv')
                if nv:
                    meta={k:nv.get(k) for k in ('peer','generation','mask','cap')}
                    if meta not in r['snapshots']:r['snapshots'].append(meta)
                for item in d['telemetry'].get('calibration_records',[]):
                    key=(item['peer'],item['generation'])
                    if key in records and records[key]!=item:conflicts.add(key)
                    records[key]=item
                r['measurements'].extend(d.get('measurements',[]))
                r['capture_chunks'].extend(d.get('capture_chunks',[]))
                r['transitions'].extend(d.get('transitions',[]))
                r['commands'].extend(d.get('commands',[]))
        r['calibration_records']=[item for key,item in records.items() if key not in conflicts]
        r['note']='GUI log; not an E42 automated acceptance report'
    else:
        with open(path) as f: r=json.load(f)
    if not isinstance(r,dict) or not isinstance(r.get('final'),dict):raise ValueError('not an E42 observation report')
    if not isinstance(r.get('measurements'),list) or not isinstance(r.get('capture_chunks'),list):raise ValueError('missing report measurements/captures')
    return r


def voltage(raw, fit):
    if raw >= 4095 or not fit["valid"]:
        raise ValueError("invalid voltage sample")
    x = raw * 1000
    pts = fit["points"]
    if len(pts) < 2 or x > pts[-1][0]:
        raise ValueError("outside fitted voltage range")
    if x <= pts[0][0]:
        return 0.
    for (lo, a), (hi, b) in zip(pts, pts[1:]):
        if lo < x <= hi:
            return (a + (b-a)*(x-lo)/(hi-lo))/1000
    raise ValueError("malformed voltage fit")

def current(raw, fit):
    if raw >= 4095:
        raise ValueError("saturated current")
    x = max(0, raw*1000-fit["izero"])
    if fit["iref"]:
        span = fit["ihigh"]-fit["izero"]
        if span <= 0:
            raise ValueError("invalid current calibration")
        return x*fit["iref"]/span/1000
    return x*44/273/1000

def report_calibration(report,peer,edge=None,generations=None):
    if edge is not None and 'calibration_records' in report:
        records={(i['peer'],i['generation']):i['record'] for i in report['calibration_records']}
        return calibration_for_edge(records,generations if generations is not None else edge_generations(report['capture_chunks']),edge)

    baseline=report.get('baseline') or {}
    final=report.get('final') or {}
    cal=final.get('calibration_record')
    if not cal or cal!=baseline.get('calibration_record') or cal.get('mask')!=7:
        return None
    if any((x.get('status') or {}).get('peer')!=peer for x in (baseline,final)):
        return None
    return cal

def persistence_indices(edges,idx,count,calibration=None):
    """Indices in capture order, selected edge last; no cross-peer/polarity overlay."""
    if not 0<=idx<len(edges):return []
    key=edges[idx][0]
    selected=calibration(idx) if calibration is not None else None
    last=[]
    if count>1:
        for j in range(idx-1,-1,-1):
            other=edges[j][0]
            if other[0]!=key[0] or other[3]!=key[3]:continue
            if calibration is not None and calibration(j)!=selected:continue
            last.append(j)
            if len(last)>=count-1:break
    return list(reversed(last))+[idx]
