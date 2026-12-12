import time, re, random, datetime, os, subprocess
from draw_now import log, status, texts, find, now, ts
import draw_2030 as D
from draw_2030 import ocr, tap, key, swipe, panel, find_cd, cum, list_rooms

LEDGER=os.path.expanduser('~/workspace/douyin-fudai/ledger.md')
def _epoch0(h,m,sec):
    d=datetime.datetime.now().replace(hour=h,minute=m,second=sec,microsecond=0)
    return d.timestamp()
DEADLINE=_epoch0(23,57,0) if time.time()<_epoch0(23,57,0) else time.time()+25*60
SKIP={'分享给','分享页面','投诉举报','暂时没有更多了','陈赫','刘媛媛','琦儿','刘南希','森觅美学','巴国','巴图','广东夫妇','清风','影视飓风','全年抄底','箭牌','琦果康','大福利','嘉之派','麦角硫因'}  # tonight non-target/no-bag, C-level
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
    s=datetime.datetime.fromtimestamp(t0).strftime('%H:%M:%S'); e=datetime.datetime.fromtimestamp(t1).strftime('%H:%M:%S')
    line=f"- 2026-12-12 {s}–{e}/{dur:.0f}秒 | {room} | {action} | {result}\n"
    open(LEDGER,'a').write(line); print(line.strip(),flush=True)

def exit_room(room):
    t0=time.time()
    for _ in range(3):
        tap(675,100); time.sleep(2); d=ocr()
        if '正在直播' in texts(d): alog(room,'退房','点退房X(675,100)回列表',t0); return d
        key(4); time.sleep(2); d=ocr()
        if '正在直播' in texts(d): alog(room,'退房','返回键回列表',t0); return d
    alog(room,'退房','3次未确认回列表',t0); return d

def wait_icon(room,wait=30):
    t0=time.time()
    while time.time()-t0<wait:
        d=ocr(); el=time.time()-t0
        hits=[l for l in d['lines'] if 150<l['y']<350 and l['x']<300 and
              ('待参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}',l['text'].strip()))]
        if hits:
            alog(room,'等图标',f"发现{hits[0]['text']}({hits[0]['x']},{hits[0]['y']})",t0); return hits[0],d
        time.sleep(2)
    alog(room,'等图标',f'等{wait}秒无福袋图标',t0); return None,d

def open_panel(room,hit):
    for dy in (25,38,15,25):
        t0=time.time(); cx,cy=hit['x'],hit['y']-dy
        tap(cx,cy); time.sleep(2); d=ocr(); txt,_=panel(d)
        ok=any(k in txt for k in ('超级福袋','一键发表评论','任务已完成','福袋奖品','发送评论','等待开奖'))
        if not ok:
            hits=[l for l in d['lines'] if 150<l['y']<350 and l['x']<300 and ('待参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}',l['text'].strip()))]
            if hits: hit=hits[0]
        alog(room,'点图标',f'点图标中心({cx},{cy})，页面{"打开" if ok else "未打开"}',t0)
        if ok: return d
    return None

def prize_of(txt):
    m=re.search(r'(iPhone\s*\d*\s*(?:Pro|Max)?|MacBook[^\s]*)',txt,re.I)
    return m.group(1) if m else txt[:40]

def shot(room):
    t0=time.time()
    fn=f"shots/draw-20261212-2330/{room}-{ts().replace(':','')}.png"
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
    btn=find(d,['一键发表评论','去发表评论'])
    if not btn:
        alog(room,'参加','面板无发表评论按钮，状态不明'); return False
    for attempt in range(3):
        t0=time.time(); delay=random.uniform(2,4); time.sleep(delay)
        tap(btn[0]['x'],btn[0]['y'])
        alog(room,'参加',f"第{attempt+1}次延迟{delay:.1f}秒点{btn[0]['text']}({btn[0]['x']},{btn[0]['y']})参加时剩余约{secs}秒",t0)
        time.sleep(3); d=ocr(); txt2,_=panel(d)
        if '任务已完成' not in txt2 and '等待开奖' not in txt2:
            hits=[l for l in d['lines'] if 150<l['y']<350 and l['x']<300 and ('参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}',l['text'].strip()))]
            if hits:
                t0=time.time(); tap(hits[0]['x'],hits[0]['y']-25); time.sleep(2); d=ocr(); txt2,_=panel(d)
                alog(room,'确认',f"再点开图标({hits[0]['x']},{hits[0]['y']-25})复核",t0)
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
        SKIP.add(room); alog(room,'跳过','一等奖非iPhone/MacBook，记本段跳过清单（C级）'); return 'skip'
    if re.search(r'观看直播\s*\d+\s*分钟',txt) and '已达成' not in txt:
        alog(room,'跳过','有观看时长要求'); return 'skip'
    if secs is None:
        alog(room,'跳过','倒计时未读到，不参加'); return 'fail'
    stats['discovered']+=1
    if secs>180:
        queue.append({'room':room,'prize':prize_of(txt),'draw':time.time()+secs})
        queue.sort(key=lambda q:q['draw'])
        alog(room,'巡房发现',f'{prize_of(txt)} 真实开奖约{drawt}（剩余{secs}秒>180）记队列离开，约150秒时返房进房')
        return 'queued'
    if join_panel(room,d,secs): return 'joined'
    return 'fail'

