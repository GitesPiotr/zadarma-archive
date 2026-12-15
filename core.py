"""Read-only Zadarma archive client. No credentials persisted by this module."""
from __future__ import annotations
import base64, hashlib, hmac, json, os, re, sqlite3, ssl, tempfile, time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event
from urllib.parse import quote_plus, urlsplit, unquote
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

from portable_support import VERSION, tls_context

BASE = 'https://api.zadarma.com'
STATS = '/v1/statistics/pbx/'
BILLING = '/v1/statistics/'
RECORD = '/v1/pbx/record/request/'
MAX_BYTES = 512 * 1024 * 1024
PAGE = 1000
ROOT = Path(__file__).resolve().parent
try:
    WARSAW = ZoneInfo('Europe/Warsaw')
except Exception:
    with (ROOT / 'Warsaw.tzif').open('rb') as f:
        WARSAW = ZoneInfo.from_file(f, key='Europe/Warsaw')

class ArchiveError(Exception): pass
class Cancelled(ArchiveError): pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def canonical_query(params):
    def enc(x):
        # PHP http_build_query, RFC1738 (space +, ~ escaped).
        return quote_plus(str(x), safe='').replace('~', '%7E')
    return '&'.join(f'{enc(k)}={enc(params[k])}' for k in sorted(params))


def authorization(key, secret, path, query):
    msg = path + query + hashlib.md5(query.encode('utf-8')).hexdigest()
    digest = hmac.new(secret.encode('utf-8'), msg.encode('utf-8'), hashlib.sha1).hexdigest()
    return key + ':' + base64.b64encode(digest.encode('ascii')).decode('ascii')


def exact_id(value):
    if isinstance(value, Decimal):
        if not value.is_finite(): return ''
        return format(value, 'f')
    if isinstance(value, int) and not isinstance(value, bool): return str(value)
    if isinstance(value, str): return value.strip()
    return ''  # never silently round binary floats


def canonical_id(value):
    x = exact_id(value)
    if re.fullmatch(r'\d+\.\d+', x): return x.rstrip('0').rstrip('.')
    return x


def phone_digits(value):
    s = exact_id(value)
    if not s or not re.fullmatch(r'\+?[\d\s().-]+', s): return ''
    s = re.sub(r'[\s().-]', '', s).removeprefix('+')
    if s.startswith('00'): s = s[2:]
    return s if re.fullmatch(r'[1-9]\d{6,14}', s) else ''


def source_zone(name):
    if name == 'Europe/Warsaw': return WARSAW
    if name == 'UTC': return timezone.utc
    m = re.fullmatch(r'UTC([+-])(\d{1,2})(?::?(\d{2}))?', name)
    if m:
        h, mi = int(m[2]), int(m[3] or 0)
        if h <= 14 and mi < 60 and (h != 14 or mi == 0):
            return timezone(timedelta(minutes=(h*60+mi)*(1 if m[1]=='+' else -1)))
    raise ArchiveError('Wybierz strefę Europe/Warsaw, UTC albo wpisz przesunięcie, np. UTC+02:00.')


def parse_call_time(value, source):
    try:
        raw = str(value).strip().replace('Z', '+00:00')
        # Do not silently interpret date-only values as midnight.
        if not re.match(r'^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}', raw): return None
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            if source is WARSAW:
                # Local spring-forward gap is not a real time; fall-back repeats
                # are ambiguous as instants but produce the same local filename.
                back = dt.replace(tzinfo=WARSAW).astimezone(timezone.utc).astimezone(WARSAW).replace(tzinfo=None)
                if back != dt: return None
            dt = dt.replace(tzinfo=source)
        return dt.astimezone(WARSAW).replace(tzinfo=None)
    except (ValueError, TypeError, OverflowError): return None


