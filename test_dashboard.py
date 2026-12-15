import unittest,tempfile,zipfile,xml.etree.ElementTree as ET
from datetime import date,timedelta
from pathlib import Path
from decimal import Decimal
from core import WARSAW
from test_core import row,DAY
from reports import make_reports,write_xlsx,REPORTS,NS
from dashboard import build_dashboard,chart_data_rows,CH

class DashboardTests(unittest.TestCase):
    def data(self,rows,bills,selected=None,first=DAY,last=DAY):
        selected=set(REPORTS) if selected is None else selected
        sheets=make_reports(rows,bills,first,last,WARSAW,'Europe/Warsaw',selected)
        return sheets,build_dashboard(rows,bills,first,last,WARSAW,selected,sheets,[])
    def test_grouped_and_no_extra_api(self):
        a,b=row('123',phone='104'),row('124',rec=False)
        a['disposition']=b['disposition']='answered'
        s,d=self.data([a,b],[])
        cards=dict(d['cards'])
        self.assertEqual(cards['Połączenia PBX'],1);self.assertEqual(cards['Odebrane'],1)
        self.assertEqual(cards['Nagrania w statystykach'],1)
        self.assertEqual(sum(sum(v) for _,v in d['charts'][0]['series']),1)
    def test_unknown_status_and_direction(self):
        a=row('123');a['disposition']='undocumented';a['pbx_call_id']='unknown';a.pop('_direction',None)
        s,d=self.data([a],[])
        card=dict(d['cards']);self.assertEqual(card['Odebrane'],0);self.assertEqual(card['Nieodebrane / nieudane'],0)
        self.assertEqual(card['Odbieralność przych.'],'—')
        self.assertEqual(sum(d['charts'][1]['series'][0][1]),1)
    def test_empty_and_billing_only(self):
        s,d=self.data([],[],{'summary'})
        self.assertEqual(d['charts'],[]);self.assertEqual(dict(d['cards'])['Połączenia PBX'],0)
        s,d=self.data([],[],{'billing'})
        self.assertEqual(d['cards'],[]);self.assertEqual(d['charts'],[])
    def test_currency_and_missing(self):
        b={'id':'1','callstart':'2026-01-07 12:34:56','currency':'PLN','billcost':Decimal('1.05')}
        s,d=self.data([],[b,{**b,'id':'2','currency':'EUR','billcost':Decimal('2.34')},{**b,'id':'3','billcost':None}],{'billing'})
        self.assertEqual(d['costs'],[('EUR',1,Decimal('2.34'),0),('PLN',2,Decimal('1.05'),1)])
        self.assertEqual(len(d['charts']),2);self.assertNotEqual(d['charts'][0]['unit'],d['charts'][1]['unit'])
    def test_periods(self):
        for days,term in [(7,'dni'),(64,'tygodni'),(400,'miesięcy')]:
            _,d=self.data([row('1')],[],{'summary'},DAY-timedelta(days=days-1),DAY)
            self.assertIn(term,d['charts'][0]['title'])
            self.assertEqual(sum(sum(v) for _,v in d['charts'][0]['series']),1)
    def test_native_chart_parts_and_data(self):
        s,d=self.data([row('123')],[])
        with tempfile.TemporaryDirectory() as td:
            p=write_xlsx(Path(td)/'dashboard.xlsx',s,d)
            with zipfile.ZipFile(p) as z:
                self.assertIsNone(z.testzip())
                for path in z.namelist():ET.fromstring(z.read(path))
                self.assertEqual(len([n for n in z.namelist() if n.startswith('xl/charts/chart')]),len(d['charts']))
                workbook=ET.fromstring(z.read('xl/workbook.xml'));self.assertEqual(workbook.find(f'.//{{{NS}}}sheet').get('name'),'Dashboard')
                data_sheet=ET.fromstring(z.read(f'xl/worksheets/sheet{len(s)+2}.xml'))
                ns={'c':CH,'s':NS}
                for k,(_,end) in enumerate(chart_data_rows(d)[1],1):
                    root=ET.fromstring(z.read(f'xl/charts/chart{k}.xml'))
                    for series in root.findall('.//c:ser',ns):
                        formula=series.find('c:val/c:numRef/c:f',ns).text
                        start=formula.split('!')[1].split(':')[0].replace('$','')
                        expected=series.find('c:val/c:numRef/c:numCache/c:pt/c:v',ns).text
                        saved=data_sheet.find(f'.//s:c[@r="{start}"]/s:v',ns).text
                        self.assertEqual(Decimal(expected),Decimal(saved))
    def test_empty_export(self):
        s,d=self.data([],[],{'billing'})
        with tempfile.TemporaryDirectory() as td:
            p=write_xlsx(Path(td)/'empty.xlsx',s,d)
            with zipfile.ZipFile(p) as z:
                self.assertNotIn('xl/drawings/drawing1.xml',z.namelist())
                self.assertIn('Dashboard',z.read('xl/workbook.xml').decode())

if __name__=='__main__':unittest.main()
