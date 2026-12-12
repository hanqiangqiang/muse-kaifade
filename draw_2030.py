import time, re, os, sys, random, datetime, json, urllib.request
from draw_now import log, status, texts, find, now, ts, TOKEN, BASE

def req2(path, data=None, timeout=35):
    for a in range(3):
        try:
            r = urllib.request.Request(BASE+path, data=json.dumps(data).encode() if data else None,
                headers={'X-Token': TOKEN, 'Content-Type': 'application/json'})
            with urllib.request.urlopen(r, timeout=timeout) as f:
                b = f.read()
                return json.loads(b) if b[:1] == b'{' else b
        except Exception as e:
            print(ts(), 'req fail', path, a, e, flush=True); time.sleep(3)
    raise RuntimeError('req failed '+path)

def ocr(): return req2('/ocr')
def tap(x, y): return req2('/tap', {'x': int(x), 'y': int(y)})
def key(c): return req2('/key', {'code': c})
def swipe(x1,y1,x2,y2): return req2('/swipe', {'x1':x1,'y1':y1,'x2':x2,'y2':y2,'ms':400})

SKIP = {'陈赫','刘媛媛','琦儿','刘南希','森觅美学','巴国','巴图'}
DEADLINE = None

def cum():
    txt = open(os.path.expanduser('~/workspace/douyin-fudai/ledger.md')).read()
    m = re.findall(r'累计\d+→(\d+)', txt)
    return int(m[-1]) if m else 0

def panel(d):
    lines = [l for l in d['lines'] if l['y'] > 350]
    return ' '.join(l['text'] for l in lines), lines

def find_cd(d):
    for l in d['lines']:
        if l['y'] > 350:
            m = re.search(r'(\d{1,2})\s*[:：]\s*(\d{2})', l['text'])
            if m and ('开奖' in ' '.join(x['text'] for x in d['lines'] if abs(x['y']-l['y'])<40)):
                return int(m.group(1))*60+int(m.group(2))
    return None

def exit_room(room):
    for a in range(3):
        tap(675,100); log(room,'点退房X(675,100)')
        time.sleep(2); d = ocr()
        if '正在直播' in texts(d): return d
        key(4); log(room,'未回列表，按返回键')
        time.sleep(2); d = ocr()
        if '正在直播' in texts(d): return d
    return d

def wait_icon(room, wait=50):
    t0 = time.time()
    while time.time()-t0 < wait:
        d = ocr(); el = time.time()-t0
        hits = [l for l in d['lines'] if 150 < l['y'] < 350 and l['x'] < 300 and
                ('待参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}', l['text'].strip()))]
        print(ts(), room, f't+{el:.0f}s', [(h['x'],h['y'],h['text']) for h in hits], flush=True)
        if hits:
            h = hits[0]; log(room, f"发现{h['text']}({h['x']},{h['y']}) 进房后{el:.0f}秒"); return h, d
        time.sleep(3)
    return None, d

def open_panel(room, hit):
    for dy in (25, 38, 15):
        cx, cy = hit['x'], hit['y']-dy
        tap(cx, cy); log(room, f'点图标中心({cx},{cy})')
        time.sleep(2); d = ocr(); txt, _ = panel(d)
        if '超级福袋' in txt or '一键发表评论' in txt or '任务已完成' in txt:
            return d
        print(ts(), 'panel not open', texts(d)[:6], flush=True)
    log(room, '点图标3次福袋页面未打开')
    return None