def date_bounds(first, last, source):
    if first > last: raise ArchiveError('Data od nie może być późniejsza niż data do.')
    # Adjacent-day padding to correlate PBX legs around midnight. Final filter in PL time.
    start = datetime.combine(first, dtime.min, WARSAW) - timedelta(days=1)
    end = datetime.combine(last + timedelta(days=2), dtime.min, WARSAW) - timedelta(seconds=1)
    # Some accounts disallow future end dates.
    end = min(end, datetime.now(WARSAW))
    if start > end: raise ArchiveError('Wybrany okres jest w przyszłości.')
    return start.astimezone(source).replace(tzinfo=None), end.astimezone(source).replace(tzinfo=None)


def date_chunks(start, end):
    while start <= end:
        stop = min(end, start + timedelta(days=29) - timedelta(seconds=1))
        yield start, stop
        start = stop + timedelta(seconds=1)


class Client:
    def __init__(self, key, secret, stats_limit=3, cancel=None, log=lambda s: None):
        self.key = key.strip(); self.secret = secret.strip()
        if not self.key or not self.secret: raise ArchiveError('Uzupełnij Key i Secret.')
        if not re.fullmatch(r'[A-Za-z0-9._~+\-/=]+', self.key):
            raise ArchiveError('Key zawiera niedozwolone znaki. Skopiuj wartość z panelu Zadarmy.')
        if any(c in self.secret for c in '\r\n\x00'):
            raise ArchiveError('Secret zawiera niedozwolone znaki.')
        self.stats_limit = max(1, min(10, int(stats_limit)))
        self.cancel = cancel or Event(); self.log = log
        self.all_times = deque(); self.stats_times = deque()
        # No proxy from environment; no redirect carrying signed authorization.
        self.opener = build_opener(ProxyHandler({}), HTTPSHandler(context=tls_context()), NoRedirect())
        self.account = hashlib.sha256(self.key.encode()).hexdigest()

    def check(self):
        if self.cancel.is_set(): raise Cancelled('Przerwano przez użytkownika.')

    def wait(self, seconds):
        if self.cancel.wait(max(0, seconds)): self.check()

    def throttle(self, stats=False):
        while True:
            self.check(); now = time.monotonic()
            for q in (self.all_times, self.stats_times):
                while q and now - q[0] >= 60.2: q.popleft()
            delay = 0
            if len(self.all_times) >= 90: delay = max(delay, 60.2 - (now-self.all_times[0]))
            if stats and len(self.stats_times) >= self.stats_limit: delay = max(delay, 60.2 - (now-self.stats_times[0]))
            if delay <= 0:
                self.all_times.append(now)
                if stats: self.stats_times.append(now)
                return
            self.log(f'Limit API – oczekiwanie {delay:.0f} s.')
            self.wait(delay)

    def redact(self, value):
        s = str(value)
        for v in (self.key, self.secret):
            if v: s = s.replace(v, '[ukryto]')
        s = re.sub(r'https?://\S+', '[adres ukryty]', s)
        return s[:220]

    def get(self, path, params=None):
        if path not in {STATS, BILLING, RECORD, '/v1/info/balance/', '/v1/info/timezone/'}:
            raise ArchiveError('Niedozwolona metoda API.')
        query = canonical_query(params or {})
        url = BASE + path + ('?' + query if query else '')
        for attempt in range(4):
            self.throttle(path in (STATS, BILLING))
            request = Request(url, method='GET', headers={'Authorization': authorization(self.key,self.secret,path,query), 'Accept':'application/json','User-Agent':f'ZadarmaArchive/{VERSION}'})
            try:
                with self.opener.open(request, timeout=30) as resp:
                    raw = resp.read(32*1024*1024+1)
                if len(raw) > 32*1024*1024: raise ArchiveError('Odpowiedź statystyk przekroczyła limit bezpieczeństwa.')
                try: result = json.loads(raw, parse_float=Decimal)
                except (ValueError, UnicodeError) as e: raise ArchiveError('API zwróciło nieprawidłowy JSON.') from e
                if not isinstance(result, dict): raise ArchiveError('Nieoczekiwany format odpowiedzi API.')
                if result.get('status') != 'success':
                    raise ArchiveError('API: ' + self.redact(result.get('message','status inny niż success')))
                return result
            except HTTPError as e:
                code=e.code; headers=e.headers; e.close()
                if code in (401,403): raise ArchiveError(f'HTTP {code}: sprawdź klucze API i dostęp konta.') from None
                if (code == 429 or code >= 500 or code == 408) and attempt < 3:
                    delay = 65 if code == 429 else 2**(attempt+1)
                    try: delay=max(delay, float(headers.get('Retry-After','0')))
                    except (ValueError,TypeError):
                        try:
                            from email.utils import parsedate_to_datetime
                            delay=max(delay,parsedate_to_datetime(headers['Retry-After']).timestamp()-time.time())
                        except Exception: pass
                    try: delay=max(delay,float(headers.get('X-RateLimit-Reset','0'))-time.time()+1)
                    except (ValueError,TypeError): pass
                    if delay > 600: raise ArchiveError('API wymaga dłuższej przerwy; ponów później.') from None
                    self.log(f'HTTP {code} – ponowienie za {delay:.0f} s.'); self.wait(delay); continue
                raise ArchiveError(f'API HTTP {code}.') from None
            except (URLError, TimeoutError, OSError):
                if attempt < 3:
                    self.log('Przejściowy błąd sieci – ponowienie.'); self.wait(2**(attempt+1)); continue
                raise ArchiveError('Nie udało się połączyć z API Zadarmy.') from None
        raise ArchiveError('Wyczerpano próby API.')

    def stats(self, first, last, source, direction='all'):
        start,end=date_bounds(first,last,source)
        rows=[]; seen=set()
        # Fetch both directions by default, retain non-recorded segments for correlation.
        # Direction-specific queries make the direction explicit even without PBX prefix.
        directions=('in','out') if direction=='all' else (direction,)
        chunks=list(date_chunks(start,end))
        for i,(a,b) in enumerate(chunks,1):
            for d in directions:
                skip=0; last_page=None
                while True:
                    self.check()
                    self.log(f'Statystyki {i}/{len(chunks)} · {"przychodzące" if d=="in" else "wychodzące"} · od wiersza {skip+1}.')
                    data=self.get(STATS, {'start':a.strftime('%Y-%m-%d %H:%M:%S'),'end':b.strftime('%Y-%m-%d %H:%M:%S'),'version':2,'skip':skip,'limit':PAGE,'call_type':d})
                    batch=data.get('stats')
                    if not isinstance(batch,list): raise ArchiveError('W odpowiedzi brakuje listy statystyk PBX.')
                    pagekey=tuple((exact_id(x.get('call_id')),str(x.get('pbx_call_id')),str(x.get('callstart'))) for x in batch if isinstance(x,dict))
                    if len(batch)>=PAGE and pagekey==last_page:
                        raise ArchiveError('API zwraca powtórzoną stronę – lista może być niekompletna. Zmniejsz okres.')
                    last_page=pagekey
                    for x in batch:
                        if not isinstance(x,dict): continue
                        row=dict(x); row['_direction']=d
                        k=json.dumps(row,sort_keys=True,default=str,ensure_ascii=False)
                        if k not in seen: seen.add(k); rows.append(row)
                    if len(batch)<PAGE: break
                    skip+=len(batch)
                    if skip>=100000: raise ArchiveError('Ponad 100 000 wierszy w jednym zakresie; zmniejsz okres.')
        return rows

    def recording_url(self, rec):
        data=self.get(RECORD, {'call_id':rec.record_id,'lifetime':1800})
        candidates=[]
        for value in (data.get('link'),data.get('links')):
            if isinstance(value,str): candidates.append(value)
            elif isinstance(value,list): candidates.extend(x for x in value if isinstance(x,str))
        candidates=list(dict.fromkeys(candidates))
        if not candidates: raise ArchiveError('Brak linku. Nagranie mogło zostać usunięte z chmury.')
        if len(candidates)>1:
            exact=[u for u in candidates if ('-'+rec.record_id+'-') in unquote(urlsplit(u).path).split('/')[-1]]
            if len(exact)!=1: raise ArchiveError('API zwróciło niejednoznaczne linki do nagrania.')
            candidates=exact
        return validate_url(candidates[0])

    def download_to(self, url, target):
        url=validate_url(url); self.check(); self.throttle()
        req=Request(url, method='GET',headers={'Accept':'audio/mpeg,application/octet-stream','User-Agent':f'ZadarmaArchive/{VERSION}'})
        # Signed download link is sufficient: never send Authorization header here.
        try:
            with self.opener.open(req,timeout=60) as resp, open(target,'wb') as f:
                if resp.status!=200: raise ArchiveError(f'Pobieranie: HTTP {resp.status}.')
                mime=resp.headers.get('Content-Type','').split(';')[0].strip().lower()
                if mime not in ('','audio/mpeg','audio/mp3','audio/x-mp3','application/octet-stream','application/force-download','application/download','application/x-download'):
                    raise ArchiveError('Odpowiedź pobierania nie ma typu MP3.')
                n=resp.headers.get('Content-Length')
                try: expected=int(n) if n is not None and not resp.headers.get('Content-Encoding') else None
                except ValueError: raise ArchiveError('Niepoprawna długość odpowiedzi.') from None
                if expected is not None and not 0<expected<=MAX_BYTES: raise ArchiveError('Plik pusty lub przekracza limit 512 MiB.')
                total=0; digest=hashlib.sha256()
                while True:
                    self.check(); chunk=resp.read(128*1024)
                    if not chunk: break
                    total+=len(chunk)
                    if total>MAX_BYTES: raise ArchiveError('Plik przekracza limit 512 MiB.')
                    digest.update(chunk); f.write(chunk)
                f.flush(); os.fsync(f.fileno())
            if not total or (expected is not None and total!=expected): raise ArchiveError('Plik pusty lub niekompletny.')
            if not plausible_mp3(target): raise ArchiveError('Dane nie przypominają prawidłowego MP3.')
            return total,digest.hexdigest()
        except HTTPError as e:
            code=e.code; e.close()
            raise ArchiveError(f'Pobieranie HTTP {code}: plik niedostępny, wygasły link lub limit. Ponów pobranie.') from None
        except (URLError,TimeoutError): raise ArchiveError('Przerwane połączenie podczas pobierania.') from None


