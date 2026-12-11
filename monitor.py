#!/usr/bin/env python3
"""Local, read-only Sonos monitor; Python 3.10+, standard library only."""
import argparse, concurrent.futures, csv, datetime as dt, http.server, io, ipaddress, json, pathlib, random, sqlite3, socket, threading, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from extras import parse_wireless, Artwork
from home import Home
import secrets, sys
import party
from ha_bridge import HA
if __name__ == "__main__": sys.modules["monitor"] = sys.modules[__name__]
BASE=pathlib.Path(__file__).resolve().parent
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))

def tag(e): return e.tag.rsplit('}',1)[-1]
def value(root,key): return next((e.text or '' for e in root.iter() if tag(e)==key),'')
def uid(serial): return 'RINCON_'+serial.split(':')[0].replace('-','').upper()+'01400'
def request(ip,path,body=None,headers=None):
    return OPENER.open(urllib.request.Request(f'http://{ip}:1400{path}',data=body,headers=headers or {}),timeout=3)
def soap(ip,service,path,action,args=''):
    ns=f'urn:schemas-upnp-org:service:{service}:1'
    body=f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action} xmlns:u="{ns}">{args}</u:{action}></s:Body></s:Envelope>'
    with request(ip,path,body.encode(),{'Content-Type':'text/xml; charset="utf-8"','SOAPACTION':f'"{ns}#{action}"'}) as r: return ET.fromstring(r.read(2_000_000))
def probe(d):
    start=time.monotonic()
    try:
        with request(d['ip'],'/xml/device_description.xml') as r: root=ET.fromstring(r.read(500_000))
        actual=value(root,'serialNum')
        if actual.upper()!=d['serial'].upper():
            return dict(ok=0,latency=None,error=f'Identity mismatch: {actual or "missing serial"}',playback='UNKNOWN')
        return dict(ok=1,latency=round((time.monotonic()-start)*1000),error='',playback='UNKNOWN')
    except Exception as e: return dict(ok=0,latency=None,error=str(e)[:250],playback='UNKNOWN')
def topology_details(ip):
    root=soap(ip,'ZoneGroupTopology','/ZoneGroupTopology/Control','GetZoneGroupState')
    xml=value(root,'ZoneGroupState')
    groups={}; locations={}
    for group in ET.fromstring(xml).iter():
        if tag(group)!='ZoneGroup': continue
        coord=group.get('Coordinator','')
        for member in group.iter():
            if tag(member) in ('ZoneGroupMember','Satellite') and member.get('UUID'):
                groups[member.get('UUID')]=coord
                locations[member.get('UUID')]=member.get('Location','')
    return groups, locations

def topology(ip): return topology_details(ip)[0]

def transport(ip):
    try:
        root=soap(ip,'AVTransport','/MediaRenderer/AVTransport/Control','GetTransportInfo','<InstanceID>0</InstanceID>')
        return value(root,'CurrentTransportState') or 'UNKNOWN'
    except Exception: return 'UNKNOWN'


def safe_location(location, networks):
    try:
        u=urllib.parse.urlsplit(location); ip=ipaddress.IPv4Address(u.hostname)
        if u.scheme=='http' and u.port==1400 and not u.username and not u.password and any(ip in n for n in networks): return str(ip)
    except (ValueError, TypeError): pass
    return None

def discover(networks):
    # Bounded multicast discovery; only accept local Sonos HTTP endpoints.
    msg=('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 1\r\nST: urn:schemas-upnp-org:device:ZonePlayer:1\r\n\r\n').encode()
    found={}
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_TTL,1)
            sock.sendto(msg,('239.255.255.250',1900)); until=time.monotonic()+2
            while time.monotonic()<until and len(found)<64:
                sock.settimeout(max(.01,until-time.monotonic()))
                try: data,_=sock.recvfrom(8192)
                except socket.timeout: break
                headers=dict((k.strip().lower(),v.strip()) for line in data.decode(errors='replace').splitlines()[1:] if ':' in line for k,v in [line.split(':',1)])
                ip=safe_location(headers.get('location',''),networks)
                if ip: found[ip]=headers.get('usn','').split('::')[0].removeprefix('uuid:')
    except OSError: pass
    return found

