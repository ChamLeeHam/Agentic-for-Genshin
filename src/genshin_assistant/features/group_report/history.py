"""Bounded asynchronous QQ history; message/profile contents are encrypted at rest."""
from collections import Counter
from contextlib import closing
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.parse import urlsplit
import hashlib,json,queue,re,sqlite3,threading,time
from genshin_assistant.common.secure_store import protected_bytes

TZ=timezone(timedelta(hours=8))
MAX_DAY_MESSAGES=50_000
def identity(*parts):return hashlib.sha256(json.dumps(parts,separators=(',',':')).encode()).hexdigest()
def day_at(stamp):return datetime.fromtimestamp(stamp,TZ).date().isoformat()
def clean_name(value):
    return re.sub(r'[\x00-\x1f\x7f]|<[^>]*>','',value).strip()[:42] if isinstance(value,str) else ''
def avatar_url(value):
    if not isinstance(value,str) or len(value)>2000:return ''
    try:
        p=urlsplit(value)
        if p.scheme=='https' and not p.username and not p.password and p.port in (None,443) and (p.hostname in ('q.qlogo.cn','thirdqq.qlogo.cn') or (p.hostname or '').endswith('.qlogo.cn')):
            return value
    except ValueError:pass
    return ''
def report_day(argument,now=None):
    if argument not in ('今天','昨天'):raise ValueError('请发送“群聊报告 今天”或“群聊报告 昨天”。')
    today=datetime.fromtimestamp(time.time() if now is None else now,TZ).date()
    return (today-timedelta(days=argument=='昨天')).isoformat()
def normalize_command(text):
    m=re.fullmatch(r'群聊报告(?:\s*[（(]\s*(今天|昨天)\s*[）)]|\s+(今天|昨天))?\s*',text)
    if m:return '群聊报告',m[1] or m[2] or '今天'
    if text.startswith('群聊报告'):return '群聊报告','无效'
    return None
def safe_text(text):
    text=re.sub(r'<@!?[A-Za-z0-9_-]+>|<qqbot-at-user[^>]*>','',text)
    text=re.sub(r'(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|(?:cookie_token|stoken|ltoken|api_key|appsecret)\s*[:=]\s*\S+)','[已隐藏凭据]',text)
    return text.strip()