def validate_url(url):
    try:
        p=urlsplit(url)
        path=unquote(p.path)
        if p.scheme!='https' or p.hostname!='api.zadarma.com' or p.port not in (None,443) or p.username or p.password or p.fragment:
            raise ValueError()
        if not p.path.startswith('/v1/pbx/record/download/') or not path.lower().endswith('.mp3'):
            raise ValueError()
        if any(x in ('.','..') for x in path.split('/')) or '\\' in path or re.search(r'[\x00-\x20\x7f]',path): raise ValueError()
        if re.search(r'[\r\n\x00]',url): raise ValueError()
        return url
    except (ValueError,TypeError,AttributeError):
        raise ArchiveError('Odrzucono nieoczekiwany adres pobrania. Dozwolone wyłącznie HTTPS api.zadarma.com.') from None


def plausible_mp3(path):
    """Basic format and first consecutive frame validation; not a full audio decoder."""
    rates=(44100,48000,32000); br1=(0,32,40,48,56,64,80,96,112,128,160,192,224,256,320,0); br2=(0,8,16,24,32,40,48,56,64,80,96,112,128,144,160,0)
    size=Path(path).stat().st_size
    with open(path,'rb') as f:
        head=f.read(10); off=0
        if len(head)>=10 and head[:3]==b'ID3':
            if any(b>=128 for b in head[6:10]): return False
            off=10+sum(b<<(7*(3-i)) for i,b in enumerate(head[6:10]))+(10 if head[3]==4 and head[5]&16 else 0)
        count=0
        while count<3 and off+4<=size:
            f.seek(off); x=f.read(4)
            if len(x)<4: break
            a,b,c,_=x; v=(b>>3)&3; r=(c>>2)&3
            if a!=255 or b&224!=224 or (b>>1)&3!=1 or v==1 or r==3: break
            br=(br1 if v==3 else br2)[c>>4]
            if not br: break
            hz=rates[r]/(1 if v==3 else 2 if v==2 else 4)
            length=int((144000 if v==3 else 72000)*br/hz)+((c>>1)&1)
            if off+length>size: break
            off+=length; count+=1
        return count>=2 or (count==1 and off==size)


