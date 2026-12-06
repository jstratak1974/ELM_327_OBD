import unittest, socketserver, threading
from obd_core import *

class MockELM(socketserver.StreamRequestHandler):
    def handle(self):
        buf=b''
        while True:
            b=self.request.recv(1024)
            if not b: return
            buf+=b
            while b'\r' in buf:
                c,buf=buf.split(b'\r',1); c=c.decode(); replies={'ATZ':'ELM327 v1.5','ATDPN':'A6','ATDP':'ISO 15765-4 CAN','0100':'41 00 BE 3E B8 13','0120':'41 20 80 00 00 01','0140':'41 40 40 00 00 00','010C':'41 0C 1A F8','010D':'41 0D 32','0105':'41 05 80','0142':'41 42 36 B0','020C00':'42 0C 00 0F A0','03':'43 02 03 01 01 71','07':'47 00','0A':'4A 01 03 01','04':'44','0101':'41 01 82 07 65 20','0902':'014\r0: 49 02 01 54 45 53\r1: 54 56 41 4E 31 32 33\r2: 34 35 36 37 38 39 30','ATRV':'14.2V'}
                reply=replies.get(c,'OK' if c.startswith('AT') else 'NO DATA'); self.request.sendall((reply+'\r>').encode())

class Tests(unittest.TestCase):
    def test_decoders(self):
        self.assertEqual(PIDS[0x0C].fn(bytes.fromhex('1AF8')),1726)
        self.assertEqual(PIDS[0x05].fn(bytes([128])),88)
        self.assertEqual(PIDS[0x42].fn(bytes.fromhex('36B0')),14)
        self.assertEqual(dtcs('43 02 03 01 01 71',3,True),['P0171','P0301'])
        self.assertEqual(dtcs('43 03 01 01 71 00 00',3,False),['P0171','P0301'])
        self.assertEqual(dtcs('43 01 C1 00',3,True),['U0100'])
        self.assertEqual(dtcs('43 00',3,True),[])
        self.assertEqual(dtcs('008\r0: 43 03 01 71 03 01\r1: 04 20',3,True),['P0171','P0301','P0420'])
        with self.assertRaises(ProtocolError): dtcs('NO DATA',3,True)
        with self.assertRaises(ProtocolError): dtcs('43 02 01 71',3,True)
        with self.assertRaises(ProtocolError): payloads('008\r0: 43 03 01 71 03 01\r2: 04 20')
        m=readiness(bytes.fromhex('82076520')); self.assertTrue(m[0]); self.assertEqual(m[1],2); self.assertIn(('Oxygen sensor','Incomplete'),m[3])
    def test_tcp(self):
        with socketserver.TCPServer(('127.0.0.1',0),MockELM) as server:
            th=threading.Thread(target=server.serve_forever,daemon=True); th.start()
            c=ELM('Wi-Fi TCP','127.0.0.1',server.server_address[1],lambda s:None)
            try:
                self.assertIn(0x0C,c.initialize()); self.assertTrue(c.can); self.assertEqual(c.read_pid(0x0C),1726); self.assertEqual(c.read_pid(0x0C,True),1000); self.assertEqual(c.faults(3),['P0171','P0301']); self.assertEqual(c.faults(7),[]); self.assertEqual(c.voltage(),14.2); self.assertTrue(c.monitor()[0][0]); self.assertEqual(c.vin(),"TESTVAN1234567890"); c.clear()
            finally: c.close(); server.shutdown(); th.join()
    def test_simulator(self):
        c=Simulator(lambda s:None); self.assertIn(0x0C,c.initialize()); self.assertTrue(c.faults(3)); c.clear(); self.assertEqual(c.faults(3),[]); self.assertEqual(c.faults(10),['P0301'])
if __name__=='__main__': unittest.main()
