# -*- coding: utf-8 -*-
'''
I2C Smart Capture - CSV 轉 Excel 彙整工具
==========================================

把 HLA (HighLevelAnalyzer.py) 輸出的交易 CSV 檔 (預設 D:\\total_periods.txt)
轉成 Excel 報表，並彙整統計數據。

需要在「電腦上的 Python」執行 (不是 Logic2 內建的 Python)，需安裝 openpyxl：
    pip install openpyxl

用法：
    python export_excel.py                         # 讀 D:\\total_periods.txt -> D:\\total_periods.xlsx
    python export_excel.py <輸入檔> [-o <輸出.xlsx>]

產生的工作表：
    Summary    : 依 Type + CmdID 分類：次數、Duration / StretchSingle / StretchTotal 的
                 P95 / Max / Min，以及 StretchSingle 標準差
    By Type    : 依交易類型 (I2C_Write / I2C_Read / I2C_WriteRead) 彙整
    By Cmd ID  : 依 類型 + Cmd ID 彙整
    Anomaly    : 罕見 Cmd ID 的交易、以及 duration / stretch 明顯偏離同一個 Cmd 平均值的交易
    Raw        : 全部交易明細 (可篩選，標題列固定)
    Info       : 來源檔、交易總數、Capture 長度、需注意交易數

注意：Logic2 HLA 執行中仍會持續寫入輸出檔，請等 HLA 分析完成後再執行本工具。
'''
import argparse
import csv
import math
import os
import sys
from collections import OrderedDict, defaultdict

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
except ImportError:
    sys.exit('需要 openpyxl，請先執行：pip install openpyxl')

DEFAULT_INPUT = r'D:\total_periods.txt'

# ---- 欄位定義 (對應 HLA 輸出的 CSV 欄位名稱) ----
# 數值欄位：讀入時轉成 float / int，彙整時計算 min / avg / max
FLOAT_COLUMNS = ('RelStart(s)', 'Duration(us)', 'Gap(us)', 'Period(us)', 'Turnaround(us)',
                 'StretchTotal(us)', 'StretchMax(us)')
INT_COLUMNS = ('No', 'StretchCount')

# 彙整表要統計的欄位：(CSV 欄位, 彙整表上的顯示名稱)
STAT_COLUMNS = (
    ('Duration(us)', 'Duration'),
    ('Gap(us)', 'Gap'),
    ('Period(us)', 'Period'),
    ('Turnaround(us)', 'Turnaround'),
    ('StretchTotal(us)', 'Stretch Total'),
    ('StretchMax(us)', 'Stretch Max'),
)

# Anomaly 判斷條件
RARE_CMD_MAX_COUNT = 2      # 同一個 類型 + Cmd ID 出現次數 <= 此值，視為罕見命令
OUTLIER_SIGMA = 3.0         # 偏離平均值超過幾個標準差
OUTLIER_MIN_RATIO = 0.05    # 且偏離量至少為平均值的 5% (避免標準差極小時誤判)
MIN_GROUP_FOR_OUTLIER = 10  # 群組筆數太少時不做偏離判斷

# ---- 樣式 ----
HEADER_FONT = Font(bold=True, color='FFFFFF')
HEADER_FILL = PatternFill('solid', fgColor='305496')
GROUP_FILL = PatternFill('solid', fgColor='D9E1F2')
TITLE_FONT = Font(bold=True, size=14)


# =====================================================================================
#  讀取 CSV
# =====================================================================================
def read_transactions(path):
    '''
    讀取 HLA 輸出檔。檔案開頭有幾行說明 (/****...****/)，
    從欄位名稱以 "No," 開頭的那一行開始才是 CSV。
    回傳 (欄位名稱列表, 交易列表)，每筆交易是一個 dict，數值欄位已轉成數字。
    '''
    with open(path, encoding='utf-8', newline='') as f:
        lines = f.read().splitlines()

    header_index = next((i for i, line in enumerate(lines) if line.startswith('No,')), None)
    if header_index is None:
        sys.exit(f'{path} 中找不到 CSV 欄位列 (以 "No," 開頭)，請確認是 I2C Smart Capture 的輸出檔。')

    reader = csv.DictReader(lines[header_index:])
    columns = reader.fieldnames
    rows = []
    for raw in reader:
        if not raw.get('No'):
            continue                      # 空行
        row = dict(raw)
        try:
            for c in FLOAT_COLUMNS:
                if c in row:
                    row[c] = float(row[c])
            for c in INT_COLUMNS:
                if c in row:
                    row[c] = int(row[c])
        except ValueError:
            # HLA 仍在寫入時，最後一行可能只寫了一半，略過
            continue
        rows.append(row)
    return columns, rows


