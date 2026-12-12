import time, re, random, datetime, os, subprocess
from draw_now import log, status, texts, find, now, ts
import draw_2030 as D
from draw_2030 import ocr, tap, key, swipe, panel, find_cd, cum, list_rooms

LEDGER=os.path.expanduser('~/workspace/douyin-fudai/ledger.md')
def _epoch0(h,m,sec):
    d=datetime.datetime.now().replace(hour=h,minute=m,second=sec,microsecond=0)
    return d.timestamp()
_now=datetime.datetime.now()
DEADLINE=(_now.replace(hour=1,minute=27,second=0,microsecond=0)+datetime.timedelta(days=1)).timestamp() if _now.hour>=20 else _now.replace(hour=1,minute=27,second=0,microsecond=0).timestamp()
SKIP={'你关注的人暂未开播','去关注页看看','分享给','分享页面','投诉举报','暂时没有更多了','陈赫','刘媛媛','琦儿','刘南希','森觅美学','巴国','巴图','广东夫妇','清风','影视飓风','全年抄底','箭牌','琦果康','大福利','嘉之派','麦角硫因','陈三废'}  # tonight non-target/no-bag, C-level; 陈三废23:33红米14C本段跳过
REDPACKET={'陈伯','陈泽','旭旭宝宝'}
import json, urllib.request
from draw_now import TOKEN, BASE
def _req(path,data=None):
    r=urllib.request.Request(BASE+path,data=json.dumps(data).encode() if data else None,headers={'X-Token':TOKEN,'Content-Type':'application/json'})
    with urllib.request.urlopen(r,timeout=40) as f:
        b=f.read(); return json.loads(b) if b[:1]==b'{' else b
def ocr(): return _req('/ocr')
def tap(x,y): return _req('/tap',{'x':int(x),'y':int(y)})
def key(c): return _req('/key',{'code':c})
def swipe(x1,y1,x2,y2): return _req('/swipe',{'x1':x1,'y1':y1,'x2':x2,'y2':y2,'ms':400})
def recover_app():
    adb=os.path.expanduser('~/workspace/android-emulator/sdk/platform-tools/adb')
    subprocess.run([adb,'-s','127.0.0.1:15559','shell','am','force-stop','com.ss.android.ugc.aweme'],timeout=15)
    time.sleep(2)
    subprocess.run([adb,'-s','127.0.0.1:15559','shell','monkey','-p','com.ss.android.ugc.aweme','-c','android.intent.category.LAUNCHER','1'],timeout=20,capture_output=True)
    time.sleep(8)
def status(room,doing,last,queue):
    open(os.path.expanduser('~/workspace/douyin-fudai/status-now.md'),'w').write(f"# 实时状态\n- 时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n- 位置：{room}\n- 在干什么：{doing}\n- 上一个结果：{last}\n- 队列下一轮：{queue}\n- 连接：Windows 识图 health ok，华为经 Windows 中转\n")
def _epoch(h,m,sec):
    d=datetime.datetime.now().replace(hour=h,minute=m,second=sec,microsecond=0)
    return d.timestamp()
queue=[]
stats={'discovered':0,'joined':0,'join_remaining':[],'stay_secs':[],'missed':[],'actions':{}}
visited={}
visited_at={}

def alog(room,action,result,t0=None):
    t1=time.time()
    if t0 is None: t0=t1
    dur=t1-t0
    a=stats['actions'].setdefault(action,[0,0.0,0.0]); a[0]+=1; a[1]+=dur; a[2]=max(a[2],dur)
    s=datetime.datetime.fromtimestamp(t0).strftime('%Y-%m-%d %H:%M:%S'); e=datetime.datetime.fromtimestamp(t1).strftime('%H:%M:%S')
    line=f"- {s}–{e}/{dur:.0f}秒 | {room} | {action} | {result}\n"
    open(LEDGER,'a').write(line); print(line.strip(),flush=True)

