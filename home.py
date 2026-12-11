"""Local home-network checks. No elevated privileges or cloud credentials."""
import concurrent.futures, ipaddress, json, pathlib, platform, re, shutil, socket, sqlite3, struct, subprocess, threading, time, secrets

class ClosingConnection(sqlite3.Connection):
    def __exit__(self,*args):
        try: return super().__exit__(*args)
        finally: self.close()

class Home:
    def __init__(self, db, config, demo=False, discover=False):
        self.db=db; self.config=config; self.demo=demo; self.discover=discover; self.stop=threading.Event(); self.last_scan=0; self.lock=threading.Lock()
        self.devices=json.loads(pathlib.Path(config).read_text())
        for d in self.devices:
            ip=ipaddress.IPv4Address(d['ip']); assert ip.is_private or (d.get('method')=='tcp' and str(ip)=='1.1.1.1')
        with self.conn() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS home_samples(ts INTEGER, id TEXT, ip TEXT, status TEXT, ms INTEGER, detail TEXT, PRIMARY KEY(ts,id));
            CREATE INDEX IF NOT EXISTS home_samples_id_ts ON home_samples(id,ts);
            CREATE TABLE IF NOT EXISTS home_events(id TEXT,start INTEGER,end INTEGER,reason TEXT,PRIMARY KEY(id,start));
            CREATE TABLE IF NOT EXISTS home_inventory(ip TEXT PRIMARY KEY,mac TEXT,last_seen INTEGER,first_seen INTEGER,source TEXT);''')
    def conn(self):
        c=sqlite3.connect(self.db,timeout=10,factory=ClosingConnection); c.row_factory=sqlite3.Row; return c
    def check(self,d):
        start=time.monotonic(); ip=d['ip']; method=d.get('method','ping'); detail=''; status='NO RESPONSE'; ms=None
        try:
            if method=='tcp':
                with socket.create_connection((ip,443),timeout=2): pass
                status='RESPONDED'; detail='TCP 443 reached; not a full internet test'; ms=round((time.monotonic()-start)*1000)
            elif method=='dns':
                ident=secrets.randbelow(65536); query=struct.pack('!6H',ident,0x0100,1,0,0,0)+b'\x07example\x03com\x00\x00\x01\x00\x01'
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                    sock.settimeout(2); sock.connect((ip,53)); sock.send(query); data=sock.recv(4096)
                rid,flags,qd,ans,_,_=struct.unpack('!6H',data[:12]); assert rid==ident and flags&0x8000 and flags&15==0 and ans>0
                status='RESPONDED'; detail='DNS A query returned an answer'; ms=round((time.monotonic()-start)*1000)
            else:
                cmd=['ping','-n','-c','1',ip]; p=subprocess.run(cmd,capture_output=True,text=True,timeout=3)
                if p.returncode==0:
                    match=re.search(r'time[=<]([\d.]+)\s*ms',p.stdout); ms=round(float(match.group(1))) if match else round((time.monotonic()-start)*1000); status='RESPONDED'; detail='ICMP reply'
                else: detail='No ICMP reply; device may block ping or sleep'
                if d.get('mac') and shutil.which('arp'):
                    a=subprocess.run(['arp','-n',ip],capture_output=True,text=True,timeout=2).stdout
                    hit=re.search(r'\bat\s+((?:[0-9a-f]{1,2}:){5}[0-9a-f]{1,2})',a,re.I) or re.search(r'\b((?:[0-9a-f]{2}:){5}[0-9a-f]{2})\b',a,re.I)
                    if hit:
                        mac=':'.join(x.zfill(2) for x in hit.group(1).lower().split(':'))
                        if mac!=d['mac'].lower(): status='IDENTITY MISMATCH'; ms=None; detail='ARP shows a different MAC; address may have changed'
                        else: detail+='; matching ARP cache entry (not proof of fresh reply)'
                    elif status=='RESPONDED': status='UNVERIFIED'; detail='ICMP reply; MAC identity not confirmed'
        except Exception as e: detail=type(e).__name__+'; probe did not complete'
        return status,ms,detail
    def inventory(self,ts):
        found={}
        if shutil.which('arp'):
            try:
                text=subprocess.run(['arp','-an'],capture_output=True,text=True,timeout=3).stdout
                for line in text.splitlines():
                    m=re.search(r'\((192\.168\.86\.\d+)\)\s+at\s+((?:[0-9a-f]{1,2}:){5}[0-9a-f]{1,2})',line,re.I)
                    if m: found[m[1]]=(':'.join(x.zfill(2) for x in m[2].lower().split(':')),'ARP cache')
            except Exception: pass
        if self.discover and shutil.which('nmap') and ts-self.last_scan>=300:
            self.last_scan=ts
            try:
                import xml.etree.ElementTree as ET
                p=subprocess.run(['nmap','-sn','-n','-oX','-','192.168.86.0/24'],capture_output=True,timeout=50)
                for h in ET.fromstring(p.stdout).findall('host'):
                    if h.find('status').get('state')!='up': continue
                    ips={a.get('addrtype'):a.get('addr') for a in h.findall('address')}
                    if ips.get('ipv4'): found[ips['ipv4']]=(ips.get('mac','').lower() or found.get(ips['ipv4'],('',))[0],'Nmap discovery')
            except Exception: pass
        with self.conn() as c:
            for ip,(mac,source) in found.items():
                c.execute('INSERT INTO home_inventory VALUES(?,?,?,?,?) ON CONFLICT(ip) DO UPDATE SET mac=excluded.mac,last_seen=excluded.last_seen,source=excluded.source',(ip,mac,ts,ts,source))
    def collect(self):
        ts=int(time.time())
        if self.demo: results=[('RESPONDED',10+i*3,'Simulation') for i,d in enumerate(self.devices)]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool: results=list(pool.map(self.check,self.devices))
        with self.conn() as c:
            for d,(status,ms,detail) in zip(self.devices,results):
                ident=d['id']; prev=c.execute('SELECT * FROM home_samples WHERE id=? ORDER BY ts DESC LIMIT 1',(ident,)).fetchone(); active=c.execute('SELECT start FROM home_events WHERE id=? AND end IS NULL',(ident,)).fetchone()
                c.execute('INSERT OR REPLACE INTO home_samples VALUES(?,?,?,?,?,?)',(ts,ident,d['ip'],status,ms,detail))
                if status=='RESPONDED' and active: c.execute('UPDATE home_events SET end=? WHERE id=? AND start=?',(ts,ident,active['start']))
                elif d.get('alert') and status!='RESPONDED' and not active and prev and prev['status']!='RESPONDED' and 0<ts-prev['ts']<=180: c.execute('INSERT OR IGNORE INTO home_events VALUES(?,?,NULL,?)',(ident,prev['ts'],detail))
            c.execute('DELETE FROM home_samples WHERE ts<?',(ts-90*86400,)); c.execute('DELETE FROM home_events WHERE end IS NOT NULL AND end<?',(ts-90*86400,)); c.execute('DELETE FROM home_inventory WHERE last_seen<?',(ts-90*86400,))
        if not self.demo: self.inventory(ts)
    def loop(self):
        while not self.stop.is_set():
            start=time.monotonic()
            try: self.collect()
            except Exception as e: print('Home collector:',type(e).__name__,flush=True)
            self.stop.wait(max(1,60-(time.monotonic()-start)))
    def state(self,hours):
        now=int(time.time()); since=now-hours*3600; rows=[]; names={d['id']:d['name'] for d in self.devices}
        with self.conn() as c:
            for d in self.devices:
                last=c.execute('SELECT * FROM home_samples WHERE id=? ORDER BY ts DESC LIMIT 1',(d['id'],)).fetchone(); n,good=c.execute("SELECT count(*),sum(status='RESPONDED') FROM home_samples WHERE id=? AND ts>=?",(d['id'],since)).fetchone()
                rows.append({**d,'latest':dict(last) if last else None,'status':last['status'] if last and now-last['ts']<=180 else 'STALE' if last else 'NO DATA','success':round(100*good/n,1) if n else None})
            events=[{**dict(r),'name':names.get(r['id'],r['id'])} for r in c.execute('SELECT * FROM home_events WHERE end IS NULL OR start>=? OR end>=? ORDER BY start DESC LIMIT 100',(since,since))]
            inventory=[dict(r) for r in c.execute('SELECT * FROM home_inventory ORDER BY last_seen DESC LIMIT 256')]
        return dict(devices=rows,events=events,inventory=inventory,discovery_enabled=self.discover,discovery_available=bool(shutil.which('nmap')))
