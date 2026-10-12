"""Persist confirmed community check-ins, scoped to account and China date."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import hashlib,json,re,threading,uuid

def community_day():
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()

class CommunitySignHistory:
    def __init__(self,data,clock=community_day):
        self.path=Path(data)/'社区签到成功记录.json';self.clock=clock;self.memory={};self.lock=threading.RLock()
    @staticmethod
    def key(account_id):
        if not isinstance(account_id,str) or not re.fullmatch(r'[0-9]{1,20}',account_id):raise ValueError('签到账号格式无效。')
        return hashlib.sha256(('community:gids:2:'+account_id).encode()).hexdigest()
    def read(self):
        try:
            if self.path.stat().st_size>64000:return {}
            value=json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(value,dict):return {}
            return {k:v for k,v in value.items() if re.fullmatch(r'[0-9a-f]{64}',k) and isinstance(v,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',v)}
        except (OSError,ValueError,TypeError):return {}
    def confirmed(self,account_id,day=None):
        day=day or self.clock();key=self.key(account_id)
        with self.lock:return self.memory.get(key)==day or self.read().get(key)==day
    def remember(self,account_id,day=None):
        day=day or self.clock();key=self.key(account_id)
        with self.lock:
            self.memory[key]=day
            values=self.read();values.update(self.memory)
            # Retain only today's confirmations; previous dates cannot suppress
            # the next day's sign-in and do not accumulate without limit.
            values={k:v for k,v in values.items() if v==day}
            temporary=self.path.with_name(self.path.name+'.'+uuid.uuid4().hex+'.tmp')
            try:
                temporary.write_text(json.dumps(values),encoding='utf-8');temporary.replace(self.path)
            except OSError:pass  # Server confirmation remains valid in memory.
            finally:
                try:temporary.unlink(missing_ok=True)
                except OSError:pass