def navigate_to_list():
    """我->关注->直播 回到正在直播列表；禁止返回键死循环"""
    for attempt in range(5):
        d=ocr(); tx=texts(d)
        if any('分享给' in t or '分享此刻' in t for t in tx):
            key(4); time.sleep(2); continue
        if any(t=='正在直播' for t in tx) and not any('你关注的人暂未开播' in t for t in tx) and any(l['text']=='正在直播' and l['y']<150 for l in d['lines']): return d
        if any('打开看看' in t or '复制的口令' in t for t in tx):
            key(4); time.sleep(2); continue
        # 关注页：有直播(N)页签
        hit=[l for l in d['lines'] if l['text'].startswith('直播') and 300<l['y']<460 and l['x']<420]
        if hit:
            tap(hit[0]['x'],hit[0]['y']); time.sleep(3); continue
        # 我的主页：关注计数
        hit=[l for l in d['lines'] if l['text']=='关注' and 450<l['y']<650]
        if hit:
            tap(hit[0]['x'],hit[0]['y']); time.sleep(3); continue
        # 底部导航 我
        hit=[l for l in d['lines'] if l['text']=='我' and l['y']>1350 and l['x']>550]
        if hit:
            tap(hit[0]['x'],hit[0]['y']); time.sleep(3); continue
        if any('你关注的人暂未开播' in t for t in tx):
            return d
        # 在直播间内：点右上X
        tap(675,100); time.sleep(2)
    d=ocr()
    return d if any(l['text']=='正在直播' and l['y']<150 for l in d['lines']) and not any('你关注的人暂未开播' in t for t in texts(d)) else None

def list_rooms():
    d=ocr()
    if any('你关注的人暂未开播' in t for t in texts(d)):
        return [],d
    if '正在直播' not in texts(d) or any('分享给' in t for t in texts(d)):
        d=navigate_to_list()
        if d is None: return [],ocr()
        if any('你关注的人暂未开播' in t for t in texts(d)): return [],d
    rooms=[]
    for l in d['lines']:
        if l['y']>=500 and l['text'] not in ('红包','卖货') and 2<=len(l['text'])<=12 and not re.search(r'卖货|直播间|万人|热销|消费券|大促|欢迎|商品|推荐|直播中|正在直播|10万|收官|决赛|来也|大舞台|正在',l['text']):
            ax=65 if l['x']<360 else 405
            rooms.append((l['text'],ax,l['y']))
    print(ts(),'list',rooms,flush=True)
    return rooms,d

def exit_room(room):
    t0=time.time()
    tap(675,100); time.sleep(2); d=ocr()
    if '正在直播' in texts(d): alog(room,'退房','点退房X(675,100)回列表',t0); return d
    # 误入主页/视频流：走我->关注->直播，不循环返回键
    d=navigate_to_list()
    if d is not None: alog(room,'退房','退房后不在列表，经我→关注→直播回列表',t0); return d
    alog(room,'退房','回列表失败，判定卡死，强制停止抖音重开',t0)
    recover_app(); d=navigate_to_list()
    if d is not None: alog(room,'退房','强停重开后经我→关注→直播回列表',t0); return d
    alog(room,'退房','强停重开后仍未能回列表',t0); return ocr()