def check_room(room,ax,ay):
    status(room,'进房查福袋','见记录',queue_str())
    t0=time.time(); tap(ax,ay); time.sleep(3)
    alog(room,'进房',f'点头像圈({ax},{ay})',t0)
    hit,d=wait_icon(room,30 if any(a in room for a in ('陈伯','旭旭','陈泽','四火','孙坚','富牛牛','董先生','小小101','贾乃亮','陈三废','巴图','彩虹','郭小胖','朱瓜瓜','罗拉')) and visited.get(room,0)<=1 else 18)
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
    while q['draw']-time.time()>178: time.sleep(3)
    if q['draw']-time.time()<35:
        alog(room,'返房',f"剩余{int(q['draw']-time.time())}秒太紧，仍尝试进房")
    check_room(room,coords[0],coords[1])

if __name__=='__main__':
    t_start=time.time()
    alog('通道','自优化调整','23:30轮开始：华为在线、识图health ok、队列无已知真实开奖。沿用页面已打开剩余<=180秒直接参加守房；23:00轮等图标26次总608秒为最大浪费，本轮反复无袋房（全年抄底/箭牌/琦果康/大福利/嘉之派/麦角硫因）降权跳过，优先陈伯/旭旭宝宝/陈泽等目标房，未知房等图标18秒、目标房首查30秒')
    try:
        d0=ocr()
        if '正在直播' not in texts(d0):
            hit=None
            for l in d0['lines']:
                if 150<l['y']<350 and l['x']<300 and ('待参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}',l['text'].strip())):
                    hit=l; break
            if hit:
                d=open_panel('当前房间',hit)
                if d is not None:
                    r=handle_panel('当前房间',d)
                    if r!='joined':
                        key(4); time.sleep(1)
                    exit_room('当前房间')
                else:
                    exit_room('当前房间')
            else:
                exit_room('当前房间')
    except Exception as e:
        alog('当前房间','执行异常',str(e))
    swipes=0
    while time.time()<DEADLINE:
        # queue priority: nearest draw within 150s -> return
        queue[:] = [q for q in queue if q['draw']>time.time()+20]
        if queue and queue[0]['draw']-time.time()<215:
            q=queue.pop(0)
            try: return_to(q)
            except Exception as e: alog(q['room'],'执行异常',str(e))
            continue
        try: rooms,d=list_rooms()
        except Exception as e:
            alog('巡房','执行异常',str(e)); time.sleep(5); continue
        if '正在直播' not in texts(d):
            alog('当前房间','退房','未在列表页，按返回键换路')
            try: key(4); time.sleep(2)
            except Exception: pass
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
            if visited.get(name,0)>=1 and time.time()-visited_at.get(name,0)<300: continue
            if ay>1450: continue
            cand=(name,ax,ay); break
        if not cand:
            if swipes<3:
                alog('列表页','巡房','本屏无新房间，上滑查更多'); swipe(360,1200,360,500); time.sleep(3); swipes+=1; continue
            # if queue has future entries, wait for nearest instead of rescanning endlessly
            if queue:
                wait_s=max(0,min(60,queue[0]['draw']-time.time()-215))
                alog('列表页','巡房',f'无新房间，队列下一轮{queue_str()}，等{wait_s:.0f}秒')
                time.sleep(wait_s+1); swipes=0; continue
            alog('列表页','巡房','上滑两屏无新房间，下滑回顶部重扫'); swipe(360,500,360,1300); time.sleep(3)
            swipes=0; continue
        name,ax,ay=cand; visited[name]=visited.get(name,0)+1; visited_at[name]=time.time()
        try:
            r=check_room(name,ax,ay); print(ts(),name,'RESULT',r,flush=True)
        except Exception as e:
            alog(name,'执行异常',str(e))
            try: key(4); time.sleep(2)
            except Exception: pass
    # summary
    acts='；'.join(f"{k} {v[0]}次 总{v[1]:.0f}秒 均{v[1]/v[0]:.0f}秒 最长{v[2]:.0f}秒" for k,v in sorted(stats['actions'].items(),key=lambda x:-x[1][1]))
    alog('汇总','23:30轮汇总',f"本轮参加成功{stats['joined']}轮，发现真实倒计时{stats['discovered']}轮，参加时剩余{stats['join_remaining']}秒，守房时长{stats['stay_secs']}秒，错过{stats['missed']}，累计{cum()}轮；动作耗时分布：{acts}",t_start)
    status('列表页','23:30轮结束','见记录',queue_str())
    print('DONE cum',cum(),stats,flush=True)
