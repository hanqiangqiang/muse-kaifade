import time, re, os, sys, random
from draw_now import *

SHOTDIR=os.path.expanduser('~/workspace/douyin-fudai/shots/draw-20261212-2000')
os.makedirs(SHOTDIR,exist_ok=True)

def dump(d,label=''):
    print(ts(),label,flush=True)
    for l in d['lines']: print(' ',l['x'],l['y'],l['text'],flush=True)

def panel_info(d):
    lines=[l for l in d['lines'] if l['y']>350]
    txt=' '.join(l['text'] for l in lines)
    return txt,lines

def find_cd_panel(d):
    # countdown like 08:29后开奖 or 03:40
    for l in d['lines']:
        m=re.search(r'(\d{1,2})[:：](\d{2})',l['text'])
        if m and ('开奖' in l['text'] or l['y']>350):
            return int(m.group(1))*60+int(m.group(2)),l
    return None,None

def exit_room2(room):
    key(4); log(room,'按返回键关福袋页面/退房')
    time.sleep(2); d=ocr()
    if '正在直播' in texts(d):
        print(ts(),'已回列表',flush=True); return d
    tap(675,100); log(room,'点退房X(675,100)')
    time.sleep(2); d=ocr()
    if '正在直播' not in texts(d):
        key(4); log(room,'未回列表，按返回键一次')
        time.sleep(2); d=ocr()
    print(ts(),'after exit',texts(d)[:10],flush=True)
    return d

def join_room(room,ax,ay,wait=50):
    status(room,'进房查福袋','见台账','无未参加已知真实开奖')
    tap(ax,ay); log(room,f'点头像圈({ax},{ay})进房')
    t0=time.time(); hit=None
    for i in range(16):
        d=ocr(); el=time.time()-t0
        cds=[l for l in d['lines'] if re.fullmatch(r'\d{1,2}[:：]\d{2}',l['text'].strip()) and 80<l['y']<350 and l['x']<300]
        dai=[l for l in d['lines'] if '待参与' in l['text'] and l['y']<350]
        print(ts(),room,f't+{el:.0f}s','cd',[c['text'] for c in cds],'dai',[(c['x'],c['y']) for c in dai],'top',texts(d)[:6],flush=True)
        if cds: hit=cds[0]; log(room,f"发现倒计时文字{hit['text']}({hit['x']},{hit['y']}) 进房后{el:.0f}秒"); break
        if dai: hit=dai[0]; log(room,f"发现待参与文字({hit['x']},{hit['y']}) 进房后{el:.0f}秒"); break
        if el>wait:
            log(room,f'等{wait}秒无福袋倒计时/待参与文字，查购物车兜底')
            tap(360,1405); log(room,'点购物车(360,1405)')
            time.sleep(3); d=ocr(); dump(d,'cart')
            return ('nocart',d)
        time.sleep(3)
    if not hit: return ('nohit',None)
    cx,cy=hit['x'],hit['y']-25
    for attempt in range(2):
        tap(cx,cy); log(room,f'点图标中心({cx},{cy}) 第{attempt+1}次')
        time.sleep(2); d=ocr(); txt,lines=panel_info(d)
        if any(k in txt for k in ['开奖','一键发表评论','去发表评论','任务','参与']):
            break
        print(ts(),'面板未打开，重试',texts(d)[:8],flush=True)
    else:
        log(room,'点图标2次福袋页面未打开'); dump(d,'panel-fail'); return ('panelfail',d)
    txt,lines=panel_info(d); dump(d,'panel')
    secs,cdl=find_cd_panel(d)
    drawt=''
    if secs is not None:
        import datetime
        dt=now()+datetime.timedelta(seconds=secs)
        drawt=dt.strftime('%H:%M:%S')
    log(room,f'福袋页面：{txt[:160]}；倒计时约{secs}秒，真实开奖约{drawt}；队列记入')
    is_target=bool(re.search(r'iPhone|iPnone|MacBook|苹果\s*1[678]|iphone',txt,re.I))
    # exclude obvious non-target even if iphone mentioned as comment? panel prize line check manually via print
    if not is_target:
        log(room,'一等奖非iPhone/MacBook，跳过记本段跳过清单')
        return ('skip',d,drawt,txt)
    # join
    btn=find(d,['一键发表评论','去发表评论'])
    if not btn:
        log(room,'面板无发表评论按钮，状态不明'); return ('nobtn',d,drawt,txt)
    b=btn[0]
    delay=random.uniform(2,4); time.sleep(delay)
    tap(b['x'],b['y']); log(room,f"延迟{delay:.1f}秒点{b['text']}({b['x']},{b['y']})")
    time.sleep(3); d=ocr(); txt2,_=panel_info(d); dump(d,'after-join')
    if '任务已完成' not in txt2 and '已成功参与' not in txt2 and '等待开奖' not in txt2:
        # reopen via 已参与 icon
        yi=[l for l in d['lines'] if 200<l['y']<350 and l['x']<220 and ('参与' in l['text'] or re.fullmatch(r'\d{1,2}[:：]\d{2}',l['text'].strip()))]
        if yi:
            tap(yi[0]['x'],yi[0]['y']-25); log(room,f"复核点已参与图标中心({yi[0]['x']},{yi[0]['y']-25})")
        else:
            tap(cx,cy); log(room,f'复核点图标中心({cx},{cy})')
        time.sleep(2); d=ocr(); txt2,_=panel_info(d); dump(d,'verify')
    secs2,_=find_cd_panel(d)
    if secs2 is not None:
        import datetime
        drawt=(now()+datetime.timedelta(seconds=secs2)).strftime('%H:%M:%S')
    if '任务已完成' in txt2 or '等待开奖' in txt2 or '已成功参与' in txt2:
        shot=req('/shot')
        path=f'{SHOTDIR}/{room}-success-{ts().replace(":","")}.png'
        if isinstance(shot,(bytes,bytearray)):
            open(path,'wb').write(shot)
        log(room,f'参加成功：{txt2[:140]}；真实开奖约{drawt}，结果待查；成功截图{path}')
        return ('success',d,drawt,txt2)
    log(room,f'参加未确认：{txt2[:140]}')
    return ('unconfirmed',d,drawt,txt2)

if __name__=='__main__':
    room=sys.argv[1]; ax=int(sys.argv[2]); ay=int(sys.argv[3])
    r=join_room(room,ax,ay)
    print('RESULT',r[0],r[2] if len(r)>2 else '',flush=True)
    if r[0] in ('success','skip','unconfirmed','nobtn','panelfail'):
        exit_room2(room)
    elif r[0]=='nocart':
        key(4); log(room,'关购物车返回')
        time.sleep(2); exit_room2(room)
