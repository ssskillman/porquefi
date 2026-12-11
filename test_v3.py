import unittest,tempfile,json,pathlib,xml.etree.ElementTree as ET
from unittest.mock import patch
import monitor,party,ha_bridge

class Scenes(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.m=monitor.Monitor(json.loads((monitor.BASE/'devices.json').read_text()),pathlib.Path(self.tmp.name)/'test.db');party.init(self.m);self.ds=party.prim(self.m);self.names={d['name']:k for k,d in self.ds.items()};self.g={monitor.uid(k):monitor.uid(k) for k in self.ds};self.g.update({monitor.uid(d['serial']):monitor.uid(self.names['Third Floor Arc']) for d in self.m.devices if d['role']=='bonded'});self.calls=[]
        self.patches=[patch.object(monitor,'probe',return_value={'ok':1}),patch.object(monitor,'topology_details',side_effect=lambda ip:(dict(self.g),{})),patch.object(party,'volume',side_effect=lambda d,v:self.calls.append(('volume',d['name'],v))),patch.object(party,'seturi',side_effect=self.join)]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in self.patches:p.stop()
        self.tmp.cleanup()
    def join(self,d,uri,meta=''):
        k=monitor.uid(d['serial']);self.g[k]=uri.removeprefix('x-rincon:');self.calls.append(('join',d['name']))
        for b in self.m.devices:
            if b.get('parent')==d['name']:self.g[monitor.uid(b['serial'])]=self.g[k]
    def test_defaults_save_and_preserve(self):
        ss=party.scenes(self.m);self.assertEqual(len(ss),6);self.assertEqual(len(ss[3]['rooms']),6)
        with self.m.conn() as c:c.execute('INSERT INTO samples VALUES (1,?,?,1,25,?,?)',(self.names['Porch'],'192.168.86.109','STOPPED',''))
        s=ss[0];s['rooms'][s['coordinator']]=20;party.command(self.m,dict(action='scene_save',**s));party.init(self.m);self.assertEqual(party.scenes(self.m)[0]['rooms'][s['coordinator']],20)
        with self.m.conn() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM samples').fetchone()[0],1)
    def test_apply_and_bonding(self):
        r=party.apply(self.m,party.scenes(self.m)[3]);self.assertTrue(r['verified_group']);self.assertEqual(sum(x[0]=='volume' for x in self.calls),6);self.assertEqual(sum(x[0]=='join' for x in self.calls),5)
        self.assertFalse(any('Third Floor Left' in x for x in self.calls))
    def test_group_excluded_room_refused(self):
        self.g[monitor.uid(self.names['Garage Door'])]=monitor.uid(self.names['Dining Room']);self.assertRaises(ValueError,party.apply,self.m,party.scenes(self.m)[0]);self.assertEqual(self.calls,[])
    def test_source_follower_refused(self):
        self.g[monitor.uid(self.names['Dining Room'])]=monitor.uid(self.names['Garage Door']);self.assertRaises(ValueError,party.apply,self.m,party.scenes(self.m)[0]);self.assertEqual(self.calls,[])
    def test_invalid_vol_and_bonded(self):
        s=party.scenes(self.m)[0];s['rooms'][s['coordinator']]=51;self.assertRaises(ValueError,party.apply,self.m,s);self.assertEqual(self.calls,[])
        s=party.scenes(self.m)[0];s['rooms'][self.m.devices[-1]['serial']]=12;self.assertRaises(ValueError,party.apply,self.m,s)
    def test_partial(self):
        with patch.object(party,'seturi',side_effect=RuntimeError('failure')):r=party.apply(self.m,party.scenes(self.m)[0]);self.assertTrue(r['partial']);self.assertEqual(len(r['completed']),3)
    def test_master_and_label(self):
        r=party.command(self.m,{'action':'master_volume','rooms':list(self.ds),'value':17});self.assertEqual(len(r['completed']),6)
        party.command(self.m,{'action':'label','ip':'192.168.86.61','name':'Unknown reservation'});self.assertEqual(party.labels(self.m)['192.168.86.61'],'Unknown reservation')
    def test_favorite_parsing(self):
        root=ET.Element('response');ET.SubElement(root,'Result').text='<DIDL-Lite><item id="FV:2/1"><title>Holiday Hits</title><res>x-sonosapi-hls:test</res><resMD>&lt;DIDL-Lite/&gt;</resMD></item></DIDL-Lite>';ET.SubElement(root,'NumberReturned').text='1';ET.SubElement(root,'TotalMatches').text='1'
        with patch.object(monitor,'soap',return_value=root): f=party.favorites(self.m,self.names['Porch']);self.assertEqual(f,[{'id':'FV:2/1','title':'Holiday Hits','playable':True}])
    def test_favorite_queue(self):
        d=self.ds[self.names['Porch']];r=ET.fromstring('<response><FirstTrackNumberEnqueued>3</FirstTrackNumberEnqueued></response>')
        with patch.object(party,'av',return_value=r) as av,patch.object(party,'seturi') as uri:
            party.play_favorite(d,dict(uri='x-sonos-http:test?a=1&b=2',meta='<DIDL-Lite/>'));self.assertEqual([a.args[1] for a in av.call_args_list],['AddURIToQueue','Seek','Play']);self.assertIn('&amp;',av.call_args_list[0].args[2]);self.assertIn('x-rincon-queue:',uri.call_args.args[1])
    def test_ha_unconfigured(self):
        with patch.dict('os.environ',{},clear=True):self.assertFalse(ha_bridge.HA().state()['configured'])
if __name__=='__main__':unittest.main(verbosity=2)
