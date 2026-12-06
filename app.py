import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading, queue, time, csv, json, os
from datetime import datetime
from collections import deque
from obd_core import ELM, Simulator, PIDS, DTC, ProtocolError, LinkError

TITLE='ELM327 Diagnostic Studio'
def stamp(): return datetime.now().astimezone().isoformat(timespec='milliseconds')
def label(pid): return PIDS[pid].name if pid in PIDS else 'Adapter supply voltage'
def unit(pid): return PIDS[pid].unit if pid in PIDS else 'V'
def fmt(v): return '—' if v is None else f'{v:.2f}'.rstrip('0').rstrip('.')

class Worker(threading.Thread):
    def __init__(self, mode,address,number,events):
        super().__init__(daemon=True); self.mode=mode; self.address=address; self.number=number; self.events=events; self.jobs=queue.Queue(); self.stop=threading.Event(); self.client=None; self.poll=False; self.selected=[]; self.interval=1; self.log=None; self.writer=None; self.logpids=[]
    def send(self,k,v=None): self.events.put((k,v))
    def trace(self,s): self.send('trace',stamp()+' '+s)
    def close_log(self):
        if self.log: self.log.close(); self.log=None; self.writer=None; self.send('logging',None)
    def run(self):
        try:
            self.client=Simulator(self.trace) if self.mode=='Simulator' else ELM(self.mode,self.address,self.number,self.trace)
            supported=self.client.initialize(); self.send('connected',(supported,self.client.version,self.client.protocol,self.mode)); next_poll=time.monotonic()
            while not self.stop.is_set():
                try: job,arg=self.jobs.get(timeout=.05 if self.poll else .2)
                except queue.Empty: job=None
                if job:
                    try:
                        if job=='poll': self.poll,self.selected,self.interval=arg; next_poll=time.monotonic()
                        elif job=='log_start':
                            self.close_log(); path, self.logpids=arg; self.log=open(path,'w',encoding='utf-8-sig',newline=''); self.writer=csv.writer(self.log); self.writer.writerow(['timestamp','source']+[f'{label(p)} [{unit(p)}]' for p in self.logpids]); self.log.flush(); self.send('logging',path)
                        elif job=='log_stop': self.close_log()
                        else: self.diagnostic(job,arg)
                    except LinkError: raise
                    except Exception as e: self.send('error',f'{job}: {e}')
                    if job not in ('poll','log_start','log_stop'): self.send('done')
                if self.poll and time.monotonic()>=next_poll and not self.stop.is_set():
                    start=time.monotonic(); values={}
                    for p in self.selected:
                        if self.stop.is_set(): break
                        try: values[p]=self.client.voltage() if p==-1 else self.client.read_pid(p)
                        except ProtocolError as e: values[p]=None; self.trace(str(e))
                    if self.stop.is_set(): break
                    ts=stamp(); self.send('sample',(ts,time.monotonic(),values,time.monotonic()-start))
                    if self.writer:
                        try: self.writer.writerow([ts,self.mode]+[values.get(p) for p in self.logpids]); self.log.flush()
                        except OSError as e: self.send('error',f'Logging stopped: {e}'); self.close_log()
                    next_poll=max(start+self.interval,time.monotonic())
        except Exception as e:
            self.send('error',str(e))
        finally:
            try: self.close_log()
            except OSError: pass
            if self.client:
                try: self.client.close()
                except Exception: pass
            self.send('disconnected')
    def diagnostic(self,job,arg):
        c=self.client
        if job=='faults':
            results=[]
            for m,name in [(3,'Stored'),(7,'Pending'),(10,'Permanent')]:
                try: results.append((name,c.faults(m),None))
                except ProtocolError as e: results.append((name,[],str(e)))
            self.send('faults',results)
        elif job=='clear':
            c.clear(); self.send('freeze',{}); self.send('notice','Mode 04 acknowledged. Re-reading faults; permanent codes may remain.'); self.diagnostic('faults',None); self.diagnostic('monitor',None)
        elif job=='monitor': self.send('monitor',c.monitor())
        elif job=='vin': self.send('vin',c.vin())
        elif job=='freeze':
            data={}
            for p in arg:
                if self.stop.is_set(): break
                try: data[p]=c.read_pid(p,True)
                except ProtocolError: data[p]=None
            self.send('freeze',data)

