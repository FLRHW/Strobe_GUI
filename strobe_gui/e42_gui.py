"""E42 telemetry dashboard and offline observation report viewer."""
import glob
import json
import time
from collections import deque
from pathlib import Path
from PyQt6.QtCore import QTimer,QSettings
from PyQt6.QtWidgets import (QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QComboBox,QCheckBox,QTabWidget,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,
    QFileDialog,QMessageBox,QPlainTextEdit,QDoubleSpinBox,QSpinBox)
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from .e42_protocol import Model,Port,STATES,FIELDS,values,limit_rows,complete_edges,read_report,version,report_calibration,voltage,current,edge_generations,calibration_for_edge,persistence_indices

from .e44_control import Controller,exact_pair,reduction_blocker

NA='—'
def table(headers):
    t=QTableWidget(0,len(headers));t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.verticalHeader().hide()
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return t
def fill(t,rows):
    t.setRowCount(len(rows))
    for i,row in enumerate(rows):
        for j,val in enumerate(row):
            t.setItem(i,j,QTableWidgetItem(NA if val is None else str(val)))
def fmt(v,unit=''):
    return NA if v is None else f'{v:g} {unit}'.strip()

class MainWindow(QMainWindow):
    def __init__(self,port):
        super().__init__();self.resize(1100,800);self.setWindowTitle('Strobe Monitor — E44 / E43 firmware')
        self.settings=QSettings('FLRHW','StrobeMonitorE42')
        self.model=Model();self.serial=None;self.report=None;self.log=None;self.control=Controller()
        self.history=deque(maxlen=10000);self.edges=[];self.next_render=0;self.next_start=0;self.last_log=0
        self.origin=time.monotonic();self.last_message=None;self.session_changes=0
        self.generations={};self.reference_cal=None;self.last_plot_cal=None
        root=QWidget();self.setCentralWidget(root);layout=QVBoxLayout(root)
        bar=QHBoxLayout();layout.addLayout(bar)
        self.port=QComboBox();self.port.setEditable(True)
        self.port.addItems(sorted(set([port,*glob.glob('/dev/serial/by-id/*'),*glob.glob('/dev/ttyACM*')])));self.port.setCurrentText(port)
        self.connect_button=QPushButton('Connect');self.connect_button.clicked.connect(self.connect)
        open_button=QPushButton('Open report / log');open_button.clicked.connect(self.open_report)
        self.log_button=QPushButton('Start JSONL log');self.log_button.clicked.connect(self.toggle_log)
        for w in (QLabel('USB port'),self.port,self.connect_button,open_button,self.log_button):bar.addWidget(w)
        self.state=QLabel('Disconnected');layout.addWidget(self.state)
        actions=QHBoxLayout();layout.addLayout(actions)
        self.disable_button=QPushButton('DISARM');self.disable_button.clicked.connect(self.disable_output);actions.addWidget(self.disable_button)
        self.control_status=QLabel();self.control_status.setWordWrap(True);actions.addWidget(self.control_status,1)
        layout.addWidget(QLabel('Initial setpoints and output enable: physical HMI. Software DISARM is not an independent hardware cutoff.'))
        self.tabs=QTabWidget();layout.addWidget(self.tabs)
        page,l=self.page('Measurements')
        self.measure=table(('Measurement','Value','Report pulse ID'));l.addWidget(self.measure)
        controls=QHBoxLayout();l.addLayout(controls)
        self.metric=QComboBox();self.metric.addItems([f[1] for f in FIELDS]);self.metric.currentTextChanged.connect(self.draw_history)
        self.span=QComboBox();self.span.addItems(['10','60','300']);self.span.setCurrentText('60');self.span.currentTextChanged.connect(self.draw_history)
        for w in (QLabel('Trend'),self.metric,QLabel('Window (s)'),self.span):controls.addWidget(w)
        self.fig=Figure(figsize=(8,3),layout='tight');self.ax=self.fig.add_subplot(111);self.canvas=FigureCanvasQTAgg(self.fig);l.addWidget(self.canvas)
        l.addWidget(QLabel('Host arrival time; invalid values are gaps. Pulse IDs can differ between reports.'))
        page,l=self.page('Limits & configuration')
        self.config=QLabel();self.config.setWordWrap(True);l.addWidget(self.config)
        self.limits=table(('Limit','Threshold','Reaction','Reported status'));l.addWidget(self.limits)
        reduce=QHBoxLayout();l.addLayout(reduce)
        self.reduce_f=QDoubleSpinBox();self.reduce_f.setDecimals(2);self.reduce_f.setRange(0.05,299.99);self.reduce_f.setSuffix(' Hz')
        self.reduce_w=QSpinBox();self.reduce_w.setRange(10,800000);self.reduce_w.setSuffix(' µs')
        self.load_profile=QPushButton('Use current profile');self.load_profile.clicked.connect(self.load_current_profile)
        self.reduce_button=QPushButton('Apply reduction');self.reduce_button.clicked.connect(self.reduce_profile)
        self.profile_loaded=False
        for w in (self.load_profile,QLabel('Frequency'),self.reduce_f,QLabel('Width'),self.reduce_w,self.reduce_button):reduce.addWidget(w)
        self.reduce_note=QLabel();self.reduce_note.setWordWrap(True);l.addWidget(self.reduce_note)
        self.limit_note=QLabel();self.limit_note.setWordWrap(True);l.addWidget(self.limit_note)
        l.addWidget(QLabel('VCOL OFF is a measured quantity, not a fourth configurable protection threshold.'))
        page,l=self.page('Raw capture')
        capture_controls=QHBoxLayout();l.addLayout(capture_controls)
        self.follow_latest=QCheckBox('Follow latest capture');self.follow_latest.setChecked(True)
        self.follow_latest.toggled.connect(lambda _:self.refresh_edges())
        capture_controls.addWidget(self.follow_latest)
        self.follow_edge=QComboBox();self.follow_edge.addItems(['Rising edge','Falling edge','Either edge'])
        self.follow_edge.currentIndexChanged.connect(self.change_follow_edge)
        capture_controls.addWidget(self.follow_edge)
        self.edge_select=QComboBox();self.edge_select.currentIndexChanged.connect(self.select_edge)
        capture_controls.addWidget(self.edge_select,1)
        mode_controls=QHBoxLayout();l.addLayout(mode_controls)
        self.raw_mode=QComboBox();self.raw_mode.addItems(['Raw ADC counts','Calibrated (V / A)']);self.raw_mode.setCurrentIndex(1)
        self.raw_mode.currentTextChanged.connect(self.draw_edge);mode_controls.addWidget(self.raw_mode,1)
        self.persistence=QComboBox();self.persistence.addItems(['Off','5 captures','10 captures','20 captures'])
        self.persistence.currentIndexChanged.connect(self.draw_edge);mode_controls.addWidget(QLabel('Persistence'));mode_controls.addWidget(self.persistence)
        self.cal_button=QPushButton('Load calibration reference…');self.cal_button.setEnabled(False)
        self.cal_button.clicked.connect(self.load_calibration);mode_controls.addWidget(self.cal_button)
        self.rawfig=Figure(figsize=(8,5),layout='tight');self.rawaxes=self.rawfig.subplots(3,1,sharex=True)
        self.rawcanvas=FigureCanvasQTAgg(self.rawfig);l.addWidget(self.rawcanvas,1)
        l.addWidget(QLabel('128 samples per complete edge, 2 µs/scan, nominal selected edge at 0. ADC bandwidth and timing resolution differ from the oscilloscope.'))
        self.raw_note=QLabel();self.raw_note.setWordWrap(True);l.addWidget(self.raw_note)
        page,l=self.page('Diagnostics')
        self.diag=QPlainTextEdit();self.diag.setReadOnly(True);l.addWidget(self.diag)
        self.tabs.currentChanged.connect(self.tab_changed)
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(25)
        self.render()
    def page(self,name):
        w=QWidget();l=QVBoxLayout(w);self.tabs.addTab(w,name);return w,l
    def stop_log(self):
        if self.log:
            self.log.close();self.log=None
        self.log_button.setText('Start JSONL log')
    def disconnect(self):
        self.control.disconnected(time.monotonic())
        self.stop_log()
        if self.serial:self.serial.close();self.serial=None
        self.connect_button.setText('Connect')
    def reset(self):
        self.disconnect();self.model=Model();self.report=None;self.history.clear();self.edges=[]
        self.generations={};self.reference_cal=None;self.last_plot_cal=None;self.cal_button.setEnabled(False)
        self.edge_select.blockSignals(True);self.edge_select.clear();self.edge_select.blockSignals(False);self.follow_latest.setChecked(True);self.draw_edge();self.origin=time.monotonic();self.last_message=None;self.session_changes=0
        self.last_log=0;self.history_at=-1;self.profile_loaded=False
    def connect(self):
        if self.serial:
            self.reset();self.render();return
        self.reset()
        try:
            self.serial=Port(self.port.currentText().strip());self.next_start=time.monotonic()+2
            self.connect_button.setText('Disconnect')
        except OSError as exc:QMessageBox.warning(self,'USB',str(exc))
        self.render()
    def open_report(self):
        path,_=QFileDialog.getOpenFileName(self,'Open observation report',str(Path(self.initial_log_path()).parent),'JSON / JSONL (*.json *.jsonl)')
        if not path:return
        try:
            r=read_report(path)
            edges=complete_edges(r['capture_chunks'])
            history=deque(maxlen=10000)
            for m in r['measurements']:
                history.append((m['host_s'],values({m['op']:m['words']})))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,'Report',str(exc));return
        self.reset();self.report=r;self.edges=edges;self.history=history
        self.generations=edge_generations(r['capture_chunks']);self.cal_button.setEnabled(True)
        self.refresh_edges();self.draw_edge();self.render()
    def load_calibration(self):
        if not self.report:return
        path,_=QFileDialog.getOpenFileName(self,'Select matching E42 observation report','','JSON (*.json)')
        if not path:return
        try:
            ref=read_report(path)
            peer=(ref['final'].get('status') or {}).get('peer')
            cal=report_calibration(ref,peer)
            if not cal:raise ValueError('Reference report lacks matching complete calibration.')
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,'Calibration reference',str(exc));return
        # Legacy log lacks per-capture calibration records. Only an explicitly
        # selected same-board reference with matching metadata may be used.
        if not self.report.get('snapshots') or not all(isinstance(s,dict) and 'generation' in s for s in self.report['snapshots']):
            QMessageBox.warning(self,'Calibration reference','No legacy GUI calibration metadata to compare.');return
        answer=QMessageBox.question(self,'Calibration reference',
            f'Use generation {cal["generation"]} from this report for legacy captures with matching generation and mask? Confirm the same Main board and unchanged calibration. Values will be labelled reference-calibrated.')
        if answer!=QMessageBox.StandardButton.Yes:return
        self.reference_cal=cal;self.draw_edge()
    def selected_calibration(self,idx=None):
        if idx is None:idx=self.edge_select.currentIndex()
        if not 0<=idx<len(self.edges):return None,''
        key=self.edges[idx][0]
        if self.serial:
            cal=calibration_for_edge(self.model.cal_records,self.generations,key)
            return cal,'live saved calibration'
        if self.report:
            cal=report_calibration(self.report,key[0],key,self.generations)
            if cal:return cal,'recorded calibration'
            if self.reference_cal:
                meta=[s for s in self.report.get('snapshots',[]) if s.get('peer')==key[0]]
                cal=self.reference_cal
                if meta and all(s.get('generation')==cal['generation'] and s.get('mask')==cal['mask'] for s in meta) and self.generations.get(key,cal['generation'])==cal['generation']:
                    return cal,'user-confirmed reference calibration'
        return None,''
    def initial_log_path(self):
        folder=Path(self.settings.value('logging/lastDirectory',str(Path.cwd()),type=str))
        if not folder.is_dir():folder=Path.cwd()
        return str(folder/'strobe-e42.jsonl')
    def toggle_log(self):
        if self.log:self.stop_log();return
        if not self.serial:
            QMessageBox.information(self,'Logging','Connect to the E42 USB stream first.');return
        path,_=QFileDialog.getSaveFileName(self,'Create log',self.initial_log_path(),'JSON Lines (*.jsonl)')
        if not path:return
        try:self.log=open(path,'x')
        except OSError as exc:QMessageBox.warning(self,'Logging',str(exc));return
        self.settings.setValue('logging/lastDirectory',str(Path(path).absolute().parent))
        self.settings.sync()
        self.last_log=time.monotonic();self.log_button.setText('Stop JSONL log')
    def load_current_profile(self):
        if not self.serial or reduction_blocker(self.model,time.monotonic()):return
        t=self.model.data['tele'];self.reduce_f.setValue(t['freq']/100);self.reduce_w.setValue(t['width'])
        self.profile_loaded=True;self.render()
    def reduce_profile(self):
        if not self.serial or not self.profile_loaded:return
        target=(round(self.reduce_f.value()*100),self.reduce_w.value())
        try:self.control.start(self.model,self.serial,time.monotonic(),target)
        except ValueError as exc:self.control.record(time.monotonic(),'Not sent: '+str(exc))
        self.render()
    def disable_output(self):
        if not self.serial:return
        try:self.control.start(self.model,self.serial,time.monotonic())
        except ValueError as exc:self.control.record(time.monotonic(),'Not sent: '+str(exc))
        self.render()
    def tick(self):
        now=time.monotonic()
        if self.serial:
            try:
                for _ in range(4):
                    data=self.serial.poll()
                    if data is None:break
                    if not data:raise OSError('USB disconnected')
                    self.model.feed(data,now)
                self.control.update(self.model,now)
                if now>=self.next_start and not self.model.fresh('status',now):
                    self.serial.start();self.next_start=now+2
            except (OSError,ValueError) as exc:
                self.reset();self.render();self.state.setText('USB error: '+str(exc));return
        if not self.serial or now<self.next_render:return
        self.next_render=now+.5
        if self.session_changes!=self.model.session_changes:
            self.history.clear();self.history_at=-1;self.session_changes=self.model.session_changes;self.profile_loaded=False
        if self.model.new_capture:
            self.edges=complete_edges(self.model.chunks) if self.model.compatible(now) else [];self.generations=edge_generations(self.model.chunks);self.refresh_edges();self.model.new_capture=False
        if self.model.compatible(now):
            new=[e for e in self.model.events if e['host_s']>getattr(self,'history_at',-1)]
            for e in new:self.history.append((e['host_s']-self.origin,values({e['op']:e['words']})))
            if new:self.history_at=new[-1]['host_s']
        if self.log and now-self.last_log>=1:
            try:
                row=dict(host_s=now-self.origin,telemetry=self.model.snapshot(now),
                    commands=[dict(e,host_s=e['host_s']-self.origin) for e in self.control.events if e['host_s']>self.last_log],
                    measurements=[dict(e,host_s=e['host_s']-self.origin) for e in self.model.events if e['host_s']>self.last_log],
                    capture_chunks=[dict(c,host_s=c['host_s']-self.origin) for c in self.model.chunks if c['host_s']>self.last_log],
                    transitions=[dict(t,host_s=t['host_s']-self.origin) for t in self.model.transitions if t['host_s']>self.last_log])
                self.log.write(json.dumps(row)+'\n');self.log.flush();self.last_log=now
            except OSError as exc:self.stop_log();QMessageBox.warning(self,'Logging',str(exc))
        self.render()
    def tab_changed(self,index):
        if index==0:self.draw_history()
        if index==2:self.draw_edge()
        if index==3:self.render()
    def select_edge(self,*_):
        # A manual historical choice pauses live following.
        self.follow_latest.blockSignals(True);self.follow_latest.setChecked(False);self.follow_latest.blockSignals(False)
        self.draw_edge()
    def change_follow_edge(self,*_):
        self.follow_latest.blockSignals(True);self.follow_latest.setChecked(True);self.follow_latest.blockSignals(False)
        self.refresh_edges()
    def refresh_edges(self):
        current=self.edge_select.currentText()
        self.edge_select.blockSignals(True);self.edge_select.clear()
        for key,_ in self.edges:
            self.edge_select.addItem(f'Peer {key[0]:08X} • pulse {key[1]} • capture {key[2]} • '+('rising' if key[3] else 'falling'))
        index=self.edge_select.findText(current)
        if self.follow_latest.isChecked():
            mode=self.follow_edge.currentIndex()
            index=next((i for i in range(len(self.edges)-1,-1,-1)
                        if mode==2 or bool(self.edges[i][0][3])==(mode==0)),-1)
        self.edge_select.setCurrentIndex(index)
        self.edge_select.blockSignals(False)
        if self.tabs.currentIndex()==2 and (current!=self.edge_select.currentText() or (self.raw_mode.currentIndex()==1 and self.selected_calibration()!=self.last_plot_cal)):self.draw_edge()
        if index<0 and self.follow_latest.isChecked():
            self.raw_note.setText('Waiting for a complete '+self.follow_edge.currentText().lower()+' capture.')
        elif self.raw_mode.currentIndex()==0:self.update_raw_note()
    def update_raw_note(self):
        count=len(self.edges)
        if self.serial:
            chunks=self.model.chunks
            groups={(c.get('peer'),c['pulse_id'],c['capture_id'],c['rising']) for c in chunks}
            latest=max((c['host_s'] for c in chunks),default=None)
            age=f'{time.monotonic()-latest:.1f} s since last chunk' if latest is not None else 'no raw chunks yet'
            self.raw_note.setText(f'{count} complete / {len(groups)} buffered edge windows • {age} • Main capture selection: up to 2 pulse pairs/s')
        elif not self.report:
            self.raw_note.setText(f'{count} complete edge windows available.')
    def draw_edge(self,*_):
        idx=self.edge_select.currentIndex()
        requested=self.raw_mode.currentIndex()==1
        cal,source=self.selected_calibration() if requested else (None,'')
        self.last_plot_cal=(cal,source)
        chosen=bool(cal)
        if requested and not cal:
            note=' Calibration unavailable for this capture; displaying raw ADC counts.'
            if self.report:note+=' For an older GUI log, load a matching calibration reference.'
        elif chosen:
            note=f' {source}, generation {cal["generation"]}; '+('nominal current scale.' if not cal['current']['iref'] else 'stored current calibration.')
        else:note=''
        for i,ax in enumerate(self.rawaxes):
            ax.clear();ax.set_ylabel(('BUS','Current','Collector')[i]+((' V',' A',' V')[i] if chosen else ' counts'))
            if 0<=idx<len(self.edges) and (not chosen or cal):
                count=(0,5,10,20)[self.persistence.currentIndex()]
                indices=persistence_indices(self.edges,idx,count,
                    (lambda j:self.selected_calibration(j)[0]) if chosen else None)
                for j in indices:
                    vals=[]
                    for row in self.edges[j][1]:
                        try:
                            vals.append((current(row[i],cal['current']) if i==1 else voltage(row[i],cal['fits']['bus' if i==0 else 'col'])) if chosen else row[i])
                        except (ValueError,KeyError,TypeError,ZeroDivisionError):vals.append(float('nan'))
                    ax.plot([(n-32)*2 for n in range(128)],vals,linewidth=1,color='tab:blue',alpha=1 if j==idx else .18)
                ax.axvline(0,linestyle=':',color='grey')
        self.rawaxes[-1].set_xlabel('Time from edge anchor (µs)')
        if self.serial and not requested:self.update_raw_note()
        else:self.raw_note.setText(f'{len(self.edges)} complete edge windows available; incomplete windows are not plotted.'+note)
        if idx<0 and self.follow_latest.isChecked():
            self.raw_note.setText('Waiting for a complete '+self.follow_edge.currentText().lower()+' capture.')
        self.rawcanvas.draw_idle()
    def draw_history(self,*_):
        self.ax.clear();name=self.metric.currentText()
        if self.history:
            end=self.history[-1][0];span=int(self.span.currentText())
            # Group by actual operation; do not invent gaps from unrelated operations.
            pts=[(t,d[name][0]) for t,d in self.history if t>=end-span and d[name][2] is not None]
            if pts:self.ax.plot([p[0] for p in pts],[float('nan') if p[1] is None else p[1] for p in pts],marker='.',markersize=2)
        self.ax.set_ylabel(name);self.ax.set_xlabel('Host time (s)');self.canvas.draw_idle()
    def render(self):
        now=time.monotonic();m=self.model
        pending=self.control.pending
        connected=bool(self.serial and not self.report)
        self.disable_button.setEnabled(connected and exact_pair(m) and not (pending and pending['op']==2))
        block=reduction_blocker(m,now) if connected else 'Connect to a live E43 pair'
        self.load_profile.setEnabled(not block and not pending)
        self.reduce_button.setEnabled(not block and not pending and self.profile_loaded)
        self.reduce_f.setEnabled(self.profile_loaded and not block and not pending)
        self.reduce_w.setEnabled(self.profile_loaded and not block and not pending)
        self.reduce_note.setText(block or ('Command pending' if pending else 'Load current profile, then decrease frequency and/or width.'))
        self.control_status.setText(self.control.message if connected else 'Historical: '+self.control.message if self.control.events else 'Connect to E43 for control')
        if connected and not exact_pair(m):self.control_status.setText('Control unavailable: exact E43 pair required • '+self.control.message)
        if self.report:
            d=self.report['final'];ws={int(k):(0,int(k),r['peer'],r['id'],*r['words']) for k,r in d.get('measurements',{}).items()}
            self.state.setText('OFFLINE REPORT — '+('complete' if self.report.get('complete') else 'incomplete')+'; historical status only')
            lim=d.get('limits') if 'limits' not in d.get('stale',[]) else None
            ws={k:w for k,w in ws.items() if k not in d.get('stale',[])}
        elif self.serial:
            d=m.data;good=m.compatible(now)
            s=d.get('status',{}) if m.fresh('status',now) else {}
            ws={k:w for k,w in m.messages.items() if good and m.fresh(k,now) and s}
            lim=d.get('limits') if good and s and m.fresh('limits',now) else None
            state=STATES[s['state']] if s and 0<=s['state']<len(STATES) else 'UNKNOWN'
            label=('E43 confirmed' if self.model.data['diag']['version']==0x020016 else 'E42 confirmed') if good and s else 'Awaiting compatible/fresh E42/E43 telemetry'
            self.state.setText(f'{label} | Main: {state} | Fault: {s.get("fault",NA)} | decode errors: {m.errors} | stream gaps: {m.gaps}')
            d={k:v for k,v in d.items() if m.fresh(k,now)}
            if not good:
                d={k:v for k,v in d.items() if k in ('hmi_dma','diag','status')}
        else:
            d={};ws={};lim=None;self.state.setText('Disconnected')
        fill(self.measure,[(k,fmt(v,u),pid) for k,(v,u,pid) in values(ws).items()])
        tele=d.get('tele') or {};nv=d.get('nv') or {};diag=d.get('diag') or {};hmi=d.get('hmi_dma') or {}
        self.config.setText(f'HMI FW: {version(hmi.get("version"))}  •  Main FW: {version(diag.get("version"))}  •  Caps: {diag.get("caps",NA)}\n'
            f'BUS (live): {fmt(tele["bus_mv"]/1000,"V") if tele.get("bus_mv") is not None else NA}  •  Configured frequency: {fmt(tele["freq"]/100,"Hz") if "freq" in tele else NA}  •  Width: {fmt(tele.get("width"),"µs")}  •  Capacitance: {fmt(nv.get("cap"),"µF")}\n'
            f'Actual measured width: {fmt(tele.get("measured_width"),"µs")}  •  Measured frequency: {fmt(tele["measured_freq"]/100,"Hz") if tele.get("measured_freq") is not None else NA}  •  Calibration mask: {nv.get("mask",NA)}  •  Generation: {nv.get("generation",NA)}')
        fill(self.limits,limit_rows(lim))
        self.limit_note.setText(f'Collector blanking: {lim["blank_us"]} µs • storage status: {lim["storage"]} • Main trip mask: 0x{lim["trip"]:X}' if lim else 'Limit telemetry unavailable / stale.')
        if self.tabs.currentIndex()==3:self.diag.setPlainText(json.dumps(dict(d, **({'gui_decode_errors':m.errors,'gui_stream_gaps':m.gaps,'gui_commands':list(self.control.events)} if self.serial else {'gui_commands':self.report.get('commands',[])} if self.report else {})),indent=2))
        if self.tabs.currentIndex()==0:self.draw_history()
        if self.tabs.currentIndex()==2 and self.raw_mode.currentIndex()==0:self.update_raw_note()
    def closeEvent(self,event):
        self.disconnect();event.accept()