def wait_icon(room,wait=30):
    t0=time.time()
    while time.time()-t0<wait:
        d=ocr(); el=time.time()-t0
        hits=[l for l in d['lines'] if 150<l['y']<350 and l['x']<300 and
              ('待参与' in l['text'] or '红包' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}',l['text'].strip()))]
        if hits:
            hits=sorted(hits,key=lambda h:0 if h['x']>100 else 1)
            alog(room,'等图标',f"发现{[(h['text'],h['x'],h['y']) for h in hits]}，优先点右图标",t0); return hits,d
        time.sleep(2)
    alog(room,'等图标',f'等{wait}秒无福袋图标',t0); return None,d

def open_panel(room,hit):
    hits=hit if isinstance(hit,list) else [hit]
    # dedupe by x bucket, right icon first
    seen=[]; uniq=[]
    for h in sorted(hits,key=lambda h:0 if h['x']>100 else 1):
        if any(abs(h['x']-u['x'])<40 for u in uniq): continue
        uniq.append(h)
    for h in uniq:
        for dy in ((38,25) if h['x']>100 else (38,)):
            t0=time.time(); cx,cy=h['x'],h['y']-dy
            tap(cx,cy); time.sleep(2); d=ocr(); txt,_=panel(d)
            ok=any(k in txt for k in ('超级福袋','一键发表评论','任务已完成','福袋奖品','发送评论','等待开奖','会员红包','抽奖任务','参与抽奖'))
            alog(room,'点图标',f'点图标中心({cx},{cy})，页面{"打开" if ok else "未打开"}',t0)
            if ok: return d
    return None

def find_cd(d):
    txt,_=panel(d)
    # countdown mm:ss usually before the word 倒计时, possibly with prize text between
    cands=[(m.start(),int(m.group(1))*60+int(m.group(2))) for m in re.finditer(r'(\d{1,2})\s*[:：]\s*(\d{2})',txt)]
    cands=[c for c in cands if 0<c[1]<=900]
    if not cands: return None
    idx=txt.find('倒计时')
    if idx>=0:
        before=[c for c in cands if c[0]<idx]
        if before: return before[-1][1]
    return cands[0][1]
def prize_of(txt):
    m=re.search(r'(iPhone\s*\d*\s*(?:Pro|Max)?|MacBook[^\s]*)',txt,re.I)
    return m.group(1) if m else txt[:40]

def shot(room):
    t0=time.time()
    fn=f"shots/draw-20261213-0100/{room}-{ts().replace(':','')}.png"
    os.makedirs(os.path.dirname(os.path.expanduser('~/workspace/douyin-fudai/'+fn)),exist_ok=True)
    adb=os.path.expanduser('~/workspace/android-emulator/sdk/platform-tools/adb')
    try:
        with open(os.path.expanduser('~/workspace/douyin-fudai/'+fn),'wb') as f:
            subprocess.run([adb,'-s','127.0.0.1:15559','shell','screencap','-p'],stdout=f,timeout=25)
        sz=os.path.getsize(os.path.expanduser('~/workspace/douyin-fudai/'+fn))
        head=open(os.path.expanduser('~/workspace/douyin-fudai/'+fn),'rb').read(4)
        ok=head==b'\x89PNG' and sz>50000
        alog(room,'参加成功截图',f'{fn} {sz}字节 {"有效PNG" if ok else "无效"}',t0)
        return fn if ok else None
    except Exception as e:
        alog(room,'参加成功截图',f'失败 {e}',t0); return None

def stay(room,secs,draw_epoch):
    t0=time.time(); status(room,'守房等开奖','参加成功',f"{datetime.datetime.fromtimestamp(draw_epoch).strftime('%H:%M:%S')}开奖")
    shot(room)
    end=draw_epoch+8
    while time.time()<end: time.sleep(min(20,max(1,end-time.time())))
    d=ocr(); txt=' '.join(texts(d))
    if '未中奖' in txt:
        res='未中奖（弹窗读到）'
        btn=find(d,['我知道了'])
        if btn: tap(btn[0]['x'],btn[0]['y']); time.sleep(2)
    elif '中奖' in txt: res=f'弹窗含中奖字样需核实：{txt[:160]}'
    else: res='开奖弹窗未读到结果，记待查'
    stats['stay_secs'].append(int(time.time()-t0))
    alog(room,'守房/开奖',res,t0)
    return res

def join_panel(room,d,secs):
    """panel open, target, secs remaining. join + stay. return True if joined"""
    txt,_=panel(d)
    for attempt in range(4):
        btn=find(d,['一键发表评论','去发表评论','一键参与','参与抽奖','立即参与']) if attempt<2 else find(d,['加入粉丝团','点亮粉丝灯牌','去发表评论','一键发表评论'])
        if not btn:
            alog(room,'参加','面板无参加按钮，状态不明'); return False
        t0=time.time(); delay=random.uniform(2,4); time.sleep(delay)
        tap(btn[0]['x'],btn[0]['y'])
        alog(room,'参加',f"第{attempt+1}次延迟{delay:.1f}秒点{btn[0]['text']}({btn[0]['x']},{btn[0]['y']})参加时剩余约{secs}秒",t0)
        time.sleep(3); d=ocr(); txt2,_=panel(d)
        if '任务已完成' not in txt2 and '等待开奖' not in txt2:
            hits=[l for l in d['lines'] if 150<l['y']<350 and l['x']<300 and ('参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}',l['text'].strip()))]
            hits=sorted(hits,key=lambda h:0 if h['x']>100 else 1)
            if hits:
                t0=time.time(); tap(hits[0]['x'],hits[0]['y']-38); time.sleep(2); d=ocr(); txt2,_=panel(d)
                alog(room,'确认',f"再点开图标({hits[0]['x']},{hits[0]['y']-38})复核",t0)
        secs2=find_cd(d)
        if secs2: secs=secs2
        if '钻石' in txt2 and '任务已完成' not in txt2:
            alog(room,'参加',f'面板出现钻石字样需核实金额：{txt2[:150]}')
        if '任务已完成' in txt2 or '等待开奖' in txt2:
            c=cum(); draw_epoch=time.time()+secs
            drawt=datetime.datetime.fromtimestamp(draw_epoch).strftime('%H:%M:%S')
            stats['joined']+=1; stats['join_remaining'].append(secs)
            alog(room,'确认',f'参加成功第{c+1}轮（累计{c}→{c+1}）{prize_of(txt2)}，参加时剩余约{secs}秒，真实开奖约{drawt}，守房到开奖，结果待查')
            # colliding queue entries missed
            for q in list(queue):
                if q['draw']<draw_epoch+30:
                    stats['missed'].append(q['room']); alog(q['room'],'错过','守房撞时间，记错过'); queue.remove(q)
            stay(room,secs,draw_epoch)
            return True
        alog(room,'确认',f'第{attempt+1}次参加未确认：{txt2[:100]}')
        if secs and secs<20: break
    stats['missed'].append(room)
    return False

