"""正式入口（用户 2026-12-08 定）：台账 ledger.md → 抖音福袋记录.xlsx。

数据源是最新台账 ledger.md 的“参与记录”表（唯一真实来源），
不再读取已删除看板的临时 JSON 导出。build_excel.py 是旧版/归档实现，
保留仅供对照，正式生成以本脚本为准。

输出路径（2026-12-08 P0 修复，不再写死绝对路径）：
- 默认：脚本所在目录下的 ``抖音福袋记录.xlsx``（相对项目路径，
  与台账同目录，Mac 与 Linux 都可用）。
- 覆盖：命令行 ``--output <路径>``，或环境变量
  ``DOUYIN_FUDAI_XLSX_OUTPUT``（命令行优先于环境变量）。
用法：``python3 build_fudai_xlsx.py [--output /path/to/xxx.xlsx]``。
"""
import argparse
import os
import re
import sys
from datetime import datetime, timezone
from collections import defaultdict, Counter
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_excel import load_rows as load_ledger_rows  # noqa: E402

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "抖音福袋记录.xlsx"
XLSX_OUTPUT_ENV_VAR = "DOUYIN_FUDAI_XLSX_OUTPUT"


def resolve_output_path(cli_arg=None, env=None) -> Path:
    """Resolve the Excel output path.

    Priority: --output argument > DOUYIN_FUDAI_XLSX_OUTPUT env var >
    project-relative default (``抖音福袋记录.xlsx`` next to this script).
    The old hard-coded absolute path is gone: it only worked on one
    machine.
    """
    if cli_arg:
        return Path(cli_arg).expanduser()
    env_map = env if env is not None else os.environ
    value = env_map.get(XLSX_OUTPUT_ENV_VAR)
    if value:
        return Path(value).expanduser()
    return DEFAULT_OUT


def participation_of(r):
    if r["participated"] == "是":
        return "已参与"
    if "失灵" in (r["result"] + r["notes"]):
        return "未参与（一键评论失灵）"
    if r["result"].startswith("未参与"):
        return "未参与（错过）"
    return "未参与"


def win_of(r):
    res = r["result"]
    if res == "中奖":
        return "中奖"
    if res == "未中奖":
        return "未中奖"
    if res == "未确认":
        return "未确认"
    if res == "待查":
        return "待查"
    return "—"


HEADERS = ['参加的时间点', '直播间名字', '产品', '福袋', '参与情况', '中奖情况']
WIDTHS = [20, 18, 20, 10, 22, 10]


def collect_rows(ledger_rows):
    rows = {}
    for r in ledger_rows:
        t = r["when"]
        draw = None
        if r["opening"]:
            hh, mm, ss = (int(v) for v in r["opening"].split(":"))
            draw = t.replace(hour=hh, minute=mm, second=ss)
        key = (r["room"], (draw or t).isoformat())
        row = {
            'time': t,
            'streamer': r["room"],
            'product': r["product"],
            'bag': r["bag"],
            'participation': participation_of(r),
            'win': win_of(r),
            'draw': draw,
            'detail_len': len(r["notes"]),
        }
        # dedupe by streamer+draw time, keep most complete
        if key in rows:
            if row['detail_len'] > rows[key]['detail_len']:
                rows[key] = row
        else:
            rows[key] = row
    return sorted(rows.values(), key=lambda x: x['time'], reverse=True)


def add_sheet(wb, title, data):
    ws = wb.create_sheet(title)
    ws.append(HEADERS)
    for c, w in enumerate(WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(c)].width = w
    hdr_fill = PatternFill('solid', fgColor='1F4E78')
    hdr_font = Font(bold=True, color='FFFFFF', size=11)
    for cell in ws[1]:
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal='center', vertical='center')
    green_fill = PatternFill('solid', fgColor='C6EFCE')
    green_font = Font(color='006100', size=11)
    red_fill = PatternFill('solid', fgColor='FFC7CE')
    red_font = Font(color='9C0006', size=11)
    for row in data:
        ws.append([
            row['time'].replace(tzinfo=None, second=0, microsecond=0),
            row['streamer'],
            row['product'],
            row['bag'],
            row['participation'],
            row['win'],
        ])
    for r in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=1, max_col=1):
        for cell in r:
            cell.number_format = 'yyyy-mm-dd hh:mm'
    for r in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=5, max_col=5):
        for cell in r:
            if cell.value == '已参与':
                cell.fill = green_fill
                cell.font = green_font
            else:
                cell.fill = red_fill
                cell.font = red_font
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    return ws


