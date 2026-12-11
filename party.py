"""Explicit, local-only room scenes, favorites and inventory labels."""
import json,time,sqlite3,xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

DEFAULTS=[('soup','Soup Sunday','Sunday gathering','🍲','Dining Room',{'Dining Room':18,'Family Room':16,'Porch':12}),('pool','Pool Party','Outdoor-first mix','☀','Porch',{'Porch':24,'Garage Door':15,'Family Room':12}),('dinner','Dinner Party','Conversation-friendly','♬','Dining Room',{'Dining Room':12,'Family Room':10}),('whole','Whole House','All six primary rooms','⌂','Family Room',{'Garage Door':12,'Porch':16,'Family Room':14,'Dining Room':14,'Family Room Soundbar':10,'Third Floor Arc':12}),('morning','Morning','Easy start','☕','Family Room',{'Family Room':9,'Dining Room':8}),('evening','Evening','Wind down','☾','Family Room',{'Family Room':8,'Dining Room':6})]
AV='/MediaRenderer/AVTransport/Control'

def init(m):
    with m.conn() as c:
        c.executescript('CREATE TABLE IF NOT EXISTS party_settings(key TEXT PRIMARY KEY, data TEXT NOT NULL); CREATE TABLE IF NOT EXISTS party_log(id INTEGER PRIMARY KEY, ts INTEGER, action TEXT, result TEXT);')
    names={d['name']:d['serial'] for d in m.devices if d['role']=='primary'}
    m.default_scenes=[dict(id=i,name=n,description=desc,icon=icon,coordinator=names.get(co,''),rooms={names[k]:v for k,v in rs.items() if k in names},favorite='') for i,n,desc,icon,co,rs in DEFAULTS]

def stored(m,key,default):
    with m.conn() as c: r=c.execute('SELECT data FROM party_settings WHERE key=?',(key,)).fetchone()
    return json.loads(r[0]) if r else default

def save(m,key,data):
    with m.conn() as c: c.execute('INSERT OR REPLACE INTO party_settings VALUES (?,?)',(key,json.dumps(data)))

def scenes(m): return stored(m,'scenes',m.default_scenes)
def labels(m): return stored(m,'labels',{})
def log(m,action,result):
    with m.conn() as c:
        c.execute('INSERT INTO party_log(ts,action,result) VALUES (?,?,?)',(int(time.time()),action,json.dumps(result)))
        c.execute('DELETE FROM party_log WHERE id NOT IN (SELECT id FROM party_log ORDER BY id DESC LIMIT 200)')

def state(m):
    with m.conn() as c: history=[dict(r) for r in c.execute('SELECT * FROM party_log ORDER BY id DESC LIMIT 15')]
    for r in history:r['result']=json.loads(r['result'])
    return dict(scenes=scenes(m),labels=labels(m),history=history)

def prim(m):return {d['serial']:d.copy() for d in m.devices if d['role']=='primary'}
def validvol(v):return type(v) is int and 0<=v<=50

def validate(m,s):
    rooms=s.get('rooms'); p=prim(m)
    if not isinstance(rooms,dict) or not rooms or not all(k in p and validvol(v) for k,v in rooms.items()): raise ValueError('Choose primary rooms and volumes between 0 and 50%')
    if s.get('coordinator') not in rooms:raise ValueError('Choose a source room included in the scene')
    if not isinstance(s.get('favorite',''),str) or len(s.get('favorite',''))>200:raise ValueError('Invalid favorite')
    return {**s,'rooms':rooms,'favorite':s.get('favorite','')}

def read_top(m,anchor):
    from monitor import probe,topology_details,safe_location,uid
    if not probe(anchor)['ok']:raise ValueError('Source room identity not verified')
    groups,locations=topology_details(anchor['ip']); devices=prim(m)
    for k,d in devices.items():
        live=safe_location(locations.get(uid(k),''),m.networks)
        if live:d['ip']=live
    return groups,devices

def verified(d):
    from monitor import probe
    if not probe(d)['ok']:raise ValueError('Room unreachable or identity mismatch: '+d['name'])

def av(d,action,args=''):
    from monitor import soap
    return soap(d['ip'],'AVTransport',AV,action,'<InstanceID>0</InstanceID>'+args)

