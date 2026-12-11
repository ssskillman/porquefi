"""Optional local wireless probes and artwork cache for v1.2."""
import re, html, urllib.parse, urllib.request, pathlib, hashlib, json, time, threading


def parse_wireless(text):
    # Only explicit labelled values; never infer SNR from noise floor alone.
    text=html.unescape(re.sub(r'<[^>]*>', '\n', text))
    out={}
    for field,pattern in {
        'snr':r'(?im)^\s*(?:SNR|Signal[- ]to[- ]Noise(?: Ratio)?)\s*[:=]\s*(-?\d+(?:\.\d+)?)\s*dB\b',
        'channel':r'(?im)^\s*(?:Current |Operating )?Channel\s*[:=]\s*(\d{1,3})\b',
        'bssid':r'(?im)^\s*(?:BSSID|AP MAC(?: Address)?)\s*[:=]\s*([0-9a-f]{2}(?::[0-9a-f]{2}){5})\b',
        'noise':r'(?im)^\s*Noise Floor\s*[:=]\s*(-?\d+)\s*dBm\b',
    }.items():
        m=re.search(pattern,text)
        if m:
            v=m.group(1); out[field]=v.lower() if field=='bssid' else float(v) if field=='snr' else int(v)
    m=re.search(r'(?im)^\s*Operating on channel\s+(\d{4})\b',text)
    if m:
        f=int(m.group(1)); ch=14 if f==2484 else (f-2407)//5 if 2412<=f<=2472 and (f-2407)%5==0 else (f-5000)//5 if 5000<f<5900 and (f-5000)%5==0 else None
        if ch is not None: out['channel']=ch; out['frequency_mhz']=f
    if not 0<=out.get('snr',-1)<=100: out.pop('snr',None)
    if not 1<=out.get('channel',0)<=196: out.pop('channel',None)
    if not -130<=out.get('noise',0)<=-10: out.pop('noise',None)
    return out

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

class Artwork:
    def __init__(self,folder):
        self.folder=pathlib.Path(folder); self.lock=threading.Lock(); self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    def safe(self,url,ips):
        try:
            u=urllib.parse.urlsplit(url); host=u.hostname or ''
            return not u.username and not u.password and ((u.scheme=='https' and u.port in (None,443) and (host.endswith('.mzstatic.com') or host=='mzstatic.com')) or (u.scheme=='http' and u.port==1400 and host in ips and u.path.startswith('/getaa')))
        except ValueError: return False
    def fetch(self,track,ips,fallback=False):
        # Called only after browser opt-in. Never fetch arbitrary external URLs.
        url=track.get('art',''); key=hashlib.sha256(json.dumps([url,track.get('artist'),track.get('album'),fallback]).encode()).hexdigest(); path=self.folder/key
        with self.lock:
            try:
                if path.exists() and time.time()-path.stat().st_mtime<7*86400:
                    b=path.read_bytes(); return b.split(b'\n',1)
                if not self.safe(url,ips) and fallback and track.get('artist') and track.get('album'):
                    q=urllib.parse.urlencode({'term':track['artist']+' '+track['album'],'entity':'album','limit':12})
                    with self.opener.open('https://itunes.apple.com/search?'+q,timeout=4) as r: data=json.loads(r.read(500000))
                    norm=lambda x: re.sub(r'[^\w]','',x.casefold())
                    match=next((x for x in data.get('results',[]) if norm(x.get('artistName',''))==norm(track['artist']) and norm(x.get('collectionName',''))==norm(track['album'])),None)
                    url=match.get('artworkUrl100','').replace('100x100bb','300x300bb') if match else ''
                if not self.safe(url,ips): return None
                with self.opener.open(url,timeout=4) as r:
                    kind=r.headers.get_content_type(); body=r.read(2_000_001)
                if kind not in ('image/jpeg','image/png','image/webp','image/gif') or len(body)>2_000_000 or not body: return None
                self.folder.mkdir(exist_ok=True); path.write_bytes(kind.encode()+b'\n'+body)
                files=sorted(self.folder.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True)
                for old in files[150:]: old.unlink(missing_ok=True)
                return kind.encode(),body
            except Exception: return None