def join_and_stay(room, ax, ay):
    """enter room, join if target, stay until draw. return result str"""
    status(room, '进房查福袋', '见记录', '无未参加已知真实开奖')
    tap(ax, ay); log(room, f'点头像圈({ax},{ay})进房')
    time.sleep(3)
    for round_no in range(3):
        hit, d = wait_icon(room, 50)
        if not hit:
            log(room, '等50秒无福袋图标，查购物车兜底')
            tap(360,1405); log(room,'点购物车(360,1405)')
            time.sleep(3); d = ocr(); txt = ' '.join(texts(d))
            print(ts(), 'cart', texts(d)[:20], flush=True)
            if '超级福袋' not in txt:
                log(room, '购物车无超级福袋条目，本轮无袋可抽')
                key(4); log(room,'关购物车返回'); time.sleep(2)
                exit_room(room); return 'nobag'
            # cart has bag: find 参与抽奖
            btn = find(d, ['参与抽奖'])
            if not btn:
                log(room,'购物车有福袋但无参与抽奖按钮，放弃'); key(4); time.sleep(2); exit_room(room); return 'nocartbtn'
            tap(btn[0]['x'], btn[0]['y']); log(room, f"点购物车参与抽奖({btn[0]['x']},{btn[0]['y']})")
            time.sleep(3); d = ocr()
        else:
            d = open_panel(room, hit)
            if d is None:
                exit_room(room); return 'panelfail'
        txt, _ = panel(d)
        secs = find_cd(d)
        drawt = (now()+datetime.timedelta(seconds=secs)).strftime('%H:%M:%S') if secs else ''
        log(room, f'福袋页面：{txt[:170]}；倒计时约{secs}秒，真实开奖约{drawt}；队列记入')
        if '任务已完成' in txt or '等待开奖' in txt:
            log(room, f'已参加状态确认，守房到开奖约{drawt}')
            return stay(room, secs)
        is_target = bool(re.search(r'iPhone|MacBook|苹果\s*1[678]', txt, re.I))
        if not is_target:
            log(room, '一等奖非iPhone/MacBook，跳过记本段跳过清单'); SKIP.add(room)
            key(4); log(room,'按返回键关福袋页面'); time.sleep(2); exit_room(room); return 'skip'
        if '观看' in txt and ('分钟' in txt):
            # check if watch-time task present and not done
            if '抽奖剩余时间不足' in txt or re.search(r'观看直播\s*\d+\s*分钟', txt):
                log(room,'有观看时长要求，跳过本轮'); key(4); time.sleep(2); exit_room(room); return 'watchskip'
        btn = find(d, ['一键发表评论','去发表评论'])
        if not btn:
            log(room,'面板无发表评论按钮，状态不明'); key(4); time.sleep(2); exit_room(room); return 'nobtn'
        delay = random.uniform(2,4); time.sleep(delay)
        tap(btn[0]['x'], btn[0]['y']); log(room, f"延迟{delay:.1f}秒点{btn[0]['text']}({btn[0]['x']},{btn[0]['y']})")
        time.sleep(3); d = ocr(); txt2, _ = panel(d)
        if '任务已完成' not in txt2 and '等待开奖' not in txt2:
            # reopen
            hits = [l for l in d['lines'] if 150 < l['y'] < 350 and l['x'] < 300 and ('参与' in l['text'] or re.fullmatch(r'[7]?\d{1,2}[:：]\d{2}', l['text'].strip()))]
            if hits:
                tap(hits[0]['x'], hits[0]['y']-25); log(room, f"再点开确认({hits[0]['x']},{hits[0]['y']-25})")
                time.sleep(2); d = ocr(); txt2, _ = panel(d)
        secs2 = find_cd(d)
        if secs2: secs = secs2; drawt = (now()+datetime.timedelta(seconds=secs)).strftime('%H:%M:%S')
        if '任务已完成' in txt2 or '等待开奖' in txt2:
            c = cum()
            log(room, f'参加成功第{c+1}轮（累计{c}→{c+1}）：{txt2[:130]}；真实开奖约{drawt}，守房到开奖，结果待查')
            return stay(room, secs)
        log(room, f'参加未确认：{txt2[:130]}')
        key(4); time.sleep(2); exit_room(room); return 'unconfirmed'
    exit_room(room); return 'done'