def parse_metadata(raw):
    if not raw or raw == 'NOT_IMPLEMENTED': return {}
    doc=ET.fromstring(raw)
    return {k:value(doc,k).strip() for k in ('title','creator','artist','album','albumArtURI','class','streamContent','radioShowMd')}

def source_for(*uris):
    for uri in uris:
        sid=urllib.parse.parse_qs(urllib.parse.urlsplit(uri).query).get('sid',[])
        if '204' in sid: return 'Apple Music'
    for uri in uris:
        for key,label in [('spotify','Spotify'),('x-sonos-htastream','TV'),('x-sonos-auxin','Line-in'),('x-rincon-mp3radio','Internet radio'),('x-sonosapi-hls','Streaming radio'),('hls-radio','Streaming radio'),('x-sonosapi-stream','Streaming radio'),('x-sonosapi-radio','Streaming radio'),('x-rincon-stream','Line-in'),('x-file-cifs','Music library'),('x-sonos-http','Streaming audio'),('aac:','AirPlay / audio stream')]:
            if key in uri.lower(): return label
    return ''

def read_position(ip):
    info={}; track={}; media={}; uris=[]; issues=[]
    for action,meta_key,uri_key in [('GetPositionInfo','TrackMetaData','TrackURI'),('GetMediaInfo','CurrentURIMetaData','CurrentURI')]:
        try:
            root=soap(ip,'AVTransport','/MediaRenderer/AVTransport/Control',action,'<InstanceID>0</InstanceID>')
            uris.append(value(root,uri_key))
            if action=='GetPositionInfo':
                info.update(position=value(root,'RelTime'),duration=value(root,'TrackDuration'))
                track=parse_metadata(value(root,meta_key))
            else: media=parse_metadata(value(root,meta_key))
        except Exception as exc: issues.append(action+': '+type(exc).__name__)
    info['source']=source_for(*uris)
    radio=('audioBroadcast' in media.get('class','') or 'audioBroadcast' in track.get('class','') or any(u.lower().startswith(('x-sonosapi-hls:','hls-radio:','x-sonosapi-stream:','x-sonosapi-radio:','x-rincon-mp3radio:')) for u in uris))
    info['kind']='radio' if radio else 'track'
    if radio: info['station']=media.get('title','')
    info.update(title=track.get('title',''),artist=track.get('creator') or track.get('artist',''),album=track.get('album',''),art=track.get('albumArtURI',''))
    stream=track.get('streamContent') or media.get('streamContent','')
    if stream:
        fields={}
        for part in stream.split('|'):
            key,sep,val=part.partition(' ')
            if sep and key in ('TITLE','ARTIST','ALBUM') and val.strip(): fields[key]=val.strip()
        if fields:
            for key,out in [('TITLE','title'),('ARTIST','artist'),('ALBUM','album')]:
                if key in fields: info[out]=fields[key]
        elif radio and ' - ' in stream and '|' not in stream:
            artist,title=stream.split(' - ',1)
            if artist.strip() and title.strip():
                info['artist']=artist.strip(); info['title']=title.strip()
    if radio and (not info['title'] or info['title']==info.get('station')):
        info['title']=''; info['artist']=''; info['album']=''; info['metadata_status']='station_only' if info.get('station') else 'unavailable'
    elif info['title']: info['metadata_status']='track'
    else: info['metadata_status']='unavailable'
    if not info['art'] and radio: info['art']=media.get('albumArtURI','')
    art=info.get('art','')
    if art.startswith('/') and not art.startswith('//'): info['art']=f'http://{ip}:1400'+art
    if issues: info['metadata_errors']=issues
    return info

def read_volume(ip):
    try:
        root=soap(ip,'RenderingControl','/MediaRenderer/RenderingControl/Control','GetVolume','<InstanceID>0</InstanceID><Channel>Master</Channel>')
        v=int(value(root,'CurrentVolume')); return v if 0<=v<=100 else None
    except Exception: return None

