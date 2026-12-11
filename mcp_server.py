"""Optional local stdio MCP adapter. Install requirements-mcp.txt separately."""
import json, os, urllib.request, urllib.error
from mcp.server.fastmcp import FastMCP

PORT=int(os.getenv('PORQUEFI_PORT','8765'))
if not 1<=PORT<=65535:raise ValueError('Invalid local port')
BASE=f'http://127.0.0.1:{PORT}'
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))
mcp=FastMCP('PorqueFi Home Observatory')

def get(path):
    with OPENER.open(BASE+path,timeout=75) as r:return json.loads(r.read(5_000_000))

def clean_state():
    s=get('/api/state?hours=24');s.pop('token',None);return s

@mcp.tool()
def sonos_health()->dict:
    """Read current local Sonos reachability, volume and baseline/live wireless metrics."""
    s=clean_state();return {'last':s.get('last'),'demo':s.get('demo'),'devices':[{k:d.get(k) for k in ('name','model','role','status','volume','success','wireless','snr','ip')} for d in s['devices']],'incidents':s.get('events',[])}

@mcp.tool()
def now_playing()->dict:
    """Read currently reported Sonos playback groups and track metadata; no raw artwork or service URLs."""
    s=clean_state();return {'last':s.get('last'),'groups':[{k:t.get(k) for k in ('coordinator','members','title','artist','album','source','station','position','duration','volume')} for t in s.get('now_playing',[])]}

@mcp.tool()
def home_health()->dict:
    """Read local home network probe results and incidents, not proof of audible playback or cloud connectivity."""
    h=get('/api/home?hours=24');return {'devices':h.get('devices',[]),'events':h.get('events',[])}

@mcp.tool()
def climate_status()->dict:
    """Read only the Home Assistant climate and sensor entities configured by the owner."""
    return get('/api/ha')

@mcp.tool()
def list_music_scenes()->list:
    """List saved party scenes and their exact room volumes. No device changes."""
    return get('/api/party').get('scenes',[])

if os.getenv('PORQUEFI_MCP_CONTROLS')=='1':
    @mcp.tool()
    def apply_music_scene(scene_id:str)->dict:
        """Apply an existing music preset ONLY after the user explicitly approves the named scene. Changes room grouping and volume and may start its saved favorite. Inspect list_music_scenes first; never retry automatically after a partial result."""
        if scene_id not in {s['id'] for s in list_music_scenes()}:raise ValueError('Unknown scene ID')
        s=get('/api/state?hours=1');token=s.get('token')
        if not s.get('controls') or not token:raise ValueError('Local music controls are disabled')
        req=urllib.request.Request(BASE+'/api/party',data=json.dumps({'action':'scene_apply','id':scene_id}).encode(),headers={'Content-Type':'application/json','Origin':BASE,'X-Control-Token':token})
        try:
            with OPENER.open(req,timeout=90) as r:return json.loads(r.read(100000))
        except urllib.error.HTTPError as e:return json.loads(e.read(100000))

if __name__=='__main__':mcp.run(transport='stdio')
