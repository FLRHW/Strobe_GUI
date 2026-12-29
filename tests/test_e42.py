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