def handle_panel(room,d):
    """returns 'joined'|'queued'|'skip'|'fail'"""
    t0=time.time(); txt,_=panel(d); secs=find_cd(d)
    drawt=(now()+datetime.timedelta(seconds=secs)).strftime('%H:%M:%S') if secs else '未读到'
    alog(room,'读奖品倒计时',f'{txt[:150]}；倒计时约{secs}秒，真实开奖约{drawt}',t0)
    if '任务已完成' in txt or '等待开奖' in txt:
        if secs: stay(room,secs,time.time()+secs); return 'joined'
        return 'fail'
    if not re.search(r'iPhone|MacBook|苹果\s*1[678]',txt,re.I):
        if any(r in room for r in REDPACKET) and ('红包' in txt or '粉丝团' in txt):
            alog(room,'读奖品倒计时',f'红包房面板未读到iPhone字样，按用户规则会员红包含iPhone尝试参加：{txt[:200]}')
        else:
            SKIP.add(room); alog(room,'跳过','一等奖非iPhone/MacBook，记本段跳过清单（C级）'); return 'skip'
    if re.search(r'观看直播\s*\d+\s*分钟',txt) and '已达成' not in txt:
        alog(room,'跳过','有观看时长要求'); return 'skip'
    if secs is None:
        alog(room,'跳过','倒计时未读到，不参加'); return 'fail'
    stats['discovered']+=1
    if secs>150:
        queue.append({'room':room,'prize':prize_of(txt),'draw':time.time()+secs})
        queue.sort(key=lambda q:q['draw'])
        alog(room,'巡房发现',f'{prize_of(txt)} 真实开奖约{drawt}（剩余{secs}秒>150）记队列离开，约165秒时返房进房等图标')
        return 'queued'
    if join_panel(room,d,secs): return 'joined'
    return 'fail'

