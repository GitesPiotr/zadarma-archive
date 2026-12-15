"""Read-only reporting, bounded availability scan, and dependency-free XLSX/ZIP export.
No API secrets, authorization headers or signed URLs are included in output.
"""
from __future__ import annotations
import json, math, os, re, tempfile, zipfile
from collections import defaultdict, Counter
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr
from core import (ArchiveError, Cancelled, STATS, BILLING, WARSAW, PAGE, exact_id,
                  canonical_id, phone_digits, parse_call_time, date_bounds, date_chunks,
                  recorded, correlate)

REPORTS = {
    'summary':'Podsumowanie', 'calls':'Wszystkie połączenia', 'incoming':'Przychodzące',
    'outgoing':'Wychodzące', 'missed':'Nieodebrane przychodzące', 'staff':'Numery wewnętrzne SIP',
    'clients':'Rozmówcy', 'billing':'Koszty połączeń', 'recordings':'Nagrania',
    'hours':'Analiza godzinowa', 'days':'Analiza dzienna', 'months':'Analiza miesięczna',
    'raw':'Segmenty PBX (techniczne)'
}
DIR={'in':'Przychodzące','out':'Wychodzące','?':'Nieustalony'}
STAT={'answered':'Odebrane','busy':'Zajęte','cancel':'Anulowane','no answer':'Brak odpowiedzi',
      'call failed':'Błąd połączenia','failed':'Błąd połączenia','no money':'Brak środków',
      'unallocated number':'Numer nie istnieje','no limit':'Limit','no day limit':'Limit dzienny',
      'line limit':'Limit linii','no money, no limit':'Brak środków / limit'}

def integer(v):
    try:
        d=Decimal(str(v)); return int(d) if d.is_finite() and d>=0 and d==int(d) else None
    except (ValueError,TypeError,InvalidOperation,OverflowError):return None

def amount(v):
    try:
        d=Decimal(str(v)); return d if d.is_finite() else None
    except (ValueError,TypeError,InvalidOperation):return None

def dt_text(t):return t.strftime('%Y-%m-%d %H:%M:%S') if t else ''

def direction(row):
    p=str(row.get('pbx_call_id') or '')
    return 'in' if p.startswith('in_') else 'out' if p.startswith('out_') else row.get('_direction') if row.get('_direction') in ('in','out') else '?'

def unique_rows(rows):
    seen=set()
    for r in rows:
        k=json.dumps(r,sort_keys=True,default=str,ensure_ascii=False)
        if k not in seen:seen.add(k);yield r

def fetch_rows(client,first,last,source,path=STATS,*,both_directions=True):
    """Fetch every page, split large intervals. Record clipping/malformed bounds warnings."""
    start,end=date_bounds(first,last,source); rows=[]; warnings=[]
    chunks=list(date_chunks(start,end)); dirs=('in','out') if path==STATS and both_directions else (None,)
    for n,(a,b) in enumerate(chunks,1):
        for d in dirs:
            skip=0; pagekeys=set()
            while True:
                client.check();client.log(f'{"PBX" if path==STATS else "Koszty"} · blok {n}/{len(chunks)} · {DIR.get(d, "wszystkie")} · wiersz {skip+1}')
                p={'start':dt_text(a),'end':dt_text(b),'skip':skip,'limit':PAGE}
                if path==STATS:p.update(version=2)
                if d:p['call_type']=d
                data=client.get(path,p);batch=data.get('stats')
                if not isinstance(batch,list) or any(not isinstance(x,dict) for x in batch):raise ArchiveError('Nieprawidłowa lista statystyk.')
                # A clipped window is not proof of full coverage. Ignore subsecond rounding in echo.
                if skip==0:
                    for fld,cmp,expected in [('start',lambda x,y:x>y,a),('end',lambda x,y:x<y-timedelta(seconds=2),b)]:
                        try:
                            actual=datetime.fromisoformat(str(data[fld])); actual=actual.astimezone(source).replace(tzinfo=None) if actual.tzinfo else actual
                            if cmp(actual,expected):warnings.append(f'{path}: API zawęziło {fld} z {dt_text(expected)} do {dt_text(actual)}.')
                        except (KeyError,ValueError,TypeError):warnings.append(f'{path}: brak potwierdzenia granicy {fld} w odpowiedzi.')
                if len(batch)>=PAGE:
                    fingerprint=json.dumps(batch,sort_keys=True,default=str,ensure_ascii=False)
                    import hashlib
                    k=hashlib.sha256(fingerprint.encode()).digest()
                    if k in pagekeys:raise ArchiveError('Powtórzona strona API; raport byłby niekompletny.')
                    pagekeys.add(k)
                for r in batch:
                    row=dict(r)
                    if d:row['_direction']=d
                    rows.append(row)
                if len(batch)<PAGE:break
                skip+=len(batch)
                if skip>=100000:raise ArchiveError('Zbyt wiele wpisów w bloku; zmniejsz zakres.')
    return list(unique_rows(rows)),list(dict.fromkeys(warnings))

