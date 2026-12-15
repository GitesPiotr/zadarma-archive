import tempfile,unittest,zipfile,xml.etree.ElementTree as ET
from pathlib import Path
from datetime import date,datetime
from decimal import Decimal
from core import Client,ArchiveError,STATS,BILLING,WARSAW,correlate,Cancelled
from test_core import row,DAY,sample_mp3
from reports import *

class Fake:
    def __init__(self):self.calls=[];self.fail=False
    def check(self):pass
    def log(self,s):pass
    def redact(self,s):return str(s)
    def get(self,path,p):
        self.calls.append((path,p.copy())); out=[]
        if p['start'][:10]<='2026-01-07'<=p['end'][:10]:
            if path==STATS:
                if p.get('call_type')!='in':out=[row('123.456',phone='104'),row('123.457',rec=False)]
            else:out=[{'id':'1001','sip':'104','callstart':'2026-01-07 12:34:56','from':'104','to':'48600100200','billseconds':5,'cost':Decimal('.1'),'billcost':Decimal('.03'),'currency':'PLN','disposition':'answered'}]
        if self.fail and path==BILLING:raise ArchiveError('HTTP 503')
        return {'status':'success','start':p['start'],'end':p['end'],'stats':out}
    def recording_url(self,rec):return 'https://api.zadarma.com/v1/pbx/record/download/test/test.mp3'

class ReportTests(unittest.TestCase):
    def test_group_one_call(self):
        calls,unknown=group_calls([row('1',phone='104'),row('2',rec=False)],DAY,DAY,WARSAW)
        self.assertEqual(len(calls),1);self.assertEqual(calls[0]['phone'],'48600100200');self.assertEqual(calls[0]['record_count'],1)
    def test_ambiguity(self):
        calls,_=group_calls([row('1'),row('2',phone='48600100201')],DAY,DAY,WARSAW);self.assertEqual(calls[0]['phone'],'')
    def test_answered_multi(self):
        a=row('1');a['disposition']='busy';b=row('2');b['disposition']='answered';b['seconds']=30
        calls,_=group_calls([a,b],DAY,DAY,WARSAW);self.assertTrue(calls[0]['answered']);self.assertEqual(calls[0]['duration'],30)
    def test_report_selection(self):
        r=row('1');r['disposition']='answered';ss=make_reports([r],[],DAY,DAY,WARSAW,'Europe/Warsaw',{'summary','calls','days'});self.assertEqual([x[0] for x in ss],['Podsumowanie','Wszystkie połączenia','Analiza dzienna','Legenda'])
    def test_cost_currencies(self):
        f=Fake();b,_=fetch_rows(f,DAY,DAY,WARSAW,BILLING);b.append({**b[0],'id':'1002','currency':'EUR','billcost':Decimal('2.34')});ss=make_reports([],b,DAY,DAY,WARSAW,'Europe/Warsaw',{'billing'});self.assertEqual(ss[0][2],[['EUR',1,Decimal('2.34'),5,0],['PLN',1,Decimal('.03'),5,0]])
    def test_cost_missing(self):
        f=Fake();b,_=fetch_rows(f,DAY,DAY,WARSAW,BILLING);b[0].pop('billcost');ss=make_reports([],b,DAY,DAY,WARSAW,'Europe/Warsaw',{'billing'});self.assertEqual(ss[0][2][0][-1],1)
    def test_fetch_pagination(self):
        f=Fake();calls=[]
        def get(path,p):
            calls.append(p['skip']);return {'start':p['start'],'end':p['end'],'stats':[row(str(i)) for i in range(1000)] if p['skip']==0 else [row('1000')]}
        f.get=get;r,w=fetch_rows(f,DAY,DAY,WARSAW,STATS,both_directions=False);self.assertEqual(len(r),1001);self.assertEqual(calls,[0,1000]);self.assertEqual(w,[])
    def test_echo_clipping(self):
        f=Fake();f.get=lambda path,p:{'start':'2026-01-07 00:00:00','end':p['end'],'stats':[]};r,w=fetch_rows(f,DAY,DAY,WARSAW,STATS,both_directions=False);self.assertTrue(w)
    def test_availability(self):
        r=availability(Fake(),30,WARSAW,True,True,today=date(2026,1,20));self.assertEqual(r['pbx'][0].date(),DAY);self.assertEqual(r['billing'][1].date(),DAY);self.assertEqual(r['recordings'][0].date(),DAY);self.assertEqual(r['checked'],1);self.assertEqual(r['confirmed'],1)
    def test_availability_failed_not_empty(self):
        f=Fake();f.fail=True;r=availability(f,30,WARSAW,True,False,today=date(2026,1,20));self.assertTrue(r['errors']);self.assertTrue(any('Niezweryfikowany' in x[-1] for x in r['rows']));self.assertEqual(r['billing'],(None,None))
    def test_xlsx_strings_and_numbers(self):
        with tempfile.TemporaryDirectory() as td:
            p=write_xlsx(Path(td)/'test.xlsx',[('Test',['ID','Kwota','Tekst'],[['001234567890123456789',Decimal('1.2345'),'=HYPERLINK("bad")']])]);
            with zipfile.ZipFile(p) as z:
                self.assertIsNone(z.testzip());
                for n in z.namelist():ET.fromstring(z.read(n))
                tree=ET.fromstring(z.read('xl/worksheets/sheet1.xml'));ns={'s':NS};self.assertEqual(tree.find('.//s:c[@r="A2"]/s:is/s:t',ns).text,'001234567890123456789');self.assertEqual(tree.find('.//s:c[@r="B2"]/s:v',ns).text,'1.2345');self.assertIsNone(tree.find('.//s:f',ns))
    def test_download_package(self):
        r=correlate([row('1')],DAY,DAY,WARSAW)[0]
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);(d/r.filename).write_bytes(sample_mp3());(d/'not-selected.mp3').write_bytes(sample_mp3());(d/'.zadarma_archive.sqlite3').write_bytes(b'sensitive')
            x,z=write_download_package(d,[(r,'Pobrano',r.filename),(r,'Błąd','')],True,True,'test','Europe/Warsaw');self.assertTrue(x.exists());self.assertTrue(z.exists())
            with zipfile.ZipFile(z) as f:self.assertEqual(set(f.namelist()),{x.name,r.filename});self.assertEqual(f.read(r.filename),sample_mp3())
    def test_get_only_allowed(self):
        c=Client('test','dummy')
        with self.assertRaises(ArchiveError):c.get('/v1/request/callback/')
    def test_no_unknown_phone_guess(self):
        r=row('1',phone='104');calls,_=group_calls([r],DAY,DAY,WARSAW);self.assertFalse(calls[0]['phone'])

if __name__=='__main__':unittest.main()
