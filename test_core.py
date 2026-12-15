import base64, hashlib, hmac, json, tempfile, unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event
from core import *

DAY=date(2026,1,7)
def row(cid, pbx='out_test', phone='48600100200', time='2026-01-07 12:34:56', rec=True, d='out'):
    return {'call_id':cid,'pbx_call_id':pbx,'destination':phone if d=='out' else '104','clid':phone if d=='in' else '104',
            'callstart':time,'seconds':5,'is_recorded':rec,'_direction':d}

def sample_mp3():
    # MPEG1 Layer III, 128kbps, 44100Hz, 417 bytes/frame; synthetic structural fixture, not speech.
    return (bytes.fromhex('fffb9000')+b'\0'*413)*4

class FakeClient:
    def __init__(self): self.calls=0
    def check(self):pass
    def recording_url(self,rec): self.calls+=1; return 'https://api.zadarma.com/v1/pbx/record/download/test/fixture.mp3'
    def download_to(self,url,target):
        data=sample_mp3()+bytes([0])*0;Path(target).write_bytes(data);return len(data),hashlib.sha256(data).hexdigest()

class Tests(unittest.TestCase):
    def test_signature(self):
        q=canonical_query({'start':'2026-01-07 00:00:00','call_type':'out','note':'a~b +c'})
        self.assertEqual(q,'call_type=out&note=a%7Eb+%2Bc&start=2026-01-07+00%3A00%3A00')
        expected='key:'+base64.b64encode(hmac.new(b'secret',('/v1/info/balance/'+hashlib.md5(b'').hexdigest()).encode(),hashlib.sha1).hexdigest().encode()).decode()
        self.assertEqual(authorization('key','secret','/v1/info/balance/',''),expected)
    def test_decimal(self):
        r=json.loads('{"call_id":1234567890.123456789}',parse_float=Decimal)
        self.assertEqual(exact_id(r['call_id']),'1234567890.123456789');self.assertEqual(exact_id(1.2),'')
    def test_correlation_other_segment(self):
        rr=correlate([row('1.01',phone='104'),row('1.02',phone='48600100200',rec=False)],DAY,DAY,WARSAW)
        self.assertEqual(len(rr),1);self.assertEqual(rr[0].phone,'48600100200');self.assertEqual(rr[0].filename,'48600100200_2026-01-07_12-34-56.mp3');self.assertEqual(rr[0].record_id,'1.01')
    def test_incoming(self):
        rr=correlate([row('2.01',pbx='in_a',d='in',phone='500123456')],DAY,DAY,WARSAW)
        self.assertEqual(rr[0].phone,'500123456');self.assertEqual(rr[0].direction,'in')
    def test_ambiguity(self):
        rr=correlate([row('1',phone='48600100200'),row('2',phone='48600100201',rec=False)],DAY,DAY,WARSAW)
        self.assertFalse(rr[0].filename);self.assertEqual(len(rr[0].candidates),2)
    def test_multiple_recordings(self):
        rr=correlate([row('1'),row('2')],DAY,DAY,WARSAW);self.assertEqual(len(rr),2)
    def test_deduplicate_id(self):
        rr=correlate([row('1.010'),row('1.01')],DAY,DAY,WARSAW);self.assertEqual(len(rr),1)
    def test_same_id_other_pbx(self):
        rr=correlate([row('1',pbx='out_a'),row('1',pbx='out_b')],DAY,DAY,WARSAW);self.assertFalse(rr[0].filename)
    def test_missing_id_reported(self):
        rr=correlate([row('')],DAY,DAY,WARSAW);self.assertEqual(rr[0].status,'Brak ID nagrania')
    def test_outside_period(self):
        self.assertEqual(correlate([row('1',time='2026-01-06 12:00:00')],DAY,DAY,WARSAW),[])
    def test_timezone(self):
        self.assertEqual(parse_call_time('2026-01-07 12:00:00',timezone.utc),datetime(2026,1,7,13))
        self.assertEqual(parse_call_time('2026-07-07 12:00:00',timezone.utc),datetime(2026,7,7,14))
        self.assertIsNone(parse_call_time('2026-03-29 02:10:00',WARSAW))
    def test_chunks(self):
        a=datetime(2025,1,1);b=datetime(2025,4,1);chunks=list(date_chunks(a,b));self.assertEqual(chunks[0][0],a);self.assertEqual(chunks[-1][1],b)
        for left,right in zip(chunks,chunks[1:]):self.assertEqual(left[1]+timedelta(seconds=1),right[0])
    def test_pagination(self):
        c=Client('test','dummy');calls=[]
        def fake(path,p):
            calls.append(p.copy());return {'status':'success','stats':[row(str(x)) for x in range(1000)] if p['skip']==0 else [row('1000')]}
        c.get=fake;rr=c.stats(DAY,DAY,WARSAW,'out');self.assertEqual(len(rr),1001);self.assertEqual([x['skip'] for x in calls],[0,1000])
    def test_repeated_page(self):
        c=Client('test','dummy');c.get=lambda path,p:{'status':'success','stats':[row(str(x)) for x in range(1000)]}
        with self.assertRaises(ArchiveError):c.stats(DAY,DAY,WARSAW,'out')
    def test_url(self):
        good='https://api.zadarma.com/v1/pbx/record/download/abc/1-2-3.mp3';self.assertEqual(validate_url(good),good)
        for u in ['http://api.zadarma.com/v1/pbx/record/download/a.mp3','https://evil.example/a.mp3','https://api.zadarma.com@evil.example/a.mp3','https://api.zadarma.com/v1/pbx/record/download/%2e%2e/a.mp3']:
            with self.assertRaises(ArchiveError):validate_url(u)
    def test_record_request(self):
        c=Client('test','dummy');r=correlate([row('1.010')],DAY,DAY,WARSAW)[0];calls=[]
        def fake(path,p):
            calls.append((path,p));return {'status':'success','link':'https://api.zadarma.com/v1/pbx/record/download/abc/1-1.010-3.mp3'}
        c.get=fake;self.assertTrue(c.recording_url(r).endswith('.mp3'));self.assertEqual(calls[0][1]['call_id'],'1.010')
    def test_multiple_links(self):
        c=Client('test','dummy');r=correlate([row('1.01')],DAY,DAY,WARSAW)[0]
        c.get=lambda path,p:{'status':'success','links':['https://api.zadarma.com/v1/pbx/record/download/a/2-1.01-3.mp3','https://api.zadarma.com/v1/pbx/record/download/b/2-9.01-3.mp3']}
        self.assertIn('2-1.01-',c.recording_url(r))
    def test_mp3(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'sample.mp3';p.write_bytes(sample_mp3());self.assertTrue(plausible_mp3(p));p.write_bytes(b'<html>error</html>');self.assertFalse(plausible_mp3(p));p.write_bytes(sample_mp3()[:100]);self.assertFalse(plausible_mp3(p))
    def test_archive_rename_skip_and_collision(self):
        with tempfile.TemporaryDirectory() as td:
            a=Archive(td,'account');c=FakeClient();r=correlate([row('1')],DAY,DAY,WARSAW)[0]
            p,st=a.save(c,r);self.assertEqual(p.name,r.filename);self.assertEqual(st,'Pobrano');self.assertEqual(p.read_bytes(),sample_mp3());p2,st=a.save(c,r);self.assertEqual(p,p2);self.assertEqual(c.calls,1)
            # Different ID, same timestamp/name: protect existing file and never overwrite.
            r2=correlate([row('2')],DAY,DAY,WARSAW)[0];p2,st=a.save(c,r2,skip=True);self.assertNotEqual(p,p2);self.assertTrue(p2.name.endswith('_02.mp3'));a.close()
    def test_corrupted_existing_redownload(self):
        with tempfile.TemporaryDirectory() as td:
            a=Archive(td,'account');c=FakeClient();r=correlate([row('1')],DAY,DAY,WARSAW)[0];p,_=a.save(c,r);p.write_bytes(b'bad');p2,st=a.save(c,r);self.assertEqual(st,'Pobrano');self.assertNotEqual(p,p2);self.assertEqual(c.calls,2);a.close()
    def test_cancel(self):
        e=Event();c=Client('test','dummy',cancel=e);e.set()
        with self.assertRaises(Cancelled):c.check()

if __name__=='__main__':unittest.main()