def group_calls(rows,first,last,source):
    """One external PBX call per pbx_call_id; no summing technical legs as conversations."""
    groups=defaultdict(list)
    for n,r in enumerate(unique_rows(rows)):
        pbx=str(r.get('pbx_call_id') or '').strip(); cid=canonical_id(r.get('call_id'))
        groups[('pbx',pbx) if pbx else ('segment',direction(r),cid or str(n))].append(r)
    calls=[]; unknown_times=0
    for k,g in groups.items():
        times=[t for r in g if (t:=parse_call_time(r.get('callstart'),source)) is not None]
        if not times:unknown_times+=1;continue
        t=min(times)
        if not first<=t.date()<=last:continue
        ds={direction(r) for r in g}-{'?'};d=next(iter(ds)) if len(ds)==1 else '?'
        field='clid' if d=='in' else 'destination' if d=='out' else None
        nums=sorted({n for r in g if field and (n:=phone_digits(r.get(field)))})
        statuses={str(r.get('disposition','')).lower().strip() for r in g}-{''}
        answered='answered' in statuses
        status='Odebrane' if answered else STAT.get(next(iter(statuses)),next(iter(statuses))) if len(statuses)==1 else 'Niejednoznaczny' if statuses else 'Nieznany'
        # Max answered leg is an estimate, not the elapsed time across transfers or sum of talk time.
        secs=[v for r in g if str(r.get('disposition','')).lower().strip()=='answered' and (v:=integer(r.get('seconds'))) is not None]
        duration=max(secs) if secs else None if answered else 0
        sips=sorted({exact_id(r.get('sip')) for r in g if exact_id(r.get('sip'))})
        recordings={canonical_id(r.get('call_id')) for r in g if recorded(r.get('is_recorded')) and canonical_id(r.get('call_id'))}
        missing_record=sum(recorded(r.get('is_recorded')) and not canonical_id(r.get('call_id')) for r in g)
        calls.append(dict(pbx=k[1] if k[0]=='pbx' else '', fallback=k[0]!='pbx',time=t,direction=d,phone=nums[0] if len(nums)==1 else '', candidates='; '.join(nums),status=status,answered=answered,known=answered or (bool(statuses) and statuses.issubset(STAT)),duration=duration,sips=sips,record_count=len(recordings),record_missing=missing_record,segments=len(g)))
    return sorted(calls,key=lambda x:x['time']),unknown_times

CALL_HEADER=['Data i godzina (PL)','Kierunek','Numer rozmówcy','Możliwe numery','Status','Czas (s, maks. segment odebrany)','SIP (wszystkie)','Nagrania z ID','Nagrania bez ID','Segmenty','PBX ID','Metoda zliczania']
def call_row(c):return [dt_text(c['time']),DIR[c['direction']],c['phone'],c['candidates'],c['status'],c['duration'],', '.join(c['sips']),c['record_count'],c['record_missing'],c['segments'],c['pbx'],'PBX' if not c['fallback'] else 'Zastępczy segment – brak PBX ID']

def stats_row(key,cs):
    answered=sum(c['answered'] for c in cs);known=sum(c['known'] for c in cs);secs=[c['duration'] for c in cs if c['answered'] and c['duration'] is not None]
    return [key,len(cs),sum(c['direction']=='in' for c in cs),sum(c['direction']=='out' for c in cs),answered,known-answered,len(cs)-known,sum(secs),round(sum(secs)/len(secs),2) if secs else None,round(answered/known*100,2) if known else None,sum(c['record_count'] for c in cs)]
AGG_HEADER=['Grupa','Połączenia','Przychodzące','Wychodzące','Odebrane','Nieodebrane / inne nieudane','Status nieznany','Czas (s, szac.)','Średni czas odebranych (s, szac.)','Odbieralność znanych (%)','Nagrania z ID']

