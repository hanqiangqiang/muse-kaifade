import json, time, urllib.request, datetime, os, re, sys
BASE='http://127.0.0.1:15565'
TOKEN=open(os.path.expanduser('~/workspace/douyin-fudai/windows-bridge/.token')).read().strip()
LEDGER=os.path.expanduser('~/workspace/douyin-fudai/ledger.md')
STATUS=os.path.expanduser('~/workspace/douyin-fudai/status-now.md')
def now(): return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
def ts(): return now().strftime('%H:%M:%S')
def log(room,msg):
    line=f"- 2026-12-12 {ts()} / {room} / {msg}\n"
    open(LEDGER,'a').write(line); print(line.strip(),flush=True)
def status(room,doing,last,queue):
    open(STATUS,'w').write(f"# 实时状态\n- 时间：2026-12-12 {ts()}\n- 位置：{room}\n- 在干什么：{doing}\n- 上一个结果：{last}\n- 队列下一轮：{queue}\n- 连接：Windows 识图 health ok，华为经 Windows 中转\n")
def req(path,data=None):
    r=urllib.request.Request(BASE+path,data=json.dumps(data).encode() if data else None,headers={'X-Token':TOKEN,'Content-Type':'application/json'})
    with urllib.request.urlopen(r,timeout=90) as f:
        b=f.read()
        return json.loads(b) if b[:1]==b'{' else b
def ocr(): return req('/ocr')
def tap(x,y): return req('/tap',{'x':x,'y':y})
def key(c): return req('/key',{'code':c})
def texts(d): return [l['text'] for l in d['lines']]
def find(d,keys):
    return [l for l in d['lines'] if any(k in l['text'] for k in keys)]

def check_room(room,ax,ay,wait=45):
    status(room,'进房查福袋','见台账','无其他已知真实开奖')
    tap(ax,ay); log(room,f'点头像圈({ax},{ay})进房')
    t0=time.time(); hit=None
    for i in range(12):
        d=ocr(); el=time.time()-t0
        hits=find(d,['待参与','福袋免费','超级福袋'])
        cds=[l for l in d['lines'] if re.fullmatch(r'\d{1,2}[:：]\d{2}',l['text'].strip()) and l['y']>80 and l['x']<300]
        print(ts(),room,f't+{el:.0f}s','hits',hits,'cd',cds,'top',texts(d)[:8],flush=True)
        if cds:
            hit=cds[0]; log(room,f"发现倒计时文字{hit['text']}({hit['x']},{hit['y']}) 进房后{el:.0f}秒"); break
        if hits and any('待参与' in h['text'] for h in hits):
            hit=hits[0]; log(room,f"发现待参与文字({hit['x']},{hit['y']}) 进房后{el:.0f}秒"); break
        if el>wait:
            log(room,f'等{wait}秒无福袋倒计时/待参与文字'); return None
        time.sleep(3)
    if not hit: return None
    cx,cy=hit['x'],hit['y']-25
    tap(cx,cy); log(room,f'点图标中心({cx},{cy})')
    time.sleep(2); d=ocr()
    print(ts(),room,'panel'); [print(l['x'],l['y'],l['text']) for l in d['lines'] if l['y']>350]
    return d

def exit_room(room):
    tap(675,100); log(room,'点退房X(675,100)')
    time.sleep(2); d=ocr(); print(ts(),'after exit',texts(d)[:8],flush=True)
    if '正在直播' not in texts(d):
        key(4); log(room,'未回列表，按返回键一次')
        time.sleep(2); d=ocr(); print(ts(),'after back',texts(d)[:8],flush=True)
    return d
