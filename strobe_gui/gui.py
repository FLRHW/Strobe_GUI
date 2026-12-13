"""Qt desktop draft. The USB endpoint is read-only with respect to the strobe."""
import glob
import time
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QGridLayout, QLabel, QPushButton, QComboBox, QTabWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QFileDialog, QMessageBox)
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from .protocol import METRICS, REQUEST_KEYS, CONFIG_KEYS, ACK, OUTPUT, sample_age_ms
from .transport import SerialTransport
from .simulator import Simulator
from .history import History, CsvLog

NA = '—'

def show_value(v):
    return NA if v is None else str(v)

def table(headers, rows):
    t = QTableWidget(len(rows),len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.verticalHeader().hide()
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    for i,row in enumerate(rows):
        for j,value in enumerate(row):
            t.setItem(i,j,QTableWidgetItem(str(value)))
    return t

class MainWindow(QMainWindow):
    def __init__(self, port):
        super().__init__()
        self.setWindowTitle('Strobe Monitor — read-only draft')
        self.resize(1050,760)
        self.serial = self.demo = self.log = self.latest = None
        self.info = {}; self.diag = {}
        self.history = History()
        self.origin = time.monotonic(); self.last_rx = self.last_query = self.last_lease = self.last_demo = 0
        self.last_plot = 0
        self.paused = False
        root = QWidget(); self.setCentralWidget(root); layout = QVBoxLayout(root)
        bar = QHBoxLayout(); layout.addLayout(bar)
        self.port = QComboBox(); self.port.setEditable(True)
        self.port.addItems(sorted(set([port,*glob.glob('/dev/ttyACM*'),*glob.glob('/dev/ttyUSB*')])))
        self.port.setCurrentText(port)
        refresh = QPushButton('Refresh ports'); refresh.clicked.connect(self.refresh_ports)
        self.connect_button = QPushButton('Connect'); self.connect_button.clicked.connect(self.toggle_connect)
        self.demo_button = QPushButton('Demo'); self.demo_button.clicked.connect(self.start_demo)
        self.state = QLabel('Disconnected'); self.state.setStyleSheet('font-weight:bold')
        for w in (QLabel('USB port:'),self.port,refresh,self.connect_button,self.demo_button,self.state): bar.addWidget(w)
        self.banner = QLabel('READ-ONLY MONITOR • Output state unavailable until reported • Not a safety indicator')
        layout.addWidget(self.banner)
        self.tabs = QTabWidget(); layout.addWidget(self.tabs)
        live=QWidget(); ll=QVBoxLayout(live); grid=QGridLayout(); ll.addLayout(grid)
        self.tiles=[]
        for i,(_,name,unit,_) in enumerate(METRICS):
            tile=QLabel(f'{name}\n{NA} {unit}'); tile.setMinimumHeight(55)
            tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tile.setStyleSheet('border:1px solid palette(mid); padding:6px; font-size:15px')
            grid.addWidget(tile,i//4,i%4); self.tiles.append(tile)
        controls=QHBoxLayout(); ll.addLayout(controls)
        self.metric=QComboBox(); self.metric.addItems([m[1] for m in METRICS])
        self.span=QComboBox(); self.span.addItems(['10','60','300']); self.span.setCurrentText('60')
        self.pause_button=QPushButton('Pause graph'); self.pause_button.clicked.connect(self.pause)
        for w in (QLabel('Plot:'),self.metric,QLabel('Window (s):'),self.span,self.pause_button): controls.addWidget(w)
        self.figure=Figure(figsize=(8,3),layout='tight'); self.canvas=FigureCanvasQTAgg(self.figure)
        self.axes=self.figure.add_subplot(111); ll.addWidget(self.canvas,1)
        self.plot_note=QLabel('New reported acquisition generations only; host arrival time, not waveform capture.'); ll.addWidget(self.plot_note)
        self.tabs.addTab(live,'Measurements')
        cfg=QWidget(); cl=QVBoxLayout(cfg)
        self.config=table(('Parameter','Requested','Reported configuration'),[(n,NA,NA) for n in ('Width (µs)','Frequency (Hz)','Supply (V)','Capacitance (µF)')]); cl.addWidget(self.config)
        self.config_status=QLabel('Configuration: UNKNOWN\nOutput: UNKNOWN\nFault mask: unavailable\nDrive count: unavailable'); cl.addWidget(self.config_status)
        self.tabs.addTab(cfg,'Configuration')
        diagnostic=QWidget(); dl=QVBoxLayout(diagnostic)
        self.diag_table=table(('Diagnostic','Value'),[]); dl.addWidget(self.diag_table)
        self.tabs.addTab(diagnostic,'Diagnostics')
        logging=QWidget(); gl=QVBoxLayout(logging)
        self.log_button=QPushButton('Start CSV logging'); self.log_button.clicked.connect(self.toggle_log)
        self.log_status=QLabel('Not logging'); gl.addWidget(self.log_button); gl.addWidget(self.log_status)
        gl.addWidget(QLabel('All HMI2 snapshots: raw integers, validity/provenance, timestamps and generations.\nDuplicate acquisitions remain identifiable in the CSV. Demo records are explicitly labelled.')); gl.addStretch()
        self.tabs.addTab(logging,'Logging')
        self.timer=QTimer(self); self.timer.timeout.connect(self.tick); self.timer.start(25)

    def refresh_ports(self):
        current=self.port.currentText(); self.port.clear(); self.port.addItems(sorted(set([current,*glob.glob('/dev/ttyACM*'),*glob.glob('/dev/ttyUSB*')]))); self.port.setCurrentText(current)

    def reset_session(self):
        self.stop_log()
        self.latest=None; self.info={}; self.diag={}; self.history=History()
        self.origin=time.monotonic(); self.last_rx=0; self.last_query=0; self.last_lease=0; self.last_demo=0
        self.render(None); self.render_diag(); self.draw_plot()

    def disconnect(self):
        if self.serial:
            try:
                self.serial.send('STREAM STOP'); self.serial.poll()
            except OSError:
                pass
            self.serial.close()
        self.serial=None; self.demo=None; self.reset_session()
        self.connect_button.setText('Connect'); self.state.setText('Disconnected')

    def toggle_connect(self):
        if self.serial:
            self.disconnect(); return
        self.disconnect()
        try:
            self.serial=SerialTransport(self.port.currentText().strip())
            self.serial.send('STREAM START'); self.serial.send('INFO'); self.serial.send('DIAG')
            self.last_lease=self.last_query=time.monotonic()
            self.connect_button.setText('Disconnect'); self.state.setText('USB open — awaiting HMI2')
        except OSError as exc:
            self.disconnect(); QMessageBox.warning(self,'Serial connection',str(exc))

    def start_demo(self):
        self.disconnect(); self.demo=Simulator(); self.state.setText('DEMO — no hardware'); self.connect_button.setText('Connect')

    def pause(self):
        self.paused=not self.paused; self.pause_button.setText('Resume graph' if self.paused else 'Pause graph')

    def toggle_log(self):
        if self.log:
            self.stop_log(); return
        if not (self.serial or self.demo):
            QMessageBox.information(self,'Logging','Connect or start demo first.'); return
        path,_=QFileDialog.getSaveFileName(self,'Create a new CSV file','strobe.csv','CSV (*.csv)')
        if not path:return
        try:
            self.log=CsvLog(path,'DEMO' if self.demo else 'USB'); self.log_button.setText('Stop CSV logging'); self.log_status.setText(path)
        except OSError as exc:
            QMessageBox.warning(self,'Logging',f'Cannot create new file: {exc}')

    def stop_log(self):
        if self.log:
            try:self.log.close()
            except OSError as exc:self.log_status.setText(f'Logging error: {exc}')
            else:self.log_status.setText(f'Saved {self.log.rows} snapshots')
            self.log=None
        self.log_button.setText('Start CSV logging')

    def accept(self, record, now):
        d=record.values
        if record.kind=='HMI2':
            self.latest=d; self.last_rx=now; self.history.add(now-self.origin,d)
            if self.log:
                try:self.log.add(d)
                except OSError as exc:
                    self.stop_log(); self.log_status.setText(f'Logging failed: {exc}')
            self.render(d)
        elif record.kind=='INFO2':self.info=d; self.render_diag()
        elif record.kind=='DIAG2':self.diag=d; self.render_diag()

    def tick(self):
        now=time.monotonic()
        try:
            if self.serial:
                if now-self.last_lease>=2:
                    self.serial.send('STREAM START'); self.last_lease=now
                if now-self.last_query>=1:
                    self.serial.send('INFO'); self.serial.send('DIAG'); self.last_query=now
                for record in self.serial.poll(): self.accept(record,now)
                if self.last_rx and now-self.last_rx>1.5:
                    self.last_rx=0; self.latest=None; self.history.gap(now-self.origin); self.render(None); self.state.setText('USB open — telemetry stale'); self.info={}; self.diag={}; self.render_diag()
                elif self.latest:self.state.setText('USB streaming' if self.latest['recent'] else 'USB alive — main telemetry unavailable')
            elif self.demo and now-self.last_demo>=0.05:
                self.last_demo=now; self.accept(self.demo.snapshot(),now)
                if now-self.last_query>=1:
                    self.accept(self.demo.info(),now); self.accept(self.demo.diag(),now); self.last_query=now
        except OSError as exc:
            self.disconnect(); self.state.setText(f'USB disconnected: {exc}')
        if now-self.last_plot>=0.25 and not self.paused:
            self.last_plot=now; self.draw_plot()

    def render(self,d):
        for i,(k,name,unit,divisor) in enumerate(METRICS):
            v=d[k] if d else None
            tags=[]
            if self.demo:tags.append('DEMO')
            if v is not None:
                if d['sim_mask']&(1<<i):tags.append('SIM')
                if d['est_mask']&(1<<i):tags.append('EST')
                age=sample_age_ms(d,i)
                if age is not None:tags.append(f'{age/1000:.2f} s old')
                if d['recovering']:tags.append('RECOVERING')
            fmt=NA if v is None else f'{v/divisor:.{0 if divisor==1 else 2 if divisor==100 else 3}f}'
            self.tiles[i].setText(f'{name}\n{fmt} {unit}'+ ('\n'+' · '.join(tags) if tags else ''))
            self.tiles[i].setStyleSheet('border:1px solid palette(mid);padding:6px;font-size:14px;'+('color:#b88700;' if 'SIM' in tags or 'RECOVERING' in tags else ''))
        for i,(r,c) in enumerate(zip(REQUEST_KEYS,CONFIG_KEYS)):
            for j,k in enumerate((r,c),1):
                value=d[k] if d else None
                self.config.item(i,j).setText(NA if value is None else f'{value/100:.2f}' if i==1 else str(value))
        if d:
            state=OUTPUT.get(d['output_state'],'UNKNOWN')
            fault=NA if d['fault_mask'] is None else f"{d['fault_mask']:04X}H"
            self.config_status.setText(f"Configuration: {ACK[d['ack']]}\nOutput: {state}\nFault mask: {fault}\nDrive count: {show_value(d['drive_count'])}\nParameter lock: {'ON' if d['locked'] else 'OFF'}")
        else:self.config_status.setText('Configuration: UNKNOWN\nOutput: UNKNOWN\nFault mask: unavailable\nDrive count: unavailable')

    def render_diag(self):
        rows=[]
        for group,fields in (('Firmware',self.info),('Diagnostic',self.diag)):
            for k,v in fields.items():
                val=f'{v:04X}H' if v is not None and k in ('hmi_reset','main_reset','main_caps') else show_value(v)
                rows.append((f'{group}: {k}',val))
        if self.serial:rows.append(('Host malformed records',str(self.serial.decoder.errors)))
        self.diag_table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            for j,value in enumerate(row):self.diag_table.setItem(i,j,QTableWidgetItem(value))

    def draw_plot(self):
        i=self.metric.currentIndex(); _,name,unit,divisor=METRICS[i]
        self.axes.clear(); now=time.monotonic()-self.origin; span=int(self.span.currentText()); start=max(0,now-span)
        points=[p for p in self.history.data[i] if p[0]>=start]
        for simulated,color,label in ((False,'tab:blue','Reported'),(True,'tab:orange','SIM')):
            if any(p[2]==simulated for p in points):
                self.axes.plot([p[0] for p in points],[p[1]/divisor if p[2]==simulated else float('nan') for p in points],color=color,label=label,marker='.',markersize=2,linewidth=1)
        self.axes.set_xlim(start,max(start+1,now)); self.axes.set_xlabel('Host arrival time (s)'); self.axes.set_ylabel(f'{name} ({unit})'); self.axes.grid(alpha=.25)
        if points:self.axes.legend(loc='best')
        self.canvas.draw_idle()

    def closeEvent(self,event):
        self.timer.stop(); self.disconnect(); event.accept()