def aggregate(calls,key):
    g=defaultdict(list)
    for c in calls:
        for k in key(c):g[k].append(c)
    return [stats_row(k,cs) for k,cs in sorted(g.items())]

REC_HEADER=['Data i godzina (PL)','Numer telefonu','Kierunek','Czas segmentu (s)','Nazwa planowana','Plik lokalny','Status','ID nagrania','PBX ID','Uwagi']
def recording_row(r,filename='',status=None):
    return [dt_text(r.start),r.phone,DIR.get(r.direction,DIR['?']),integer(r.seconds),r.filename,filename,status or r.status,r.record_id,r.pbx,r.note]

def notes(first,last,zone,warnings,unknown=0):
    rows=[['Zakres wybrany (PL)',f'{first} – {last}'],['Strefa źródłowa',zone],['Źródło','https://zadarma.com/en/support/api/'],['Metoda PBX','Jedno połączenie = pbx_call_id. Brak PBX ID: techniczny segment, oznaczony oddzielnie.'],['Czas','Szacunek: maksimum czasu odebranego segmentu w grupie PBX; transfery mogą zmieniać rzeczywisty czas.'],['Status','Odebrane, jeśli co najmniej jeden segment jest answered; pozostałe statusy mogą być niejednoznaczne.'],['Odbieralność','Odebrane / połączenia ze znanym statusem, w %.'],['Numery SIP','Przypisanie do wszystkich SIP w grupie; sumy nie muszą równać się liczbie rozmów. Nie są to nazwiska pracowników.'],['Rozmówcy','Numer tylko przy jednoznacznym dopasowaniu; w przeciwnym razie osobna grupa.'],['Nagrania','Flaga is_recorded wskazuje nagranie w statystykach; nie gwarantuje obecności MP3.'],['Koszty','Oddzielne ogólne statystyki /v1/statistics/; billcost to koszt naliczony, cost to stawka za minutę. Waluty nie są sumowane razem. Brak uzgodnienia z fakturą, nie obejmuje abonamentów.'],['Brak poprawnej daty',unknown],['Retencja','Puste okresy mogą oznaczać brak ruchu lub brak danych. Raport nie dowodzi pełnej retencji.']]
    rows += [['Ostrzeżenie',w] for w in warnings]
    return ('Legenda',['Pozycja','Opis'],rows)