def check_room(room,ax,ay):
    status(room,'进房查福袋','见记录',queue_str())
    t0=time.time(); tap(ax,ay); time.sleep(3)
    alog(room,'进房',f'点头像圈({ax},{ay})',t0)
    hit,d=wait_icon(room,45 if any(a in room for a in ('陈伯','旭旭','陈泽')) else (30 if any(a in room for a in ('四火','孙坚','富牛牛','董先生','小小101','贾乃亮','巴图','彩虹','郭小胖','朱瓜瓜','罗拉')) and visited.get(room,0)<=1 else 18))
    if not hit: exit_room(room); return 'nobag'
    d=open_panel(room,hit)
    if d is None: exit_room(room); return 'panelfail'
    r=handle_panel(room,d)
    if r=='joined':
        # same room new round?
        hit,d=wait_icon(room,25)
        if hit:
            d=open_panel(room,hit)
            if d is not None:
                r2=handle_panel(room,d)
                if r2=='joined': pass
        exit_room(room); return 'joined'
    key(4); time.sleep(1); exit_room(room); return r

def queue_str():
    if not queue: return '队列无已知真实开奖'
    q=queue[0]; return f"{q['room']} {datetime.datetime.fromtimestamp(q['draw']).strftime('%H:%M:%S')}开奖"

def find_in_list(room):
    """scroll list to find room avatar coords; return (ax,ay) or None"""
    for i in range(4):
        rooms,d=list_rooms()
        for name,ax,ay in rooms:
            if room in name or name in room: return ax,ay
        swipe(360,1200,360,500); time.sleep(3)
    swipe(360,500,360,1300); time.sleep(2); swipe(360,500,360,1300); time.sleep(2)
    rooms,d=list_rooms()
    for name,ax,ay in rooms:
        if room in name or name in room: return ax,ay
    return None

def return_to(q):
    room=q['room']; status(room,'返房参加','队列到时',queue_str())
    coords=find_in_list(room)
    if not coords:
        alog(room,'返房','列表未找到房间，记错过'); stats['missed'].append(room); return
    # wait until ~110s remaining before entering (icon ~30s)
    while q['draw']-time.time()>165: time.sleep(3)
    if q['draw']-time.time()<35:
        alog(room,'返房',f"剩余{int(q['draw']-time.time())}秒太紧，仍尝试进房")
    check_room(room,coords[0],coords[1])

