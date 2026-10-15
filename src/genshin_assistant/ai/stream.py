"""Bounded chat-completion JSON/SSE assembly; never expose reasoning or partial tool calls."""
import json

class StreamError(ValueError):pass

MAX_JSON_BYTES=1024*1024
MAX_SSE_WIRE_BYTES=32*1024*1024
MAX_TEXT_CHARS=262144

class ChatStream:
    def __init__(self):
        self.mode=None;self.pending=bytearray();self.total=0;self.data=[]
        self.text=[];self.calls={};self.finish_reason=None;self.done=False;self.usage=None
        self.content_started=False
        self.text_chars=0
    def feed(self,chunk):
        if not isinstance(chunk,bytes):raise StreamError('接口返回了无效的数据流。')
        self.total+=len(chunk)
        self.pending.extend(chunk)
        if self.mode is None:
            first=bytes(self.pending).lstrip()
            if not first:return
            if first.startswith((b'data:',b':',b'event:')):self.mode='sse'
            elif first.startswith((b'{',b'[')) or len(first)>=8:self.mode='json'
            else:return
        limit=MAX_SSE_WIRE_BYTES if self.mode=='sse' else MAX_JSON_BYTES
        if self.total>limit:raise StreamError('接口数据流过大。')
        if self.mode=='json':return
        while b'\n' in self.pending:
            line,_,rest=self.pending.partition(b'\n');self.pending=bytearray(rest)
            self._line(bytes(line).rstrip(b'\r'))
        if len(self.pending)+sum(map(len,self.data))>MAX_JSON_BYTES:raise StreamError('接口单条事件过大。')
    def _line(self,line):
        if not line:
            if self.data:self._event(b'\n'.join(self.data));self.data=[]
        elif line.startswith(b'data:'):
            self.data.append(line[5:].lstrip(b' '))
    def _event(self,raw):
        if raw.strip()==b'[DONE]':self.done=True;return
        if self.done:raise StreamError('接口在结束后又发送了数据。')
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise StreamError('接口数据流格式无效。') from None
        if not isinstance(body,dict) or body.get('error'):raise StreamError('流式接口未完成请求。')
        if isinstance(body.get('usage'),dict):self.usage=body['usage']
        choices=body.get('choices',[])
        if not isinstance(choices,list):raise StreamError('接口数据流格式无效。')
        for choice in choices:
            if not isinstance(choice,dict):raise StreamError('接口数据流格式无效。')
            if choice.get('index',0)!=0:continue
            delta=choice.get('delta',{})
            if not isinstance(delta,dict):raise StreamError('接口数据流格式无效。')
            content=delta.get('content')
            tools=delta.get('tool_calls')
            if self.finish_reason is not None and (content or tools):raise StreamError('接口在结束后又发送了正文。')
            if content is not None:
                if not isinstance(content,str):raise StreamError('接口正文格式无效。')
                if content:
                    self.text_chars+=len(content)
                    if self.text_chars>MAX_TEXT_CHARS:raise StreamError('接口正文过大。')
                    self.text.append(content);self.content_started=True
            # reasoning_content is deliberately discarded, including private thinking.
            if tools is not None:
                if not isinstance(tools,list):raise StreamError('接口工具数据流格式无效。')
                for part in tools:
                    if not isinstance(part,dict) or type(part.get('index')) is not int or not 0<=part['index']<4:
                        raise StreamError('接口工具数据流格式无效。')
                    call=self.calls.setdefault(part['index'],{'id':'','type':'function','function':{'name':'','arguments':''}})
                    if part.get('type','function')!='function':raise StreamError('接口工具类型无效。')
                    if part.get('id') is not None:
                        if not isinstance(part['id'],str):raise StreamError('接口工具标识无效。')
                        if call['id'] and call['id']!=part['id']:raise StreamError('接口工具标识发生变化。')
                        call['id']=part['id']
                    function=part.get('function',{})
                    if not isinstance(function,dict):raise StreamError('接口工具数据流格式无效。')
                    for name in ('name','arguments'):
                        value=function.get(name)
                        if value is not None:
                            if not isinstance(value,str):raise StreamError('接口工具数据流格式无效。')
                            call['function'][name]+=value
                    if len(call['id'])>128 or len(call['function']['name'])>128 or len(call['function']['arguments'])>2000:
                        raise StreamError('接口工具数据流过大。')
            reason=choice.get('finish_reason')
            if reason is not None:
                if reason not in ('stop','length','tool_calls','content_filter'):raise StreamError('模型生成被服务端中断。')
                if self.finish_reason is not None and self.finish_reason!=reason:raise StreamError('接口结束标记不一致。')
                self.finish_reason=reason
    def result(self):
        if self.mode=='sse':
            if self.pending:self._line(bytes(self.pending).rstrip(b'\r'));self.pending.clear()
            if self.data:self._event(b'\n'.join(self.data));self.data=[]
            if not self.done and self.finish_reason is None:raise StreamError('接口数据流中断，回答未完成。')
            message={'content':''.join(self.text)}
            if self.calls:message['tool_calls']=[self.calls[i] for i in sorted(self.calls)]
            choice={'message':message,'finish_reason':self.finish_reason or ('tool_calls' if self.calls else 'stop')}
            body={'choices':[choice]}
            if self.usage is not None:body['usage']=self.usage
            return body
        try:return json.loads(self.pending)
        except (ValueError,UnicodeError):raise StreamError('接口没有返回聊天结果。') from None
