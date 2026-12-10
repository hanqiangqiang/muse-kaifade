"""【旧版/归档】Build 抖音福袋记录.xlsx directly from ledger.md's 参与记录 table.

本脚本是早期实现，保留仅供对照。正式入口是 build_fudai_xlsx.py
（用户 2026-12-08 定），两个脚本都读台账 ledger.md，不再读看板导出；
不要同时用两个脚本各出一份 Excel，避免两个互相矛盾的正式数据入口。

Source of truth is ledger.md only -- no dashboard data, no invented
numbers. Re-run after the ledger changes to regenerate the file.
Sheets: 汇总, 12-06, 12-07, 12-08, ... (one per calendar date).
Columns follow the user's 2026-12-08 request (参加时间 / 直播间 /
产品 / 福袋 / 参与情况 / 中奖情况), plus 开奖时间 / 参与人数 / 备注,
which are needed to tell rounds apart (streamer + draw time is the
unique key; the dashboard duplicate bug came from matching without it).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
LEDGER = ROOT / "ledger.md"
OUT = Path.home() / "workspace/goals/douyin-lucky-bag-drawing/files/抖音福袋记录.xlsx"

PRODUCT_RES = [
    (re.compile(r"iPhone\s*18\s*Pro", re.I), "iPhone 18 Pro"),
    (re.compile(r"iPhone\s*18", re.I), "iPhone 18"),
    (re.compile(r"iPhone\s*17", re.I), "iPhone 17"),
    (re.compile(r"iPad", re.I), "iPad"),
    (re.compile(r"红米\s*14C|Redmi\s*14C", re.I), "红米 14C"),
    (re.compile(r"拍立得"), "拍立得"),
    (re.compile(r"CCD"), "CCD 相机"),
]

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
TITLE_FONT = Font(bold=True, size=14)
STATUS_FILL = {
    "待查": PatternFill("solid", fgColor="FFF2CC"),
    "未确认": PatternFill("solid", fgColor="FFF2CC"),
    "未中奖": PatternFill("solid", fgColor="EDEDED"),
    "未参与": PatternFill("solid", fgColor="EDEDED"),
}
# 参与情况颜色（用户 2026-12-08 要求）：已参与绿、未参与红、未确认黄
PARTICIPATION_FILL = {
    "是": PatternFill("solid", fgColor="C6EFCE"),
    "否": PatternFill("solid", fgColor="FFC7CE"),
    "未确认": PatternFill("solid", fgColor="FFEB9C"),
}


def parse_time(raw: str):
    approx = "约" in raw
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})\s*(?:约\s*)?(\d{1,2}):(\d{2})(?::(\d{2}))?", raw)
    if not m:
        return None, approx
    y, mo, d, h, mi, s = (int(v) if v else 0 for v in m.groups())
    return datetime(y, mo, d, h, mi, s), approx


def parse_opening(result: str, notes: str):
    for text in (result, notes):
        m = re.search(r"(\d{2}:\d{2}:\d{2})\s*开奖", text)
        if m:
            return m.group(1), False
        m = re.search(r"预计\s*(\d{2}:\d{2}:\d{2})\s*开奖", text)
        if m:
            return m.group(1), True
        m = re.search(r"约\s*(\d{2}:\d{2}:\d{2})", text)
        if m:
            return m.group(1), True
    return "", False


def parse_participants(notes: str):
    m = re.search(r"(\d+(?:\.\d+)?)\s*万人参与", notes)
    if m:
        return int(float(m.group(1)) * 10000)
    m = re.search(r"(\d[\d,]*)\s*人(?:已)?参与", notes)
    if m:
        return int(m.group(1).replace(",", ""))
    # Fallback: "3万人（07:59）→3.8万人（08:02）" -- take the last count,
    # which is the复核 count closest to participation. Blank if none.
    ms = re.findall(r"(\d+(?:\.\d+)?)\s*万人", notes)
    if ms:
        return int(float(ms[-1]) * 10000)
    return None


def result_status(result: str) -> str:
    r = result.replace("*", "").strip()
    if r.startswith("未中奖"):
        return "未中奖"
    if r.startswith("未确认"):
        return "未确认"
    if r.startswith("待查"):
        return "待查"
    if r.startswith("未参与"):
        return "未参与"
    if r in ("—", ""):
        return "—"
    return r[:12]


def product_of(prize: str) -> str:
    for rx, name in PRODUCT_RES:
        if rx.search(prize):
            return name
    return prize[:20]


def load_rows():
    text = LEDGER.read_text(encoding="utf-8")
    sec = text.split("## 参与记录", 1)[1].split("## 参与人数追踪", 1)[0]
    rows = []
    for line in sec.splitlines():
        line = line.strip()
        if not line.startswith("|") or line.startswith("|---") or "日期时间" in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 7:
            continue
        when, approx = parse_time(cells[0])
        if when is None:
            continue
        room = cells[1].replace("刘媛媛", "刘媛媛·媛之有物") if cells[1] == "刘媛媛" else cells[1]
        opening, opening_approx = parse_opening(cells[5], cells[6])
        rows.append(
            {
                "when": when,
                "approx": approx,
                "room": room,
                "product": product_of(cells[2]),
                "bag": "超级福袋" if "超级福袋" in cells[2] else "福袋",
                "participated": cells[4].split("（")[0].strip(),
                "result": result_status(cells[5]),
                "opening": opening,
                "opening_approx": opening_approx,
                "participants": parse_participants(cells[6]),
                "notes": re.sub(r"\s+", " ", cells[6])[:200],
                "key": (cells[0], cells[1]),
            }
        )
    rows.sort(key=lambda r: r["when"])
    keys = [r["key"] for r in rows]
    dups = [k for k, v in Counter(keys).items() if v > 1]
    assert not dups, f"duplicate rounds in ledger: {dups}"
    return rows


def style_header(ws, ncols: int):
    for c in range(1, ncols + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(ncols)}{ws.max_row}"


def build(rows):
    wb = Workbook()
    headers = ["参加时间", "直播间", "产品", "福袋", "参与情况", "中奖情况", "开奖时间", "参与人数", "备注"]
    widths = [19, 16, 14, 10, 10, 10, 11, 11, 70]

    # ---- summary ----
    ws = wb.active
    ws.title = "汇总"
    total = len(rows)
    part = sum(1 for r in rows if r["participated"] == "是")
    won = sum(1 for r in rows if r["result"] == "中奖")
    lines = [
        ("抖音福袋记录", None),
        ("数据来源", "台账 ~/workspace/douyin-fudai/ledger.md “参与记录”表，原样生成，不编数字"),
        ("生成时间", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("总轮次", total),
        ("参加成功", part),
        ("中奖", won),
        ("未中奖", sum(1 for r in rows if r["result"] == "未中奖")),
        ("未确认", sum(1 for r in rows if r["result"] == "未确认")),
        ("待查", sum(1 for r in rows if r["result"] == "待查")),
        ("未参与（错过/跳过）", sum(1 for r in rows if r["participated"] != "是")),
        ("", None),
        ("按日期", "轮次 / 参加成功"),
        *[(d, f"{n} / {sum(1 for r in rows if r['when'].date().isoformat() == d and r['participated'] == '是')}")
          for d, n in sorted(Counter(r["when"].date().isoformat() for r in rows).items())],
        ("", None),
        ("按直播间", "总轮次 / 已参与 / 未参与 / 未中奖 / 未确认 / 待查 / 中奖"),
        *[
            (
                room,
                f"{sum(1 for r in rows if r['room'] == room)} / "
                f"{sum(1 for r in rows if r['room'] == room and r['participated'] == '是')} / "
                f"{sum(1 for r in rows if r['room'] == room and r['participated'] != '是')} / "
                f"{sum(1 for r in rows if r['room'] == room and r['result'] == '未中奖')} / "
                f"{sum(1 for r in rows if r['room'] == room and r['result'] == '未确认')} / "
                f"{sum(1 for r in rows if r['room'] == room and r['result'] == '待查')} / "
                f"{sum(1 for r in rows if r['room'] == room and r['result'] == '中奖')}",
            )
            for room, _ in Counter(r["room"] for r in rows).most_common()
        ],
        ("", None),
        ("说明", "一轮的唯一标识是 直播间＋开奖时间；时间带“约”的是未二次核实。看板曾出现重复轮次，原因是按名字/相近时间匹配；本表直接取台账行，（参加时间，直播间）无重复。"),
        ("说明", "时间显示精确到分（用户 2026-12-08 要求）；底下时间值仍保留到秒，排序不受影响，秒数在台账和备注里。"),
    ]
    for i, (k, v) in enumerate(lines, start=1):
        ws.cell(row=i, column=1, value=k)
        ws.cell(row=i, column=2, value=v)
        if i == 1:
            ws.cell(row=i, column=1).font = TITLE_FONT
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 90

    # ---- one sheet per date, most recent first (user 2026-12-08) ----
    by_date = defaultdict(list)
    for r in rows:
        by_date[r["when"].date().isoformat()].append(r)
    for date in sorted(by_date, reverse=True):
        ws = wb.create_sheet(date)
        ws.append(headers)
        style_header(ws, len(headers))
        for r in by_date[date]:
            ws.append(
                [
                    r["when"],
                    r["room"],
                    r["product"],
                    r["bag"],
                    r["participated"],
                    r["result"],
                    r["opening"][:5] + ("（约）" if r["opening_approx"] else "") if r["opening"] else "",
                    r["participants"],
                    ("时间约数；" if r["approx"] else "") + r["notes"],
                ]
            )
        for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
            # Display to the minute (user 2026-12-08); value keeps seconds.
            row[0].number_format = "yyyy-mm-dd hh:mm"
            row[4].alignment = Alignment(horizontal="center")
            row[5].alignment = Alignment(horizontal="center")
            row[6].alignment = Alignment(horizontal="center")
            pfill = PARTICIPATION_FILL.get(row[4].value)
            if pfill:
                row[4].fill = pfill
            fill = STATUS_FILL.get(row[5].value)
            if fill:
                row[5].fill = fill
            row[8].alignment = Alignment(wrap_text=True, vertical="top")
        for col, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(col)].width = w
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    print(f"wrote {OUT}  rows={total} participated={part} won={won} sheets={list(by_date)}")


if __name__ == "__main__":
    build(load_rows())