class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title(TITLE+'  |  v1.0'); self.geometry('1180x800'); self.minsize(890,650)
        self.configure(bg='#eef2f6'); style=ttk.Style(self); style.theme_use('clam'); style.configure('TFrame',background='#eef2f6'); style.configure('TLabel',background='#eef2f6',foreground='#173047',font=('Segoe UI',10)); style.configure('TButton',font=('Segoe UI',10),padding=5); style.configure('Accent.TButton',background='#176b85',foreground='white'); style.configure('Treeview',font=('Segoe UI',10),rowheight=25); style.configure('Treeview.Heading',font=('Segoe UI',10,'bold')); style.configure('TNotebook.Tab',padding=(14,8)); style.configure('TLabelframe',background='#eef2f6'); style.configure('TLabelframe.Label',background='#eef2f6',foreground='#173047'); style.configure('TCheckbutton',background='#eef2f6')
        self.events=queue.Queue(); self.worker=None; self.online=False; self.polling=False; self.logging=False; self.busy=False; self.supported=set(); self.selected={}; self.hist={}; self.latest={}; self.fault_data=[]; self.monitor_data=[]; self.freeze_data={}; self.session={}; self.last_ts=None; self.trace_count=0; self.graph_ids=[]; self.closing=False
        self.mode=tk.StringVar(value='Bluetooth / USB serial'); self.port=tk.StringVar(); self.baud=tk.StringVar(value='38400'); self.host=tk.StringVar(value='192.168.0.10'); self.tcp=tk.StringVar(value='35000'); self.interval=tk.StringVar(value='1.0'); self.status=tk.StringVar(value='Disconnected'); self.summary=tk.StringVar(value='Connect an adapter or select Simulator.'); self.log_status=tk.StringVar(value='Not recording'); self.graph=tk.StringVar(value='Engine speed'); self.vin_text=tk.StringVar(value='VIN: not requested'); self.cards={}
        self.build(); self.refresh_ports(); self.mode_changed(); self.after(80,self.drain); self.protocol('WM_DELETE_WINDOW',self.on_close)
    def button(self,parent,text,command,**kw): return ttk.Button(parent,text=text,command=command,**kw)
    def build(self):
        head=tk.Frame(self,bg='#102c43',padx=18,pady=12); head.pack(fill='x'); tk.Label(head,text=TITLE,bg='#102c43',fg='white',font=('Segoe UI',22,'bold')).pack(side='left'); tk.Label(head,text='GENERIC OBD-II  /  VEHICLE TELEMETRY',bg='#102c43',fg='#9ed4e4',font=('Segoe UI',10)).pack(side='right')
        conn=ttk.LabelFrame(self,text='Connection',padding=9); conn.pack(fill='x',padx=12,pady=8)
        self.mode_box=ttk.Combobox(conn,textvariable=self.mode,values=['Bluetooth / USB serial','Wi-Fi TCP','Simulator'],state='readonly',width=22); self.mode_box.grid(row=0,column=0,padx=4); self.mode_box.bind('<<ComboboxSelected>>',lambda e:self.mode_changed())
        self.serial_frame=ttk.Frame(conn); self.serial_frame.grid(row=0,column=1,sticky='w'); ttk.Label(self.serial_frame,text='COM').pack(side='left'); self.port_box=ttk.Combobox(self.serial_frame,textvariable=self.port,width=13); self.port_box.pack(side='left',padx=4); self.button(self.serial_frame,'Refresh',self.refresh_ports).pack(side='left'); ttk.Label(self.serial_frame,text='Baud').pack(side='left',padx=4); ttk.Combobox(self.serial_frame,textvariable=self.baud,values=['9600','38400','115200','230400'],width=9).pack(side='left')
        self.wifi_frame=ttk.Frame(conn); self.wifi_frame.grid(row=0,column=1,sticky='w'); ttk.Label(self.wifi_frame,text='IP / host').pack(side='left'); ttk.Entry(self.wifi_frame,textvariable=self.host,width=17).pack(side='left',padx=4); ttk.Label(self.wifi_frame,text='TCP port').pack(side='left'); ttk.Entry(self.wifi_frame,textvariable=self.tcp,width=8).pack(side='left',padx=4)
        self.connect_btn=self.button(conn,'Connect',self.connect,style='Accent.TButton'); self.connect_btn.grid(row=0,column=2,padx=5); self.disconnect_btn=self.button(conn,'Disconnect',self.disconnect); self.disconnect_btn.grid(row=0,column=3); ttk.Label(conn,textvariable=self.status).grid(row=0,column=4,padx=8,sticky='w'); ttk.Label(conn,textvariable=self.summary,wraplength=1050).grid(row=1,column=0,columnspan=5,sticky='w',pady=(7,0))
        self.tabs=ttk.Notebook(self); self.tabs.pack(fill='both',expand=True,padx=12,pady=(0,8)); self.live=ttk.Frame(self.tabs,padding=10); self.fault=ttk.Frame(self.tabs,padding=10); self.ready=ttk.Frame(self.tabs,padding=10); self.freeze=ttk.Frame(self.tabs,padding=10); self.raw=ttk.Frame(self.tabs,padding=10); self.help=ttk.Frame(self.tabs,padding=10)
        for f,n in [(self.live,'Live dashboard'),(self.fault,'Fault codes'),(self.ready,'Readiness / VIN'),(self.freeze,'Freeze frame'),(self.raw,'Communication'),(self.help,'Help')]: self.tabs.add(f,text=n)
        top=ttk.Frame(self.live); top.pack(fill='x'); self.poll_btn=self.button(top,'Start live data',self.toggle_poll,style='Accent.TButton'); self.poll_btn.pack(side='left'); ttk.Label(top,text='Target sweep (s)').pack(side='left',padx=(10,3)); self.interval_entry=ttk.Entry(top,textvariable=self.interval,width=6); self.interval_entry.pack(side='left'); self.log_btn=self.button(top,'Start CSV logging',self.toggle_log); self.log_btn.pack(side='left',padx=8); ttk.Label(top,textvariable=self.log_status).pack(side='left')
        cardframe=ttk.Frame(self.live); cardframe.pack(fill='x',pady=10)
        for i,p in enumerate([0x0C,0x0D,0x05,0x04,0x42]):
            c=tk.Frame(cardframe,bg='white',highlightbackground='#d0dbe4',highlightthickness=1,padx=12,pady=10); c.grid(row=0,column=i,sticky='nsew',padx=3); cardframe.columnconfigure(i,weight=1); tk.Label(c,text=label(p),bg='white',fg='#45647a',font=('Segoe UI',10)).pack(anchor='w'); v=tk.StringVar(value='—'); self.cards[p]=v; tk.Label(c,textvariable=v,bg='white',fg='#146d85',font=('Segoe UI',24,'bold')).pack(anchor='w'); tk.Label(c,text=unit(p),bg='white',fg='#45647a').pack(anchor='w')
        panes=ttk.Panedwindow(self.live,orient='horizontal'); panes.pack(fill='both',expand=True); left=ttk.Frame(panes); right=ttk.Frame(panes); panes.add(left,weight=3); panes.add(right,weight=2)
        opts=ttk.Frame(left); opts.pack(fill='x'); ttk.Label(opts,text='Double-click a row to select/deselect.').pack(side='left'); self.defaults_btn=self.button(opts,'Defaults',lambda:self.choose(False)); self.defaults_btn.pack(side='right'); self.all_btn=self.button(opts,'All supported',lambda:self.choose(True)); self.all_btn.pack(side='right')
        self.table=self.tree(left,('Use','PID','Parameter','Value','Unit','Support'),(45,50,245,80,65,90)); self.table.bind('<Double-1>',self.toggle_pid)
        graphbar=ttk.Frame(right); graphbar.pack(fill='x'); ttk.Label(graphbar,text='Trend · last 120 s').pack(side='left'); self.graphbox=ttk.Combobox(graphbar,textvariable=self.graph,state='readonly',width=28,values=[label(p) for p in list(PIDS)+[-1]]); self.graphbox.pack(side='right'); self.graphbox.bind('<<ComboboxSelected>>',lambda e:self.draw()); self.canvas=tk.Canvas(right,bg='white',highlightthickness=1,highlightbackground='#d0dbe4',height=280); self.canvas.pack(fill='both',expand=True,pady=7); self.canvas.bind('<Configure>',lambda e:self.draw()); self.sweep=tk.StringVar(value='No samples yet'); ttk.Label(right,textvariable=self.sweep,wraplength=420).pack(anchor='w')
        bar=ttk.Frame(self.fault); bar.pack(fill='x'); self.read_btn=self.button(bar,'Read stored / pending / permanent',lambda:self.job('faults'),style='Accent.TButton'); self.read_btn.pack(side='left'); self.clear_btn=self.button(bar,'Clear emission DTCs (Mode 04)',self.clear_faults); self.clear_btn.pack(side='left',padx=8); self.button(bar,'Save diagnostic report (JSON)',self.report).pack(side='left'); ttk.Label(self.fault,text='Clear only after diagnosis/repair. Clears freeze-frame and resets readiness; permanent DTCs are not manually erasable.',wraplength=980).pack(anchor='w',pady=8); self.fault_table=self.tree(self.fault,('Category','Code','Description / result'),(130,100,650))
        bar=ttk.Frame(self.ready); bar.pack(fill='x'); self.monitor_btn=self.button(bar,'Read readiness / MIL',lambda:self.job('monitor'),style='Accent.TButton'); self.monitor_btn.pack(side='left'); self.vin_btn=self.button(bar,'Read VIN',lambda:self.job('vin')); self.vin_btn.pack(side='left',padx=8); ttk.Label(bar,textvariable=self.vin_text).pack(side='left'); self.mon_table=self.tree(self.ready,('Response','Monitor','State'),(120,320,350))
        bar=ttk.Frame(self.freeze); bar.pack(fill='x'); self.freeze_btn=self.button(bar,'Read frame 00 (selected PIDs)',lambda:self.job('freeze',[p for p in self.active() if p!=-1]),style='Accent.TButton'); self.freeze_btn.pack(side='left'); ttk.Label(bar,text='Mode 02; availability depends on ECU.').pack(side='left',padx=10); self.freeze_table=self.tree(self.freeze,('PID','Parameter','Value','Unit'),(70,360,120,100))
        bar=ttk.Frame(self.raw); bar.pack(fill='x'); self.button(bar,'Save trace',self.save_trace).pack(side='left'); self.button(bar,'Clear display',lambda:self.trace.delete('1.0','end')).pack(side='left',padx=8); self.trace=tk.Text(self.raw,wrap='word',font=('Consolas',10),bg='#102c43',fg='#d6eaf2'); self.trace.pack(fill='both',expand=True,pady=8)
        text=tk.Text(self.help,wrap='word',font=('Segoe UI',11),padx=14,pady=14); text.pack(fill='both',expand=True); text.insert('1.0',HELP); text.configure(state='disabled'); ttk.Label(self,text='Generic emissions diagnostics only  •  Park safely before operating  •  Not a replacement for manufacturer diagnostics',anchor='center').pack(fill='x',pady=(0,8)); self.populate(); self.controls()
    def tree(self,parent,cols,widths):
        f=ttk.Frame(parent); f.pack(fill='both',expand=True); t=ttk.Treeview(f,columns=cols,show='headings',selectmode='browse'); y=ttk.Scrollbar(f,orient='vertical',command=t.yview); x=ttk.Scrollbar(f,orient='horizontal',command=t.xview); t.configure(yscrollcommand=y.set,xscrollcommand=x.set); t.grid(row=0,column=0,sticky='nsew'); y.grid(row=0,column=1,sticky='ns'); x.grid(row=1,column=0,sticky='ew'); f.rowconfigure(0,weight=1); f.columnconfigure(0,weight=1)
        for c,w in zip(cols,widths): t.heading(c,text=c); t.column(c,width=w,minwidth=40,stretch=c in ('Parameter','Description / result','Monitor','State'))
        return t
    def refresh_ports(self):
        try:
            from serial.tools.list_ports import comports
            ports=[p.device for p in comports()]; self.port_box['values']=ports
            if ports and not self.port.get(): self.port.set(ports[0])
        except ImportError: self.port_box['values']=[]
    def mode_changed(self):
        self.serial_frame.grid_remove(); self.wifi_frame.grid_remove()
        if self.mode.get()=='Wi-Fi TCP': self.wifi_frame.grid()
        elif self.mode.get()!='Simulator': self.serial_frame.grid()
    def controls(self):
        def st(widget,enabled): widget.configure(state='normal' if enabled else 'disabled')
        st(self.connect_btn,self.worker is None); st(self.disconnect_btn,self.worker is not None); self.mode_box.configure(state='readonly' if self.worker is None else 'disabled')
        for w in [self.poll_btn,self.read_btn,self.clear_btn,self.monitor_btn,self.vin_btn,self.freeze_btn]: st(w,self.online and not self.busy)
        st(self.log_btn,self.online and self.polling and not self.busy); st(self.defaults_btn,self.online and not self.polling); st(self.all_btn,self.online and not self.polling); st(self.interval_entry,not self.polling)
    def populate(self):
        self.table.delete(*self.table.get_children());
        for p in list(PIDS)+[-1]:
            support='Adapter' if p==-1 else ('Yes' if p in self.supported else 'No' if self.online else 'Unknown'); self.table.insert('','end',iid=str(p),values=('✓' if self.selected.get(p) else '',f'{p:02X}' if p!=-1 else 'ATRV',label(p),fmt(self.latest.get(p)),unit(p),support))
    def choose(self,all_pids):
        if self.polling: return
        self.selected={p:True for p in self.supported if p in PIDS and (all_pids or p in [0x0C,0x0D,0x05,0x04,0x11,0x0B,0x42,0x0F])}; self.selected[-1]=True; self.populate()
    def active(self): return [p for p in list(PIDS)+[-1] if self.selected.get(p)]
    def toggle_pid(self,e):
        if not self.online or self.polling: return
        iid=self.table.identify_row(e.y)
        if iid:
            p=int(iid)
            if p==-1 or p in self.supported: self.selected[p]=not self.selected.get(p,False); self.populate()
    def connect(self):
        m=self.mode.get(); addr=''; number=0
        try:
            if m=='Wi-Fi TCP': addr=self.host.get().strip(); number=int(self.tcp.get()); assert addr and 1<=number<=65535
            elif m!='Simulator': addr=self.port.get().strip(); number=int(self.baud.get()); assert addr and number>0
        except (ValueError,AssertionError): messagebox.showerror('Connection','Enter valid connection settings.'); return
        self.latest.clear(); self.hist.clear(); self.fault_data=[]; self.monitor_data=[]; self.freeze_data={}; self.session={}; self.last_ts=None; self.vin_text.set('VIN: not requested'); self.sweep.set('No samples yet')
        for t in (self.fault_table,self.mon_table,self.freeze_table): t.delete(*t.get_children())
        for v in self.cards.values(): v.set('—')
        self.draw(); self.status.set('Connecting…'); self.worker=Worker(m,addr,number,self.events); self.worker.start(); self.controls()
    def disconnect(self):
        if self.worker: self.worker.stop.set(); self.online=False; self.status.set('Disconnecting…'); self.controls()
    def toggle_poll(self):
        if not self.worker or not self.online: return
        if self.polling:
            self.worker.jobs.put(('poll',(False,[],1))); self.worker.jobs.put(('log_stop',None)); self.polling=False; self.poll_btn.configure(text='Start live data')
        else:
            try: interval=float(self.interval.get()); assert .2<=interval<=60 and self.active()
            except (ValueError,AssertionError): messagebox.showerror('Polling','Select at least one parameter and a sweep interval of 0.2–60 s.'); return
            self.latest.clear(); self.hist.clear(); self.populate(); self.draw()
            for v in self.cards.values(): v.set('—')
            self.polling=True; self.worker.jobs.put(('poll',(True,self.active(),interval))); self.poll_btn.configure(text='Stop live data')
        self.controls()
    def toggle_log(self):
        if self.logging: self.worker.jobs.put(('log_stop',None)); return
        path=filedialog.asksaveasfilename(defaultextension='.csv',initialfile='obd_log_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.csv',filetypes=[('CSV','*.csv')]);
        if path: self.worker.jobs.put(('log_start',(path,self.active())))
    def job(self,k,arg=None):
        if not self.online or self.busy: return
        self.busy=True; self.worker.jobs.put((k,arg)); self.controls()
    def clear_faults(self):
        if not self.online: return
        if messagebox.askyesno('Confirm emission fault reset','Mode 04 erases emission-related stored/pending DTCs and freeze-frame data and resets emissions readiness. It does NOT repair a fault or erase permanent DTCs. Save diagnostic evidence first.\n\nVehicle stationary, ignition ON, engine OFF? Proceed with clear?',icon='warning',default='no'): self.job('clear')
    def draw(self):
        c=self.canvas; c.delete('all'); w=max(c.winfo_width(),120); h=max(c.winfo_height(),120); p=next((p for p in list(PIDS)+[-1] if label(p)==self.graph.get()),0x0C); data=list(self.hist.get(p,[])); now=data[-1][0] if data else 0; data=[(t,v) for t,v in data if t>=now-120]; vals=[v for t,v in data if v is not None]; c.create_text(12,10,text=f'{label(p)} [{unit(p)}]',anchor='nw',fill='#173047',font=('Segoe UI',10,'bold')); l,r,top,b=65,w-14,38,h-34
        if r<=l or b<=top: return
        if not vals: c.create_text(w/2,h/2,text='No valid samples',fill='#668090'); return
        lo=min(vals); hi=max(vals); pad=max((hi-lo)*.12,abs(hi)*.01,.1); lo-=pad; hi+=pad
        for i in range(5):
            y=b-(b-top)*i/4; c.create_line(l,y,r,y,fill='#dce6ec'); c.create_text(l-5,y,text=f'{lo+(hi-lo)*i/4:.3g}',anchor='e',fill='#45647a')
        for i in range(5):
            x=l+(r-l)*i/4; c.create_text(x,b+12,text=f'{-120+30*i}s',fill='#45647a')
        prev=None
        for t,v in data:
            if v is None: prev=None; continue
            x=l+(t-(now-120))/120*(r-l); y=b-(v-lo)/(hi-lo)*(b-top)
            if prev: c.create_line(*prev,x,y,fill='#16869e',width=2)
            else: c.create_oval(x-2,y-2,x+2,y+2,fill='#16869e',outline='')
            prev=(x,y)
    def report(self):
        path=filedialog.asksaveasfilename(defaultextension='.json',initialfile='obd_diagnostic_report.json',filetypes=[('JSON','*.json')]);
        if not path: return
        try:
            with open(path,'w',encoding='utf-8') as f: json.dump({'exported':stamp(),'session':self.session,'faults':self.fault_data,'readiness':self.monitor_data,'freeze_frame':{label(p):{'value':v,'unit':unit(p)} for p,v in self.freeze_data.items()},'latest_sample':self.last_ts,'live':{label(p):{'value':v,'unit':unit(p)} for p,v in self.latest.items()}},f,indent=2,ensure_ascii=False)
        except OSError as e: messagebox.showerror('Export',str(e))
    def save_trace(self):
        path=filedialog.asksaveasfilename(defaultextension='.txt',filetypes=[('Text','*.txt')]);
        if path:
            try:
                with open(path,'w',encoding='utf-8') as f: f.write(self.trace.get('1.0','end'))
            except OSError as e: messagebox.showerror('Export',str(e))
    def drain(self):
        for _ in range(300):
            try: k,v=self.events.get_nowait()
            except queue.Empty: break
            if k=='trace':
                self.trace.insert('end',v+'\n'); self.trace.see('end'); lines=int(self.trace.index('end-1c').split('.')[0]);
                if lines>3000: self.trace.delete('1.0','501.0')
            elif k=='connected':
                self.supported,version,proto,mode=v; self.online=not self.worker.stop.is_set(); self.session={'connected_at':stamp(),'adapter':version,'protocol':proto,'source':mode}; self.status.set('SIMULATION' if mode=='Simulator' else 'Connected'); self.summary.set(f'{version} | {proto} | {len(set(PIDS)&self.supported)} supported display PIDs'); self.choose(False); self.controls()
            elif k=='disconnected':
                self.worker=None; self.online=self.polling=self.logging=self.busy=False; self.status.set('Disconnected'); self.summary.set('Disconnected — displayed results are from the previous session.'); self.poll_btn.configure(text='Start live data'); self.log_btn.configure(text='Start CSV logging'); self.log_status.set('Not recording'); self.controls()
                if self.closing: self.destroy(); return
            elif k=='sample':
                ts,t,values,duration=v; self.last_ts=ts; self.latest.update(values)
                for p,val in values.items():
                    q=self.hist.setdefault(p,deque(maxlen=4000)); q.append((t,val));
                    while q and q[0][0]<t-120: q.popleft()
                    if self.table.exists(str(p)): self.table.set(str(p),'Value',fmt(val))
                    if p in self.cards: self.cards[p].set(fmt(val))
                self.sweep.set(f'Last sweep: {duration:.2f} s · {sum(x is not None for x in values.values())}/{len(values)} valid · {ts[11:19]}'); self.draw()
            elif k=='logging': self.logging=bool(v); self.log_status.set('Recording: '+os.path.basename(v) if v else 'Not recording'); self.log_btn.configure(text='Stop CSV logging' if v else 'Start CSV logging'); self.controls()
            elif k=='done': self.busy=False; self.controls()
            elif k=='error':
                if not self.closing: messagebox.showerror('Diagnostic Studio',v)
            elif k=='notice': self.summary.set(v)
            elif k=='faults':
                self.fault_data={'read_at':stamp(),'results':v}; self.fault_table.delete(*self.fault_table.get_children())
                for name,codes,err in v:
                    if err: self.fault_table.insert('','end',values=(name,'—',err))
                    elif not codes: self.fault_table.insert('','end',values=(name,'—','No codes in positive response'))
                    else:
                        for code in codes: self.fault_table.insert('','end',values=(name,code,DTC.get(code,'Description not in local dictionary; consult service information')))
            elif k=='monitor':
                self.monitor_data={'read_at':stamp(),'responses':v}; self.mon_table.delete(*self.mon_table.get_children())
                if not v: self.mon_table.insert('','end',values=('—','No valid response','Unavailable'))
                for i,(mil,n,ign,rows) in enumerate(v,1):
                    self.mon_table.insert('','end',values=(i,'MIL / DTC count / ignition',f'{"ON" if mil else "OFF"} / {n} / {ign}'))
                    for name,state in rows: self.mon_table.insert('','end',values=(i,name,state))
            elif k=='vin': self.vin_text.set('VIN: '+(v or 'Unavailable')); self.session['vin']=v
            elif k=='freeze':
                self.freeze_data=v; self.freeze_table.delete(*self.freeze_table.get_children())
                for p,val in v.items(): self.freeze_table.insert('','end',values=(f'{p:02X}',label(p),fmt(val),unit(p)))
        self.after(80,self.drain)
    def on_close(self):
        if self.worker: self.closing=True; self.disconnect()
        else: self.destroy()