def make_reports(rows,bills,first,last,source,zone,selected,warnings=()):
    calls,unknown=group_calls(rows,first,last,source); sheets=[]; warn=list(warnings)
    recs=correlate(rows,first,last,source,'all')
    if 'summary' in selected:
        s=stats_row('Razem',calls);sheets.append(('Podsumowanie',['Wskaźnik','Wartość'],[[k,v] for k,v in zip(AGG_HEADER[1:],s[1:])]+[['Nieznane daty grup',unknown],['Grupy bez PBX ID',sum(c['fallback'] for c in calls)],['Nagrania w statystykach (unikalne ID + bez ID)',len(recs)]]))
    for key,filterfn in [('calls',lambda c:True),('incoming',lambda c:c['direction']=='in'),('outgoing',lambda c:c['direction']=='out'),('missed',lambda c:c['direction']=='in' and c['known'] and not c['answered'])]:
        if key in selected:sheets.append((REPORTS[key],CALL_HEADER,[call_row(c) for c in calls if filterfn(c)]))
    for key,fn in [('staff',lambda c:c['sips'] or ['Nieustalony']),('clients',lambda c:[c['phone'] or 'Nieustalony / wiele numerów']),('hours',lambda c:[c['time'].strftime('%H:00')]),('days',lambda c:[c['time'].date().isoformat()]),('months',lambda c:[c['time'].strftime('%Y-%m')])]:
        if key in selected:sheets.append((REPORTS[key],AGG_HEADER,aggregate(calls,fn)))
    if 'recordings' in selected:sheets.append(('Nagrania',REC_HEADER,[recording_row(r,status='W statystykach – dostępność MP3 niezweryfikowana' if r.filename else r.status) for r in recs]))
    if 'billing' in selected:
        det=[];tot=defaultdict(lambda:[0,Decimal(0),0,0]); seen=set();bad=0;missing=0
        for r in unique_rows(bills):
            t=parse_call_time(r.get('callstart'),source)
            if not t:bad+=1;continue
            if not first<=t.date()<=last:continue
            cid=exact_id(r.get('id'))
            if cid and cid in seen:warn.append('Powtórzone ID w statystykach kosztów – użyto pierwszego wpisu.');continue
            if cid:seen.add(cid)
            cur=str(r.get('currency') or 'Nieustalona');cost=amount(r.get('billcost'));sec=integer(r.get('billseconds'))
            q=tot[cur];q[0]+=1;q[2]+=sec or 0
            if cost is not None:q[1]+=cost
            else:q[3]+=1;missing+=1
            det.append([dt_text(t),cid,exact_id(r.get('sip')),exact_id(r.get('from')),exact_id(r.get('to')),str(r.get('description') or ''),str(r.get('disposition') or ''),sec,amount(r.get('cost')),cost,cur])
        sheets.append(('Koszty wg walut',['Waluta','Wpisy rozliczeniowe','Suma znanych kosztów','Sekundy rozliczone','Wpisy bez kwoty'],[[k,*v] for k,v in sorted(tot.items())]))
        sheets.append(('Koszty połączeń',['Data PL','ID','SIP','Z numeru','Na numer','Opis','Status API','Sekundy rozliczone','Stawka za minutę','Koszt naliczony','Waluta'],det))
        if bad or missing:warn.append(f'Koszty: {bad} wpisów bez poprawnej daty; {missing} wpisów bez kwoty. Nie są traktowane jako koszt 0.')
    if 'raw' in selected:
        raw=[]
        for r in unique_rows(rows):
            t=parse_call_time(r.get('callstart'),source)
            if t and not first<=t.date()<=last:continue
            raw.append([dt_text(t),str(r.get('callstart') or ''),DIR[direction(r)],exact_id(r.get('call_id')),str(r.get('pbx_call_id') or ''),exact_id(r.get('sip')),exact_id(r.get('clid')),exact_id(r.get('destination')),str(r.get('disposition') or ''),integer(r.get('seconds')),recorded(r.get('is_recorded'))])
        sheets.append(('Segmenty PBX',['Data PL','Data źródłowa','Kierunek','Call ID','PBX ID','SIP','CLID','Destination','Status API','Sekundy','Flaga nagrania'],raw))
    sheets.append(notes(first,last,zone,list(dict.fromkeys(warn)),unknown));return sheets


def availability(client,days,source,include_billing=True,check_links=False,today=None):
    """Probe bounded date windows. Empty/failed windows are not assumed expired."""
    today=today or datetime.now(WARSAW).date();first=today-timedelta(days=days-1)
    sections=[];pbx_times=[];bill_times=[];flagged=[];errors=[];coverage=[]
    a=first
    while a<=today:
        b=min(today,a+timedelta(days=25));client.check();client.log(f'Dostępność · {a} – {b}')
        for path in ([STATS,BILLING] if include_billing else [STATS]):
            try:
                # Combined PBX request is supported by API; avoid two direction calls for availability only.
                rows,warn=fetch_rows(client,a,b,source,path,both_directions=False)
                dates=[];recs=[];bad=0
                for r in rows:
                    t=parse_call_time(r.get('callstart'),source)
                    if not t:bad+=1;continue
                    if not a<=t.date()<=b:continue
                    dates.append(t)
                    if path==STATS and recorded(r.get('is_recorded')):
                        recs.append((t,exact_id(r.get('call_id'))))
                (pbx_times if path==STATS else bill_times).extend(dates);flagged.extend(recs)
                state='Dane' if dates else 'Brak wpisów w odpowiedzi'
                if warn or bad:state+=' / zakres niepewny';coverage.extend(warn)
                sections.append([a.isoformat(),b.isoformat(),'PBX' if path==STATS else 'Koszty',len(dates),len(recs),dt_text(min(dates)) if dates else '',dt_text(max(dates)) if dates else '',state])
            except Cancelled:raise
            except ArchiveError as e:
                msg=client.redact(str(e));errors.append(msg);sections.append([a.isoformat(),b.isoformat(),'PBX' if path==STATS else 'Koszty',None,None,'','','Niezweryfikowany: '+msg])
                if 'HTTP 401' in msg or 'HTTP 403' in msg:raise
        a=b+timedelta(days=1)
    link_times=[];link_checked=0;link_errors=[]
    if check_links:
        from core import Recording
        ordered=sorted(set((t,rid) for t,rid in flagged if rid)); candidates=list(dict.fromkeys(ordered[:5]+ordered[-5:]))
        for t,rid in candidates:
            client.check();link_checked+=1;client.log(f'Sprawdzanie linku {link_checked}/{len(candidates)}…')
            try:client.recording_url(Recording(rid,'','?','',t,''));link_times.append(t)
            except Cancelled:raise
            except ArchiveError as e:link_errors.append(client.redact(str(e)))
    def limits(times):return (min(times),max(times)) if times else (None,None)
    return dict(first=first,last=today,pbx=limits(pbx_times),billing=limits(bill_times),recordings=limits([t for t,_ in flagged]),links=limits(link_times),checked=link_checked,confirmed=len(link_times),rows=sections,errors=errors,coverage=coverage,link_errors=link_errors,include_billing=include_billing)