@dataclass
class Recording:
    record_id: str
    pbx: str
    direction: str
    phone: str
    start: datetime|None
    seconds: str
    candidates: list[str]=field(default_factory=list)
    note: str=''
    status: str='Gotowe'
    filename: str=''

    def refresh(self):
        self.filename=(f'{self.phone}_{self.start:%Y-%m-%d_%H-%M-%S}.mp3' if self.phone and self.start else '')
        self.status='Gotowe' if self.filename else 'Do weryfikacji'


def recorded(value):
    return value is True or str(value).strip().lower() in ('true','1','yes')


def correlate(rows, first, last, source, direction='all'):
    groups=defaultdict(list)
    by_record=defaultdict(list)
    missing_ids=[]
    for i,r in enumerate(rows):
        pbx=str(r.get('pbx_call_id') or '').strip()
        cid=exact_id(r.get('call_id'))
        g=pbx or 'no-pbx:'+str(i)
        groups[g].append(r)
        if recorded(r.get('is_recorded')):
            if cid: by_record[canonical_id(cid)].append((g,r))
            else: missing_ids.append((g,r))
    out=[]
    for cid,matches in by_record.items():
        group_ids={g for g,_ in matches}; group_id,row=matches[0]; peers=groups[group_id]
        pbx=str(row.get('pbx_call_id') or '').strip()
        dirs={str(r.get('_direction')) for r in peers if r.get('_direction') in ('in','out')}
        known='in' if pbx.startswith('in_') else 'out' if pbx.startswith('out_') else next(iter(dirs)) if len(dirs)==1 else '?'
        if direction!='all' and known not in (direction,'?'): continue
        fieldname='clid' if known=='in' else 'destination' if known=='out' else None
        candidates=sorted({n for r in peers for n in ([phone_digits(r.get(fieldname))] if fieldname else []) if n})
        # Use the earliest call start among matching PBX segments, never guess an extension.
        times=[t for r in peers if (t:=parse_call_time(r.get('callstart'),source)) is not None]
        call_start=min(times) if times else None
        if call_start is not None and not first<=call_start.date()<=last: continue
        note=''
        if len(group_ids)>1:
            phone=''; note='Ten sam identyfikator nagrania w różnych grupach PBX. Sprawdź w panelu.'
        elif len(candidates)==1:
            phone=candidates[0]
            if not phone_digits(row.get(fieldname)):
                note='Numer ustalono z innego segmentu tej samej rozmowy.'
        else:
            phone=''; note='Wiele numerów w rozmowie – wybierz ręcznie.' if candidates else 'Brak jednoznacznego numeru zewnętrznego.'
        if not call_start: note=(note+' Brak poprawnej daty.').strip()
        r=Recording(exact_id(row.get('call_id')),pbx,known,phone,call_start,str(row.get('seconds','')),candidates,note)
        r.refresh(); out.append(r)
    for g,row in missing_ids:
        t=parse_call_time(row.get('callstart'),source)
        if t and not first<=t.date()<=last: continue
        d=row.get('_direction','?')
        if direction!='all' and d!=direction: continue
        r=Recording('',str(row.get('pbx_call_id') or ''),d,'',t,str(row.get('seconds','')),[],
                    'Statystyki oznaczają nagranie, ale nie zawierają call_id. Nie można pobrać go automatycznie.', 'Brak ID nagrania')
        out.append(r)
    return sorted(out,key=lambda r:(r.start is None,r.start or datetime.max,r.record_id))


