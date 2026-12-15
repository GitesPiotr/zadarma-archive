"""Zadarma Archive 2.2 – Polish portable desktop GUI, standard library only."""
from __future__ import annotations
import csv, hashlib, os, queue, sys, threading, json, tempfile
from datetime import datetime, date, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from core import Client, Archive, ArchiveError, Cancelled, WARSAW, source_zone, correlate, phone_digits, STATS, BILLING
from reports import REPORTS, REC_HEADER, recording_row, make_reports, write_xlsx, fetch_rows, availability, write_download_package, dt_text

from dashboard import build_dashboard, preview_dashboard
from portable_support import VERSION, settings_path, open_directory, FONT, FONT_BOLD, ROOT

DIRECTIONS={'Wszystkie':'all','Przychodzące':'in','Wychodzące':'out'}
DIR_LABEL={'in':'Przychodzące','out':'Wychodzące','?':'Nieustalony'}

class App:
    def __init__(self, root, settings_file=None):
        self.root=root; self.root.title(f'Zadarma Archive {VERSION} | Nagrania i raporty'); self.root.geometry('1250x850'); self.root.minsize(1000,700)
        self.q=queue.Queue(); self.busy=False; self.cancel=threading.Event(); self.client=None; self.records=[]; self.files={}; self.success_callback=None; self.results_account=None; self.result_range=""; self.report_data=None; self.dashboard_window=None; self.avail_data=None; self.result_zone=""; self.result_dates=None; self.settings_file=Path(settings_file) if settings_file is not None else settings_path(); self.prefs=self.load_settings()
        
        try:
            self.app_icon=tk.PhotoImage(file=str(ROOT/'assets'/'icon.png'));self.root.iconphoto(True,self.app_icon)
        except (tk.TclError,OSError):pass
        self.style(); self.create(); self.root.after(70,self.poll); self.root.protocol('WM_DELETE_WINDOW',self.on_close)

    def style(self):
        self.bg='#f4f6fa'; self.fg='#172b46'; self.blue='#2459a9'; self.muted='#526479'
        self.root.configure(bg=self.bg)
        s=ttk.Style(self.root); s.theme_use('clam')
        s.configure('.',font=(FONT,10),foreground=self.fg)
        s.configure('TFrame',background=self.bg); s.configure('TLabel',background=self.bg)
        s.configure('Panel.TFrame',background='white'); s.configure('Panel.TLabel',background='white')
        s.configure('Muted.TLabel',foreground=self.muted,background=self.bg,font=(FONT,9))
        s.configure('WhiteMuted.TLabel',foreground=self.muted,background='white',font=(FONT,9))
        s.configure('Section.TLabel',background='white',font=(FONT_BOLD,11))
        s.configure('TButton',padding=(9,4)); s.configure('Accent.TButton',background=self.blue,foreground='white',font=(FONT_BOLD,10),padding=(13,7))
        s.map('Accent.TButton',background=[('disabled','#a8b8ce'),('active','#1b478b')],foreground=[('disabled','white')])
        s.configure('Treeview',background='white',fieldbackground='white',rowheight=28,font=(FONT,10),borderwidth=0)
        s.configure('Treeview.Heading',font=(FONT_BOLD,9),background='#e8eef6',padding=(5,8))
        s.map('Treeview',background=[('selected','#dce9fc')],foreground=[('selected',self.fg)])
        s.configure('TEntry',padding=5); s.configure('TCombobox',padding=5); s.configure('Horizontal.TProgressbar',background=self.blue,troughcolor='#dfe6ef')

    def panel(self, parent):
        return ttk.Frame(parent,style='Panel.TFrame',padding=(14,10))
    def label(self,parent,text,**kw): return ttk.Label(parent,text=text,style='Panel.TLabel',**kw)
    def create(self):
        banner=tk.Frame(self.root,bg='#172b46',padx=20,pady=10); banner.pack(fill='x')
        tk.Label(banner,text='ZADARMA  /  ARCHIVE',bg='#172b46',fg='white',font=(FONT_BOLD,20)).pack(side='left')
        tk.Label(banner,text=f'v{VERSION}  •  API tylko do odczytu',bg='#172b46',fg='#bfcee2',font=(FONT,10)).pack(side='right')
        body=ttk.Frame(self.root,padding=(16,12)); body.pack(fill='both',expand=True)
        self.tabs=ttk.Notebook(body); self.tabs.pack(fill='both',expand=True)
        rec_tab=ttk.Frame(self.tabs,padding=10); rep_tab=ttk.Frame(self.tabs,padding=10); settings_tab=ttk.Frame(self.tabs,padding=10)
        self.tabs.add(rec_tab,text='  Pobieranie nagrań  '); self.tabs.add(rep_tab,text='  Raporty  '); self.tabs.add(settings_tab,text='  Ustawienia  ')
        self.tabs.select(settings_tab)
        conn=self.panel(settings_tab); conn.pack(fill='x',pady=(0,8)); conn.columnconfigure(1,weight=1); conn.columnconfigure(3,weight=1)
        ttk.Label(conn,text='1   Połączenie z Zadarmą',style='Section.TLabel').grid(row=0,column=0,columnspan=5,sticky='w',pady=(0,8))
        self.key=tk.StringVar(); self.secret=tk.StringVar(); self.reveal=tk.BooleanVar(value=False)
        self.label(conn,'Key').grid(row=1,column=0,padx=(0,6),sticky='w'); self.key_entry=ttk.Entry(conn,textvariable=self.key,show='•'); self.key_entry.grid(row=1,column=1,sticky='ew',padx=(0,12))
        self.label(conn,'Secret').grid(row=1,column=2,padx=(0,6),sticky='w'); self.secret_entry=ttk.Entry(conn,textvariable=self.secret,show='•'); self.secret_entry.grid(row=1,column=3,sticky='ew',padx=(0,8))
        self.test_btn=ttk.Button(conn,text='Sprawdź połączenie',command=self.test_connection,style='Accent.TButton'); self.test_btn.grid(row=1,column=4,sticky='ew')
        tk.Checkbutton(conn,text='Pokaż klucze',variable=self.reveal,command=self.toggle_secret,bg='white',fg=self.fg,activebackground='white',font=(FONT,9),highlightthickness=0).grid(row=2,column=1,sticky='w')
        self.conn_status=tk.StringVar(value='Klucze nie są zapisywane. Po zamknięciu aplikacji wpisz je ponownie.')
        ttk.Label(conn,textvariable=self.conn_status,style='WhiteMuted.TLabel',wraplength=1050).grid(row=2,column=2,columnspan=3,sticky='w',pady=(5,0))

        # Shared non-secret configuration is kept in Ustawienia.
        self.zone=tk.StringVar(value=self.prefs.get('zone','Europe/Warsaw')); self.rate=tk.StringVar(value=self.prefs.get('rate','3'))
        body=rec_tab
        cfg=self.panel(body); cfg.pack(fill='x',pady=(0,8)); cfg.columnconfigure(8,weight=1)
        ttk.Label(cfg,text='1   Wyszukiwanie i zakres',style='Section.TLabel').grid(row=0,column=0,columnspan=10,sticky='w',pady=(0,7))
        today=datetime.now(WARSAW).date(); self.first=tk.StringVar(value=(today-timedelta(days=6)).isoformat()); self.last=tk.StringVar(value=today.isoformat())
        self.label(cfg,'Od').grid(row=1,column=0,padx=(0,4)); self.first_entry=ttk.Entry(cfg,width=13,textvariable=self.first); self.first_entry.grid(row=1,column=1,padx=(0,10))
        self.label(cfg,'Do').grid(row=1,column=2,padx=(0,4)); self.last_entry=ttk.Entry(cfg,width=13,textvariable=self.last); self.last_entry.grid(row=1,column=3,padx=(0,10))
        self.label(cfg,'Strefa danych:').grid(row=1,column=4,padx=(0,4)); ttk.Label(cfg,textvariable=self.zone,style='WhiteMuted.TLabel').grid(row=1,column=5,padx=(0,10))
        self.search_btn=ttk.Button(cfg,text='Pobierz listę nagrań',style='Accent.TButton',command=self.search); self.search_btn.grid(row=1,column=8,sticky='e')
        presets=ttk.Frame(cfg,style='Panel.TFrame'); presets.grid(row=2,column=0,columnspan=8,sticky='w',pady=(5,0))
        for name,days in [('Dzisiaj',1),('Ostatnie 7 dni',7),('Ostatnie 30 dni',30)]:
            ttk.Button(presets,text=name,command=lambda d=days:self.preset(d)).pack(side='left',padx=(0,5))
        ttk.Label(cfg,text='Daty: RRRR-MM-DD (czas polski)',style='WhiteMuted.TLabel').grid(row=2,column=8,sticky='e')

        self.rec_avail=tk.StringVar(value='Zakres danych: niesprawdzony — otwórz Ustawienia i sprawdź dostępność.')
        ttk.Label(body,textvariable=self.rec_avail,style='Muted.TLabel',wraplength=1080).pack(anchor='w',pady=(0,5))
        bar=ttk.Frame(body); bar.pack(fill='x',pady=(3,5)); self.direction=tk.StringVar(value='Wszystkie'); self.phone=tk.StringVar()
        ttk.Label(bar,text='Kierunek:').pack(side='left'); self.dir_box=ttk.Combobox(bar,state='readonly',textvariable=self.direction,values=list(DIRECTIONS),width=17); self.dir_box.pack(side='left',padx=(4,13))
        ttk.Label(bar,text='Numer:').pack(side='left'); self.filter_entry=ttk.Entry(bar,textvariable=self.phone,width=19); self.filter_entry.pack(side='left',padx=(4,10)); self.direction.trace_add('write',lambda *_: self.render()); self.phone.trace_add('write',lambda *_: self.render())
        ttk.Button(bar,text='Zaznacz widoczne',command=self.select_all).pack(side='left',padx=(0,5)); ttk.Button(bar,text='Odznacz',command=self.deselect).pack(side='left')
        self.count=tk.StringVar(value='0 nagrań'); ttk.Label(bar,textvariable=self.count,font=(FONT_BOLD,10)).pack(side='right')

        tframe=ttk.Frame(body); tframe.pack(fill='both',expand=True)
        cols=('date','phone','direction','duration','filename','status')
        self.tree=ttk.Treeview(tframe,columns=cols,show='headings',selectmode='extended',height=1)
        for c,h,w in zip(cols,['Data i godzina (PL)','Numer telefonu','Kierunek','Sekundy','Nazwa pliku','Status'],[159,135,112,65,338,185]):
            self.tree.heading(c,text=h,command=lambda col=c:self.sort(col)); self.tree.column(c,width=w,minwidth=60,anchor='w',stretch=c in ('filename','status'))
        vs=ttk.Scrollbar(tframe,orient='vertical',command=self.tree.yview); hs=ttk.Scrollbar(tframe,orient='horizontal',command=self.tree.xview); self.tree.configure(yscrollcommand=vs.set,xscrollcommand=hs.set)
        self.tree.grid(row=0,column=0,sticky='nsew'); vs.grid(row=0,column=1,sticky='ns'); hs.grid(row=1,column=0,sticky='ew'); tframe.rowconfigure(0,weight=1); tframe.columnconfigure(0,weight=1)
        self.tree.tag_configure('review',background='#fff0d9'); self.tree.tag_configure('ok',foreground='#166534'); self.tree.tag_configure('error',foreground='#a12626'); self.tree.tag_configure('odd',background='#f6f8fc')
        self.tree.bind('<Double-1>',lambda e:self.edit()); self.reverse=False
        ttk.Label(body,text='Ctrl/Shift – wybór wielu nagrań. Dwuklik – szczegóły i ręczna korekta niejednoznacznych danych.',style='Muted.TLabel').pack(anchor='w',pady=(3,6))

        out=self.panel(body); out.pack(fill='x',pady=(0,6)); out.columnconfigure(1,weight=1)
        self.folder=tk.StringVar(value=self.prefs.get('folder',str(Path.home()/'Downloads'/'Zadarma'))); self.skip=tk.BooleanVar(value=self.prefs.get('skip',True)); self.include_excel=tk.BooleanVar(value=self.prefs.get('excel',True)); self.make_zip=tk.BooleanVar(value=self.prefs.get('zip',False))
        self.label(out,'Folder docelowy').grid(row=0,column=0,sticky='w',padx=(0,8)); self.folder_entry=ttk.Entry(out,textvariable=self.folder); self.folder_entry.grid(row=0,column=1,sticky='ew',padx=(0,8))
        ttk.Button(out,text='Wybierz…',command=self.choose_folder).grid(row=0,column=2,padx=(0,5)); ttk.Button(out,text='Otwórz folder',command=self.open_folder).grid(row=0,column=3)
        tk.Checkbutton(out,text='Pomiń wcześniej pobrane nagrania (nie nadpisuj plików)',variable=self.skip,bg='white',fg=self.fg,activebackground='white',font=(FONT,9),highlightthickness=0).grid(row=1,column=1,columnspan=3,sticky='w')
        opts=ttk.Frame(out,style='Panel.TFrame'); opts.grid(row=2,column=1,columnspan=3,sticky='w')
        self.excel_check=ttk.Checkbutton(opts,text='Dołącz raport Excel XLSX',variable=self.include_excel); self.excel_check.pack(side='left',padx=(0,15))
        self.zip_check=ttk.Checkbutton(opts,text='Utwórz też paczkę ZIP (MP3 + Excel)',variable=self.make_zip,command=self.zip_changed); self.zip_check.pack(side='left')
        acts=ttk.Frame(body); acts.pack(fill='x',pady=(0,6))
        self.selected_btn=ttk.Button(acts,text='Pobierz zaznaczone',style='Accent.TButton',command=lambda:self.download(False)); self.selected_btn.pack(side='left',padx=(0,6))
        self.all_btn=ttk.Button(acts,text='Pobierz wszystkie widoczne',command=lambda:self.download(True)); self.all_btn.pack(side='left',padx=(0,6))
        self.edit_btn=ttk.Button(acts,text='Szczegóły / popraw',command=self.edit); self.edit_btn.pack(side='left',padx=(0,6))
        self.csv_btn=ttk.Button(acts,text='Zapisz listę CSV',command=self.export_csv); self.csv_btn.pack(side='left')
        self.xlsx_btn=ttk.Button(acts,text='Zapisz listę XLSX',command=self.export_recordings_xlsx); self.xlsx_btn.pack(side='left',padx=(6,0))
        footer=ttk.Frame(self.root,padding=(16,2,16,10)); footer.pack(side='bottom',fill='x',before=self.tabs.master)
        self.stop_btn=ttk.Button(footer,text='Zatrzymaj',command=self.stop,state='disabled'); self.stop_btn.pack(side='right',padx=(8,0))
        self.progress=ttk.Progressbar(footer,mode='determinate',maximum=100); self.progress.pack(fill='x',pady=(3,4))
        self.status=tk.StringVar(value='Gotowe. Wprowadź klucze API w Ustawieniach i sprawdź połączenie.'); ttk.Label(footer,textvariable=self.status,style='Muted.TLabel',wraplength=1050).pack(anchor='w')
        self.lock_controls=[self.test_btn,self.search_btn,self.selected_btn,self.all_btn,self.edit_btn,self.csv_btn,self.xlsx_btn,self.key_entry,self.secret_entry,self.first_entry,self.last_entry,self.folder_entry,self.excel_check,self.zip_check]
        self.create_reports(rep_tab); self.create_settings(settings_tab)
        self.key.trace_add('write',lambda *_:self.invalidate_account()); self.secret.trace_add('write',lambda *_:self.invalidate_account())
        self.zone.trace_add('write',lambda *_:self.invalidate_zone())

    def load_settings(self):
        try:
            data=json.loads(self.settings_file.read_text(encoding='utf-8'))
            if not isinstance(data,dict):return {}
            out={}
            for k in ('folder','zone','rate','probe_days'):
                if isinstance(data.get(k),str):out[k]=data[k]
            for k in ('skip','excel','zip','probe_billing','probe_links'):
                if isinstance(data.get(k),bool):out[k]=data[k]
            if out.get('rate') not in ('3','10'):out.pop('rate',None)
            if out.get('probe_days') not in ('30','90','180','365','730','1825'):out.pop('probe_days',None)
            if isinstance(data.get('reports'),list):out['reports']=[x for x in data['reports'] if x in REPORTS]
            try:source_zone(out.get('zone','Europe/Warsaw'))
            except ArchiveError:out.pop('zone',None)
            return out
        except (OSError,ValueError,TypeError):return {}
    def save_settings(self,silent=False):
        if self.busy:return
        try:
            source_zone(self.zone.get().strip())
            data={'zone':self.zone.get().strip(),'rate':self.rate.get(),'folder':self.folder.get(),'skip':self.skip.get(),'excel':self.include_excel.get(),'zip':self.make_zip.get(),'probe_days':self.probe_days.get(),'probe_billing':self.probe_billing.get(),'probe_links':self.probe_links.get(),'reports':[k for k,v in self.report_checks.items() if v.get()]}
            self.settings_file.parent.mkdir(parents=True,exist_ok=True)
            fd,tmp=tempfile.mkstemp(dir=self.settings_file.parent,suffix='.tmp')
            try:
                with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
                os.replace(tmp,self.settings_file)
            finally:Path(tmp).unlink(missing_ok=True)
            if not silent:self.status.set('Zapisano ustawienia lokalne. Key i Secret nie są zapisywane.')
        except (OSError,ArchiveError) as e:
            if not silent:messagebox.showerror('Ustawienia',str(e))
    def invalidate_account(self):
        self.records=[];self.files={};self.results_account=None;self.result_range='';self.result_dates=None;self.report_data=None;self.avail_data=None
        self.conn_status.set('Zmieniono klucze — sprawdź połączenie.')
        self.render();self.clear_availability();self.clear_report()
    def invalidate_zone(self):
        self.records=[];self.files={};self.results_account=None;self.result_range='';self.result_dates=None;self.report_data=None;self.avail_data=None
        self.render();self.clear_availability();self.clear_report()
    def zip_changed(self):
        if self.make_zip.get():self.include_excel.set(True)
    def create_reports(self,tab):
        p=self.panel(tab);p.pack(fill='x',pady=(0,8))
        ttk.Label(p,text='1   Wybierz okres raportu',style='Section.TLabel').grid(row=0,column=0,columnspan=9,sticky='w',pady=(0,8))
        today=datetime.now(WARSAW).date();self.report_first=tk.StringVar(value=today.replace(day=1).isoformat());self.report_last=tk.StringVar(value=today.isoformat())
        self.label(p,'Od').grid(row=1,column=0,padx=(0,5));self.rf=ttk.Entry(p,textvariable=self.report_first,width=14);self.rf.grid(row=1,column=1,padx=(0,10))
        self.label(p,'Do').grid(row=1,column=2,padx=(0,5));self.rl=ttk.Entry(p,textvariable=self.report_last,width=14);self.rl.grid(row=1,column=3,padx=(0,10))
        for col,(label,days) in enumerate([('Dzisiaj',1),('7 dni',7),('30 dni',30),('Ten miesiąc',0)],4):ttk.Button(p,text=label,command=lambda d=days:self.report_preset(d)).grid(row=1,column=col,padx=(0,5))
        self.rep_avail=tk.StringVar(value=self.rec_avail.get());ttk.Label(p,textvariable=self.rep_avail,style='WhiteMuted.TLabel',wraplength=1080).grid(row=2,column=0,columnspan=9,sticky='w',pady=(8,0))
        ch=self.panel(tab);ch.pack(fill='x',pady=(0,8))
        ttk.Label(ch,text='2   Wybierz arkusze w jednym pliku Excel',style='Section.TLabel').grid(row=0,column=0,columnspan=3,sticky='w',pady=(0,5))
        self.report_checks={};self.report_widgets=[];defaults=self.prefs.get('reports',list(REPORTS))
        for i,(k,name) in enumerate(REPORTS.items()):
            v=tk.BooleanVar(value=k in defaults);self.report_checks[k]=v; w=ttk.Checkbutton(ch,text=name,variable=v);w.grid(row=1+i//3,column=i%3,sticky='w',padx=(0,24),pady=2);self.report_widgets.append(w)
        for col in range(3):ch.columnconfigure(col,weight=1)
        row=1+(len(REPORTS)+2)//3
        b=ttk.Frame(ch,style='Panel.TFrame');b.grid(row=row,column=0,columnspan=3,sticky='w',pady=(7,0))
        ttk.Button(b,text='Zaznacz wszystkie',command=lambda:self.set_report_checks(True)).pack(side='left',padx=(0,5));ttk.Button(b,text='Odznacz wszystkie',command=lambda:self.set_report_checks(False)).pack(side='left')
        bar=ttk.Frame(tab);bar.pack(fill='x',pady=(0,8));self.report_btn=ttk.Button(bar,text='Pobierz dane do raportów',command=self.search_reports,style='Accent.TButton');self.report_btn.pack(side='left',padx=(0,6));self.report_save_btn=ttk.Button(bar,text='Zapisz Excel XLSX',command=self.export_reports);self.report_save_btn.pack(side='left',padx=(0,6));self.dashboard_btn=ttk.Button(bar,text='Otwórz dashboard',style='Accent.TButton',command=self.open_dashboard);self.dashboard_btn.pack(side='left')
        self.report_info=tk.StringVar(value='Nie pobrano danych. Wybierz okres i raporty.');ttk.Label(tab,textvariable=self.report_info,style='Muted.TLabel',wraplength=1100).pack(anchor='w',pady=(0,5))
        frame=ttk.Frame(tab);frame.pack(fill='both',expand=True)
        self.report_tree=ttk.Treeview(frame,columns=('name','rows','source'),show='headings',height=6)
        for c,h,w in [('name','Arkusz Excel',320),('rows','Liczba wierszy',125),('source','Zakres / metoda',650)]:self.report_tree.heading(c,text=h);self.report_tree.column(c,width=w,stretch=c=='source')
        self.report_tree.bind('<Double-1>',lambda e:self.preview_report());self.report_tree.pack(side='left',fill='both',expand=True);sc=ttk.Scrollbar(frame,orient='vertical',command=self.report_tree.yview);sc.pack(side='right',fill='y');self.report_tree.configure(yscrollcommand=sc.set)
        ttk.Label(tab,text='Połączenia zliczamy po PBX ID, nie po segmentach. Koszty pobieramy z osobnych statystyk rozliczeniowych. Metodologia i ostrzeżenia znajdują się w Legendzie.',style='Muted.TLabel',wraplength=1100).pack(anchor='w',pady=(6,0))
        self.lock_controls += [self.rf,self.rl,self.report_btn,self.report_save_btn,self.dashboard_btn,*self.report_widgets]
    def create_settings(self,tab):
        p=self.panel(tab);p.pack(fill='x',pady=(0,8));p.columnconfigure(3,weight=1)
        ttk.Label(p,text='2   Ustawienia aplikacji',style='Section.TLabel').grid(row=0,column=0,columnspan=5,sticky='w',pady=(0,8))
        self.label(p,'Strefa danych API').grid(row=1,column=0,sticky='w',padx=(0,6));self.zone_entry=ttk.Combobox(p,textvariable=self.zone,values=['Europe/Warsaw','UTC'],width=19);self.zone_entry.grid(row=1,column=1,sticky='w',padx=(0,15))
        self.label(p,'Statystyk/min').grid(row=1,column=2,padx=(0,5));self.rate_entry=ttk.Combobox(p,textvariable=self.rate,values=['3','10'],state='readonly',width=5);self.rate_entry.grid(row=1,column=3,sticky='w');self.save_btn=ttk.Button(p,text='Zapisz ustawienia',command=self.save_settings);self.save_btn.grid(row=1,column=4)
        ttk.Label(p,text='Ustaw 10/min tylko, jeśli panel konta pokazuje taki limit. Zapis dotyczy folderu, strefy, limitów i preferencji raportów; klucze zawsze pozostają w pamięci.',style='WhiteMuted.TLabel',wraplength=1050).grid(row=2,column=0,columnspan=5,sticky='w',pady=(6,0))
        a=self.panel(tab);a.pack(fill='x',pady=(0,8));a.columnconfigure(3,weight=1)
        ttk.Label(a,text='3   Sprawdź dostępny okres w Zadarmie',style='Section.TLabel').grid(row=0,column=0,columnspan=5,sticky='w',pady=(0,8))
        self.probe_days=tk.StringVar(value=self.prefs.get('probe_days','180'));self.probe_billing=tk.BooleanVar(value=self.prefs.get('probe_billing',True));self.probe_links=tk.BooleanVar(value=self.prefs.get('probe_links',False))
        self.label(a,'Zbadaj ostatnie dni').grid(row=1,column=0,sticky='w',padx=(0,6));self.probe_days_entry=ttk.Combobox(a,textvariable=self.probe_days,values=['30','90','180','365','730','1825'],state='readonly',width=8);self.probe_days_entry.grid(row=1,column=1,padx=(0,15))
        self.probe_bill_check=ttk.Checkbutton(a,text='Także koszty',variable=self.probe_billing);self.probe_bill_check.grid(row=1,column=2,padx=(0,8));self.probe_link_check=ttk.Checkbutton(a,text='Sprawdź próbkę linków do MP3',variable=self.probe_links);self.probe_link_check.grid(row=1,column=3,sticky='w')
        self.probe_btn=ttk.Button(a,text='Sprawdź dostępność',command=self.probe,style='Accent.TButton');self.probe_btn.grid(row=1,column=4,sticky='e')
        self.avail_info=tk.StringVar(value='Brak pomiaru. Wynik będzie najstarszą i najnowszą datą znalezioną w zbadanym zakresie, a nie gwarantowaną granicą retencji.');ttk.Label(a,textvariable=self.avail_info,style='WhiteMuted.TLabel',wraplength=1080).grid(row=2,column=0,columnspan=5,sticky='w',pady=(7,5))
        bar=ttk.Frame(a,style='Panel.TFrame');bar.grid(row=3,column=0,columnspan=5,sticky='w');self.use_rec_btn=ttk.Button(bar,text='Użyj zakresu nagrań',command=lambda:self.use_available('recordings'));self.use_rec_btn.pack(side='left',padx=(0,6));self.use_rep_btn=ttk.Button(bar,text='Użyj zakresu PBX w raportach',command=lambda:self.use_available('pbx'));self.use_rep_btn.pack(side='left',padx=(0,6));self.use_cost_btn=ttk.Button(bar,text='Użyj zakresu kosztów',command=lambda:self.use_available('billing'));self.use_cost_btn.pack(side='left')
        frame=ttk.Frame(tab);frame.pack(fill='both',expand=True)
        cols=('from','to','type','rows','recorded','old','new','status');self.avail_tree=ttk.Treeview(frame,columns=cols,show='headings',height=7)
        for c,h,w in zip(cols,['Od','Do','Typ','Wpisy','Flagi MP3','Najstarszy wpis','Najnowszy wpis','Status'],[90,90,68,60,78,147,147,310]):self.avail_tree.heading(c,text=h);self.avail_tree.column(c,width=w,minwidth=45,stretch=c=='status')
        self.avail_tree.grid(row=0,column=0,sticky='nsew');v=ttk.Scrollbar(frame,orient='vertical',command=self.avail_tree.yview);v.grid(row=0,column=1,sticky='ns');h=ttk.Scrollbar(frame,orient='horizontal',command=self.avail_tree.xview);h.grid(row=1,column=0,sticky='ew');self.avail_tree.configure(yscrollcommand=v.set,xscrollcommand=h.set);frame.rowconfigure(0,weight=1);frame.columnconfigure(0,weight=1)
        ttk.Label(tab,text='Flaga MP3 nie gwarantuje obecności pliku. Próbka linków sprawdza najwyżej 10 najstarszych/najnowszych pozycji, bez pobierania audio. Puste okresy ≠ usunięte dane. Skan respektuje limity API.',style='Muted.TLabel',wraplength=1080).pack(anchor='w',pady=(5,0))
        self.readonly_controls=[self.rate_entry,self.probe_days_entry];self.lock_controls += [self.zone_entry,self.rate_entry,self.save_btn,self.probe_days_entry,self.probe_bill_check,self.probe_link_check,self.probe_btn,self.use_rec_btn,self.use_rep_btn,self.use_cost_btn]
    def clear_report(self):
        if self.dashboard_window is not None and self.dashboard_window.winfo_exists():self.dashboard_window.destroy()
        self.dashboard_window=None
        if hasattr(self,'report_tree'):
            self.report_tree.delete(*self.report_tree.get_children());self.report_info.set('Nie pobrano danych dla bieżącego konta / strefy.')
    def clear_availability(self):
        if hasattr(self,'avail_tree'):
            self.avail_tree.delete(*self.avail_tree.get_children());self.avail_info.set('Zakres niesprawdzony dla bieżącego konta / strefy.')
            self.rec_avail.set('Zakres danych: niesprawdzony — otwórz Ustawienia.');self.rep_avail.set(self.rec_avail.get())
    def report_preset(self,days):
        if self.busy:return
        today=datetime.now(WARSAW).date();self.report_first.set((today-timedelta(days=days-1) if days else today.replace(day=1)).isoformat());self.report_last.set(today.isoformat())
    def set_report_checks(self,v):
        if not self.busy:
            for x in self.report_checks.values():x.set(v)
    def search_reports(self):
        try:
            a=date.fromisoformat(self.report_first.get().strip());b=date.fromisoformat(self.report_last.get().strip());src=source_zone(self.zone.get().strip());zone=self.zone.get().strip();selected={k for k,v in self.report_checks.items() if v.get()}
            if not selected:raise ValueError('Zaznacz przynajmniej jeden raport.')
            if a>b or b>datetime.now(WARSAW).date() or (b-a).days>366*5:raise ValueError('Nieprawidłowy okres; maksymalnie 5 lat.')
        except (ValueError,ArchiveError) as e:messagebox.showerror('Raporty',str(e));return
        self.report_data=None;self.clear_report()
        def run(c):
            rows=[];bills=[];warnings=[]
            if selected-{'billing'}:rows,w=fetch_rows(c,a,b,src,STATS);warnings+=w
            if 'billing' in selected:bills,w=fetch_rows(c,a,b,src,BILLING);warnings+=w
            c.check();sheets=make_reports(rows,bills,a,b,src,zone,selected,warnings);model=build_dashboard(rows,bills,a,b,src,selected,sheets,warnings);return sheets,c.account,a,b,zone,selected,len(warnings),model
        def done(result):
            self.report_data=result;sheets,_,a1,b1,z,sel,w,model=result;self.report_tree.delete(*self.report_tree.get_children())
            for name,headers,rows in sheets:self.report_tree.insert('', 'end',values=(name,len(rows),f'{a1} – {b1} · {"Rozliczenia" if name.startswith("Koszty") else "PBX / metodologia"}'))
            self.report_info.set(f'Gotowe: dashboard + {len(sheets)} arkuszy · {a1} – {b1} · ostrzeżenia zakresu: {w}. Otwórz dashboard lub zapisz Excel z wykresami.');self.status.set('Pobrano dane do raportów. Sprawdź Legendę, także gdy API zwróciło pusty okres.')
        self.launch(run,done)
    def preview_report(self):
        if self.busy or self.report_data is None:return
        selected=self.report_tree.selection()
        if not selected:return
        n=self.report_tree.index(selected[0]);name,headers,rows=self.report_data[0][n]
        dlg=tk.Toplevel(self.root);dlg.title('Podgląd: '+name);dlg.geometry('1100x550');dlg.transient(self.root)
        ttk.Label(dlg,text=f'{name} · pierwsze {min(200,len(rows))} z {len(rows)} wierszy. XLSX zawiera cały raport.',padding=10).pack(fill='x')
        frame=ttk.Frame(dlg,padding=10);frame.pack(fill='both',expand=True);frame.rowconfigure(0,weight=1);frame.columnconfigure(0,weight=1)
        cols=[str(i) for i in range(len(headers))];t=ttk.Treeview(frame,columns=cols,show='headings')
        for c,h in zip(cols,headers):t.heading(c,text=h);t.column(c,width=max(130,min(360,len(h)*8)),stretch=False)
        for row in rows[:200]:t.insert('', 'end',values=tuple('—' if v is None else str(v) for v in row))
        t.grid(row=0,column=0,sticky='nsew');v=ttk.Scrollbar(frame,orient='vertical',command=t.yview);v.grid(row=0,column=1,sticky='ns');h=ttk.Scrollbar(frame,orient='horizontal',command=t.xview);h.grid(row=1,column=0,sticky='ew');t.configure(yscrollcommand=v.set,xscrollcommand=h.set)
    def open_dashboard(self):
        if self.busy:return
        if not self.report_data:messagebox.showinfo('Dashboard','Najpierw pobierz dane do raportów.');return
        _,account,a,b,zone,selected,_,model=self.report_data
        if account!=hashlib.sha256(self.key.get().strip().encode()).hexdigest() or zone!=self.zone.get().strip() or (self.report_first.get().strip(),self.report_last.get().strip(),{k for k,v in self.report_checks.items() if v.get()})!=(a.isoformat(),b.isoformat(),selected):
            messagebox.showinfo('Dashboard','Zmieniono zakres, konto, strefę lub raporty. Pobierz dane ponownie.');return
        if self.dashboard_window is not None and self.dashboard_window.winfo_exists():self.dashboard_window.lift();return
        self.dashboard_window=preview_dashboard(self.root,model)
    def export_reports(self):
        if self.busy:return
        if self.report_data is None:messagebox.showinfo('Raporty','Najpierw pobierz dane do raportów.');return
        sheets,account,a,b,zone,selected,warnings,model=self.report_data
        if account!=hashlib.sha256(self.key.get().strip().encode()).hexdigest() or zone!=self.zone.get().strip():messagebox.showerror('Raporty','Zmieniono konto lub strefę; pobierz dane ponownie.');return
        if (self.report_first.get(),self.report_last.get(),{k for k,v in self.report_checks.items() if v.get()})!=(a.isoformat(),b.isoformat(),selected):messagebox.showinfo('Raporty','Zmieniono zakres lub wybór arkuszy. Pobierz dane ponownie.');return
        path=filedialog.asksaveasfilename(defaultextension='.xlsx',initialfile=f'Zadarma_raport_{a}_{b}.xlsx',filetypes=[('Excel','*.xlsx')]);
        if not path:return
        def run(c):c.check();return write_xlsx(path,sheets,model)
        self.launch(run,lambda p:self.status.set('Zapisano raport Excel: '+p.name))
    def export_recordings_xlsx(self):
        if self.busy:return
        if not self.records:messagebox.showinfo('Excel','Brak listy do zapisania.');return
        path=filedialog.asksaveasfilename(defaultextension='.xlsx',initialfile='Zadarma_lista_nagran.xlsx',filetypes=[('Excel','*.xlsx')]);
        if not path:return
        rows=[recording_row(self.records[i],self.files.get(i,'')) for i in self.visible()]; sheets=[('Nagrania',REC_HEADER,rows),('Informacje',['Pozycja','Wartość'],[['Zakres listy (PL)',self.result_range],['Strefa źródłowa',self.result_zone],['Źródło','https://zadarma.com/en/support/api/'],['Uwaga','Lista widocznych nagrań; status Gotowe oznacza przygotowane metadane, nie potwierdzoną dostępność pliku.']])]
        self.launch(lambda c:write_xlsx(path,sheets),lambda p:self.status.set('Zapisano listę nagrań: '+p.name))
    def probe(self):
        try:days=int(self.probe_days.get());src=source_zone(self.zone.get().strip())
        except (ValueError,ArchiveError) as e:messagebox.showerror('Dostępność',str(e));return
        bills=self.probe_billing.get();links=self.probe_links.get()
        self.avail_data=None;self.clear_availability()
        def run(c):return availability(c,days,src,bills,links)
        self.launch(run,self.show_availability)
    def show_availability(self,r):
        self.avail_data=r;self.avail_tree.delete(*self.avail_tree.get_children())
        for x in r['rows']:self.avail_tree.insert('', 'end',values=tuple('—' if v is None else v for v in x))
        def fmt(key):
            a,b=r[key];return f'{a.date()} – {b.date()}' if a and b else 'brak potwierdzonych wpisów'
        rec='Nagrania w statystykach: '+fmt('recordings');pbx='PBX: '+fmt('pbx');billing='Koszty: '+(fmt('billing') if r['include_billing'] else 'nie badano')
        extra=f' | Błędy bloków: {len(r["errors"])} | Ostrzeżenia zakresu: {len(r["coverage"])}'
        probe=f' | Próbka linków: {r["confirmed"]}/{r["checked"]}; daty: {fmt("links")}' if r['checked'] else ''
        self.avail_info.set(f'Badanie {r["first"]} – {r["last"]} (PL). {pbx} | {rec} | {billing}{extra}{probe}. Granica retencji nie jest potwierdzona.')
        self.rec_avail.set(rec+' (najstarszy/najnowszy znaleziony wpis w skanie)');self.rep_avail.set(pbx+' | '+billing+' (zakres znaleziony, nie gwarancja pełnej historii)');self.status.set('Skan dostępności zakończony. Sprawdź statusy poszczególnych okresów.')
    def use_available(self,key):
        if self.busy:return
        if self.avail_data is None or not all(self.avail_data[key]):messagebox.showinfo('Zakres','Brak potwierdzonego zakresu. Wykonaj skan.');return
        a,b=self.avail_data[key];f,l=(self.first,self.last) if key=='recordings' else (self.report_first,self.report_last);f.set(a.date().isoformat());l.set(b.date().isoformat());self.tabs.select(0 if key=='recordings' else 1)
    def toggle_secret(self):
        for e in (self.key_entry,self.secret_entry):e.configure(show='' if self.reveal.get() else '•')
    def preset(self,days):
        if self.busy:return
        now=datetime.now(WARSAW).date(); self.first.set((now-timedelta(days=days-1)).isoformat()); self.last.set(now.isoformat())
    def get_client(self):
        k,s=self.key.get().strip(),self.secret.get().strip(); lim=int(self.rate.get())
        if self.client is None or self.client.key!=k or self.client.secret!=s:
            self.client=Client(k,s,lim,self.cancel,lambda m:self.q.put(('log',m)))
        else:
            self.client.cancel=self.cancel; self.client.stats_limit=lim
        return self.client
    def set_busy(self,yes):
        self.busy=yes
        for w in self.lock_controls:
            if not yes and w in self.readonly_controls: w.configure(state='readonly')
            else: w.configure(state='disabled' if yes else 'normal')
        self.stop_btn.configure(state='normal' if yes else 'disabled')
    def launch(self,worker,success,indeterminate=True):
        if self.busy:return
        self.cancel=threading.Event()
        try: client=self.get_client()
        except (ArchiveError,ValueError) as e:messagebox.showerror('Konfiguracja',str(e));return
        self.set_busy(True); self.success_callback=success; self.progress.configure(mode='indeterminate' if indeterminate else 'determinate',value=0)
        if indeterminate:self.progress.start(12)
        def task():
            try: self.q.put(('success',worker(client)))
            except Cancelled:self.q.put(('cancel',None))
            except Exception as e:self.q.put(('error',client.redact(str(e)) or type(e).__name__))
        threading.Thread(target=task,daemon=True).start()
    def poll(self):
        try:
            while True:
                kind,value=self.q.get_nowait()
                if kind=='log':self.status.set(value)
                elif kind=='row':
                    idx,st,name=value; self.records[idx].status=st
                    if name:self.files[idx]=name
                    if self.tree.exists(str(idx)):
                        r=self.records[idx]; tag='error' if st.startswith('Błąd') else 'ok'
                        self.tree.item(str(idx),values=self.values(idx),tags=(tag,))
                elif kind=='progress':self.progress.configure(value=value)
                elif kind in ('success','error','cancel'):
                    self.progress.stop(); self.progress.configure(mode='determinate'); self.set_busy(False)
                    if kind=='success':
                        self.progress.configure(value=100); self.success_callback(value)
                    elif kind=='error':
                        self.status.set('Błąd: '+value); messagebox.showerror('Zadarma Archive',value)
                    else:self.status.set('Przerwano. Zapisane pliki pozostały na dysku.')
        except queue.Empty:pass
        self.root.after(80,self.poll)
    def stop(self):
        self.cancel.set(); self.status.set('Zatrzymywanie… Aktualne żądanie sieciowe może jeszcze się kończyć.')
    def test_connection(self):
        def run(c):
            bal=c.get('/v1/info/balance/')
            try: tz=c.get('/v1/info/timezone/').get('timezone','nieznana')
            except Cancelled: raise
            except ArchiveError:tz='nie udało się odczytać'
            return f"Połączenie działa · saldo {bal.get('balance','—')} {bal.get('currency','')} · strefa konta: {tz}"
        def done(s):self.conn_status.set(s);self.status.set('Test API zakończony. Zweryfikuj strefę statystyk przed pobraniem listy.')
        self.launch(run,done)
    def search(self):
        try:
            a=date.fromisoformat(self.first.get().strip()); b=date.fromisoformat(self.last.get().strip()); src=source_zone(self.zone.get().strip())
            if a>b:raise ValueError('Data od nie może być późniejsza niż do.')
            if b>datetime.now(WARSAW).date():raise ValueError('Data do nie może być w przyszłości.')
            if (b-a).days>366*5:raise ValueError('Wybierz okres maksymalnie 5 lat.')
        except (ValueError,ArchiveError) as e:messagebox.showerror('Zakres dat',str(e));return
        def run(c):
            rows,warnings=fetch_rows(c,a,b,src,STATS); c.check(); recs=correlate(rows,a,b,src,'all'); return recs,len(rows),c.account,warnings
        def done(result):
            self.records,n,self.results_account,warnings=result; self.result_range=f'{a.isoformat()} – {b.isoformat()}'; self.result_dates=(a,b); self.result_zone=self.zone.get(); self.files={}; self.render(); reviews=sum(not r.filename for r in self.records)
            self.status.set(f'Znaleziono {len(self.records)} nagrań w statystykach ({n} segmentów, w tym bufor dat). Do sprawdzenia: {reviews}. Dostępność MP3 potwierdzi pobranie. Ostrzeżenia zakresu: {len(warnings)}.')
            if warnings:messagebox.showwarning('Zakres API','API nie potwierdziło pełnego zakresu. Wynik może być niekompletny.\n'+'\n'.join(warnings[:6]))
        self.launch(run,done)
    def visible(self):
        d=DIRECTIONS.get(self.direction.get(),'all'); ph=''.join(c for c in self.phone.get() if c.isdigit())
        return [i for i,r in enumerate(self.records) if (d=='all' or d==r.direction) and (not ph or ph in r.phone or any(ph in x for x in r.candidates))]
    def values(self,i):
        r=self.records[i]; return (r.start.strftime('%Y-%m-%d %H:%M:%S') if r.start else '—',r.phone or '—',DIR_LABEL.get(r.direction,'Nieustalony'),r.seconds,self.files.get(i,r.filename) or '—',r.status)
    def render(self,keep=False):
        if not hasattr(self,'tree'):return
        sel=self.tree.selection() if keep else (); y=self.tree.yview() if keep else None
        self.tree.delete(*self.tree.get_children()); ids=self.visible()
        for j,i in enumerate(ids):
            r=self.records[i]; tag='review' if not r.filename else 'error' if r.status.startswith('Błąd') else 'ok' if r.status.startswith(('Pobrano','Pominięto')) else 'odd' if j%2 else ''
            self.tree.insert('', 'end', iid=str(i),values=self.values(i),tags=(tag,) if tag else ())
        self.count.set(f'{len(ids)} / {len(self.records)} nagrań' + (f'  ·  {self.result_range}' if self.result_range else ''))
        if keep:
            self.tree.selection_set([x for x in sel if self.tree.exists(x)])
            if y:self.tree.yview_moveto(y[0])
    def sort(self,col):
        self.reverse=not self.reverse
        ids=self.tree.get_children(); key=lambda iid:self.tree.set(iid,col)
        if col=='duration':
            def key(iid):
                try:return float(self.tree.set(iid,col))
                except ValueError:return -1
        for pos,iid in enumerate(sorted(ids,key=key,reverse=self.reverse)):self.tree.move(iid,'',pos)
    def select_all(self):self.tree.selection_set(self.tree.get_children())
    def deselect(self):self.tree.selection_remove(self.tree.selection())
    def choose_folder(self):
        if self.busy:return
        p=filedialog.askdirectory(initialdir=self.folder.get() if Path(self.folder.get()).is_dir() else str(Path.home()))
        if p:self.folder.set(p)
    def open_folder(self):
        try:
            p=Path(self.folder.get()).expanduser();p.mkdir(parents=True,exist_ok=True)
            open_directory(p)
        except OSError as e:messagebox.showerror('Folder',str(e))
    def edit(self):
        if self.busy:return
        ids=self.tree.selection()
        if len(ids)!=1:messagebox.showinfo('Szczegóły','Zaznacz jeden wiersz.');return
        i=int(ids[0]); r=self.records[i]
        if not r.record_id:
            messagebox.showinfo('Szczegóły',r.note);return
        dlg=tk.Toplevel(self.root); dlg.title('Szczegóły nagrania'); dlg.transient(self.root); dlg.grab_set(); dlg.resizable(False,False)
        f=ttk.Frame(dlg,padding=16);f.pack(fill='both',expand=True)
        ttk.Label(f,text='Identyfikator nagrania: '+r.record_id,wraplength=620).pack(anchor='w'); ttk.Label(f,text='PBX: '+(r.pbx or 'brak'),wraplength=620).pack(anchor='w',pady=(4,0)); ttk.Label(f,text=r.note or 'Numer ustalono z grupy statystyk PBX.',wraplength=600).pack(anchor='w',pady=(5,12))
        pv=tk.StringVar(value=r.phone); dv=tk.StringVar(value=r.start.strftime('%Y-%m-%d %H:%M:%S') if r.start else '')
        ttk.Label(f,text='Numer telefonu (potwierdź w panelu Zadarmy)').pack(anchor='w'); ttk.Combobox(f,textvariable=pv,values=r.candidates,width=40).pack(fill='x',pady=(3,8))
        ttk.Label(f,text='Data rozpoczęcia w czasie polskim (RRRR-MM-DD GG:MM:SS)').pack(anchor='w'); ttk.Entry(f,textvariable=dv).pack(fill='x',pady=(3,8))
        ttk.Label(f,text='Zmiana dotyczy tylko nazwy lokalnego pliku; nie zmienia danych Zadarmy.',wraplength=600).pack(anchor='w',pady=(0,8))
        def save():
            n=phone_digits(pv.get())
            try:t=datetime.strptime(dv.get().strip(),'%Y-%m-%d %H:%M:%S')
            except ValueError:messagebox.showerror('Data','Wpisz poprawną datę i godzinę.',parent=dlg);return
            if not n:messagebox.showerror('Numer','Wpisz poprawny numer zewnętrzny (7–15 cyfr).',parent=dlg);return
            r.phone=n;r.start=t;r.note='Metadane potwierdzone ręcznie przez użytkownika.';r.refresh();self.files.pop(i,None);self.render();dlg.destroy()
        ttk.Button(f,text='Zatwierdź dane',style='Accent.TButton',command=save).pack(side='right'); ttk.Button(f,text='Anuluj',command=dlg.destroy).pack(side='right',padx=(0,6))
    def download(self,all_visible):
        ids=[int(x) for x in (self.tree.get_children() if all_visible else self.tree.selection())]
        if not ids:messagebox.showinfo('Pobieranie','Najpierw pobierz listę i zaznacz nagrania.');return
        if hashlib.sha256(self.key.get().strip().encode()).hexdigest()!=self.results_account:
            messagebox.showerror('Konto','Zmieniono klucz API. Pobierz listę ponownie dla tego konta.');return
        good=[i for i in ids if self.records[i].filename and self.records[i].record_id]
        if not good:messagebox.showinfo('Pobieranie','Brak jednoznacznych nagrań. Uzupełnij dane w Szczegóły / popraw. Możesz zapisać ich listę XLSX.');return
        folder=self.folder.get().strip(); skip=self.skip.get(); include_excel=self.include_excel.get(); package=self.make_zip.get(); period=self.result_range; zone=self.result_zone
        if not folder:messagebox.showerror('Folder','Wybierz folder docelowy.');return
        if not messagebox.askyesno('Pobieranie',f'Pobrać {len(good)} nagrań z listy {self.result_range} do:\n{folder}\n\nPominięto {len(ids)-len(good)} niejednoznacznych pozycji. Excel: {"tak" if include_excel or package else "nie"}, ZIP: {"tak" if package else "nie"}. Nie zmieniamy danych Zadarmy.'):return
        def run(c):
            arch=Archive(folder,c.account); ok=sk=fail=0; results={}; stopped=False
            for i in ids:
                if i not in good:results[i]=('Pominięto – brak potwierdzonych danych lub ID','')
            try:
                for j,i in enumerate(good,1):
                    c.check(); self.q.put(('log',f'Pobieranie {j}/{len(good)}…'))
                    try:
                        p,st=arch.save(c,self.records[i],skip); ok+=st=='Pobrano'; sk+=st!='Pobrano'; results[i]=(st,p.name); self.q.put(('row',(i,st,p.name)))
                    except Cancelled:raise
                    except Exception as e:
                        fail+=1; st='Błąd: '+c.redact(str(e)); results[i]=(st,''); self.q.put(('row',(i,st,None)))
                    self.q.put(('progress',j*100/len(good)))
            except Cancelled:stopped=True
            finally:arch.close()
            for i in ids:
                if i not in results:results[i]=('Nie pobrano – przerwano','')
            xlsx=zp=None; export_error=''
            if include_excel or package:
                self.q.put(('log','Tworzenie raportu Excel i ewentualnej paczki ZIP…'))
                try:xlsx,zp=write_download_package(folder,[(self.records[i],*results[i]) for i in ids],include_excel,package and not stopped,period,zone)
                except Exception as e:export_error=c.redact(str(e))
            return ok,sk,fail,xlsx,zp,stopped,export_error
        def done(result):
            ok,sk,fail,xlsx,zp,stopped,export_error=result; txt=f'Pobrano: {ok} · Pominięto: {sk} · Błędy: {fail}'
            if stopped:txt='Przerwano. '+txt
            extra=('\nExcel: '+xlsx.name if xlsx else '')+('\nZIP: '+zp.name if zp else '')+('\nBłąd eksportu: '+export_error if export_error else '')
            self.status.set(txt+(' · raport zapisany' if xlsx else '')); messagebox.showinfo('Wynik pobierania',txt+extra+'\nSzczegóły w kolumnie Status.')
        self.launch(run,done,False)
    def export_csv(self):
        if not self.records:messagebox.showinfo('CSV','Brak listy do zapisania.');return
        p=filedialog.asksaveasfilename(defaultextension='.csv',initialfile='zadarma_raport.csv',filetypes=[('CSV','*.csv')]);
        if not p:return
        def safe(x):
            s=str(x or '');return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s
        try:
            with open(p,'w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f,delimiter=';');w.writerow(['Data PL','Numer','Kierunek','Sekundy','Plik','Status','ID nagrania','PBX ID','Uwagi'])
                for i in self.visible():
                    r=self.records[i];w.writerow([safe(x) for x in (*self.values(i),r.record_id,r.pbx,r.note)])
            self.status.set('Zapisano raport CSV (widoczne wiersze).')
        except OSError as e:messagebox.showerror('CSV',str(e))
    def on_close(self):
        if self.busy:
            if messagebox.askyesno('Zadarma Archive','Przerwać aktualną operację? Po jej zakończeniu zamknij okno.'):self.stop()
            return
        self.save_settings(silent=True)
        self.root.destroy()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--self-test':
        from selftest import run_selftest
        raise SystemExit(run_selftest(Path(sys.argv[2]), App))
    r=tk.Tk();App(r);r.mainloop()