# =====================================================================================
#  統計
# =====================================================================================
def _mean(values):
    return sum(values) / len(values) if values else 0.0


def _std(values):
    '''母體標準差。'''
    if len(values) < 2:
        return 0.0
    m = _mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


def _percentile(sorted_values, p):
    '''線性內插百分位數 (sorted_values 需已排序)。'''
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * p
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def summarize(rows, key_func):
    '''
    依 key_func(row) 分組，對每組計算：
      筆數，以及 STAT_COLUMNS 每個欄位的 min / avg / max / P99，
      另外 Stretch Total 多一個「累計 sum」，Stretch Count 也加總。
    回傳 OrderedDict{key: {...}}，依 key 排序。
    '''
    groups = defaultdict(list)
    for r in rows:
        groups[key_func(r)].append(r)

    result = OrderedDict()
    for key in sorted(groups):
        items = groups[key]
        stats = {'count': len(items)}
        for col, _ in STAT_COLUMNS:
            values = [r[col] for r in items]
            # Gap / Period 的第一筆交易沒有前一筆 (值為 0)，不列入統計
            if col in ('Gap(us)', 'Period(us)'):
                values = [r[col] for r in items if r['No'] != 1]
            # Turnaround 只對 WriteRead 有意義
            if col == 'Turnaround(us)':
                values = [r[col] for r in items if r['Type'] == 'I2C_WriteRead']
            values.sort()
            stats[col] = {
                'min': values[0] if values else None,
                'avg': _mean(values) if values else None,
                'max': values[-1] if values else None,
                'p99': _percentile(values, 0.99) if values else None,
            }
        stats['stretch_sum'] = sum(r['StretchTotal(us)'] for r in items)
        stats['stretch_count_sum'] = sum(r['StretchCount'] for r in items)
        result[key] = stats
    return result


def find_anomalies(rows):
    '''
    找出需要注意的交易：
      1. 罕見命令：同一個 類型 + Cmd ID 出現次數 <= RARE_CMD_MAX_COUNT
      2. 偏離值：Duration 或 StretchTotal 偏離同一個 類型 + Cmd ID 平均值
         超過 OUTLIER_SIGMA 個標準差，且偏離量 >= 平均值的 OUTLIER_MIN_RATIO
      3. Address NACK
    回傳 [(row, 原因字串)]，依交易編號排序。
    '''
    groups = defaultdict(list)
    for r in rows:
        groups[(r['Type'], r['CmdID'])].append(r)

    reasons = defaultdict(list)
    for (kind, cmd), items in groups.items():
        if len(items) <= RARE_CMD_MAX_COUNT:
            for r in items:
                reasons[r['No']].append(f'罕見命令 (共 {len(items)} 筆)')
            continue
        if len(items) < MIN_GROUP_FOR_OUTLIER:
            continue
        for col, name in (('Duration(us)', 'Duration'), ('StretchTotal(us)', 'Stretch Total')):
            values = [r[col] for r in items]
            m = _mean(values)
            s = _std(values)
            limit = max(OUTLIER_SIGMA * s, abs(m) * OUTLIER_MIN_RATIO)
            if s == 0:
                continue
            for r in items:
                diff = r[col] - m
                if abs(diff) > limit:
                    sign = '+' if diff > 0 else ''
                    reasons[r['No']].append(f'{name} {r[col]:.2f}us, 平均 {m:.2f}us ({sign}{diff:.2f})')

    for r in rows:
        if str(r.get('AddrNACK', '')).lower() == 'true':
            reasons[r['No']].append('Address NACK')

    by_no = {r['No']: r for r in rows}
    return [(by_no[no], '; '.join(text)) for no, text in sorted(reasons.items())]


# =====================================================================================
#  寫入 Excel
# =====================================================================================
def _write_header(ws, row_idx, headers):
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=col_idx, value=text)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)


def _autosize(ws, min_width=8, max_width=60):
    '''依內容長度調整欄寬 (只看前 2000 列，避免大量資料時太慢)。'''
    widths = {}
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 2000)):
        for cell in row:
            if cell.value is None:
                continue
            length = len(str(cell.value))
            # 中文字寬度約為兩個英文字
            length += sum(1 for ch in str(cell.value) if ord(ch) > 0x2E80)
            widths[cell.column] = max(widths.get(cell.column, 0), length)
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(min_width, min(max_width, w + 2))