if __name__=='__main__':
    t_start=time.time()
    alog('通道','通道断恢复','01:00轮续跑：01:00:17华为漫游到次卧AP、局域网地址192.168.31.219→192.168.1.16，Windows识图500刷屏约4分钟已停脚本；经旧通道确认手机存活，Windows adb connect新地址成功，start-bridge.ps1写入ADB_SERIAL=192.168.1.16:5555并重启FudaiBridge，health ok。注意：手机再漫游换地址还会断，根治需路由器固定地址或识图服务自动找手机')
    try:
        d0=navigate_to_list()
        if d0 is None: alog('列表页','巡房','开轮未能回正在直播列表')
    except Exception as e:
        alog('列表页','执行异常',str(e))
    swipes=0
    while time.time()<DEADLINE:
        # queue priority: nearest draw within 150s -> return
        queue[:] = [q for q in queue if q['draw']>time.time()+20]
        if queue and queue[0]['draw']-time.time()<185:
            q=queue.pop(0)
            try: return_to(q)
            except Exception as e: alog(q['room'],'执行异常',str(e))
            continue
        try: rooms,d=list_rooms()
        except Exception as e:
            alog('巡房','执行异常',str(e)); time.sleep(30); continue
        if any('你关注的人暂未开播' in t for t in texts(d)):
            alog('列表页','巡房','正在直播列表为空（关注的人暂未开播），等75秒再刷新复查，不空转')
            status('列表页','列表为空等刷新','无在播房间',queue_str())
            time.sleep(75); tap(40,95); time.sleep(3)
            try: navigate_to_list()
            except Exception as e: alog('列表页','执行异常',str(e))
            continue
        if '正在直播' not in texts(d):
            alog('列表页','巡房','未在列表页，走我→关注→直播回列表')
            if navigate_to_list() is None:
                alog('列表页','巡房','回列表失败，等10秒再试'); time.sleep(10)
            continue
        A=['陈伯','旭旭宝宝','陈泽','四火姐姐','孙坚','富牛牛','董先生','小小101','贾乃亮','巴图','彩虹夫妇','刘媛媛','郭小胖','陈三废','朱瓜瓜','琦儿','王一楠','广东夫妇','骆王宇','罗拉','秦磊','张白鸽','ally','陈泽','陈伯','旭旭宝宝']
        rooms=[r for r in rooms if not r[0].isdigit() and len(r[0])>=2]
        ded=[]
        for r in rooms:
            if ded and r[2]-ded[-1][2]<80 and r[1]==ded[-1][1]: continue
            ded.append(r)
        rooms=sorted(ded,key=lambda r: next((i for i,a in enumerate(A) if a in r[0]),99))
        cand=None
        for name,ax,ay in rooms:
            if any(s in name for s in SKIP) or '正在' in name: continue
            if visited.get(name,0)>=1 and time.time()-visited_at.get(name,0)<(180 if any(a in name for a in A) else 600): continue
            if ay>1380: continue
            if not any(a in name for a in A): continue
            cand=(name,ax,ay); break
        if not cand:
            if swipes<3:
                alog('列表页','巡房','本屏无新房间，上滑查更多'); swipe(360,1200,360,500); time.sleep(3); swipes+=1; continue
            # if queue has future entries, wait for nearest instead of rescanning endlessly
            if queue:
                wait_s=max(0,min(60,queue[0]['draw']-time.time()-185))
                alog('列表页','巡房',f'无新房间，队列下一轮{queue_str()}，等{wait_s:.0f}秒')
                time.sleep(wait_s+1); swipes=0; continue
            alog('列表页','巡房','无新房间，下滑回顶部等45秒再复查A级房（不空转刷无袋房）'); swipe(360,500,360,1300); time.sleep(3); swipe(360,500,360,1300); time.sleep(42)
            swipes=0; continue
        name,ax,ay=cand; visited[name]=visited.get(name,0)+1; visited_at[name]=time.time()
        try:
            r=check_room(name,ax,ay); print(ts(),name,'RESULT',r,flush=True)
        except Exception as e:
            alog(name,'执行异常',str(e))
            try: navigate_to_list()
            except Exception: pass
    # summary
    acts='；'.join(f"{k} {v[0]}次 总{v[1]:.0f}秒 均{v[1]/v[0]:.0f}秒 最长{v[2]:.0f}秒" for k,v in sorted(stats['actions'].items(),key=lambda x:-x[1][1]))
    alog('汇总','01:00轮汇总',f"本轮参加成功{stats['joined']}轮，发现真实倒计时{stats['discovered']}轮，参加时剩余{stats['join_remaining']}秒，守房时长{stats['stay_secs']}秒，错过{stats['missed']}，累计{cum()}轮；动作耗时分布：{acts}",t_start)
    status('列表页','01:00轮结束','见记录',queue_str())
    print('DONE cum',cum(),stats,flush=True)