def volume(d,v):
    from monitor import soap
    soap(d['ip'],'RenderingControl','/MediaRenderer/RenderingControl/Control','SetVolume',f'<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredVolume>{v}</DesiredVolume>')

def seturi(d,uri,meta=''):
    return av(d,'SetAVTransportURI',f'<CurrentURI>{escape(uri)}</CurrentURI><CurrentURIMetaData>{escape(meta)}</CurrentURIMetaData>')

def favorite_items(d):
    from monitor import soap,value,tag
    verified(d); items=[]
    for start in range(0,500,50):
        root=soap(d['ip'],'ContentDirectory','/MediaServer/ContentDirectory/Control','Browse',f'<ObjectID>FV:2</ObjectID><BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter><StartingIndex>{start}</StartingIndex><RequestedCount>50</RequestedCount><SortCriteria></SortCriteria>')
        raw=value(root,'Result'); doc=ET.fromstring(raw) if raw else []
        for item in doc:
            uri=value(item,'res'); meta=value(item,'resMD'); title=value(item,'title'); fid=item.get('id','')
            if fid and title:items.append(dict(id=fid,title=title,uri=uri,meta=meta,playable=bool(uri and meta and uri.startswith(('x-sonosapi-','x-sonos-http:','x-rincon-cpcontainer:','x-file-cifs:','http:','https:','x-rincon-playlist:','x-sonos-spotify:')))))
        n=int(value(root,'NumberReturned') or 0); total=int(value(root,'TotalMatches') or 0)
        if n<50 or start+n>=total:break
    return items

def favorites(m,serial):
    d=prim(m).get(serial)
    if not d:raise ValueError('Select a primary room')
    return [{k:f[k] for k in ('id','title','playable')} for f in favorite_items(d)]

def select_favorite(d,fid):
    f=next((x for x in favorite_items(d) if x['id']==fid and x['playable']),None)
    if not f:raise ValueError('Favorite not found or not playable using local API')
    return f

def play_favorite(d,f):
    from monitor import uid,value
    uri=f['uri']; meta=f['meta']
    # Broadcasts use direct transport; albums/tracks/playlists append to existing queue.
    if uri.startswith(('x-sonosapi-stream:','x-sonosapi-radio:','x-sonosapi-hls:','http:','https:')):
        seturi(d,uri,meta)
    else:
        root=av(d,'AddURIToQueue',f'<EnqueuedURI>{escape(uri)}</EnqueuedURI><EnqueuedURIMetaData>{escape(meta)}</EnqueuedURIMetaData><DesiredFirstTrackNumberEnqueued>0</DesiredFirstTrackNumberEnqueued><EnqueueAsNext>0</EnqueueAsNext>')
        first=int(value(root,'FirstTrackNumberEnqueued') or 0)
        if first<1:raise ValueError('Favorite queue position unavailable')
        seturi(d,'x-rincon-queue:'+uid(d['serial'])+'#0');av(d,'Seek',f'<Unit>TRACK_NR</Unit><Target>{first}</Target>')
    av(d,'Play','<Speed>1</Speed>')

def apply(m,s):
    from monitor import uid,topology_details,transport
    s=validate(m,s); target=s['coordinator']; selected=set(s['rooms']); groups,ds=read_top(m,prim(m)[target]); anchor=ds[target]; wanted={uid(k) for k in selected}; own=uid(target)
    # Refuse unknown non-bonded members. Never dissolve a group with an unselected room.
    known={uid(d['serial']):d for d in m.devices}; bonded={k for k,d in known.items() if d['role']=='bonded'}
    if any(uid(k) not in groups for k in selected):raise ValueError('Current room topology is incomplete; no changes made')
    for k in selected:
        ident=uid(k)
        if ident==own or groups[ident]==ident:
            extras={x for x,g in groups.items() if g==ident and x not in bonded and x not in wanted}
            if extras:raise ValueError('Existing group includes unselected rooms. Ungroup them in Sonos first; no changes made.')
    # To retain current music, choose a room that already coordinates playback.
    if groups[own]!=own:raise ValueError('Source room is a group member. Select its coordinator or ungroup it first; no changes made.')
    for k in selected:verified(ds[k])
    fav=select_favorite(anchor,s['favorite']) if s['favorite'] else None
    done=[]
    try:
        # Set conservative volume before joining to prevent a loud burst.
        for k,v in s['rooms'].items():volume(ds[k],v);done.append('Volume: '+ds[k]['name'])
        # Move group followers before their old coordinator, so no excluded members are affected.
        order=sorted(selected-{target},key=lambda k:groups[uid(k)]==uid(k))
        for k in order:
            if groups[uid(k)]!=own:seturi(ds[k],'x-rincon:'+own);done.append('Joined: '+ds[k]['name'])
        actual={};
        for _ in range(5):
            actual,_=topology_details(anchor['ip'])
            if all(actual.get(x)==own for x in wanted):break
            time.sleep(.5)
        if not all(actual.get(x)==own for x in wanted):raise ValueError('Grouping not confirmed; inspect Sonos before retrying')
        if fav:play_favorite(anchor,fav);done.append('Started favorite')
        return dict(target=s['name'],completed=done,verified_group=True,message='Group verified; '+('favorite started (command accepted)' if fav else 'source transport left unchanged; start music if idle'))
    except Exception as e:
        return dict(target=s['name'],completed=done,partial=True,message=(str(e) if isinstance(e,ValueError) else 'Sonos rejected a command')+'; changes may be partial; inspect Sonos before retrying.')

