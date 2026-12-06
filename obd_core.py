"""Generic SAE J1979 OBD-II over ELM327. No proprietary ECU writes."""
import re, socket, time, math
from dataclasses import dataclass

@dataclass(frozen=True)
class PID:
    name: str
    unit: str
    n: int
    fn: object

def word(b): return b[0]*256+b[1]
def pct(b): return b[0]*100/255
def temp(b): return b[0]-40
def trim(b): return (b[0]-128)*100/128
PIDS = {
  0x0C: PID('Engine speed','rpm',2,lambda b:word(b)/4),
  0x0D: PID('Vehicle speed','km/h',1,lambda b:b[0]),
  0x05: PID('Coolant temperature','°C',1,temp),
  0x04: PID('Calculated engine load','%',1,pct),
  0x11: PID('Throttle position','%',1,pct),
  0x0B: PID('Intake manifold absolute pressure','kPa',1,lambda b:b[0]),
  0x0F: PID('Intake air temperature','°C',1,temp),
  0x10: PID('Mass air flow','g/s',2,lambda b:word(b)/100),
  0x06: PID('Short fuel trim bank 1','%',1,trim),
  0x07: PID('Long fuel trim bank 1','%',1,trim),
  0x08: PID('Short fuel trim bank 2','%',1,trim),
  0x09: PID('Long fuel trim bank 2','%',1,trim),
  0x0E: PID('Ignition timing advance','°',1,lambda b:b[0]/2-64),
  0x0A: PID('Fuel pressure (gauge)','kPa',1,lambda b:b[0]*3),
  0x1F: PID('Engine run time','s',2,word),
  0x21: PID('Distance with MIL on','km',2,word),
  0x22: PID('Fuel rail pressure relative to manifold','kPa',2,lambda b:word(b)*.079),
  0x23: PID('Fuel rail gauge pressure','kPa',2,lambda b:word(b)*10),
  0x2F: PID('Fuel tank level','%',1,pct),
  0x31: PID('Distance since DTC clear','km',2,word),
  0x33: PID('Barometric pressure','kPa',1,lambda b:b[0]),
  0x42: PID('ECU supply voltage','V',2,lambda b:word(b)/1000),
  0x43: PID('Absolute engine load','%',2,lambda b:word(b)*100/255),
  0x44: PID('Commanded equivalence ratio','ratio',2,lambda b:word(b)/32768),
  0x45: PID('Relative throttle position','%',1,pct),
  0x46: PID('Ambient air temperature','°C',1,temp),
  0x49: PID('Accelerator pedal position D','%',1,pct),
  0x4A: PID('Accelerator pedal position E','%',1,pct),
  0x52: PID('Ethanol fuel percentage','%',1,pct),
  0x59: PID('Fuel rail absolute pressure','kPa',2,lambda b:word(b)*10),
  0x5C: PID('Engine oil temperature','°C',1,temp),
  0x5E: PID('Engine fuel rate','L/h',2,lambda b:word(b)/20),
  0x3C: PID('Catalyst temperature B1S1','°C',2,lambda b:word(b)/10-40),
  0x14: PID('Oxygen sensor B1S1 voltage','V',2,lambda b:b[0]/200),
  0x15: PID('Oxygen sensor B1S2 voltage','V',2,lambda b:b[0]/200),
}
DTC = {'P0100':'Mass air flow circuit','P0101':'Mass air flow range/performance','P0102':'Mass air flow circuit low','P0103':'Mass air flow circuit high','P0106':'MAP/barometric pressure range/performance','P0113':'Intake air temperature circuit high','P0116':'Coolant temperature range/performance','P0128':'Coolant temperature below thermostat regulating temperature','P0130':'Oxygen sensor circuit B1S1','P0133':'Oxygen sensor slow response B1S1','P0135':'Oxygen sensor heater circuit B1S1','P0171':'System too lean bank 1','P0172':'System too rich bank 1','P0174':'System too lean bank 2','P0201':'Injector circuit cylinder 1','P0299':'Turbo/supercharger underboost','P0234':'Turbo/supercharger overboost','P0300':'Random/multiple cylinder misfire','P0325':'Knock sensor 1 circuit','P0335':'Crankshaft position sensor A circuit','P0340':'Camshaft position sensor A circuit','P0401':'EGR flow insufficient','P0420':'Catalyst efficiency below threshold bank 1','P0430':'Catalyst efficiency below threshold bank 2','P0440':'Evaporative emission system fault','P0442':'EVAP small leak','P0455':'EVAP large leak','P0500':'Vehicle speed sensor fault','P0562':'System voltage low','P0606':'ECM/PCM processor fault','P0700':'Transmission control system MIL request','U0100':'Lost communication with ECM/PCM','U0121':'Lost communication with ABS control module'}
for i in range(1,13): DTC[f'P03{i:02d}']=f'Cylinder {i} misfire detected'