class GroupHistory:
    def __init__(self,data,*,capacity=4096,clock=time.time):
        self.path=Path(data)/'QQ群机器人'/'群聊报告'/'群消息.sqlite3'
        self.clock=clock;self.jobs=queue.Queue(capacity);self.lock=threading.RLock();self.thread=None
        self.lost=Counter();self.error=False
    def _start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():return
            self.thread=threading.Thread(target=self._writer,daemon=True,name='QQ encrypted history');self.thread.start()
    def capture(self,app,group,value,*,mentioned=False,redact=lambda s:s):
        # Caller checks the configured group allowlist before this entry point.
        author=value.get('author') or {};member=author.get('member_openid');msg=value.get('id');text=value.get('content','')
        if not all(isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',s) for s in (app,group,member)):return
        if author.get('bot') is True or not isinstance(msg,str) or not msg or len(msg)>512 or not isinstance(text,str):return
        try:
            dt=datetime.fromisoformat(value.get('timestamp','').replace('Z','+00:00'))
            if dt.tzinfo is None:return
            stamp=dt.timestamp()
        except (ValueError,TypeError):return
        if not -30<=self.clock()-stamp<=285:return
        text=safe_text(text)
        # Authentication and report-control messages are not conversation material.
        if re.match(r'^(?:[/#]\s*)?(?:群聊报告|绑定|确认绑定|米游社授权|米游社验证|社区验证|授权米游社面板)(?:\b|\s|[（(]|$)',text):return
        text=redact(text)
        attachments=value.get('attachments') or []
        row={'member':member,'name':clean_name(author.get('username') or author.get('nickname') or author.get('nick')),
             'avatar':avatar_url(author.get('avatar') or author.get('avatar_url')),'text':text[:2000],'stamp':stamp,
             'hour':dt.astimezone(TZ).hour,'chars':len(text),'emoji':len(re.findall(r'[\U0001f300-\U0001faff\u2600-\u27bf]|<face[^>]*>',text)),
             'links':len(re.findall(r'https?://\S+',text)),'media':len(attachments) if isinstance(attachments,list) else 0,
             'models':len(re.findall(r'\b(?:gpt[-\w.]*|deepseek|gemini|claude|glm[-\w.]*)\b',text,re.I)),
             'full':value.get('_event_name')=='GROUP_MESSAGE_CREATE' and not mentioned,'truncated':len(text)>2000}
        key=(identity(app,group),day_at(stamp));self._start()
        try:self.jobs.put_nowait(('message',key,identity(app,group,msg),row))
        except queue.Full:
            with self.lock:self.lost[key]+=1
    def _writer(self):
        db=None
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            db=sqlite3.connect(self.path,timeout=5)
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS messages(scope TEXT,day TEXT,id TEXT,stamp REAL,data BLOB,PRIMARY KEY(scope,day,id))')
            db.execute('CREATE INDEX IF NOT EXISTS messages_day ON messages(day)')
            db.execute('CREATE TABLE IF NOT EXISTS gaps(scope TEXT,day TEXT,count INTEGER,PRIMARY KEY(scope,day))')
            counts={};last_minimum=None
            def prune():
                nonlocal last_minimum,counts
                minimum=(datetime.fromtimestamp(self.clock(),TZ).date()-timedelta(days=2)).isoformat()
                if minimum!=last_minimum:
                    db.execute('DELETE FROM messages WHERE day<?',(minimum,));db.execute('DELETE FROM gaps WHERE day<?',(minimum,))
                    counts={k:v for k,v in counts.items() if k[1]>=minimum};last_minimum=minimum
            prune();db.commit()
            while True:
                job=self.jobs.get()
                try:
                    if job[0] in ('flush','close'):
                        prune()
                        with self.lock:lost=dict(self.lost);self.lost.clear()
                        for (scope,day),count in lost.items():
                            db.execute('INSERT INTO gaps VALUES(?,?,?) ON CONFLICT(scope,day) DO UPDATE SET count=count+excluded.count',(scope,day,count))
                        db.commit()
                        if job[0]=='close':return
                        job[1].set();continue
                    if job[0]=='purge':
                        db.execute('DELETE FROM messages WHERE scope=?',(job[1],));db.execute('DELETE FROM gaps WHERE scope=?',(job[1],));db.commit()
                        counts={k:v for k,v in counts.items() if k[0]!=job[1]};continue
                    _,(scope,day),msg,row=job
                    prune()
                    count=counts.get((scope,day))
                    if db.execute('SELECT 1 FROM messages WHERE scope=? AND day=? AND id=?',(scope,day,msg)).fetchone():continue
                    if count is None:count=db.execute('SELECT count(*) FROM messages WHERE scope=? AND day=?',(scope,day)).fetchone()[0]
                    if count<MAX_DAY_MESSAGES:
                        blob=protected_bytes(json.dumps(row,ensure_ascii=False).encode())
                        inserted=db.execute('INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?)',(scope,day,msg,row['stamp'],blob))
                        counts[(scope,day)]=count+inserted.rowcount
                    else:
                        with self.lock:self.lost[(scope,day)]+=1
                    db.commit()
                except Exception:
                    self.error=True
                    if job[0]=='flush':job[1].set()
                finally:self.jobs.task_done()
        except Exception:self.error=True
        finally:
            if db:db.close()
    def flush(self,timeout=5):
        self._start();event=threading.Event()
        try:self.jobs.put(('flush',event),timeout=timeout)
        except queue.Full:raise ValueError('群消息保存仍在排队，请稍后重新请求报告。') from None
        if not event.wait(timeout):raise ValueError('群消息保存未完成，请稍后重新请求报告。')
        if self.error:raise ValueError('群消息存储未完成，本次不生成可能缺失的报告。请检查本机磁盘。')
    def snapshot(self,app,group,day):
        self.flush();scope=identity(app,group)
        with closing(sqlite3.connect(self.path,timeout=5)) as db:
            rows=db.execute('SELECT data FROM messages WHERE scope=? AND day=? ORDER BY stamp,id',(scope,day)).fetchall()
            gap=db.execute('SELECT count FROM gaps WHERE scope=? AND day=?',(scope,day)).fetchone()
        result=[]
        for (blob,) in rows:
            try:result.append(json.loads(protected_bytes(blob,True)))
            except Exception:raise ValueError('部分群记录无法解密，本次不生成报告。') from None
        return {'day':day,'rows':result,'dropped':gap[0] if gap else 0,'full_message_seen':any(r['full'] for r in result)}
    def purge(self,app,group):
        if not self.path.exists() and not self.thread:return
        self._start()
        try:self.jobs.put(('purge',identity(app,group)),timeout=2)
        except queue.Full:self.error=True
    def close(self):
        thread=self.thread
        if not thread or not thread.is_alive():return
        try:self.jobs.put(('close',),timeout=2)
        except queue.Full:self.error=True;return
        thread.join(3)