def write_stats_sheet(ws, title, key_headers, stats):
    '''
    彙整表格式：
      key 欄位 | 筆數 | Stretch 累計(us) | Stretch 次數 | 每個統計欄位的 Min / Avg / Max / P99
    '''
    ws.cell(row=1, column=1, value=title).font = TITLE_FONT
    headers = list(key_headers) + ['Count', 'Stretch Sum (us)', 'Stretch Count Sum']
    for _, name in STAT_COLUMNS:
        headers += [f'{name} Min (us)', f'{name} Avg (us)', f'{name} Max (us)', f'{name} P99 (us)']
    header_row = 3
    _write_header(ws, header_row, headers)

    r = header_row + 1
    for key, s in stats.items():
        keys = key if isinstance(key, tuple) else (key,)
        values = list(keys) + [s['count'], round(s['stretch_sum'], 3), s['stretch_count_sum']]
        for col, _ in STAT_COLUMNS:
            st = s[col]
            for k in ('min', 'avg', 'max', 'p99'):
                v = st[k]
                values.append(round(v, 3) if v is not None else None)
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=r, column=c, value=v)
            if c > len(keys) + 1:
                cell.number_format = '#,##0.000'
        r += 1

    # 固定 key 欄位與標題列，方便左右捲動時對照
    ws.freeze_panes = ws.cell(row=header_row + 1, column=len(key_headers) + 1)
    ws.auto_filter.ref = f'A{header_row}:{get_column_letter(len(headers))}{r - 1}'
    _autosize(ws)
    for c in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(c)].width = max(
            ws.column_dimensions[get_column_letter(c)].width or 0, 11)
    ws.row_dimensions[header_row].height = 32


def write_raw_sheet(ws, columns, rows):
    _write_header(ws, 1, columns)
    for r in rows:
        ws.append([r.get(c) for c in columns])
    for c, name in enumerate(columns, start=1):
        if name in FLOAT_COLUMNS:
            fmt = '0.000000000' if name == 'RelStart(s)' else '#,##0.000'
            for cell in ws.iter_cols(min_col=c, max_col=c, min_row=2):
                for x in cell:
                    x.number_format = fmt
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{get_column_letter(len(columns))}{len(rows) + 1}'
    _autosize(ws)


def write_anomaly_sheet(ws, columns, anomalies):
    ws.cell(row=1, column=1, value='需要注意的交易').font = TITLE_FONT
    ws.cell(row=2, column=1, value=(
        f'條件：罕見命令 (同一個 類型 + Cmd ID <= {RARE_CMD_MAX_COUNT} 筆)、'
        f'Duration / Stretch Total 偏離同一個 Cmd 平均值 > {OUTLIER_SIGMA:g}σ '
        f'且 > {OUTLIER_MIN_RATIO:.0%}、Address NACK'))
    headers = ['Reason'] + list(columns)
    _write_header(ws, 4, headers)
    for i, (row, reason) in enumerate(anomalies, start=5):
        ws.cell(row=i, column=1, value=reason)
        for c, name in enumerate(columns, start=2):
            ws.cell(row=i, column=c, value=row.get(name))
    if not anomalies:
        ws.cell(row=5, column=1, value='(無)')
    ws.freeze_panes = 'B5'
    ws.auto_filter.ref = f'A4:{get_column_letter(len(headers))}{max(5, len(anomalies) + 4)}'
    _autosize(ws)


# Summary 工作表的欄位 (依使用者指定的格式與順序，單位皆為 us)
#   StretchSingle = 每筆交易中「單次最長」的 clock stretch (CSV 的 StretchMax(us))
#   StretchTotal  = 每筆交易 clock stretch 的「累計」時間   (CSV 的 StretchTotal(us))
#   標準差        = 同一組 Type + CmdID 內 StretchSingle 的樣本標準差 (同 Excel STDEV.S)
SUMMARY_HEADERS = ['Type', 'CmdID', '次數',
                   'Duration(P95)', 'Duration(Max)', 'Duration(Min)',
                   'StretchSingle(P95)', 'StretchSingle(Max)', 'StretchSingle(Min)', '標準差',
                   'StretchTotal(P95)', 'StretchTotal(Max)', 'StretchTotal(Min)']


def _sample_std(values):
    '''樣本標準差 (n - 1)，與 Excel 的 STDEV.S 相同；只有 1 筆時為 0。'''
    if len(values) < 2:
        return 0.0
    m = _mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / (len(values) - 1))