class ProtocolError(Exception): pass
class LinkError(Exception): pass

class Transport:
    def __init__(self, mode, address, number):
        self.sock=None; self.ser=None
        if mode=='Wi-Fi TCP':
            self.sock=socket.create_connection((address,number),timeout=5); self.sock.settimeout(.2)
        else:
            import serial
            self.ser=serial.Serial(address,number,timeout=.2,write_timeout=2)
    def write(self,b):
        if self.sock: self.sock.sendall(b)
        else: self.ser.write(b)
    def read(self):
        if self.sock:
            try:
                b=self.sock.recv(4096)
                if not b: raise LinkError('TCP connection closed')
                return b
            except socket.timeout: return b''
        return self.ser.read(max(1,min(self.ser.in_waiting,4096)))
    def close(self):
        if self.sock: self.sock.close()
        if self.ser: self.ser.close()

# Header-off ELM auto-formatting: plain lines, or length + 0:/1:/... blocks.
# Reject interleaved/incomplete blocks rather than inventing a code or VIN.
def payloads(raw):
    out=[]; block=None; length=None; index=0
    for line in raw.upper().replace('>','').replace('\r','\n').splitlines():
        line=line.strip()
        if not line: continue
        compact=re.sub(r'\s+','',line)
        m=re.fullmatch(r'([0-9A-F]):([0-9A-F]+)',compact)
        if m:
            k=int(m[1],16)
            if k!=index%16 or len(m[2])%2 or length is None: raise ProtocolError('Ambiguous/incomplete multi-frame reply; inspect raw trace')
            block.extend(bytes.fromhex(m[2])); index+=1
            if len(block)>=length:
                out.append(bytes(block[:length])); block=None; length=None; index=0
            continue
        if block is not None: raise ProtocolError('Interrupted multi-frame reply')
        if re.fullmatch(r'[0-9A-F]{3}',compact):
            length=int(compact,16); block=bytearray(); index=0; continue
        if len(compact)%2==0 and re.fullmatch(r'[0-9A-F]{2,}',compact): out.append(bytes.fromhex(compact))
    if block is not None: raise ProtocolError('Incomplete multi-frame reply')
    return out

def matching(raw,prefix): return [p[len(prefix):] for p in payloads(raw) if p.startswith(prefix)]
def dtcs(raw, mode, can):
    data=matching(raw,bytes([mode+0x40])); codes=[]
    if not data: raise ProtocolError('No valid positive DTC reply (unsupported or no response)')
    for b in data:
        if can:
            if not b or len(b)<1+2*b[0]: raise ProtocolError('Truncated DTC reply')
            b=b[1:1+2*b[0]]
        if len(b)%2: raise ProtocolError('Odd DTC payload length')
        for a,c in zip(b[::2],b[1::2]):
            if a or c: codes.append('PCBU'[a>>6]+f'{(a>>4)&3:X}{a&15:X}{c:02X}')
    return sorted(set(codes))

def readiness(b):
    if len(b)<4: raise ProtocolError('Short monitor status')
    a, bb,c,d=b[:4]; diesel=bool(bb&8)
    names=['NMHC catalyst','NOx/SCR','Reserved','Boost pressure','Reserved','Exhaust gas sensor','PM filter','EGR/VVT'] if diesel else ['Catalyst','Heated catalyst','EVAP','Secondary air','A/C refrigerant','Oxygen sensor','Oxygen sensor heater','EGR/VVT']
    rows=[(n,'Incomplete' if bb&(1<<(i+4)) else 'Complete') if bb&(1<<i) else (n,'Not supported') for i,n in enumerate(['Misfire','Fuel system','Comprehensive components'])]
    rows += [(n,('Incomplete' if d&(1<<i) else 'Complete') if c&(1<<i) else 'Not supported') for i,n in enumerate(names) if n!='Reserved']
    return bool(a&128),a&127,('Compression' if diesel else 'Spark'),rows