def stay(room, secs):
    if secs is None: secs = 300
    status(room, '守房等开奖', '参加成功', f'约{secs}秒后开奖')
    end = time.time() + secs + 8
    while time.time() < end:
        time.sleep(min(30, max(1, end-time.time())))
        print(ts(), room, '守房中', int(end-time.time()), 's left', flush=True)
    d = ocr(); txt = ' '.join(texts(d))
    if '未中奖' in txt:
        log(room, '开奖结果：未中奖（弹窗读到），守房完成')
        btn = find(d, ['我知道了'])
        if btn: tap(btn[0]['x'], btn[0]['y']); log(room,'点我知道了关结果弹窗'); time.sleep(2)
    elif '中奖' in txt:
        log(room, f'开奖弹窗含中奖字样，需核实：{txt[:200]}')
    else:
        log(room, f'开奖时间已到，弹窗未读到结果，记待查：{txt[:120]}')
    # check new bag in same room briefly
    hit, d = wait_icon(room, 35)
    if hit:
        log(room, '房内出现新一轮福袋，留在房里参加')
        # reuse join flow without re-entering: emulate by open_panel path
        d = open_panel(room, hit)
        if d is not None:
            txt, _ = panel(d); secs = find_cd(d)
            drawt = (now()+datetime.timedelta(seconds=secs)).strftime('%H:%M:%S') if secs else ''
            log(room, f'新一轮福袋页面：{txt[:170]}；真实开奖约{drawt}')
            if re.search(r'iPhone|MacBook|苹果\s*1[678]', txt, re.I) and '任务已完成' not in txt:
                btn = find(d, ['一键发表评论','去发表评论'])
                if btn:
                    delay = random.uniform(2,4); time.sleep(delay)
                    tap(btn[0]['x'], btn[0]['y']); log(room, f"延迟{delay:.1f}秒点{btn[0]['text']}({btn[0]['x']},{btn[0]['y']})")
                    time.sleep(3); d = ocr(); txt2, _ = panel(d)
                    if '任务已完成' in txt2 or '等待开奖' in txt2:
                        c = cum(); secs2 = find_cd(d) or secs
                        drawt = (now()+datetime.timedelta(seconds=secs2)).strftime('%H:%M:%S')
                        log(room, f'参加成功第{c+1}轮（累计{c}→{c+1}）：{txt2[:130]}；真实开奖约{drawt}，守房到开奖，结果待查')
                        return stay(room, secs2)
                    log(room, f'新一轮参加未确认：{txt2[:130]}')
            elif '任务已完成' in txt:
                return stay(room, secs)
            else:
                log(room,'新一轮非iPhone/MacBook，跳过记本段跳过清单'); SKIP.add(room)
    exit_room(room)
    return 'success-stayed'

def list_rooms():
    d = ocr()
    if '正在直播' not in texts(d):
        key(4); time.sleep(2); d = ocr()
    rooms = []
    for l in d['lines']:
        if l['y'] > 350 and 2 <= len(l['text']) <= 12 and not re.search(r'卖货|直播间|聊聊天|万人|热销|消费券|大促|欢迎|商品|推荐|直播中|正在直播', l['text']):
            ax = 65 if l['x'] < 360 else 425
            rooms.append((l['text'], ax, l['y']))
    print(ts(), 'list', rooms, flush=True)
    return rooms, d

if __name__ == '__main__':
    deadline_min = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    DEADLINE = time.time() + deadline_min*60
    visited = {}
    # first exit current room if in one
    d = ocr()
    if '正在直播' not in texts(d):
        log('当前房间','退房巡房'); exit_room('当前房间')
    while time.time() < DEADLINE:
        rooms, d = list_rooms()
        cand = None
        for name, ax, ay in rooms:
            base = re.sub(r'[^一-鿿A-Za-z0-9].*$','',name)
            if any(s in name for s in SKIP): continue
            if visited.get(name, 0) >= 1: continue
            cand = (name, ax, ay); break
        if not cand:
            log('列表页','本屏无新房间，上滑查更多')
            swipe(360,1200,360,500); time.sleep(3)
            rooms2, _ = list_rooms()
            if rooms2 == rooms:
                log('列表页','上滑后房间不变，下滑回顶部重扫')
                swipe(360,500,360,1300); time.sleep(3); visited.clear()
            continue
        name, ax, ay = cand
        visited[name] = visited.get(name,0)+1
        try:
            r = join_and_stay(name, ax, ay)
            print(ts(), name, 'RESULT', r, flush=True)
        except Exception as e:
            log(name, f'执行异常：{e}，按返回键换路')
            try: key(4); time.sleep(2)
            except Exception: pass
    log('巡房','本轮时间预算到，结束巡房')
    status('列表页','本轮结束','见记录','下一轮接续')