def wireless(ip):
    try:
        with request(ip,'/status/proc/ath_rincon/status') as r:
            data=parse_wireless(r.read(350000).decode(errors='replace'))
        return {**data,'status':'reported' if data else 'unsupported','ts':int(time.time())}
    except Exception: return {'status':'unavailable','ts':int(time.time())}

class ClosingConnection(sqlite3.Connection):
    def __exit__(self,*args):
        try: return super().__exit__(*args)
        finally: self.close()

class Monitor:
    def __init__(self, devices, db, interval=30, demo=False):
        self.wake=threading.Event(); self.command_lock=threading.Lock(); self.home=None; self.devices=devices; self.db=db; self.interval=interval; self.demo=demo; self.stop=threading.Event(); self.lock=threading.Lock(); self.last=None; self.now_playing=[]; self.volumes={}; self.last_discovery=0; self.radio={}; self.radio_last=0; self.controls=False; self.token=secrets.token_urlsafe(32); self.artwork=Artwork(BASE/"artwork-cache"); self.networks={ipaddress.IPv4Network(d['ip']+'/24',strict=False) for d in devices}
        with self.conn() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS samples(ts INTEGER NOT NULL, serial TEXT NOT NULL, ip TEXT NOT NULL, ok INTEGER NOT NULL, latency INTEGER, playback TEXT, error TEXT, PRIMARY KEY(ts,serial));
            CREATE TABLE IF NOT EXISTS events(serial TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER, reason TEXT, PRIMARY KEY(serial,start));
            CREATE INDEX IF NOT EXISTS sample_serial_ts ON samples(serial,ts);
            CREATE TABLE IF NOT EXISTS playback_changes(ts INTEGER NOT NULL, serial TEXT NOT NULL, old TEXT, new TEXT, note TEXT, PRIMARY KEY(ts,serial));
            CREATE TABLE IF NOT EXISTS ip_changes(ts INTEGER NOT NULL, serial TEXT NOT NULL, old TEXT, new TEXT, PRIMARY KEY(ts,serial));
            CREATE TABLE IF NOT EXISTS wireless_samples(ts INTEGER NOT NULL, serial TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(ts,serial));
            CREATE TABLE IF NOT EXISTS tracks(ts INTEGER NOT NULL, room TEXT NOT NULL, title TEXT NOT NULL, artist TEXT, album TEXT, source TEXT, duration TEXT, PRIMARY KEY(ts,room));
            CREATE TABLE IF NOT EXISTS listening(ts INTEGER NOT NULL, room TEXT NOT NULL, seconds INTEGER NOT NULL, PRIMARY KEY(ts,room));
            CREATE TABLE IF NOT EXISTS track_cursor(room TEXT PRIMARY KEY, signature TEXT NOT NULL, position INTEGER, ts INTEGER NOT NULL);''')
    def conn(self):
        c=sqlite3.connect(self.db,timeout=10,factory=ClosingConnection); c.row_factory=sqlite3.Row; return c
    def collect(self):
        ts=int(time.time()); playing=[]; volumes={}; ip_changes=[]; radio_new={}; groups=None
        if self.demo:
            tick=ts//self.interval
            results=[dict(ok=int(not (i==2 and tick%12 in (3,4,5))),latency=20+(i*13+tick)%100,error='',playback='PLAYING' if i in (2,3,5,6,7,8) else 'STOPPED') for i in range(len(self.devices))]
            for r in results:
                if not r['ok']: r.update(latency=None,error='Simulated timeout',playback='UNKNOWN')
            for d,r in zip(self.devices,results):
                if d['role']=='primary' and r['ok']:
                    volumes[d['serial']]=30
                    if r['playback']=='PLAYING': playing.append(dict(coordinator=d['name'],members=[d['name']],title='Demo track',artist='Demo artist',album='Demo album',position='00:01:24',duration='00:03:48',source='Simulation',volume=30))
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool: results=list(pool.map(probe,self.devices))
            def get_topology():
                for d,r in zip(self.devices,results):
                    if d['role']=='primary' and r['ok']:
                        try: return topology_details(d['ip'])
                        except Exception: pass
                return None,{}
            groups,locations=get_topology()
            candidates={}
            for k,v in locations.items():
                ip=safe_location(v,self.networks)
                if ip: candidates[k]=ip
            if any(not r['ok'] for r in results) and ts-self.last_discovery>=60:
                self.last_discovery=ts
                for ip,k in discover(self.networks).items():
                    if k: candidates.setdefault(k,ip)
            for d,r in zip(self.devices,results):
                new=candidates.get(uid(d['serial']))
                if not r['ok'] and new and new!=d['ip']:
                    trial={**d,'ip':new}; check=probe(trial)
                    if check['ok']:
                        ip_changes.append((ts,d['serial'],d['ip'],new)); d['ip']=new; r.update(check)
            if ip_changes: groups,locations=get_topology()
            prim=[(d,r) for d,r in zip(self.devices,results) if d['role']=='primary' and r['ok']]
            coords={uid(d['serial']):d for d,r in prim}
            if ts-self.radio_last>=120:
                self.radio_last=ts
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                    radio_new=dict(zip([d['serial'] for d,r in prim],pool.map(wireless,[d['ip'] for d,r in prim])))
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                volumes=dict(zip([d['serial'] for d,r in prim],pool.map(read_volume,[d['ip'] for d,r in prim])))
                if groups is not None:
                    wanted=sorted({groups.get(uid(d['serial'])) for d,r in prim}&set(coords))
                    states=dict(zip(wanted,pool.map(transport,[coords[k]['ip'] for k in wanted])))
                    active=[k for k in wanted if states[k]=='PLAYING']
                    metadata=dict(zip(active,pool.map(read_position,[coords[k]['ip'] for k in active])))
                    byname={}
                    for d,r in zip(self.devices,results):
                        if d['role']=='primary':
                            r['playback']=states.get(groups.get(uid(d['serial'])),'UNKNOWN') if r['ok'] else 'UNKNOWN'; byname[d['name']]=r['playback']
                    for d,r in zip(self.devices,results):
                        if d['role']=='bonded' and r['ok']: r['playback']=byname.get(d.get('parent'),'UNKNOWN')
                    for k in active:
                        d=coords[k]; members=[x['name'] for x in self.devices if x['role']=='primary' and groups.get(uid(x['serial']))==k]
                        playing.append(dict(**metadata[k],coordinator=d['name'],members=members,volume=volumes.get(d['serial']),sample_ts=int(time.time()),serial=d['serial']))
        with self.conn() as c:
            for d,r in zip(self.devices,results):
                s=d['serial']; prev=c.execute('SELECT ts,ok,playback FROM samples WHERE serial=? ORDER BY ts DESC LIMIT 1',(s,)).fetchone()
                c.execute('INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?,?)',(ts,s,d['ip'],r['ok'],r['latency'],r['playback'],r['error']))
                if d['role']=='primary' and prev and prev['playback']!=r['playback'] and 0<ts-prev['ts']<=max(3*self.interval,60):
                    note=('Possible interruption: local check failed during playback' if prev['playback']=='PLAYING' and not r['ok'] else 'Possible interruption: transport unavailable during playback' if prev['playback']=='PLAYING' and r['playback']=='UNKNOWN' else 'Playback stopped/paused; intent unknown' if prev['playback']=='PLAYING' and r['playback'] in ('STOPPED','PAUSED_PLAYBACK') else 'Transport state changed; intent unknown')
                    c.execute('INSERT OR IGNORE INTO playback_changes VALUES(?,?,?,?,?)',(ts,s,prev['playback'],r['playback'],note))
                active=c.execute('SELECT start FROM events WHERE serial=? AND end IS NULL ORDER BY start DESC LIMIT 1',(s,)).fetchone()
                if r['ok'] and active: c.execute('UPDATE events SET end=? WHERE serial=? AND start=?',(ts,s,active['start']))
                elif not r['ok'] and not active and prev and not prev['ok'] and 0<ts-prev['ts']<=max(3*self.interval,60):
                    c.execute('INSERT OR IGNORE INTO events VALUES(?,?,NULL,?)',(s,prev['ts'],r['error']))
            c.execute('DELETE FROM samples WHERE ts<?',(ts-90*86400,)); c.execute('DELETE FROM events WHERE end IS NOT NULL AND end<?',(ts-90*86400,))
            c.executemany('INSERT OR IGNORE INTO ip_changes VALUES(?,?,?,?)',ip_changes)
            for serial,radio in radio_new.items():
                c.execute('INSERT OR REPLACE INTO wireless_samples VALUES(?,?,?)',(ts,serial,json.dumps(radio)))
            if not self.demo:
                for t in playing:
                    for room in t.get('members',[]):
                        if not any(d['name']==room and r['ok'] and r['playback']=='PLAYING' for d,r in zip(self.devices,results)): continue
                        signature=json.dumps([t.get(k,'') for k in ('title','artist','album','source','station')]); title=t.get('title',''); pos=t.get('position','')
                        try: pos=sum(int(x)*60**i for i,x in enumerate(reversed(pos.split(':'))))
                        except (ValueError,AttributeError): pos=None
                        prev=c.execute('SELECT * FROM track_cursor WHERE room=?',(room,)).fetchone()
                        gap=ts-prev['ts'] if prev else 0
                        if prev and 0<gap<=self.interval*1.5: c.execute('INSERT OR IGNORE INTO listening VALUES(?,?,?)',(ts,room,gap))
                        if title and (not prev or prev['signature']!=signature or (0<gap<=self.interval*1.5 and t.get('kind')!='radio' and pos is not None and prev['position'] is not None and prev['position']-pos>max(20,self.interval))):
                            c.execute('INSERT OR IGNORE INTO tracks VALUES(?,?,?,?,?,?,?)',(ts,room,title,t.get('artist'),t.get('album'),t.get('source'),t.get('duration')))
                        c.execute('INSERT OR REPLACE INTO track_cursor VALUES(?,?,?,?)',(room,signature,pos,ts))
                active_rooms={d['name'] for d,r in zip(self.devices,results) if d['role']=='primary' and r['ok'] and r['playback']=='PLAYING'}
                for row in c.execute('SELECT room FROM track_cursor').fetchall():
                    if row['room'] not in active_rooms: c.execute('DELETE FROM track_cursor WHERE room=?',(row['room'],))
            for table in ('wireless_samples','tracks','listening'): c.execute(f'DELETE FROM {table} WHERE ts<?',(ts-90*86400,))
            for table in ('ip_changes','playback_changes'): c.execute(f'DELETE FROM {table} WHERE ts<?',(ts-90*86400,))
        with self.lock: self.last=ts; self.now_playing=playing; self.volumes=volumes; self.radio.update(radio_new)
    def loop(self):
        while not self.stop.is_set():
            t=time.monotonic()
            try: self.collect()
            except Exception as e: print(f'Collector error: {e}',flush=True)
            self.wake.wait(max(1,self.interval-(time.monotonic()-t))); self.wake.clear()
            self.stop.wait(max(0,1-(time.monotonic()-t)))
    def state(self,hours):
        now=int(time.time()); since=now-hours*3600; devices=[]
        with self.lock: last=self.last; playing=list(self.now_playing); volumes=dict(self.volumes); radio=dict(self.radio)
        if last is None or now-last>max(3*self.interval,60): playing=[]; volumes={}
        with self.conn() as c:
            for d in self.devices:
                s=d['serial']; latest=c.execute('SELECT * FROM samples WHERE serial=? ORDER BY ts DESC LIMIT 1',(s,)).fetchone()
                stats=c.execute('SELECT COUNT(*) n,SUM(ok) good,AVG(latency) avg,MIN(ts) first,MAX(ts) last FROM samples WHERE serial=? AND ts>=?',(s,since)).fetchone()
                # 60 bins, no observations = null, failures never invented in gaps.
                buckets=[None]*60; latency_bins=[None]*60
                for b in c.execute('SELECT CAST((ts-?)*60.0/? AS INTEGER) b,AVG(ok) rate,AVG(latency) latency FROM samples WHERE serial=? AND ts>=? AND ts<=? GROUP BY b',(since,hours*3600,s,since,now)):
                    idx=min(59,max(0,b['b'])); buckets[idx]=round(b['rate'],3); latency_bins[idx]=round(b['latency']) if b['latency'] is not None else None
                status='NO DATA' if latest is None else ('STALE' if now-latest['ts']>max(3*self.interval,60) else ('REACHABLE' if latest['ok'] else 'FAILED'))
                devices.append({**d,'volume':volumes.get(s),'status':status,'latest':dict(latest) if latest else None,'success':round(100*stats['good']/stats['n'],2) if stats['n'] else None,'avg_latency':round(stats['avg']) if stats['avg'] is not None else None,'checks':stats['n'],'first':stats['first'],'last':stats['last'],'bins':buckets,'latency_bins':latency_bins,'wireless':radio.get(s) if status=='REACHABLE' and now-radio.get(s,{}).get('ts',0)<300 else None})
            events=[dict(r) for r in c.execute('SELECT * FROM events WHERE start>=? OR end>=? OR end IS NULL ORDER BY start DESC LIMIT 100',(since,since))]
            changes=[dict(r) for r in c.execute('SELECT * FROM playback_changes WHERE ts>=? ORDER BY ts DESC LIMIT 100',(since,))]
            moves=[dict(r) for r in c.execute('SELECT * FROM ip_changes WHERE ts>=? ORDER BY ts DESC LIMIT 100',(since,))]
            tracks=[dict(r) for r in c.execute('SELECT * FROM tracks WHERE ts>=? ORDER BY ts DESC LIMIT 100',(since,))]
            listening=[dict(r) for r in c.execute('SELECT room,SUM(seconds) seconds FROM listening WHERE ts>=? GROUP BY room ORDER BY seconds DESC',(since,))]
        names={d['serial']:d['name'] for d in self.devices}
        for e in changes+moves: e['name']=names.get(e['serial'],e['serial'])
        for e in events: e['name']=names.get(e['serial'],e['serial'])
        return dict(version="3.0",tracks=tracks,listening=listening,controls=self.controls and not self.demo,token=self.token if self.controls and not self.demo else None,now_playing=playing,playback_changes=changes,ip_changes=moves,now=now,last=last,interval=self.interval,demo=self.demo,hours=hours,devices=devices,events=events)
    def csv(self,hours):
        out=io.StringIO(); w=csv.writer(out); w.writerow(['timestamp_utc','name','serial','ip','reachable','http_latency_ms','group_playback','error'])
        names={d['serial']:d['name'] for d in self.devices}
        with self.conn() as c:
            for r in c.execute('SELECT * FROM samples WHERE ts>=? ORDER BY ts DESC',(int(time.time())-hours*3600,)):
                w.writerow([dt.datetime.fromtimestamp(r['ts'],dt.timezone.utc).isoformat(),names.get(r['serial'],''),r['serial'],r['ip'],r['ok'],r['latency'],r['playback'],r['error']])
        return out.getvalue().encode()

def control_command(m,payload):
    d=next((x.copy() for x in m.devices if x['serial']==payload.get('serial') and x['role']=='primary'),None)
    if not d: raise ValueError('Select a primary room')
    action=payload.get('action')
    if action not in ('volume','play','pause','next','previous'): raise ValueError('Unknown action')
    if not probe(d)['ok']: raise ValueError('Device identity could not be verified')
    if action=='volume':
        v=payload.get('value')
        if type(v) is not int or not 0<=v<=100: raise ValueError('Invalid volume')
        soap(d['ip'],'RenderingControl','/MediaRenderer/RenderingControl/Control','SetVolume',f'<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredVolume>{v}</DesiredVolume>')
        return {'target':d['name'],'action':action}
    groups,locations=topology_details(d['ip']); coordinator=groups.get(uid(d['serial']))
    target=next((x.copy() for x in m.devices if x['role']=='primary' and uid(x['serial'])==coordinator),None)
    if not target: raise ValueError('Current playback group coordinator is unknown')
    live_ip=safe_location(locations.get(coordinator,''),m.networks)
    if live_ip: target['ip']=live_ip
    if not probe(target)['ok']: raise ValueError('Group coordinator identity could not be verified')
    if action in ('next','previous'):
        try: available=value(soap(target['ip'],'AVTransport','/MediaRenderer/AVTransport/Control','GetCurrentTransportActions','<InstanceID>0</InstanceID>'),'Actions')
        except Exception: available=''
        if available and action.lower() not in {v.strip().lower() for v in available.split(',')}: raise ValueError('Current source does not report support for '+action+' track')
    soap(target['ip'],'AVTransport','/MediaRenderer/AVTransport/Control',action.title(),'<InstanceID>0</InstanceID>'+('<Speed>1</Speed>' if action=='play' else ''))
    return {'target':target['name'],'action':action}

def serve(m,host,port):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if host=="127.0.0.1" and self.headers.get("Host") not in (f"127.0.0.1:{port}",f"localhost:{port}"): self.send_error(403); return
            u=urllib.parse.urlparse(self.path)
            try: h=int(urllib.parse.parse_qs(u.query).get('hours',['24'])[0]); h=h if h in (1,24,168,720) else 24
            except ValueError: h=24
            if u.path=='/': data=(BASE/'index.html').read_bytes(); kind='text/html; charset=utf-8'
            elif u.path=='/api/state': data=json.dumps(m.state(h)).encode(); kind='application/json'
            elif u.path=='/api/export': data=m.csv(h); kind='text/csv; charset=utf-8'
            elif u.path=='/api/home': data=json.dumps(m.home.state(h) if m.home else {}).encode(); kind='application/json'
            elif u.path=='/api/party': data=json.dumps(party.state(m)).encode(); kind='application/json'
            elif u.path=='/api/ha': data=json.dumps(m.ha.state()).encode(); kind='application/json'
            elif u.path=='/api/favorites':
                if m.demo or not m.controls or host!='127.0.0.1': self.send_error(403); return
                try: data=json.dumps({'items':party.favorites(m,urllib.parse.parse_qs(u.query).get('serial',[''])[0])}).encode(); kind='application/json'
                except Exception: self.send_error(502,'Favorites unavailable'); return
            elif u.path=='/party.js': data=(BASE/'party.js').read_bytes(); kind='text/javascript; charset=utf-8'
            elif u.path=='/home.js': data=(BASE/'home.js').read_bytes(); kind='text/javascript; charset=utf-8'
            elif u.path=='/extra.js': data=(BASE/'extra.js').read_bytes(); kind='text/javascript; charset=utf-8'
            elif u.path=='/api/art':
                q=urllib.parse.parse_qs(u.query); name=q.get('room',[''])[0]; fallback=q.get('fallback',['0'])[0]=='1'
                with m.lock: track=next((t.copy() for t in m.now_playing if t.get('coordinator')==name),None)
                if not track or self.headers.get('Sec-Fetch-Site')=='cross-site': self.send_error(404); return
                result=m.artwork.fetch(track,{d['ip'] for d in m.devices},fallback)
                if not result: self.send_error(404); return
                kind,data=result[0].decode(),result[1]
            else: self.send_error(404); return
            self.send_response(200); self.send_header('Content-Type',kind); self.send_header('Cache-Control','private, max-age=3600' if u.path=='/api/art' else 'no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Length',str(len(data)))
            if u.path=='/api/export': self.send_header('Content-Disposition','attachment; filename="sonos-samples.csv"')
            self.end_headers(); self.wfile.write(data)
        def do_POST(self):
            if self.path not in ('/api/control','/api/party') or not m.controls or m.demo or host!='127.0.0.1' or self.headers.get('Host') not in (f'127.0.0.1:{port}',f'localhost:{port}') or self.headers.get('Origin') not in (f'http://127.0.0.1:{port}',f'http://localhost:{port}') or not secrets.compare_digest(self.headers.get('X-Control-Token',''),m.token): self.send_error(403); return
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=16384: raise ValueError()
                payload=json.loads(self.rfile.read(n))
                with m.command_lock:
                    if self.path=='/api/party':
                        result=party.command(m,payload); party.log(m,payload.get('action'),result)
                    else: result=control_command(m,payload)
                m.wake.set()
                data=json.dumps({'ok':True,**result}).encode(); self.send_response(200); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
            except Exception as e:
                # Never expose streaming URLs, authentication data or raw upstream faults.
                message=str(e) if isinstance(e,ValueError) else 'Sonos rejected or could not complete the command; this source may not support it.'
                data=json.dumps({'ok':False,'error':message[:180]}).encode(); self.send_response(400); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
        def log_message(self,*a): pass
    server=http.server.ThreadingHTTPServer((host,port),Handler)
    thread=threading.Thread(target=m.loop,daemon=True); thread.start()
    home_thread=threading.Thread(target=m.home.loop,daemon=True) if m.home else None
    if home_thread: home_thread.start()
    print(f'Sonos Monitor: http://{host}:{port}'+('  [DEMO DATA]' if m.demo else ''),flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        m.stop.set(); m.wake.set()
        if m.home: m.home.stop.set()
        server.server_close(); thread.join(timeout=20)
        if home_thread: home_thread.join(timeout=5)

def main():
    p=argparse.ArgumentParser(); p.add_argument('--host',default='127.0.0.1'); p.add_argument('--port',type=int,default=8765); p.add_argument('--interval',type=int,default=30); p.add_argument('--demo',action='store_true'); p.add_argument('--enable-controls',action='store_true',help='Enable local-only playback and volume commands'); p.add_argument('--config',type=pathlib.Path,default=BASE/'devices.json'); p.add_argument('--db',type=pathlib.Path); p.add_argument('--ignore-saved-ips',action='store_true',help='Start from configured addresses instead of last successful sample'); p.add_argument('--discover-lan',action='store_true',help='Optional Nmap discovery of your 192.168.86.0/24 LAN every five minutes'); p.add_argument('--no-home',action='store_true'); p.add_argument('--home-config',type=pathlib.Path,default=BASE/'home-devices.json'); a=p.parse_args()
    if a.interval<10: p.error('Minimum interval is 10 seconds')
    devices=json.loads(a.config.read_text()); serials=set()
    for d in devices:
        ip=ipaddress.ip_address(d['ip']); assert ip.version==4 and ip.is_private, 'Use private IPv4 addresses only'; assert d['serial'] not in serials,'Duplicate serial'; serials.add(d['serial'])
    m=Monitor(devices,a.db or BASE/('demo.sqlite3' if a.demo else 'sonos.sqlite3'),a.interval,a.demo)
    # Recover last verified IPs across restarts, without rewriting user configuration.
    if not a.demo and not a.ignore_saved_ips:
        with m.conn() as c:
            for d in devices:
                row=c.execute('SELECT ip FROM samples WHERE serial=? AND ok=1 ORDER BY ts DESC LIMIT 1',(d['serial'],)).fetchone()
                if row and any(ipaddress.IPv4Address(row['ip']) in n for n in m.networks): d['ip']=row['ip']
    party.init(m); m.ha=HA()
    if a.demo or a.host!="127.0.0.1": m.ha.enabled=False
    m.controls=a.enable_controls and a.host=="127.0.0.1"
    if not a.no_home: m.home=Home(m.db,a.home_config,a.demo,a.discover_lan)
    serve(m,a.host,a.port)
if __name__=='__main__': main()