class ELM:
    def __init__(self, mode,address,number,trace):
        self.trace=trace; self.transport=Transport(mode,address,number); self.can=False; self.supported=set(); self.protocol=''; self.version=''
    def close(self): self.transport.close()
    def command(self,c,timeout=5):
        self.trace('> '+c); buf=bytearray()
        try:
            self.transport.write((c+'\r').encode('ascii')); end=time.monotonic()+timeout
            while time.monotonic()<end:
                buf.extend(self.transport.read())
                if b'>' in buf:
                    r=bytes(buf).split(b'>',1)[0].decode('ascii','replace'); self.trace('< '+r.strip().replace('\r',' | ').replace('\n',' ')); return r
                if len(buf)>65536: raise LinkError('Adapter reply too large')
            raise LinkError('Adapter prompt timed out; reconnect before continuing')
        except (OSError,ValueError) as e: raise LinkError(str(e)) from e
    def initialize(self):
        self.version=self.command('ATZ',8).strip(); time.sleep(.2)
        for c in ('ATE0','ATL0','ATS1','ATH0','ATSP0'):
            if 'OK' not in self.command(c).upper(): raise ProtocolError(c+' not acknowledged')
        # Auto-formatting and flow control normally default on; request explicitly on CAN.
        first=self.command('0100',18)
        p=self.command('ATDPN').strip().upper(); p=p.splitlines()[-1].strip() if p else ''
        if p.startswith('A') and len(p)>1: p=p[1:]
        if p not in '123456789' or len(p)!=1: raise ProtocolError('Unsupported or unknown OBD protocol: '+p)
        self.can=p in '6789'; self.protocol=self.command('ATDP').strip()
        if self.can:
            for c in ('ATCAF1','ATCFC1'):
                if 'OK' not in self.command(c).upper(): raise ProtocolError(c+' not acknowledged')
            first=self.command('0100')
        for base in range(0,0x60,0x20):
            r=first if base==0 else self.command(f'01{base:02X}')
            masks=matching(r,bytes([0x41,base])); masks=[m for m in masks if len(m)>=4]
            if not masks:
                if base==0: raise ProtocolError('Adapter connected but no valid vehicle OBD-II response')
                break
            found=set()
            for m in masks:
                mask=int.from_bytes(m[:4],'big'); found.update(base+i+1 for i in range(32) if mask&(1<<(31-i)))
            self.supported.update(found)
            if base+32 not in found: break
        return self.supported
    def read_pid(self,pid,freeze=False):
        p=PIDS[pid]; prefix=bytes([0x42 if freeze else 0x41,pid]+([0] if freeze else [])); raw=self.command(f'{2 if freeze else 1:02X}{pid:02X}'+('00' if freeze else ''))
        hits=[b for b in matching(raw,prefix) if len(b)>=p.n]
        return p.fn(hits[0][:p.n]) if hits else None
    def voltage(self):
        r=self.command('ATRV'); m=re.search(r'(\d+(?:\.\d+)?)\s*V',r,re.I); return float(m[1]) if m else None
    def faults(self,mode): return dtcs(self.command(f'{mode:02X}'),mode,self.can)
    def monitor(self):
        b=matching(self.command('0101'),b'\x41\x01'); return [readiness(x) for x in b if len(x)>=4]
    def vin(self):
        r=self.command('0902'); b=matching(r,b'\x49\x02')
        if self.can: candidates=[x[1:].decode('ascii','ignore').strip('\x00 ') for x in b if x and x[0]==1]
        else:
            chunks={}
            for x in b:
                if x:
                    if x[0] in chunks: raise ProtocolError('Multiple VIN sources; inspect trace')
                    chunks[x[0]]=x[1:]
            candidates=[b''.join(chunks[i] for i in sorted(chunks)).decode('ascii','ignore').strip('\x00 ')]
        return next((x for x in candidates if re.fullmatch('[A-HJ-NPR-Z0-9]{17}',x)),None)
    def clear(self):
        r=self.command('04',10)
        if not matching(r,b'\x44'): raise ProtocolError('No positive Mode 04 acknowledgement; clear NOT confirmed')

class Simulator:
    def __init__(self, trace): self.trace=trace; self.supported=set(PIDS); self.version='ELM327 simulator'; self.protocol='SIMULATED CAN'; self.start=time.monotonic(); self.cleared=False
    def initialize(self): return self.supported
    def close(self): pass
    def read_pid(self,pid,freeze=False):
        t=0 if freeze else time.monotonic()-self.start; wave=math.sin(t/4); base={0x0C:1500+700*wave,0x0D:45+20*wave,0x05:88+2*wave,0x04:35+15*wave,0x11:25+10*wave,0x0B:100+30*wave,0x0F:28,0x10:12+5*wave,0x06:2*wave,0x07:-1.5,0x42:14.1,0x5C:93,0x2F:65,0x5E:4+2*wave,0x23:12000+2000*wave,0x59:12100+2000*wave,0x33:101,0x46:23,0x1F:int(t),0x44:1,0x14:.45+.3*wave,0x15:.6}
        p=PIDS[pid]; return base.get(pid,10+wave if p.unit!='ratio' else 1.)
    def voltage(self): return 14.2
    def faults(self,mode): return ['P0301'] if mode==10 else ([] if self.cleared else {3:['P0301','P0171'],7:['P0301']}[mode])
    def monitor(self): return [readiness(bytes([0 if self.cleared else 0x82,7,0x65,0x65 if self.cleared else 0x20]))]
    def vin(self): return 'TESTVIN1234567890' # synthetic only
    def clear(self): self.cleared=True; self.trace('SIMULATION: Mode 04 acknowledged')