def file_digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()


class Archive:
    def __init__(self, folder, account):
        self.folder=Path(folder).expanduser().resolve(); self.folder.mkdir(parents=True,exist_ok=True)
        self.account=account
        self.db=sqlite3.connect(self.folder/'.zadarma_archive.sqlite3',timeout=15)
        self.db.execute('CREATE TABLE IF NOT EXISTS downloads(account TEXT, record_id TEXT, filename TEXT, size INTEGER, sha256 TEXT, PRIMARY KEY(account,record_id))')
        self.db.commit()
    def close(self): self.db.close()
    def existing(self, rec):
        old=self.db.execute('SELECT filename,size,sha256 FROM downloads WHERE account=? AND record_id=?',(self.account,canonical_id(rec.record_id))).fetchone()
        if old:
            name,size,digest=old
            if Path(name).name!=name: return None
            p=self.folder/name
            if not p.is_symlink() and p.is_file() and p.stat().st_size==size and file_digest(p)==digest: return p
        return None
    def save(self, client, rec, skip=True):
        if not rec.filename or not rec.phone or not rec.start: raise ArchiveError('Uzupełnij numer i datę przed pobraniem.')
        name=f'{rec.phone}_{rec.start:%Y-%m-%d_%H-%M-%S}.mp3'
        if not re.fullmatch(r'[1-9]\d{6,14}_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.mp3',name): raise ArchiveError('Nieprawidłowa nazwa pliku.')
        if skip and (p:=self.existing(rec)): return p,'Pominięto – już pobrano'
        url=client.recording_url(rec)
        fd,tmp=tempfile.mkstemp(prefix='.zadarma_',suffix='.part',dir=self.folder); os.close(fd)
        tmp=Path(tmp)
        try:
            size,digest=client.download_to(url,tmp); client.check()
            n=1
            while True:
                p=self.folder/(name if n==1 else f'{Path(name).stem}_{n:02d}.mp3')
                if p.exists():
                    # Do not deduplicate distinct recordings just because their bytes match.
                    # A manifest entry for this exact recording ID is required (also after key rotation).
                    same_id=self.db.execute('SELECT 1 FROM downloads WHERE record_id=? AND filename=? LIMIT 1', (canonical_id(rec.record_id),p.name)).fetchone()
                    if skip and same_id and not p.is_symlink() and p.is_file() and p.stat().st_size==size and file_digest(p)==digest:
                        status='Pominięto – identyczny plik'; break
                    n+=1; continue
                try:
                    # Atomic publication on Windows; hard link on POSIX. Both refuse overwrite.
                    if os.name=='nt': os.rename(tmp,p)
                    else: os.link(tmp,p)
                except FileExistsError:
                    n+=1; continue
                except OSError:
                    # Filesystems without hard-link support: reserve name exclusively.
                    try: fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                    except FileExistsError:
                        n+=1; continue
                    try:
                        with os.fdopen(fd,'wb') as dest, tmp.open('rb') as src:
                            for block in iter(lambda:src.read(1024*1024),b''):
                                client.check(); dest.write(block)
                            dest.flush(); os.fsync(dest.fileno())
                    except BaseException:
                        p.unlink(missing_ok=True); raise
                status='Pobrano'; break
            self.db.execute('INSERT OR REPLACE INTO downloads VALUES(?,?,?,?,?)',(self.account,canonical_id(rec.record_id),p.name,size,digest)); self.db.commit()
            return p,status
        finally: tmp.unlink(missing_ok=True)