HELP='''GETTING STARTED\n1. Park safely. Plug the adapter into the OBD-II socket. Switch ignition on.\n2. Bluetooth Classic: pair in Windows Settings, then find the outgoing COM port under Bluetooth COM Ports. Select it here (38400 default; try 9600 or 115200 if specified by adapter). USB serial adapters work similarly. BLE-only adapters are not supported.\n3. Wi-Fi: connect Windows to the adapter's Wi-Fi network. Enter its TCP address (often 192.168.0.10:35000). The Wi-Fi adapter may not provide internet.\n4. Connect. The software negotiates the vehicle protocol and reads supported PID bitmaps. Select sensors before starting live data; double-click rows. More sensors mean slower sweeps. Blank/— means no valid result, not zero. Live readings use the first matching valid response; different ECUs may respond. Adapter voltage (ATRV) is distinct from ECU voltage (PID 42).\n5. Start live data, then CSV logging. Each CSV row is a sequential sweep, not simultaneous readings. Target interval is a minimum; actual duration is displayed. Stop logging before disconnecting.\n6. Fault codes: read stored, pending and permanent codes. Save the report before clearing. A positive Mode 04 response is not proof every ECU cleared; re-read codes and readiness. Permanent codes require ECU-defined successful monitor cycles. Never clear merely to hide a fault or bypass inspection.\n7. Readiness/VIN: read emissions monitors, MIL status and optional VIN. Freeze frame: request Mode 02 frame 00 for selected PIDs. No data may mean unsupported or no stored frame.\n8. Simulator: use without a vehicle. Values and faults are artificial; simulator exports are labeled.\n\nLIMITS / SAFETY\nGeneric SAE J1979 OBD-II/EOBD only. Does not perform ABS, airbag, immobilizer, coding, service resets, adaptations, actuator tests or proprietary VAG UDS diagnostics. Manufacturer-specific DTC descriptions require service documentation. Low-cost ELM clones may misreport features or drop replies. Header-off responses can be ambiguous when several ECUs return interleaved multi-frame messages; inspect the trace and use a professional scanner when necessary. Do not operate the computer while driving. Disconnect the adapter when finished to avoid battery drain or unauthorized wireless access. VIN and communication traces can contain identifying information; share carefully. Verify operation on your vehicle before relying on results.\n'''
if __name__=='__main__': App().mainloop()
