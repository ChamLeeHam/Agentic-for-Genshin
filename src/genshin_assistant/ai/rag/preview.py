"""Throttled desktop draft text; never emit reasoning or machine evidence indexes."""
import time
from genshin_assistant.ai.rag.evidence import OPEN


class AnswerPreview:
    def __init__(self,emit,secrets=()):
        self.emit=emit;self.secrets=tuple(s for s in secrets if s)
        self.tail=max([len(OPEN),*[len(s) for s in self.secrets]])
        self.started=time.perf_counter();self.sent_at=0.;self.last='';self.first_ms=None

    def publish(self,content):
        now=time.perf_counter()
        if now-self.sent_at<.15:return
        text=content.split(OPEN,1)[0]
        for secret in self.secrets:text=text.replace(secret,'[密钥已隐藏]')
        # Holding the tail also prevents a split marker/partial secret from
        # appearing before the following stream chunk makes it identifiable.
        if OPEN not in content:text=text[:-self.tail] if len(text)>self.tail else ''
        if not text or text==self.last:return
        self.emit({'type':'answer_preview','text':text})
        if self.first_ms is None:self.first_ms=round((now-self.started)*1000,2)
        self.last=text;self.sent_at=now
