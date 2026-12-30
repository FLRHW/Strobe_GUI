import binascii
import struct
import unittest
from strobe_gui.e42_protocol import *

def wire(op,peer,ident,words,seq=1,boot=MAIN,uptime=100):
    p=struct.pack('<16I',MAGIC,op,peer,ident,*words)
    raw=struct.pack('<BBHII',0x34,64,seq,uptime,boot)+p
    raw+=struct.pack('<H',binascii.crc_hqx(raw,0xffff))
    out=bytearray([0]);i=0
    for b in raw:
        if b:out.append(b)
        else:out[i]=len(out)-i;i=len(out);out.append(0)
    out[i]=len(out)-i
    return bytes(out)+b'\0'

class E42Tests(unittest.TestCase):
    def test_persistence_matching(self):
        edges=[((1,1,1,True),[]),((1,1,2,False),[]),((2,1,3,True),[]),
               ((1,2,4,True),[]),((1,3,5,True),[])]
        self.assertEqual(persistence_indices(edges,4,0),[4])
        self.assertEqual(persistence_indices(edges,4,2),[3,4])
        self.assertEqual(persistence_indices(edges,4,5),[0,3,4])
        self.assertEqual(persistence_indices(edges,4,5,lambda i: i!=3),[0,4])
    def test_e43_contract(self):
        m=Model()
        m.feed(b'\0'+wire(16,7,0,[1]*12),1)
        m.feed(wire(29,7,0,[0]*8+[0x020016|255<<24,0x3901<<16,0,0],2),2)
        m.feed(wire(39,7,0x02011c,[0]*12,boot=USB),2)
        self.assertTrue(m.compatible(2))
    def test_frame_and_fragmentation(self):
        m=Model()
        status=wire(16,7,0,[1,0,0,1,0,0,1,0,0,0,1,0])
        m.feed(b'garbage\0'+status[:9],1);m.feed(status[9:],1)
        self.assertEqual(m.data['status']['state'],1)
        self.assertEqual(m.peer,7)
        self.assertTrue(m.fresh('status',2));self.assertFalse(m.fresh('status',4))
        b=bytearray(status);b[10]^=1
        m.feed(b,2);self.assertEqual(m.errors,1)
    def test_peer_and_flags(self):
        m=Model()
        m.feed(b'\0'+wire(16,7,0,[1]*12),1)
        m.feed(wire(25,7,9,[4,15,4000,1000,123,150,0,0,0,0,0,0],2),2)
        self.assertEqual(values(m.messages)['Cap ΔE'][0],.15)
        self.assertEqual(values(m.messages)['BUS pre'][0],400)
        self.assertIsNone(values(m.messages)['Lamp E'][0])
        m.feed(wire(16,8,0,[1]*12,3),3)
        self.assertFalse(m.messages)
    def test_limit_policy(self):
        w=[MAGIC,37,1,1,100,200,1|8<<28|15<<3,1|10<<2,16,4,2,1,0,16,0,0]
        d=unpack_limits(w)
        self.assertEqual(d['col_dv'],15)
        self.assertEqual(d['blank_us'],10)
        self.assertEqual(limit_rows(d)[3],('Collector ON','1.5 V','WARN','ACTIVE, TRIP'))
        d['col_dv']=0
        self.assertEqual(limit_rows(d)[3][2],'OFF')
    def test_vce_and_invalid(self):
        w=(MAGIC,28,7,12,8|(17<<16),0,99,888,0,0,0,0,0,0,0,0)
        self.assertEqual(values({28:w})['VCE ON'][0],1.7)
        self.assertIsNone(values({28:w})['VCOL OFF'][0])
    def test_edges(self):
        chunks=[dict(peer=1,pulse_id=2,capture_id=3,rising=True,anchor_scan=10,pre_scans=32,total_scans=128,offset=i,samples=[[1,2,3]]*min(15,128-i)) for i in range(0,128,15)]
        self.assertEqual(len(complete_edges(chunks)),1)
        self.assertEqual(complete_edges(chunks[:-1]),[])
        self.assertEqual(complete_edges(chunks+[chunks[0]]),[])
    def test_contract(self):
        m=Model()
        m.feed(b'\0'+wire(16,7,0,[1]*12),1)
        m.feed(wire(29,7,0,[0]*8+[MAIN_VERSION|255<<24,0x3901<<16,0,0],2),2)
        m.feed(wire(39,7,HMI_VERSION,[0]*12,boot=USB),2)
        self.assertTrue(m.compatible(2))
        self.assertFalse(m.compatible(5))

    def test_sequence_gap_keeps_complete_edge_and_peer_change_clears(self):
        m=Model()
        m.feed(b'\0'+wire(16,7,0,[1]*12),1)
        chunks=[dict(peer=7,pulse_id=2,capture_id=3,rising=True,anchor_scan=10,pre_scans=32,total_scans=128,offset=i,samples=[[1,2,3]]*min(15,128-i),host_s=1) for i in range(0,128,15)]
        m.chunks.extend(chunks)
        m.chunks.append(dict(chunks[0],capture_id=4,rising=False))
        m.feed(wire(16,7,0,[1]*12,seq=3),2)
        self.assertEqual(m.gaps,1)
        self.assertEqual(len(complete_edges(m.chunks)),1)
        self.assertEqual(len(m.chunks),10)
        m.feed(wire(16,8,0,[1]*12,seq=4),3)
        self.assertEqual(len(m.chunks),0)

    def test_saved_calibration_chunks_and_generation(self):
        m=Model();m.feed(b'\0'+wire(16,7,0,[1]*12),1)
        nv=[2,7,3,0,0,0,5,0,0,1,0,0]
        m.feed(wire(20,7,0,nv,seq=2),1)
        # One saved chunk per voltage channel, plus current scale metadata.
        m.feed(wire(22,7,3,[17,2,1,0,0,0,2000000,500000,0,0,0,0],seq=3),1)
        m.feed(wire(22,7,3,[20,2,1,0,0,0,2000000,400000,0,0,0,0],seq=4),1)
        m.feed(wire(23,7,0,[3,0,0,0,0,0,0,0,0,0,0,0],seq=5),1)
        cal=m.cal_records[(7,3)]
        self.assertEqual(voltage(1000,cal['fits']['bus']),250)
        self.assertEqual(voltage(1000,cal['fits']['col']),200)
        self.assertAlmostEqual(current(100,cal['current']),100*44/273)
        k=(7,12,23,True)
        chunk=dict(peer=7,pulse_id=12,capture_id=23,rising=True,cal_generation=3)
        self.assertEqual(calibration_for_edge(m.cal_records,edge_generations([chunk]),k),cal)
        self.assertIsNone(calibration_for_edge(m.cal_records,edge_generations([chunk,dict(chunk,cal_generation=4)]),k))
        self.assertEqual(m.snapshot(1)['calibration_records'][0]['generation'],3)
        # A preview must not replace a saved fit.
        m.feed(wire(22,7,99,[25,2,1,0,0,0,2000000,1000,0,0,0,0],seq=6),1)
        self.assertEqual(m.cal_records[(7,3)],cal)
        m.feed(wire(20,7,0,[2,7,4]+nv[3:],seq=7),1)
        self.assertNotIn((7,4),m.cal_records)

    def test_jsonl_calibration_roundtrip(self):
        import tempfile
        from pathlib import Path
        cal=dict(mask=7,generation=3)
        chunk=dict(peer=7,pulse_id=12,capture_id=23,rising=True,cal_generation=3)
        entry=dict(peer=7,generation=3,record=cal)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'test.jsonl'
            row=dict(telemetry=dict(calibration_records=[entry],nv=dict(peer=7,generation=3,mask=7,cap=2)),capture_chunks=[chunk])
            path.write_text(json.dumps(row)+'\n'+json.dumps(dict(telemetry={},capture_chunks=[]))+'\n')
            r=read_report(path)
            self.assertEqual(report_calibration(r,7,(7,12,23,True)),cal)
            self.assertIsNone(report_calibration(r,8,(8,12,23,True)))
