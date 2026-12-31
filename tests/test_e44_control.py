import unittest
from strobe_gui.e42_protocol import Model,MAIN,USB
from strobe_gui.e44_control import Controller,command_bytes,exact_pair,reduction_blocker
from test_e42 import wire

class FakePort:
    def __init__(self):self.sent=[]
    def control(self,tag,target):self.sent.append(command_bytes(tag,target))

def model(now=10):
    m=Model()
    m.feed(b'\0'+wire(16,7,0,[3,0,0,1,0,0,100,5,5,4,0,9]),now)
    m.feed(wire(29,7,0,[0]*8+[0x020016|255<<24,0x3901<<16,0,0],2),now)
    m.feed(wire(39,7,0x02011c,[0]*12,boot=USB),now)
    m.data['tele']=dict(freq=100,width=20,accepted=True)
    m.at['tele']=now
    return m

def ack(m,c,now,tag=None,op=None,result=0,f=50,w=10,peer=7):
    p=c.pending
    m.feed(wire(45,peer,0,[p['tag'] if tag is None else tag,p['op'] if op is None else op,result,f,w]+[0]*7,boot=USB),now)

class ControlTests(unittest.TestCase):
    def setUp(self):
        self.m=model();self.p=FakePort();self.c=Controller()
    def test_command_strict(self):
        self.assertEqual(command_bytes(1,(29999,1650)),b'R42 1 29999 1650\n')
        self.assertEqual(command_bytes(1),b'D42 1\n')
        for target in ((30000,10),(29999,1651),(5,800001),(5.0,10),(0,10)):
            with self.assertRaises(ValueError):command_bytes(1,target)
        with self.assertRaises(ValueError):command_bytes(0)
    def test_reduction_and_confirm(self):
        self.c.start(self.m,self.p,10,(50,10))
        self.assertEqual(len(self.p.sent),1)
        ack(self.m,self.c,10.1,tag=0);self.c.update(self.m,10.1)
        self.assertFalse(self.c.pending['ack'])
        ack(self.m,self.c,10.2);self.c.update(self.m,10.2)
        self.assertTrue(self.c.pending['ack'])
        self.m.data['tele'].update(freq=50,width=10)
        self.m.at.update(tele=10.3,status=10.3)
        self.c.update(self.m,10.3)
        self.assertIsNone(self.c.pending);self.assertIn('confirmed reduced',self.c.message)
        self.assertEqual(len(self.p.sent),1)
    def test_stale_and_increase_denied(self):
        for target in ((101,10),(50,21),(100,20)):
            with self.assertRaises(ValueError):self.c.start(self.m,self.p,10,target)
        with self.assertRaises(ValueError):self.c.start(self.m,self.p,13,(50,10))
        self.assertFalse(self.p.sent)
        self.m.data['diag']['version']=0x020015
        self.assertFalse(exact_pair(self.m))
        with self.assertRaises(ValueError):self.c.start(self.m,self.p,10,None)
    def test_denied_and_no_retry(self):
        self.c.start(self.m,self.p,10,(50,10))
        ack(self.m,self.c,10.1,result=2);self.c.update(self.m,10.1)
        self.assertIsNone(self.c.pending);self.assertIn('locked',self.c.message)
        self.c.update(self.m,20);self.assertEqual(len(self.p.sent),1)
    def test_disable_supersedes_and_checks_fresh_counts(self):
        self.c.start(self.m,self.p,10,(50,10))
        self.c.start(self.m,self.p,10.1)
        self.assertEqual(len(self.p.sent),2)
        self.assertTrue(self.p.sent[-1].startswith(b'D42 '))
        ack(self.m,self.c,10.2);self.c.update(self.m,10.2)
        self.m.data['status'].update(state=1,pin_low=1,pulses=5)
        self.m.at['status']=10.3;self.c.update(self.m,10.3)
        self.c.update(self.m,11.4) # old snapshot alone is insufficient
        self.assertIsNotNone(self.c.pending)
        self.m.at['status']=11.4;self.c.update(self.m,11.4)
        self.assertIsNone(self.c.pending);self.assertIn('pulse count stable',self.c.message)
    def test_disable_available_on_fault_and_stale(self):
        self.m.data['status'].update(state=5,fault=4)
        self.c.start(self.m,self.p,14)
        self.assertEqual(len(self.p.sent),1)
        self.c.update(self.m,18)
        self.assertIsNone(self.c.pending);self.assertIn('UNCONFIRMED',self.c.message)
    def test_session_and_errors(self):
        self.c.start(self.m,self.p,10,(50,10));self.m.gaps+=1;self.c.update(self.m,10.2)
        self.assertIsNone(self.c.pending);self.assertIn('UNCONFIRMED',self.c.message)
        self.c.start(self.m,self.p,10.3);self.m.clear_data();self.c.update(self.m,10.4)
        self.assertIsNone(self.c.pending);self.assertIn('session changed',self.c.message)
    def test_disconnect(self):
        self.c.start(self.m,self.p,10);self.c.disconnected(10.1)
        self.assertIsNone(self.c.pending);self.assertIn('disconnected',self.c.message)
    def test_wrong_peer_and_wrong_target(self):
        self.c.start(self.m,self.p,10,(50,10))
        ack(self.m,self.c,10.1,peer=8);self.c.update(self.m,10.1)
        self.assertFalse(self.c.pending['ack'])
        ack(self.m,self.c,10.2,w=11);self.c.update(self.m,10.2)
        self.assertIsNone(self.c.pending);self.assertIn('target mismatch',self.c.message)
    def test_low_rate_confirmation_wait(self):
        self.c.start(self.m,self.p,10,(5,10))
        ack(self.m,self.c,10.1,f=5);self.c.update(self.m,10.1)
        self.m.at.update(diag=19,hmi_dma=19,status=19,tele=19)
        self.c.update(self.m,19)
        self.assertIsNotNone(self.c.pending)
        self.m.at.update(diag=35,hmi_dma=35,status=35,tele=35)
        self.c.update(self.m,35)
        self.assertIsNone(self.c.pending);self.assertIn('timed out',self.c.message)
