import os
import pty
import tempfile
import unittest
from pathlib import Path
from strobe_gui.protocol import decode, encode, ProtocolError, LineDecoder, sample_age_ms, SNAPSHOT_FIELDS, DIAG_FIELDS
from strobe_gui.simulator import Simulator
from strobe_gui.transport import SerialTransport
from strobe_gui.history import History, CsvLog

class Tests(unittest.TestCase):
    def test_schema(self):
        self.assertEqual(len(SNAPSHOT_FIELDS),44)
        self.assertEqual(len(DIAG_FIELDS),35)
        s=Simulator(); record=s.snapshot(); self.assertEqual(record.kind,'HMI2')
        self.assertEqual(record.values['bus_mv'],600000)
        self.assertEqual(sample_age_ms(record.values,0),50)
        self.assertIsNone(sample_age_ms(record.values,6))
        self.assertEqual(s.info().values['hmi_patch'],3)
        self.assertEqual(s.diag().values['telemetry_rate'],20)

    def test_stream_fragmentation(self):
        p=LineDecoder(); s=Simulator(); a=encode('HMI2',s.snapshot().values); b=encode('INFO2',s.info().values)
        self.assertEqual(p.feed(a[:17]),[])
        self.assertEqual([r.kind for r in p.feed(a[17:]+b)],['HMI2','INFO2'])
        self.assertEqual(p.feed(b'X'*700+b'\nINVALID\n'),[])
        self.assertEqual(p.errors,2)
        self.assertEqual(len(p.feed(a)),1)

    def test_invalid_records(self):
        d=Simulator().snapshot().values
        d['valid_mask']=0
        with self.assertRaises(ProtocolError):decode(encode('HMI2',d))
        with self.assertRaises(ProtocolError):decode(b'HMI2,1,2')
        with self.assertRaises(ProtocolError):decode(b'\xff')
        d=Simulator().snapshot().values; d['bus_mv']=2**32
        with self.assertRaises(ProtocolError):decode(encode('HMI2',d))

    def test_history_and_log(self):
        s=Simulator(); h=History(limit=3); d=s.snapshot().values
        h.add(0,d); h.add(1,d); self.assertEqual(len(h.data[0]),1)
        h.add(2,s.snapshot().values); self.assertEqual(len(h.data[0]),2)
        h.gap(3); self.assertEqual(len(h.data[0]),3)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'record.csv'; log=CsvLog(p,'DEMO'); log.add(d); log.close()
            self.assertIn('DEMO',p.read_text()); self.assertIn('record_seq',p.read_text())
            with self.assertRaises(FileExistsError):CsvLog(p,'USB')

    def test_linux_pseudo_terminal(self):
        master,slave=pty.openpty(); t=SerialTransport(os.ttyname(slave))
        try:
            t.send('STREAM START'); t.poll(); self.assertEqual(os.read(master,256),b'STREAM START\n')
            with self.assertRaises(ValueError):t.send('ARM')
            line=encode('HMI2',Simulator().snapshot().values)
            os.write(master,line[:15]); self.assertEqual(t.poll(),[])
            os.write(master,line[15:]); self.assertEqual(t.poll()[0].kind,'HMI2')
        finally:t.close();os.close(master);os.close(slave)

if __name__=='__main__':unittest.main()
