"""Explicit operator reductions and disable via the existing E43 protocol.

No ARM, parameter increase, automatic command retries or automatic restoration.
An ACK means HMI accepted a request, not that Main applied it.
"""
import secrets
from collections import deque

DENIALS={1:'HMI/Main not ready or configuration pending',
         2:'HOME not displayed, parameters locked or local edit rejected',
         3:'Invalid or increasing profile'}

def profile(f,w):
    return type(f) is int and type(w) is int and 5<=f<=29999 and 10<=w<=800000 and w<=50*(1000000//f)

def exact_pair(m):
    d=m.data.get('diag',{});h=m.data.get('hmi_dma',{})
    return bool(m.peer and d.get('peer')==h.get('peer')==m.peer and
                d.get('version')==0x020016 and h.get('version')==0x02011c and
                d.get('caps')==255 and d.get('contract')==0x3901)

def reduction_blocker(m,now):
    if not exact_pair(m) or not m.compatible(now):return 'Compatible fresh E43 telemetry required'
    if not all(m.fresh(k,now) for k in ('status','tele')):return 'Status or configuration stale'
    s,t=m.data['status'],m.data['tele']
    if s.get('state')!=3 or s.get('fault'):return 'Main not running normally'
    if not s.get('configured') or s.get('pending') or not t.get('accepted'):return 'Configuration not confirmed'
    if not profile(t.get('freq'),t.get('width')):return 'Reported profile invalid'
    return ''

def command_bytes(tag,target=None):
    if type(tag) is not int or not 1<=tag<=65535:raise ValueError('Invalid command tag')
    if target is None:return f'D42 {tag}\n'.encode('ascii')
    if not profile(*target):raise ValueError('Invalid reduction target')
    return f'R42 {tag} {target[0]} {target[1]}\n'.encode('ascii')

class Controller:
    def __init__(self):
        self.pending=None
        self.message='No command sent'
        self.events=deque(maxlen=100)
        self.tag=0

    def record(self,now,message):
        self.message=message
        self.events.append(dict(host_s=now,message=message))

    def finish(self,now,message):
        self.pending=None
        self.record(now,message)

    def disconnected(self,now):
        if self.pending:self.finish(now,'UNCONFIRMED: disconnected during command; check physical HMI')

    def start(self,m,port,now,target=None):
        if not exact_pair(m):raise ValueError('E43 identity not established')
        if self.pending and target is not None:raise ValueError('A command is pending')
        if self.pending and self.pending['op']==2:raise ValueError('DISARM is pending')
        s=m.data.get('status',{});t=m.data.get('tele',{})
        old=(t.get('freq'),t.get('width'))
        if target is not None:
            if block:=reduction_blocker(m,now):raise ValueError(block)
            if not profile(*target) or target==old or any(a>b for a,b in zip(target,old)):
                raise ValueError('Both frequency and width must not increase; change at least one')
        elif self.pending:self.finish(now,'Reduction superseded by operator DISARM')
        tag=secrets.randbelow(65535)+1
        while tag in (self.tag,(m.data.get('ack') or {}).get('tag')):tag=secrets.randbelow(65535)+1
        self.tag=tag
        self.pending=dict(tag=tag,op=1 if target is not None else 2,target=target,old=old,
            peer=m.peer,session=m.session_changes,epoch=s.get('epoch'),stamp=now,
            errors=(m.errors,m.gaps),ack=False,verify=None)
        self.record(now,('Reduction '+str(target) if target else 'DISARM')+f' sent (tag {tag}); awaiting ACK')
        try:port.control(tag,target)
        except (OSError,ValueError) as exc:self.finish(now,'UNCONFIRMED: command transmission failed: '+str(exc))

    def update(self,m,now):
        p=self.pending
        if not p:return
        s=m.data.get('status',{});t=m.data.get('tele',{})
        if not exact_pair(m) or m.peer!=p['peer'] or m.session_changes!=p['session'] or (
                p['epoch'] is not None and s.get('epoch') is not None and
                (p['epoch']&0x3fffffff)!=(s['epoch']&0x3fffffff)):
            self.finish(now,'UNCONFIRMED: session changed; check physical HMI');return
        if p['op']==1:
            if (not m.compatible(now) or not m.fresh('status',now) or not m.fresh('tele',now)
                    or s.get('fault') or s.get('state')!=3 or (m.errors,m.gaps)!=p['errors']
                    or (t.get('freq'),t.get('width')) not in (p['old'],p['target'])):
                self.finish(now,'UNCONFIRMED: reduction status, link or profile changed; check HMI');return
        if not p['ack']:
            a=m.data.get('ack') or {}
            if (m.at.get('ack',-1)>=p['stamp'] and a.get('peer')==p['peer']
                    and a.get('tag')==p['tag'] and a.get('op')==p['op']):
                if a['result']:
                    self.finish(now,'Rejected: '+DENIALS.get(a['result'],f"result {a['result']}"));return
                if p['op']==1 and (a['f'],a['w'])!=p['target']:
                    self.finish(now,'UNCONFIRMED: acknowledgement target mismatch');return
                p['ack']=True
                self.record(now,'HMI accepted; awaiting Main confirmation')
            elif now-p['stamp']>=4:
                self.finish(now,'UNCONFIRMED: no matching HMI acknowledgement; check HMI');return
        if not p['ack']:return
        fresh_status=m.fresh('status',now) and m.at.get('status',-1)>p['stamp']
        if p['op']==1:
            if (fresh_status and m.at.get('tele',-1)>p['stamp'] and
                    s.get('configured') and not s.get('pending') and t.get('accepted')
                    and (t.get('freq'),t.get('width'))==p['target']):
                self.finish(now,'Main confirmed reduced frequency/width');return
            timeout=max(8,100/min(p['old'][0],p['target'][0])+4)
        else:
            if fresh_status and s.get('state')==1 and s.get('pin_low')==1:
                if p['verify'] is None:p['verify']=(now,s.get('pulses'))
                elif s.get('pulses')!=p['verify'][1]:
                    self.finish(now,'UNCONFIRMED: pulse count changed after inhibit');return
                elif now-p['verify'][0]>=1 and m.at['status']>=p['verify'][0]+1:
                    self.finish(now,'Main reports INHIBITED, pin low, pulse count stable');return
            elif p['verify'] is not None:
                self.finish(now,'UNCONFIRMED: reported inhibition lost; check HMI');return
            timeout=10
        if now-p['stamp']>=timeout:self.finish(now,'UNCONFIRMED: Main confirmation timed out; check HMI')