def write_summary_sheet(ws, rows):
    '''
    Summary：依 Type + CmdID 分類，每組一列，欄位見 SUMMARY_HEADERS。
    P95 以線性內插計算 (同 Excel 的 PERCENTILE.INC)。
    '''
    groups = defaultdict(list)
    for r in rows:
        groups[(r['Type'], r['CmdID'])].append(r)

    _write_header(ws, 1, SUMMARY_HEADERS)
    row_idx = 2
    for (kind, cmd) in sorted(groups):
        items = groups[(kind, cmd)]
        duration = sorted(r['Duration(us)'] for r in items)
        single = sorted(r['StretchMax(us)'] for r in items)
        total = sorted(r['StretchTotal(us)'] for r in items)
        values = [kind, cmd, len(items),
                  _percentile(duration, 0.95), duration[-1], duration[0],
                  _percentile(single, 0.95), single[-1], single[0], _sample_std(single),
                  _percentile(total, 0.95), total[-1], total[0]]
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=c, value=round(v, 3) if isinstance(v, float) else v)
            if c > 3:
                cell.number_format = '#,##0.000'
        row_idx += 1

    ws.freeze_panes = 'D2'
    ws.auto_filter.ref = f'A1:{get_column_letter(len(SUMMARY_HEADERS))}{row_idx - 1}'
    _autosize(ws, min_width=10)


def write_info_sheet(ws, source, rows, anomalies):
    '''Info：來源檔與整體數量 (原本放在 Summary 上方的資訊)。'''
    ws.cell(row=1, column=1, value='I2C Smart Capture Report').font = TITLE_FONT
    info = [
        ('來源檔案', os.path.abspath(source)),
        ('交易總數', len(rows)),
        ('Capture 長度 (s)', round(rows[-1]['RelStart(s)'], 6) if rows else 0),
        ('需注意交易數 (Anomaly)', len(anomalies)),
    ]
    for i, (k, v) in enumerate(info, start=3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws.cell(row=i, column=2, value=v)
    _autosize(ws)


def export(input_path, output_path):
    columns, rows = read_transactions(input_path)
    if not rows:
        sys.exit(f'{input_path} 中沒有任何交易資料。')

    by_type = summarize(rows, lambda r: r['Type'])
    by_cmd = summarize(rows, lambda r: (r['Type'], r['CmdID']))
    anomalies = find_anomalies(rows)

    wb = Workbook()
    write_summary_sheet(wb.active, rows)
    wb.active.title = 'Summary'
    write_stats_sheet(wb.create_sheet('By Type'), '依交易類型彙整', ['Type'], by_type)
    write_stats_sheet(wb.create_sheet('By Cmd ID'), '依交易類型 + Cmd ID 彙整', ['Type', 'Cmd ID'], by_cmd)
    write_anomaly_sheet(wb.create_sheet('Anomaly'), columns, anomalies)
    write_raw_sheet(wb.create_sheet('Raw'), columns, rows)
    write_info_sheet(wb.create_sheet('Info'), input_path, rows, anomalies)

    try:
        wb.save(output_path)
    except PermissionError:
        sys.exit(f'無法寫入 {output_path}，檔案可能正被 Excel 開啟，請關閉後再執行。')

    print(f'輸入 : {input_path} ({len(rows)} 筆交易)')
    print(f'輸出 : {output_path}')
    for kind, s in by_type.items():
        print(f'  {kind:<14} {s["count"]:>7} 筆  Stretch 累計 {s["stretch_sum"] / 1000:,.3f} ms  '
              f'單次最大 {s["StretchMax(us)"]["max"]:.3f} us')
    print(f'  Cmd ID 種類 {len(by_cmd)}，需注意交易 {len(anomalies)} 筆')


def main():
    parser = argparse.ArgumentParser(description='I2C Smart Capture: CSV 轉 Excel 彙整報表')
    parser.add_argument('input', nargs='?', default=DEFAULT_INPUT,
                        help=f'HLA 輸出的 CSV 檔 (預設 {DEFAULT_INPUT})')
    parser.add_argument('-o', '--output', help='輸出的 .xlsx 路徑 (預設與輸入檔同名、副檔名 .xlsx)')
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        sys.exit(f'找不到輸入檔：{args.input}')
    output = args.output or os.path.splitext(args.input)[0] + '.xlsx'
    export(args.input, output)


if __name__ == '__main__':
    main()
