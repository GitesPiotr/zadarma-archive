"""One local, read-only dashboard model for Tk preview and native XLSX charts."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from xml.sax.saxutils import escape

from portable_support import VERSION, FONT

PALETTE = ['2864B8','168C82','E38B32','78889E','BD4D60','805EB0']

def chart(title, labels, series, kind='col', unit='Połączenia'):
    return dict(title=title, labels=list(labels), series=list(series), kind=kind, unit=unit)

def build_dashboard(rows,bills,first,last,source,selected,sheets,warnings):
    # Reuse the report's grouping and exact cost totals. No network access.
    from reports import group_calls
    calls_loaded=bool(selected-{'billing'})
    calls,unknown=group_calls(rows,first,last,source) if calls_loaded else ([],0)
    cards=[]; charts=[]; notes=[]
    if calls_loaded:
        count=len(calls)
        incoming=[c for c in calls if c['direction']=='in'];outgoing=[c for c in calls if c['direction']=='out']
        answered=sum(c['answered'] for c in calls)
        known=sum(c['known'] for c in calls)
        known_in=sum(c['known'] for c in incoming);answered_in=sum(c['answered'] for c in incoming)
        durations=[c['duration'] for c in calls if c['answered'] and c['duration'] is not None]
        rec_table=next((x for x in sheets if x[0]=='Nagrania'),None)
        from core import correlate
        rec_count=len(rec_table[2]) if rec_table else len(correlate(rows,first,last,source,'all'))
        cards=[
          ('Połączenia PBX',count),('Przychodzące',len(incoming)),('Wychodzące',len(outgoing)),
          ('Odebrane',answered),('Nieodebrane / nieudane',known-answered),('Odbieralność przych.',f'{answered_in/known_in:.1%}' if known_in else '—'),
          ('Łączny czas (szac.)',fmt_seconds(sum(durations)) if durations else '—'),
          ('Średni czas (szac.)',fmt_seconds(round(sum(durations)/len(durations))) if durations else '—'),
          ('Nagrania w statystykach',rec_count)
        ]
        if count:
            span=(last-first).days+1
            if span<=31:
                keys=[(first+timedelta(days=i)).isoformat() for i in range(span)]
                def key(c):return c['time'].date().isoformat()
                title='Połączenia wg dni'
            elif span<=180:
                start=first-timedelta(days=first.weekday())
                keys=[(start+timedelta(days=i)).isoformat() for i in range(0,(last-start).days+1,7)]
                def key(c):
                    d=c['time'].date();return (d-timedelta(days=d.weekday())).isoformat()
                title='Połączenia wg tygodni (od pon.)'
            else:
                keys=[]; d=first.replace(day=1)
                while d<=last:
                    keys.append(d.strftime('%Y-%m'));d=(d.replace(day=28)+timedelta(days=4)).replace(day=1)
                def key(c):return c['time'].strftime('%Y-%m')
                title='Połączenia wg miesięcy'
            counts=Counter((key(c),c['direction']) for c in calls)
            labels=[k[5:] if span<=31 else k for k in keys]
            series=[(name,[counts[k,d] for k in keys]) for d,name in [('in','Przychodzące'),('out','Wychodzące'),('?','Nieustalony')]]
            if not any(series[-1][1]):series.pop()
            charts.append(chart(title,labels,series,kind='stack'))
            charts.append(chart('Wynik połączenia',['Odebrane','Nieudane','Nieznany'],[('Połączenia',[answered,known-answered,count-known])],kind='bar'))
            hours=Counter(c['time'].hour for c in calls)
            charts.append(chart('Aktywność według godzin (PL)',[f'{h:02d}:00' for h in range(24)],[('Połączenia',[hours[h] for h in range(24)])]))
            dirs=[('Przychodzące',len(incoming)),('Wychodzące',len(outgoing)),('Nieustalony',count-len(incoming)-len(outgoing))]
            charts.append(chart('Kierunki połączeń',[r[0] for r in dirs],[('Połączenia',[r[1] for r in dirs])],kind='bar'))
            sip_counts=Counter(sip for c in calls for sip in c['sips'])
            top=sip_counts.most_common(10)
            if top:charts.append(chart('Najaktywniejsze SIP (TOP 10)',[x[0] for x in top],[('Przypisane połączenia',[x[1] for x in top])],kind='bar'))
            top=Counter(c['phone'] for c in calls if c['phone']).most_common(10)
            if top:charts.append(chart('Najczęstsi rozmówcy (TOP 10)',[x[0] for x in top],[('Połączenia',[x[1] for x in top])],kind='bar'))
        else:notes.append('Brak grup PBX z poprawną datą w odpowiedzi. Nie jest to dowód braku połączeń.')
        notes.append(f'Połączenia wg PBX ID; grupy zastępcze bez PBX ID: {sum(c["fallback"] for c in calls)}; grupy bez daty: {unknown}.')
        notes.append('Czasy są szacunkami z najdłuższego odebranego segmentu; odbieralność = odebrane / przychodzące ze znanym statusem.')
        notes.append('Połączenie może być przypisane do kilku SIP; rozmówcy tylko z jednoznacznym numerem. Flaga nagrania nie potwierdza MP3.')
        notes.append('Wykresy pokazują otrzymane wpisy. Zero w danym okresie nie potwierdza, że nie było rozmów.')
    else:notes.append('Nie pobierano statystyk PBX: wybrano wyłącznie koszty.')
    costs=[]
    cost_rows=next((s[2] for s in sheets if s[0]=='Koszty wg walut'),None)
    if cost_rows is not None:
        for currency,n,total,sec,missing in cost_rows:
            costs.append((currency,n,total if missing<n else None,missing))
        if not costs:notes.append('Brak wpisów rozliczeniowych w odpowiedzi.')
        # Single chart per currency; use already deduplicated and filtered detail rows.
        details=next((s[2] for s in sheets if s[0]=='Koszty połączeń'),[])
        by=defaultdict(Counter)
        for r in details:
            if r[9] is None:continue
            k=r[0][:10] if (last-first).days<31 else r[0][:7]
            by[r[10]][k]+=r[9]
        for currency in sorted(by)[:4]:
            items=sorted(by[currency].items())
            charts.append(chart(f'Koszty naliczone · {currency}',[k for k,v in items],[('Znane kwoty',[v for k,v in items])],unit=currency))
        if len(by)>4:notes.append('Wykresy kosztów ograniczone do 4 walut; tabela zawiera wszystkie.')
        notes.append('Koszty tylko dla znanych kwot billcost, oddzielnie wg walut. Brak kwoty nie oznacza zera. Nie obejmują abonamentów.')
    else:notes.append('Nie pobierano kosztów.')
    actual_warn=[r[1] for name,_,rs in sheets if name=='Legenda' for r in rs if r[0]=='Ostrzeżenie']
    notes.insert(0,'Otrzymane dane mogą być niekompletne. '+(f'Ostrzeżenia: {len(actual_warn)} – szczegóły w Legendzie.' if actual_warn else 'Brak zgłoszonych ostrzeżeń zakresu; retencja niepotwierdzona.'))
    return dict(period=f'{first} – {last} (PL)',cards=cards,costs=costs,charts=charts,notes=notes)

def fmt_seconds(n):
    n=int(n);h,rem=divmod(n,3600);m,s=divmod(rem,60)
    return f'{h} h {m:02d} min' if h else f'{m} min {s:02d} s'

def fmt_number(n):
    if n is None:return "—"
    if isinstance(n,int):return f'{n:,}'.replace(',',' ')
    if isinstance(n,Decimal):return format(n,'f').replace('.',',')
    if isinstance(n,float):return f'{n:,.2f}'.replace(',',' ').replace('.',',')
    return str(n)

def chart_data_rows(model):
    """Visible tables underlying the charts; returns chart range coordinates."""
    rows=[];ranges=[]
    for c in model['charts']:
        rows.append([c['title']]);rows.append(['Okres / grupa',*[s[0] for s in c['series']]])
        first=len(rows)+1
        for i,k in enumerate(c['labels']):rows.append([k,*[s[1][i] for s in c['series']]])
        ranges.append((first,len(rows)));rows.append([])
    return rows,ranges

# OOXML native charts: references and cached values, no macros or external links.
CH='http://schemas.openxmlformats.org/drawingml/2006/chart'
DRAW='http://schemas.openxmlformats.org/drawingml/2006/main'
XDR='http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
def e(x):return escape(str(x))
def rgb(hex):return f'<a:solidFill><a:srgbClr val="{hex}"/></a:solidFill>'
def chart_xml(c,first,last,table_name):
    from reports import colnum
    sheet="'"+table_name.replace("'","''")+"'!"
    def ref(col,a,b):return e(f'{sheet}${col}${a}:${col}${b}')
    def cache(values,num=False):
        tag='numCache' if num else 'strCache'
        fmt='<c:formatCode>General</c:formatCode>' if num else ''
        return f'<c:{tag}>{fmt}<c:ptCount val="{len(values)}"/>'+''.join(f'<c:pt idx="{i}"><c:v>{e(v)}</c:v></c:pt>' for i,v in enumerate(values))+f'</c:{tag}>'
    series=''
    for i,(name,values) in enumerate(c['series']):
        col=colnum(i+2);color=PALETTE[i%len(PALETTE)]
        series+=f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/><c:tx><c:strRef><c:f>{ref(col,first-1,first-1)}</c:f>{cache([name])}</c:strRef></c:tx><c:spPr>{rgb(color)}<a:ln><a:noFill/></a:ln></c:spPr><c:cat><c:strRef><c:f>{ref("A",first,last)}</c:f>{cache(c["labels"])}</c:strRef></c:cat><c:val><c:numRef><c:f>{ref(col,first,last)}</c:f>{cache(values,True)}</c:numRef></c:val></c:ser>'
    horizontal=c['kind']=='bar';stack=c['kind']=='stack';cat_axis='l' if horizontal else 'b';val_axis='b' if horizontal else 'l'
    title=f'<c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="1200" b="1"/></a:pPr><a:r><a:rPr lang="pl-PL"/><a:t>{e(c["title"])}</a:t></a:r></a:p></c:rich></c:tx><c:layout/><c:overlay val="0"/></c:title>'
    # For long periods suppress some category labels; keep underlying data complete.
    skip=max(1,(len(c['labels'])+11)//12) if not horizontal else 1
    orientation='maxMin' if horizontal else 'minMax'
    grouping='stacked' if stack else 'clustered'
    legend='<c:legend><c:legendPos val="b"/><c:layout/><c:overlay val="0"/></c:legend>' if len(c['series'])>1 else ''
    return f'''<c:chartSpace xmlns:c="{CH}" xmlns:a="{DRAW}"><c:lang val="pl-PL"/><c:chart>{title}<c:autoTitleDeleted val="0"/><c:plotArea><c:layout/><c:barChart><c:barDir val="{'bar' if horizontal else 'col'}"/><c:grouping val="{grouping}"/><c:varyColors val="0"/>{series}<c:gapWidth val="85"/><c:overlap val="{100 if stack else 0}"/><c:axId val="12345"/><c:axId val="12346"/></c:barChart><c:catAx><c:axId val="12345"/><c:scaling><c:orientation val="{orientation}"/></c:scaling><c:delete val="0"/><c:axPos val="{cat_axis}"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:crossAx val="12346"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/><c:tickLblSkip val="{skip}"/><c:tickMarkSkip val="{skip}"/></c:catAx><c:valAx><c:axId val="12346"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="{val_axis}"/><c:majorGridlines/><c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:crossAx val="12345"/><c:crosses val="{'max' if horizontal else 'autoZero'}"/><c:crossBetween val="between"/></c:valAx></c:plotArea>{legend}<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart><c:spPr>{rgb('FFFFFF')}<a:ln>{rgb('DDE5EF')}</a:ln></c:spPr></c:chartSpace>'''

def drawing_xml(charts,start_row):
    anchors=[]
    for i,c in enumerate(charts):
        col=(i%2)*9;row=start_row+(i//2)*19
        def pos(tag,col,row):return f'<xdr:{tag}><xdr:col>{col}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{row}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:{tag}>'
        anchors.append(f'<xdr:twoCellAnchor editAs="oneCell">{pos("from",col,row)}{pos("to",col+8,row+18)}<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="{i+1}" name="Wykres {i+1}"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="{CH}"><c:chart xmlns:c="{CH}" r:id="rId{i+1}"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>')
    return f'<xdr:wsDr xmlns:xdr="{XDR}" xmlns:a="{DRAW}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'+''.join(anchors)+'</xdr:wsDr>'

def dashboard_styles(base):
    extra_fonts='''<font><b/><color rgb="FFFFFFFF"/><sz val="20"/><name val="Calibri"/></font><font><b/><color rgb="FF526479"/><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FF17365D"/><sz val="20"/><name val="Calibri"/></font><font><color rgb="FF526479"/><sz val="10"/><name val="Calibri"/></font>'''
    extra_xfs='''<xf numFmtId="0" fontId="2" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center"/></xf><xf numFmtId="0" fontId="3" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="4" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center"/></xf><xf numFmtId="0" fontId="5" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'''
    return base.replace('<fonts count="2">','<fonts count="6">').replace('</fonts>',extra_fonts+'</fonts>').replace('<cellXfs count="4">','<cellXfs count="8">').replace('</cellXfs>',extra_xfs+'</cellXfs>')

def dashboard_sheet(model):
    from reports import NS,REL,cell,colnum
    grid=defaultdict(dict);merges=[];heights={}
    def add(r,a,b,val,style,h=None):
        grid[r][a]=(val,style)
        # Fill full merged region for consistent color in Excel.
        for j in range(a+1,b+1):grid[r][j]=(None,style)
        if b>a:merges.append(f'{colnum(a)}{r}:{colnum(b)}{r}')
        if h:heights[r]=max(h,heights.get(r,0))
    add(1,1,18,'ZADARMA  /  RAPORT PODSUMOWUJĄCY',4,35)
    add(2,1,18,model['period']+'  |  Migawka pobranych danych',7,24)
    add(3,1,18,model['notes'][0],7,27)
    row=4
    for i,(label,val) in enumerate(model['cards']):
        r=4+(i//3)*3;a=1+(i%3)*6
        add(r,a,a+4,label,5,24);add(r+1,a,a+4,val,6,33);row=r+3
    if model['costs']:
        add(row,1,18,'KOSZTY NALICZONE · według walut',1,27);row+=1
        for a,b,h in [(1,3,'Waluta'),(4,7,'Wpisy'),(8,12,'Suma znanych kwot'),(13,17,'Bez kwoty')]:add(row,a,b,h,5,26)
        row+=1
        for cur,n,total,missing in model['costs']:
            for a,b,v in [(1,3,cur),(4,7,n),(8,12,total if total is not None else "—"),(13,17,missing)]:add(row,a,b,v,2,21)
            row+=1
        row+=1
    chart_start=row+1 # zero-based drawing anchor, leaving one spacer
    row=chart_start+((len(model['charts'])+1)//2)*19+2 if model['charts'] else row
    add(row,1,18,'METODOLOGIA I OGRANICZENIA',1,27);row+=1
    for note in model['notes'][1:]:
        add(row,1,18,note,7,30);row+=1
    end=row
    data=''.join(f'<row r="{r}" ht="{heights.get(r,17)}" customHeight="1">'+''.join(cell(f'{colnum(j)}{r}',v,s) for j,(v,s) in sorted(vals.items()))+'</row>' for r,vals in sorted(grid.items()))
    merge='<mergeCells count="'+str(len(merges))+'">'+''.join(f'<mergeCell ref="{m}"/>' for m in merges)+'</mergeCells>'
    drawing='<drawing r:id="rId1"/>' if model['charts'] else ''
    return f'<worksheet xmlns="{NS}" xmlns:r="{REL}"><dimension ref="A1:R{end}"/><sheetViews><sheetView showGridLines="0" workbookViewId="0" zoomScale="85"/></sheetViews><sheetFormatPr defaultRowHeight="17"/><cols><col min="1" max="18" width="12" customWidth="1"/></cols><sheetData>{data}</sheetData>{merge}{drawing}</worksheet>',chart_start

def preview_dashboard(parent,model):
    """Native Tk window; no browser, internet or stored credentials."""
    import tkinter as tk
    from tkinter import ttk
    bg='#F1F5F9';navy='#17365D';muted='#526479';white='#FFFFFF'
    dlg=tk.Toplevel(parent);dlg.title(f'Zadarma Archive {VERSION} – Dashboard')
    dlg.geometry('1180x800');dlg.minsize(820,570);dlg.configure(bg=bg)
    banner=tk.Frame(dlg,bg=navy,padx=22,pady=14);banner.pack(fill='x')
    tk.Label(banner,text='Raport podsumowujący',font=(FONT,20,'bold'),bg=navy,fg=white).pack(anchor='w')
    tk.Label(banner,text=model['period']+'  •  pobrane dane',font=(FONT,10),bg=navy,fg='#CAD9EB').pack(anchor='w')
    tk.Label(banner,text=model['notes'][0],font=(FONT,9),bg=navy,fg='#F8D794',wraplength=730,justify='left').pack(anchor='w',pady=(4,0))
    holder=tk.Frame(dlg,bg=bg);holder.pack(fill='both',expand=True)
    view=tk.Canvas(holder,bg=bg,highlightthickness=0);scroll=ttk.Scrollbar(holder,orient='vertical',command=view.yview)
    view.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');view.pack(side='left',fill='both',expand=True)
    content=tk.Frame(view,bg=bg,padx=16,pady=12);win=view.create_window((0,0),window=content,anchor='nw')
    def resized(ev):view.itemconfigure(win,width=ev.width)
    view.bind('<Configure>',resized);content.bind('<Configure>',lambda ev:view.configure(scrollregion=view.bbox('all')))
    def wheel(ev):view.yview_scroll(-1 if ev.delta>0 else 1,'units')
    dlg.bind('<MouseWheel>',wheel);dlg.bind('<Button-4>',lambda e:view.yview_scroll(-1,'units'));dlg.bind('<Button-5>',lambda e:view.yview_scroll(1,'units'))
    for i in range(6):content.columnconfigure(i,weight=1,uniform='cols')
    for i,(label,val) in enumerate(model['cards']):
        card=tk.Frame(content,bg=white,padx=15,pady=10,highlightbackground='#DDE5EF',highlightthickness=1)
        card.grid(row=i//3,column=(i%3)*2,columnspan=2,sticky='nsew',padx=5,pady=5)
        tk.Label(card,text=label,font=(FONT,10),bg=white,fg=muted).pack(anchor='w')
        tk.Label(card,text=fmt_number(val),font=(FONT,24,'bold'),bg=white,fg=navy).pack(anchor='w')
    row=(len(model['cards'])+2)//3
    if model['costs']:
        box=tk.Frame(content,bg=white,padx=15,pady=10);box.grid(row=row,column=0,columnspan=6,sticky='ew',padx=5,pady=5);row+=1
        tk.Label(box,text='Koszty naliczone według walut',font=(FONT,13,'bold'),bg=white,fg=navy).pack(anchor='w')
        for cur,n,total,missing in model['costs']:
            tk.Label(box,text=f'{cur}   {fmt_number(total)}   |  wpisy: {n}   |  bez kwoty: {missing}',font=(FONT,11),fg=navy,bg=white).pack(anchor='w',pady=2)
    for i,spec in enumerate(model['charts']):
        panel=tk.Frame(content,bg=white,padx=10,pady=8,highlightbackground='#DDE5EF',highlightthickness=1)
        panel.grid(row=row+i//2,column=(i%2)*3,columnspan=3,sticky='nsew',padx=5,pady=5)
        tk.Label(panel,text=spec['title'],font=(FONT,12,'bold'),bg=white,fg=navy,anchor='w',wraplength=365,justify='left').pack(fill='x',padx=4,pady=(4,0))
        c=tk.Canvas(panel,bg=white,highlightthickness=0,height=238,width=310);c.pack(fill='both',expand=True)
        c.bind('<Configure>',lambda ev,c=c,spec=spec:paint_chart(c,spec))
    row+=((len(model['charts'])+1)//2)
    box=tk.Frame(content,bg=white,padx=15,pady=10);box.grid(row=row,column=0,columnspan=6,sticky='ew',padx=5,pady=5)
    for note in model['notes'][1:]:
        l=tk.Label(box,text=note,font=(FONT,10),bg=white,fg=muted,justify='left',anchor='w',wraplength=750);l.pack(fill='x',pady=2)
        box.bind('<Configure>',lambda ev,l=l:l.configure(wraplength=max(200,ev.width-30)),add='+')
    return dlg

def paint_chart(canvas,spec):
    canvas.delete('all')
    w=max(canvas.winfo_width(),260);h=max(canvas.winfo_height(),220)
    labels=spec['labels'];series=spec['series'];n=len(labels)
    if not n:return
    navy='#17365D';muted='#526479';grid='#E3E9F1';colors=['#'+p for p in PALETTE]
    if spec['kind']=='bar':
        left=min(128,w*.36);right=w-34;top=8;bottom=h-12
        vals=series[0][1];mx=max(max(vals),1);step=(bottom-top)/n
        for i,(label,val) in enumerate(zip(labels,vals)):
            y=top+(i+.5)*step;x=left+(right-left)*float(val/mx)
            canvas.create_text(left-7,y,text=str(label),fill=muted,font=(FONT,9),anchor='e')
            canvas.create_rectangle(left,y-step*.31,x,y+step*.31,fill=colors[0],outline='')
            canvas.create_text(min(x+5,w-3),y,text=fmt_number(val),fill=navy,font=(FONT,9,'bold'),anchor='w' if x+28<w else 'e')
        return
    stack=spec['kind']=='stack';vals=[float(v) for _,vs in series for v in vs]
    high=max([0,*vals,*(sum(float(s[1][i]) for s in series) for i in range(n))] if stack else [0,*vals])
    low=min(0,min(vals));high=high if high>low else low+1
    left=56;right=w-14;top=18;bottom=h-48 if len(series)>1 else h-30
    def y(v):return bottom-(float(v)-low)/(high-low)*(bottom-top)
    for i in range(5):
        val=low+(high-low)*i/4;yy=y(val)
        canvas.create_line(left,yy,right,yy,fill=grid)
        canvas.create_text(left-5,yy,text=f'{val:g}',anchor='e',font=(FONT,8),fill=muted)
    step=(right-left)/n;barw=max(1,step*.68)
    for i,label in enumerate(labels):
        x=left+(i+.5)*step;base=0
        for s,(_,values) in enumerate(series):
            value=float(values[i]);x0=x-barw/2
            y0=y(base if stack else 0);y1=y(base+value if stack else value)
            canvas.create_rectangle(x0,min(y0,y1),x0+barw,max(y0,y1),fill=colors[s],outline='')
            if stack:base+=value
        tick=max(1,(n+max(1,int((right-left)/65))-1)//max(1,int((right-left)/65)))
        if i%tick==0:canvas.create_text(x,bottom+9,text=str(label),font=(FONT,8),fill=muted,anchor='n')
    canvas.create_line(left,y(0),right,y(0),fill=muted)
    if len(series)>1:
        x=left
        for i,(name,_) in enumerate(series):
            canvas.create_rectangle(x,h-13,x+9,h-4,fill=colors[i],outline='')
            short={'Przychodzące':'Przych.','Wychodzące':'Wych.','Nieustalony':'Nieust.'}.get(name,name)
            t=canvas.create_text(x+13,h-8,text=short,anchor='w',font=(FONT,8),fill=muted)
            x=canvas.bbox(t)[2]+12
