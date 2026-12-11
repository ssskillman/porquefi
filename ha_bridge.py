"""Opt-in read-only Home Assistant REST bridge. Credentials never enter browser."""
import os,json,time,threading,re,urllib.request,urllib.parse
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None
class HA:
    def __init__(self):
        self.url=os.getenv('PORQUEFI_HA_URL','').rstrip('/');self.token=os.getenv('PORQUEFI_HA_TOKEN','');self.entities=[e.strip() for e in os.getenv('PORQUEFI_HA_ENTITIES','').split(',') if re.fullmatch(r'(sensor|climate)\.[a-z0-9_]+',e.strip())][:20];self.lock=threading.Lock();self.cached=None;self.last=0
        u=urllib.parse.urlsplit(self.url);self.enabled=bool(self.token and self.entities and u.scheme in ('http','https') and u.hostname and not u.username and not u.password and not u.query and not u.fragment and not u.path)
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    def state(self):
        if not self.enabled:return dict(configured=False,entities=[],message='Set HA URL, token and explicit climate/sensor entity IDs to enable.')
        with self.lock:
            if self.cached is not None and time.time()-self.last<30:return self.cached
            rows=[]
            for entity in self.entities:
                try:
                    with self.opener.open(urllib.request.Request(self.url+'/api/states/'+entity,headers={'Authorization':'Bearer '+self.token}),timeout=3) as r:d=json.loads(r.read(500000))
                    a=d.get('attributes',{});rows.append(dict(id=entity,name=a.get('friendly_name',entity),state=d.get('state'),unit=a.get('unit_of_measurement'),temperature=a.get('current_temperature'),humidity=a.get('current_humidity'),target=a.get('temperature'),updated=d.get('last_updated')))
                except Exception:rows.append(dict(id=entity,name=entity,state='unavailable'))
            self.last=time.time();self.cached=dict(configured=True,entities=rows,checked_at=int(self.last));return self.cached