# XLSX is generated at runtime without external packages. Only inline strings (never formulas).
NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG='http://schemas.openxmlformats.org/package/2006/relationships'
CT='http://schemas.openxmlformats.org/package/2006/content-types'
INVALID_XML=re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
def xmltext(v):return escape(INVALID_XML.sub('',str(v))[:32767])
def colnum(n):
    s=''
    while n:n,r=divmod(n-1,26);s=chr(65+r)+s
    return s

def cell(ref,v,style):
    if v is None:return f'<c r="{ref}" s="{style}"/>'
    if isinstance(v,bool):return f'<c r="{ref}" s="{style}" t="b"><v>{int(v)}</v></c>'
    if isinstance(v,(int,float,Decimal)) and (not isinstance(v,float) or math.isfinite(v)) and (not isinstance(v,Decimal) or v.is_finite()):
        return f'<c r="{ref}" s="{style}" t="n"><v>{v}</v></c>'
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{xmltext(v)}</t></is></c>'

STYLES=f'''<styleSheet xmlns="{NS}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF17365D"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFF1F5F9"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFill="1" applyFont="1" applyAlignment="1"><alignment wrapText="1" vertical="center"/></xf><xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0" applyFill="1"/><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''

def write_xlsx(path,sheets,dashboard=None):
    if dashboard is not None:
        from dashboard import chart_data_rows,dashboard_sheet,dashboard_styles,drawing_xml,chart_xml
        chart_rows,chart_ranges=chart_data_rows(dashboard)
        sheets=[('Dashboard',['Przegląd'],[])]+list(sheets)
        if dashboard['charts']:
            data_width=max(2,max(len(r) for r in chart_rows))
            sheets.append(('Dane wykresów',['Grupa / okres',*[f'Seria {n}' for n in range(1,data_width)]],chart_rows))
        dash_xml,dash_start=dashboard_sheet(dashboard)
        charts=dashboard['charts']
    else:charts=[]
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True); fd,tmp=tempfile.mkstemp(suffix='.xlsx.part',dir=path.parent);os.close(fd)
    used=set();names=[]
    try:
        for name,headers,rows in sheets:
            name=re.sub(r'[\\/:?*\[\]]',' ',name)[:31] or 'Raport';base=name;i=2
            while name.lower() in used:name=base[:27]+' '+str(i);i+=1
            used.add(name.lower());names.append(name)
            if len(rows)>1048575 or len(headers)>16384:raise ArchiveError('Raport przekracza limit arkusza Excel; skróć okres.')
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            z.writestr('[Content_Types].xml',f'<Types xmlns="{CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'+''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1,len(sheets)+1))+(''.join(f'<Override PartName="/xl/charts/chart{k}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>' for k in range(1,len(charts)+1))+'<Override PartName="/xl/drawings/drawing1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>' if charts else '')+'</Types>')
            z.writestr('_rels/.rels',f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
            z.writestr('xl/workbook.xml',f'<workbook xmlns="{NS}" xmlns:r="{REL}"><bookViews><workbookView/></bookViews><sheets>'+''.join(f'<sheet name={quoteattr(n)} sheetId="{i}" r:id="rId{i}"/>' for i,n in enumerate(names,1))+'</sheets></workbook>')
            z.writestr('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{PKG}">'+''.join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1,len(sheets)+1))+f'<Relationship Id="rId{len(sheets)+1}" Type="{REL}/styles" Target="styles.xml"/></Relationships>')
            z.writestr('xl/styles.xml',dashboard_styles(STYLES) if dashboard is not None else STYLES)
            if dashboard is not None:
                z.writestr('xl/worksheets/sheet1.xml',dash_xml)
            if charts:
                z.writestr('xl/worksheets/_rels/sheet1.xml.rels',f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/drawing" Target="../drawings/drawing1.xml"/></Relationships>')
                z.writestr('xl/drawings/drawing1.xml',drawing_xml(charts,dash_start))
                z.writestr('xl/drawings/_rels/drawing1.xml.rels',f'<Relationships xmlns="{PKG}">'+''.join(f'<Relationship Id="rId{k}" Type="{REL}/chart" Target="../charts/chart{k}.xml"/>' for k in range(1,len(charts)+1))+'</Relationships>')
                for k,(chart,(a,b)) in enumerate(zip(charts,chart_ranges),1):
                    z.writestr(f'xl/charts/chart{k}.xml',chart_xml(chart,a+1,b+1,names[-1]))
            for i,(sheet_name,headers,rows) in enumerate(sheets,1):
                if dashboard is not None and i==1:continue
                widths=[max(13,min(42,max(len(str(h)),*(len(str(r[j])) for r in rows[:200] if j<len(r) and r[j] is not None),0)+2)) for j,h in enumerate(headers)]
                if sheet_name in ('Legenda','Informacje'):widths=[34,88]
                # Keep the sheet streaming instead of creating a huge in-memory XML string.
                last=f'{colnum(len(headers))}{len(rows)+1}'
                with z.open(f'xl/worksheets/sheet{i}.xml','w') as f:
                    def put(s):f.write(s.encode('utf-8'))
                    put(f'<worksheet xmlns="{NS}"><dimension ref="A1:{last}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="16"/><cols>'+''.join(f'<col min="{j}" max="{j}" width="{w}" customWidth="1"/>' for j,w in enumerate(widths,1))+'</cols><sheetData>')
                    for rowno,row in enumerate([headers,*rows],1):
                        st=1 if rowno==1 else 3 if sheet_name in ('Legenda','Informacje') else 2 if rowno%2==0 else 0
                        height=' ht="36" customHeight="1"' if rowno==1 else ' ht="45" customHeight="1"' if sheet_name in ('Legenda','Informacje') else ''
                        put(f'<row r="{rowno}"'+height+'>'+''.join(cell(f'{colnum(j)}{rowno}',v,st) for j,v in enumerate(row,1))+'</row>')
                    put(f'</sheetData>'+('' if sheet_name=='Dane wykresów' else f'<autoFilter ref="A1:{last}"/>')+'</worksheet>')
        os.replace(tmp,path);return path
    finally:Path(tmp).unlink(missing_ok=True)

def unique_path(folder,stem,ext):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);p=folder/(stem+ext);i=2
    while p.exists():p=folder/(f'{stem}_{i:02d}'+ext);i+=1
    return p

def write_download_package(folder,entries,report=True,package=False,period='',zone=''):
    """Entries are (recording, final status, basename or empty). Include only actual selected files."""
    folder=Path(folder).resolve();stamp=datetime.now().strftime('%Y%m%d_%H%M%S');base='Zadarma_nagrania_'+stamp
    xlsx=None;zp=None
    if report or package:
        xlsx=unique_path(folder,base,'.xlsx');write_xlsx(xlsx,[('Nagrania',REC_HEADER,[recording_row(r,name,st) for r,st,name in entries]),('Informacje',['Pozycja','Wartość'],[['Zakres listy (PL)',period],['Strefa źródłowa',zone],['Źródło','https://zadarma.com/en/support/api/'],['Zawartość','Tylko pozycje wybrane do tej operacji; błędy i pominięcia pozostają w raporcie.']])])
    if package:
        zp=unique_path(folder,base,'.zip');fd,tmp=tempfile.mkstemp(suffix='.zip.part',dir=folder);os.close(fd)
        try:
            with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as z:
                z.write(xlsx,xlsx.name);seen=set()
                for _,st,name in entries:
                    if not name or Path(name).name!=name or name in seen:continue
                    p=folder/name
                    if p.is_file() and not p.is_symlink() and p.suffix.lower()=='.mp3':z.write(p,p.name);seen.add(name)
            os.replace(tmp,zp)
        finally:Path(tmp).unlink(missing_ok=True)
    return xlsx,zp