def command(m,p):
    action=p.get('action'); ds=prim(m); serial=p.get('serial'); d=ds.get(serial)
    if action=='scene_save':
        ss=scenes(m); old=next((s for s in ss if s['id']==p.get('id')),None)
        if not old:raise ValueError('Unknown preset')
        new=validate(m,{**old,'rooms':p.get('rooms'),'coordinator':p.get('coordinator'),'favorite':p.get('favorite','')});save(m,'scenes',[new if s['id']==old['id'] else s for s in ss]);return dict(target=old['name'],message='Preset saved')
    if action=='scene_apply':
        s=next((s for s in scenes(m) if s['id']==p.get('id')),None)
        if not s:raise ValueError('Unknown preset')
        return apply(m,s)
    if action=='group':return apply(m,dict(name='Custom group',rooms=p.get('rooms'),coordinator=p.get('coordinator'),favorite=''))
    if action=='ungroup':
        if not d:raise ValueError('Choose a primary room')
        from monitor import uid,topology_details
        verified(d);g,_=topology_details(d['ip'])
        if uid(serial) not in g:raise ValueError('Current topology unavailable')
        if g[uid(serial)]==uid(serial):raise ValueError('Choose a group member, not its coordinator')
        av(d,'BecomeCoordinatorOfStandaloneGroup');
        for _ in range(5):
            g,_=topology_details(d['ip'])
            if g.get(uid(serial))==uid(serial):return dict(target=d['name'],message='Standalone group verified')
            time.sleep(.5)
        return dict(target=d['name'],partial=True,message='Ungroup requested but not verified; check Sonos app')
    if action=='master_volume':
        v=p.get('value'); targets=p.get('rooms')
        if not validvol(v) or not isinstance(targets,list) or not targets or len(set(targets))!=len(targets) or any(k not in ds for k in targets):raise ValueError('Select rooms and volume 0–50%')
        for k in targets:verified(ds[k])
        done=[]
        try:
            for k in targets:volume(ds[k],v);done.append(ds[k]['name'])
        except Exception:return dict(target='Master volume',partial=True,completed=done,message='Volume update partially completed; check each room')
        return dict(target='Master volume',completed=done,message='Volume commands accepted for selected rooms')
    if action=='favorite_play':
        from monitor import uid
        if not d:raise ValueError('Select a source room')
        g,live=read_top(m,d); co=g.get(uid(serial)); target=next((x for k,x in live.items() if uid(k)==co),None)
        if not target:raise ValueError('Group coordinator unavailable')
        f=select_favorite(target,p.get('favorite'));play_favorite(target,f);return dict(target=target['name'],message='Favorite start accepted')
    if action=='label':
        import ipaddress
        ip=str(ipaddress.IPv4Address(p.get('ip',''))); name=p.get('name','').strip()
        if not any(ipaddress.IPv4Address(ip) in n for n in m.networks) or len(name)>80:raise ValueError('Invalid local IP or label')
        ls=labels(m)
        if name:ls[ip]=name
        else:ls.pop(ip,None)
        save(m,'labels',ls);return dict(target=ip,message='Local inventory label saved (not a router rename)')
    raise ValueError('Unknown party command')
