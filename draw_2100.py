import time, re, random, datetime, sys
from draw_now import log, status, texts, find, now, ts
import draw_2030 as D
from draw_2030 import ocr, tap, key, swipe, panel, find_cd, cum, stay, join_and_stay, list_rooms, exit_room

D.SKIP = {'陈赫','刘媛媛','琦儿','刘南希','森觅美学','巴国'}

def join_current(room):
    d = ocr(); txt,_ = panel(d); secs = find_cd(d)
    drawt = (now()+datetime.timedelta(seconds=secs)).strftime('%H:%M:%S') if secs else ''
    log(room, f'21:00轮接手：福袋页面仍打开，{txt[:150]}；倒计时约{secs}秒，真实开奖约{drawt}')
    status(room,'参加福袋','上一轮点按失败未参加',f'开奖约{drawt}')
    if '任务已完成' in txt or '等待开奖' in txt:
        log(room, f'已参加状态确认，守房到开奖约{drawt}')
        return stay(room, secs)
    btn = find(d, ['一键发表评论','去发表评论'])
    if not btn:
        log(room,'面板无发表评论按钮，状态不明'); return 'nobtn'
    delay = random.uniform(2,4); time.sleep(delay)
    tap(btn[0]['x'], btn[0]['y']); log(room, f"延迟{delay:.1f}秒点{btn[0]['text']}({btn[0]['x']},{btn[0]['y']})")
    time.sleep(3); d = ocr(); txt2,_ = panel(d)
    if '任务已完成' not in txt2 and '等待开奖' not in txt2:
        hits=[l for l in d['lines'] if 150<l['y']<350 and l['x']<300 and ('参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}', l['text'].strip()))]
        if hits:
            tap(hits[0]['x'], hits[0]['y']-25); log(room, f"再点开确认({hits[0]['x']},{hits[0]['y']-25})")
            time.sleep(2); d=ocr(); txt2,_=panel(d)
    secs2 = find_cd(d)
    if secs2: secs=secs2; drawt=(now()+datetime.timedelta(seconds=secs)).strftime('%H:%M:%S')
    if '任务已完成' in txt2 or '等待开奖' in txt2:
        c=cum()
        log(room, f'参加成功第{c+1}轮（累计{c}→{c+1}）：{txt2[:130]}；真实开奖约{drawt}，守房到开奖，结果待查；成功截图此前/shot两次冲断识图隧道，本轮只记识图文字留证')
        return stay(room, secs)
    log(room, f'参加未确认：{txt2[:130]}')
    return 'unconfirmed'

if __name__=='__main__':
    deadline = time.time() + 29*60
    try:
        r = join_current('四火姐姐')
        print(ts(),'四火姐姐 RESULT',r,flush=True)
    except Exception as e:
        log('四火姐姐', f'执行异常：{e}')
        try: key(4); time.sleep(2)
        except Exception: pass
    visited={}
    swipes=0
    while time.time() < deadline:
        try:
            rooms,d = list_rooms()
        except Exception as e:
            log('巡房', f'执行异常：{e}'); time.sleep(5); continue
        if '正在直播' not in texts(d):
            log('当前房间','未在列表页，按返回键换路')
            try: key(4); time.sleep(2)
            except Exception: pass
            continue
        cand=None
        for name,ax,ay in rooms:
            if any(s in name for s in D.SKIP): continue
            if visited.get(name,0)>=1: continue
            if ay>1450: continue
            cand=(name,ax,ay); break
        if not cand:
            if swipes<2:
                log('列表页','本屏无新房间，上滑查更多'); swipe(360,1200,360,500); time.sleep(3); swipes+=1; continue
            log('列表页','上滑两屏无新房间，下滑回顶部重扫'); swipe(360,500,360,1300); time.sleep(3)
            visited.clear(); swipes=0; continue
        name,ax,ay=cand; visited[name]=visited.get(name,0)+1
        try:
            r=join_and_stay(name,ax,ay); print(ts(),name,'RESULT',r,flush=True)
        except Exception as e:
            log(name, f'执行异常：{e}，按返回键换路')
            try: key(4); time.sleep(2)
            except Exception: pass
    log('巡房','21:00轮时间预算到，结束本轮巡房（驻守中的轮次已守到开奖）')
    status('列表页','21:00轮结束','见记录','下一轮接续')
    print('DONE cum',cum(),flush=True)