def build(output_path=None, ledger_rows=None) -> Path:
    """Build the workbook from the ledger and save it.

    ``output_path`` overrides the resolved default (see
    resolve_output_path); ``ledger_rows`` overrides the ledger read
    (tests pass fake rows). Returns the path written.
    """
    out = Path(output_path) if output_path is not None else resolve_output_path()
    rows_in = ledger_rows if ledger_rows is not None else load_ledger_rows()
    all_rows = collect_rows(rows_in)
    print('total rows:', len(all_rows))
    print(Counter(x['participation'] for x in all_rows))
    print(Counter(x['win'] for x in all_rows))

    wb = Workbook()
    wb.remove(wb.active)

    # summary sheet first
    ws = wb.create_sheet('汇总')
    ws.append(['抖音福袋记录', '', '', '', '', ''])
    ws.append(['数据来源：台账 ledger.md（唯一来源），生成时间：' + datetime.now().strftime('%Y-%m-%d %H:%M')])
    ws.append([])
    ws.append(['日期', '轮次', '已参与', '中奖', '未中奖', '未确认', '待查', '错过/跳过'])
    by_day = defaultdict(list)
    for row in all_rows:
        by_day[row['time'].strftime('%Y-%m-%d')].append(row)
    for day in sorted(by_day):
        rs = by_day[day]
        ws.append([
            day, len(rs),
            sum(1 for x in rs if x['participation'] == '已参与'),
            sum(1 for x in rs if x['win'] == '中奖'),
            sum(1 for x in rs if x['win'] == '未中奖'),
            sum(1 for x in rs if x['win'] == '未确认'),
            sum(1 for x in rs if x['win'] == '待查'),
            sum(1 for x in rs if x['participation'].startswith('未参与')),
        ])
    ws.append([
        '合计', len(all_rows),
        sum(1 for x in all_rows if x['participation'] == '已参与'),
        sum(1 for x in all_rows if x['win'] == '中奖'),
        sum(1 for x in all_rows if x['win'] == '未中奖'),
        sum(1 for x in all_rows if x['win'] == '未确认'),
        sum(1 for x in all_rows if x['win'] == '待查'),
        sum(1 for x in all_rows if x['participation'].startswith('未参与')),
    ])
    for c in range(1, 9):
        ws.column_dimensions[get_column_letter(c)].width = 12
    ws.column_dimensions['A'].width = 14
    for cell in ws[4]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='D9E2F3')

    # per-streamer table in summary
    ws.append([])
    ws.append(['直播间', '轮次', '已参与', '中奖', '未中奖', '未确认', '待查', '错过/跳过'])
    by_streamer = defaultdict(list)
    for row in all_rows:
        by_streamer[row['streamer']].append(row)
    streamer_rows = sorted(by_streamer.items(),
                           key=lambda kv: (-len(kv[1]),
                                           -sum(1 for x in kv[1] if x['participation'] == '已参与')))
    hdr_row = ws.max_row
    for cell in ws[hdr_row]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='D9E2F3')
    for name, rs in streamer_rows:
        ws.append([
            name, len(rs),
            sum(1 for x in rs if x['participation'] == '已参与'),
            sum(1 for x in rs if x['win'] == '中奖'),
            sum(1 for x in rs if x['win'] == '未中奖'),
            sum(1 for x in rs if x['win'] == '未确认'),
            sum(1 for x in rs if x['win'] == '待查'),
            sum(1 for x in rs if x['participation'].startswith('未参与')),
        ])
    ws.column_dimensions['A'].width = 20

    add_sheet(wb, '全部', all_rows)
    for day in sorted(by_day, reverse=True):
        label = day[5:].replace('-', '月') + '日'
        add_sheet(wb, label, by_day[day])

    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    print('saved', out)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="台账 ledger.md → 抖音福袋记录.xlsx（正式入口）"
    )
    parser.add_argument(
        "--output", default=None,
        help="输出路径；不指定时用项目相对默认路径（脚本同目录的 "
        "抖音福袋记录.xlsx），或环境变量 DOUYIN_FUDAI_XLSX_OUTPUT。",
    )
    args = parser.parse_args(argv)
    build(output_path=args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
