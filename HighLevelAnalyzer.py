# High Level Analyzer
# For more information and documentation, please go to https://support.saleae.com/extensions/high-level-analyzer-extensions
#
# =====================================================================================
#  I2C Smart Capture
# =====================================================================================
#  用途：
#    掛在 Logic2 內建的 I2C Analyzer 之上，把零散的 I2C frame (start / address / data /
#    stop) 組成「一筆完整的 I2C 交易」，並計算每筆交易的時間資訊。
#
#  模式 (由 HLA 設定 "Mode" 選擇)：
#    Capture-Mode   : 每筆交易輸出一個 frame，分類為 I2C_Write / I2C_Read / I2C_WriteRead，
#                     並附上交易長度 (duration)、與前一筆交易的間隔 (gap / period)、
#                     WriteRead 的 repeated START 轉換時間 (turnaround)。
#    Diagnosis-Mode : 每筆交易輸出一個 hi2c frame，顯示 address 與所有 data byte。
#    Update-Mode    : 保留，目前不輸出 frame (有設定輸出檔時仍會寫檔)。
#
#  輸出檔：
#    設定 Output file 路徑後，不論哪種模式，每筆交易都會以 CSV 格式寫入該檔案
#    (例如 D:\total_periods.txt)，方便之後用 Excel 統計；路徑留空則不輸出檔案。
#
#  時間定義 (單位皆為 us)：
#
#        前一筆交易                          這一筆交易
#    |S ... P|                         |S  Addr(W) Data.. Sr  Addr(R) Data.. P|
#    ^       ^                         ^                ^ ^                   ^
#    |       |<-------- gap ---------->|                | |                   |
#    |<------------ period ----------->|                |-| turnaround        |
#                                      |<------------- duration ------------->|
#
#    S = START, Sr = repeated START, P = STOP
#    duration   : 這筆交易 START -> STOP
#    gap        : 前一筆 STOP  -> 這筆 START (bus 閒置時間)
#    period     : 前一筆 START -> 這筆 START (交易週期)
#    turnaround : (僅 WriteRead) 寫入階段最後一個 byte 結束 -> repeated START
#
#  Cmd ID：
#    每筆交易的「第一個 data byte」視為 Cmd ID，用來分類同一種命令：
#      I2C_Write     : 第一個寫入 byte
#      I2C_WriteRead : 第一個寫入 byte (repeated START 之前)
#      I2C_Read      : 第一個讀回 byte
#    沒有任何 data byte 的交易 Cmd ID 顯示為 "--"。
#    在 Logic2 Data Table 搜尋 "cmd_id" 欄位 (例如 0x20) 即可只看同一個命令。
#
#  Clock Stretch (SCL 被拉低超過正常時間)：
#    HLA 只拿得到 I2C Analyzer 的 frame，拿不到原始 SCL 波形，因此以 frame 的時間
#    搭配設定的 SCL 頻率 (T = 1 / f) 推算「比正常多出來的 SCL low 時間」：
#
#        |<-- address / data frame -->|          |<-- 下一個 frame ...
#        | b7 b6 ... b0 [stretch①] ACK|[stretch②]| b7 ...
#                                     ^          ^
#                                   frame end    next frame start
#
#      ① frame 內 (第 8 bit 之後、ACK 之前)：frame 長度 - 8.5T
#      ② frame 之間 (ACK 之後、下一個 byte 之前)：間隔 - 0.5T
#      ③ 最後一個 byte 之後、STOP / repeated START 之前：間隔 - 1.5T (SCL low + STOP / Sr 的 setup 時間)
#    每一段多出來的時間若大於 0.5T 才算一次 clock stretch (濾掉 duty / 量測誤差)。
#    每筆交易輸出：
#      stretch_total_us : 這筆交易所有 clock stretch 的累計時間
#      stretch_max_us   : 這筆交易中單次最長的 clock stretch
#      stretch_count    : 這筆交易 clock stretch 的次數
#    SCL 頻率設定為 0 (預設) 時每筆交易自動偵測：T ≈ START 到第一個 bit 的間隔 (約 1T，
#    slave 無法拉長)；master 依命令切換速度 (例如 400kHz / 100kHz 混用) 也能各自正確推算。
#    每筆交易實際使用的 SCL 頻率會寫在輸出檔的 SCL(kHz) 欄位。
#    注意：這是「估算值」，若手動指定 SCL 頻率，必須接近實際值 (例如實際 390kHz 卻設成
#          100kHz，T 被高估 4 倍，frame 內的 stretch 會全部漏算)；duty 不是 50% 時
#          每段約有 ±(實際 low - 0.5T) 的誤差。
# =====================================================================================
import os
from saleae.analyzers import (HighLevelAnalyzer, AnalyzerFrame, StringSetting, ChoicesSetting,
                              NumberSetting)
# 版本號，會寫入輸出檔表頭，發版時請與 extension.json 的 version 一起更新
VERSION = '01.01'
# 設定畫面上提示的輸出檔範例路徑 (路徑留空 = 不輸出檔案)
EXAMPLE_OUTPUT_FILE = r'D:\total_periods.txt'
# 自動偵測 SCL 時，還沒看到任何 byte frame 前暫用的值 (kHz)
DEFAULT_SCL_KHZ = 400

# ---- HLA 模式 (對應設定下拉選單的字串，不可隨意更改，否則已存的設定會失效) ----
MODE_DIAGNOSIS = 'Diagnosis-Mode'
MODE_UPDATE = 'Update-Mode'
MODE_CAPTURE = 'Capture-Mode'

# ---- 交易類型 (同時也是輸出 frame 的 type，可在 Logic2 Data Table 中用來篩選) ----
KIND_WRITE = 'I2C_Write'            # 只有寫入：S Addr(W) Data... P
KIND_READ = 'I2C_Read'              # 只有讀取：S Addr(R) Data... P
KIND_WRITE_READ = 'I2C_WriteRead'   # 先寫後讀：S Addr(W) Data... Sr Addr(R) Data... P
KIND_OTHER = 'I2C_Other'            # 其他組合 (例如先讀後寫、或多次 repeated START)

# 交易 frame 在波形上共用的顯示格式，{{data.xxx}} 會帶入 AnalyzerFrame 的 data 欄位
_TRANSACTION_FORMAT = ('{{data.addr}} CMD={{data.cmd_id}} dur={{data.duration_us}}us '
                       'gap={{data.gap_us}}us period={{data.period_us}}us '
                       'stretch={{data.stretch_total_us}}/{{data.stretch_max_us}}us')


def _seconds(delta):
    '''GraphTimeDelta (兩個 GraphTime 相減的結果) 轉成 float 秒數。'''
    return float(delta)


def _us(delta):
    '''GraphTimeDelta 轉成 us，四捨五入到小數 3 位 (即 ns 解析度)。'''
    return round(_seconds(delta) * 1e6, 3)


def _hex_list(values):
    '''把 byte 數值列表轉成 "20 4F AC" 這種以空白分隔的十六進位字串。'''
    return ' '.join(f'{v:02X}' for v in values)


class _Transaction:
    '''
    暫存一筆 I2C 交易 (START ... STOP) 期間收到的所有資訊。

    一筆交易可能包含多個「階段 (phase)」：每遇到一個 address frame 就開始一個新階段，
    其後的 data byte 都屬於該階段。
      - 一般 Write / Read：只有 1 個階段
      - WriteRead       ：2 個階段 (寫 -> repeated START -> 讀)
    '''

    def __init__(self, start_time):
        self.start_time = start_time        # 這筆交易 START 的時間點
        self.address = None                 # 7-bit slave address (取最後一個 address frame)
        self.addr_nack = False              # 任何一個 address 沒被 ACK 就標記為 True
        # 每個 phase 的內容：
        # {'read': bool,          True = 讀取階段, False = 寫入階段
        #  'data': [int],         該階段收到的 data byte
        #  'start': GraphTime,    該階段 address frame 的開始時間
        #  'last_end': GraphTime} 該階段最後一個 frame (address 或 data) 的結束時間
        self.phases = []
        self.repeated_start_time = None     # 第一個 repeated START 的時間點 (沒有則為 None)
        # ---- clock stretch 統計 ----
        self.last_byte_end = None           # 上一個 address / data frame 的結束時間 (= ACK 後 SCL 下降)
        # 量到的時間區段 [(實際長度 秒, 正常長度是幾個 T)]，等 STOP 時再用當下的 SCL 週期一次結算。
        # (自動偵測 SCL 時，週期估算值會隨著看到更多 frame 而更準，延後結算可避免交易前段用到不準的值)
        self.segments = []
        # ---- 自動偵測 SCL 用 (master 可能依命令切換 I2C 速度，所以每筆交易各自判斷) ----
        self.min_frame = None               # 這筆交易最短的 address / data frame 長度 (秒)
        self.start_gap = None               # START -> 第一個 address frame 開始 (秒)，約 0.5T ~ 1T
        self.stretch_total = 0.0            # 累計 clock stretch 時間 (秒)
        self.stretch_max = 0.0              # 單次最長 clock stretch (秒)
        self.stretch_count = 0              # clock stretch 次數

    def add_segment(self, measured, nominal_periods):
        '''記錄一段時間 (秒) 與它在沒有 clock stretch 時應有的長度 (幾個 SCL 週期)。'''
        self.segments.append((measured, nominal_periods))

    def compute_stretch(self, scl_period):
        '''
        用 SCL 週期 T 結算 clock stretch：每段「實際長度 - 正常長度」即為多出來的 SCL low 時間，
        超過 0.5T 才算一次 clock stretch，避免把 duty 誤差當成 stretch。
        '''
        threshold = 0.5 * scl_period
        self.stretch_total = 0.0
        self.stretch_max = 0.0
        self.stretch_count = 0
        for measured, nominal_periods in self.segments:
            excess = measured - nominal_periods * scl_period
            if excess > threshold:
                self.stretch_total += excess
                self.stretch_count += 1
                if excess > self.stretch_max:
                    self.stretch_max = excess

    def add_address(self, frame):
        '''收到 address frame：記錄位址 / ACK 狀態，並開始一個新的階段。'''
        self.address = frame.data['address'][0]
        if not frame.data.get('ack', True):
            self.addr_nack = True
        self.phases.append({
            'read': bool(frame.data['read']),
            'data': [],
            'start': frame.start_time,
            'last_end': frame.end_time,
        })

    def add_data(self, frame):
        '''收到 data frame：把 byte 加到目前階段，並更新該階段的結束時間。'''
        if not self.phases:
            # 理論上 data 前一定有 address；若沒有 (例如 capture 從交易中間開始) 就忽略
            return
        phase = self.phases[-1]
        phase['data'].append(frame.data['data'][0])
        phase['last_end'] = frame.end_time

    @property
    def kind(self):
        '''依各階段的讀寫方向判斷交易類型。'''
        rw = [p['read'] for p in self.phases]
        if rw and not any(rw):          # 全部都是寫入
            return KIND_WRITE
        if rw and all(rw):              # 全部都是讀取
            return KIND_READ
        if rw == [False, True]:         # 先寫一次、再讀一次
            return KIND_WRITE_READ
        return KIND_OTHER

    @property
    def cmd_id(self):
        '''
        Cmd ID = 這筆交易的第一個 data byte (依階段順序找第一個有資料的階段)。
        Write / WriteRead 取第一個寫入 byte，Read 取第一個讀回 byte；沒有 data 則為 None。
        '''
        for p in self.phases:
            if p['data']:
                return p['data'][0]
        return None

    @property
    def write_data(self):
        '''所有寫入階段的 data byte (依順序串接)。'''
        return [b for p in self.phases if not p['read'] for b in p['data']]

    @property
    def read_data(self):
        '''所有讀取階段的 data byte (依順序串接)。'''
        return [b for p in self.phases if p['read'] for b in p['data']]


# High level analyzers must subclass the HighLevelAnalyzer class.
class Hla(HighLevelAnalyzer):
    # ---- 使用者可在 Logic2 HLA 設定視窗調整的參數 ----
    # 注意：變數名稱 (my_string_setting / my_choices_setting) 是設定的識別 key，
    #       透過 MCP / Automation API 加入 HLA 時要用這個名字，改名會讓舊設定失效。
    my_string_setting = StringSetting(label=f'Output file (empty = no file, e.g. {EXAMPLE_OUTPUT_FILE})')
    my_choices_setting = ChoicesSetting(choices=(MODE_CAPTURE, MODE_DIAGNOSIS, MODE_UPDATE),
                                        label='Mode')
    # 正常的 SCL 頻率 (kHz)，用來推算 clock stretch；未設定或 0 時由波形自動偵測
    my_number_setting = NumberSetting(min_value=0, max_value=5000,
                                      label='SCL frequency kHz (0 = auto detect)')

    # ---- 輸出 frame 的類型與顯示格式 ----
    # 在 class 層級還拿不到使用者設定值，無法依模式切換，所以把所有模式會用到的類型都列出來。
    result_types = {
        KIND_WRITE: {'format': 'W ' + _TRANSACTION_FORMAT},
        KIND_READ: {'format': 'R ' + _TRANSACTION_FORMAT},
        KIND_WRITE_READ: {'format': 'WR ' + _TRANSACTION_FORMAT + ' turnaround={{data.turnaround_us}}us'},
        KIND_OTHER: {'format': '? ' + _TRANSACTION_FORMAT},
        'hi2c': {'format': 'address: {{data.address}}; data[{{data.count}}]: [ {{data.data}} ]'},
        'error': {'format': 'Error!'},
    }

    def __init__(self):
        '''
        HLA 初始化。Logic2 每次 (重新) 執行分析時都會建立新的實例，
        此時設定值已可透過 self.my_xxx_setting 取得。
        '''
        self.mode = self.my_choices_setting or MODE_CAPTURE
        self.transaction = None          # 目前正在收集中的交易 (_Transaction)，不在交易中則為 None
        self.prev_start_time = None      # 上一筆交易的 START 時間，用來算 period
        self.prev_stop_time = None       # 上一筆交易的 STOP 時間，用來算 gap
        self.count = 0                   # 已完成的交易數量 (輸出檔的 No 欄位)
        self.first_start_time = None     # 第一筆交易的 START，輸出檔 RelStart(s) 以此為 0

        # ---- clock stretch 推算用的正常 SCL 週期 ----
        # 設定 0 (預設) = 每筆交易自動偵測 (見 _period_for)；> 0 = 所有交易都用固定值。
        try:
            setting_khz = float(self.my_number_setting or 0)
        except (TypeError, ValueError):
            setting_khz = 0.0            # 設定值無法解析時改用自動偵測
        self.scl_auto = setting_khz <= 0
        self.fixed_period = 1.0 / ((setting_khz if setting_khz > 0 else DEFAULT_SCL_KHZ) * 1000.0)
        self.speed_levels = []           # 自動偵測到的速度等級 [[start_gap 平均 (秒), 筆數], ...]
        self.scl_warned = False          # 固定 SCL 設定與波形不符的警告只印一次

        # ---- 開啟輸出檔 ----
        # 只在初始化時開一次 (覆寫舊內容)，之後每筆交易寫入後 flush，
        # 這樣即使 Logic2 沒有正常結束 HLA，資料也已經寫進檔案。
        # 路徑留空 = 不輸出檔案，只在波形 / Data Table 上產生 frame。
        self.file_path = (self.my_string_setting or '').strip()
        self.file = None
        if self.file_path:
            try:
                folder = os.path.dirname(self.file_path)
                if folder and not os.path.isdir(folder):
                    os.makedirs(folder, exist_ok=True)
                self.file = open(self.file_path, 'w', encoding='utf-8')
                # 表頭
                self.file.write('/******************\n')
                self.file.write('*I2C Smart Capture*\n')
                self.file.write(f'*****Ver.{VERSION}*****\n')
                self.file.write('******************/\n')
                # CSV 欄位名稱
                self.file.write('No,Type,Addr,CmdID,RelStart(s),Duration(us),Gap(us),Period(us),'
                                'Turnaround(us),StretchTotal(us),StretchMax(us),StretchCount,'
                                'WriteData,ReadData,AddrNACK,SCL(kHz)\n')
                self.file.flush()
            except OSError as e:
                # 無法寫檔 (路徑不存在、權限不足、檔案被 Excel 鎖住...) 時不要讓 HLA 當掉，
                # 只是不輸出檔案，波形上的 frame 仍照常產生。
                print(f'Cannot open output file {self.file_path}: {e}')
                self.file = None

        # 印到 Logic2 的 HLA Terminal，方便確認目前設定
        scl_text = 'auto' if self.scl_auto else f'{setting_khz:g}kHz'
        print('Settings:', self.mode, self.file_path or '(no output file)', f'SCL={scl_text}')
        print('Author   : Chengyu Chen ')
        print(f'Version  : Ver.{VERSION} ')

    def __del__(self):
        '''HLA 被釋放時關閉輸出檔。'''
        # __init__ 中途失敗時 self.file 可能還不存在，所以用 getattr
        f = getattr(self, 'file', None)
        if f:
            f.close()

    # ------------------------------------------------------------------ helpers
    def _period_for(self, t):
        '''
        決定這筆交易推算 clock stretch 用的 SCL 週期 T (秒)。

        自動偵測的依據是「START -> 第一個 address frame 開始」的間隔 (start_gap)：
          START 後 master 先把 SCL 拉低 (hold 約 0.5T)，再經過 SCL low (約 0.5T) 才送出第一個 bit，
          合計約 1T，而且這段 slave 不會拉長，比 frame 長度 (常含 stretch) 可靠。
          實測：770kHz -> 1.2~1.32us、390kHz -> 2.56us、95kHz -> 10.5us。
        master 可能依命令切換速度 (例如大部分命令 400kHz、某個命令 100kHz)，所以每筆交易各自判斷，
        並把相近 (±15%) 的 start_gap 歸成同一個「速度等級」取平均，降低單筆的量測誤差。
        start_gap 不合理時 (沒有 START、glitch 造成的超長間隔)，改用這筆交易最短的 frame 推回 T。
        '''
        gap = t.start_gap
        valid = (gap is not None and gap > 0 and
                 (t.min_frame is None or gap * 8.5 <= t.min_frame * 1.5))
        if valid:
            level = self._speed_level(gap)
            if not self.scl_auto:
                # 固定設定：只用來檢查設定值與波形是否相符
                if not self.scl_warned and abs(level - self.fixed_period) > 0.25 * self.fixed_period:
                    self.scl_warned = True
                    print(f'Warning: SCL setting {1e-3 / self.fixed_period:g}kHz, but transaction No.{self.count + 1} '
                          f'looks like {1e-3 / level:.0f}kHz; clock stretch values may be wrong. '
                          f'Set SCL frequency to 0 (auto detect).')
                return self.fixed_period
            return level
        if not self.scl_auto:
            return self.fixed_period
        if t.min_frame is not None:
            # 一個 frame 至少約 8.2T：取「不超過這個上限」的最慢已知速度等級
            limit = t.min_frame / 8.2
            known = [m for m, _ in self.speed_levels if m <= limit]
            return max(known) if known else t.min_frame / 8.5
        return self.fixed_period

    def _speed_level(self, gap):
        '''把 start_gap 歸入 (或新增) 一個速度等級，回傳該等級目前的平均值 (秒)。'''
        for level in self.speed_levels:
            mean, n = level
            if abs(gap - mean) <= 0.15 * mean:
                level[0] = (mean * n + gap) / (n + 1)
                level[1] = n + 1
                return level[0]
        self.speed_levels.append([gap, 1])
        return gap

    def _finish_transaction(self, stop_frame):
        '''
        收到 STOP 時呼叫：結算這筆交易的時間資訊、寫入輸出檔，
        並依目前模式回傳要顯示在波形上的 AnalyzerFrame (或 None)。
        '''
        t = self.transaction
        self.transaction = None
        if t is None or not t.phases:
            # 沒有 START 或沒有任何 address 的 STOP (例如 capture 從交易中間開始)，略過
            return None

        # ---- 計算時間 (單位 us) ----
        end_time = stop_frame.end_time
        # duration：這筆交易 START -> STOP
        duration = _us(end_time - t.start_time)
        # gap：上一筆 STOP -> 這筆 START；第一筆交易沒有前一筆，記為 0
        gap = _us(t.start_time - self.prev_stop_time) if self.prev_stop_time is not None else 0.0
        # period：上一筆 START -> 這筆 START；第一筆交易記為 0
        period = _us(t.start_time - self.prev_start_time) if self.prev_start_time is not None else 0.0
        # turnaround：WriteRead 中，寫入階段最後一個 byte 結束 -> repeated START
        # (可看出 master 在寫完 register 後多久才開始讀)
        turnaround = 0.0
        if t.kind == KIND_WRITE_READ and t.repeated_start_time is not None:
            turnaround = _us(t.repeated_start_time - t.phases[0]['last_end'])

        # clock stretch：最後一個 byte 之後到 STOP 之前 (③)，正常約 1.5T (low + setup)
        if t.last_byte_end is not None:
            t.add_segment(_seconds(stop_frame.start_time - t.last_byte_end), 1.5)
        scl_period = self._period_for(t)
        t.compute_stretch(scl_period)
        scl_khz = round(1e-3 / scl_period, 1)
        stretch_total = round(t.stretch_total * 1e6, 3)
        stretch_max = round(t.stretch_max * 1e6, 3)

        # 記錄這筆的 START / STOP，給下一筆交易計算 gap / period 用
        self.prev_start_time = t.start_time
        self.prev_stop_time = end_time
        self.count += 1

        # 轉成顯示用字串
        addr = f'0x{t.address:02X}' if t.address is not None else '--'
        cmd = t.cmd_id
        cmd_id = f'0x{cmd:02X}' if cmd is not None else '--'
        write_data = _hex_list(t.write_data)
        read_data = _hex_list(t.read_data)

        # ---- 寫入輸出檔 (所有模式都會寫) ----
        if self.file:
            if self.first_start_time is None:
                self.first_start_time = t.start_time
            # RelStart：相對於第一筆交易的開始時間 (秒)
            rel_start = _seconds(t.start_time - self.first_start_time)
            self.file.write(f'{self.count},{t.kind},{addr},{cmd_id},{rel_start:.9f},{duration},{gap},{period},'
                            f'{turnaround},{stretch_total},{stretch_max},{t.stretch_count},'
                            f'{write_data},{read_data},{t.addr_nack},{scl_khz}\n')
            self.file.flush()

        # ---- 依模式產生波形上的 frame ----
        if self.mode == MODE_DIAGNOSIS:
            # Diagnosis-Mode：hi2c 格式，data 依序列出寫入 byte 再接讀取 byte
            data = write_data if t.kind == KIND_WRITE else ' '.join(x for x in (write_data, read_data) if x)
            return AnalyzerFrame('hi2c', t.start_time, end_time, {
                'address': addr,
                'data': data,
                'count': len(t.write_data) + len(t.read_data),
            })
        if self.mode == MODE_CAPTURE:
            # Capture-Mode：frame 涵蓋整筆交易 (START -> STOP)，type 即為交易類型，
            # 以下欄位都會出現在 Logic2 Data Table 中，可排序 / 搜尋 / 匯出
            return AnalyzerFrame(t.kind, t.start_time, end_time, {
                'addr': addr,                       # slave address，例如 0x12
                'cmd_id': cmd_id,                   # Cmd ID (第一個 data byte)，例如 0x20
                'duration_us': duration,            # 交易長度
                'gap_us': gap,                      # 與前一筆的閒置間隔
                'period_us': period,                # 與前一筆的週期
                'turnaround_us': turnaround,        # WriteRead 寫->讀轉換時間 (其他類型為 0)
                'stretch_total_us': stretch_total,  # clock stretch 累計時間 (估算)
                'stretch_max_us': stretch_max,      # 單次最長 clock stretch (估算)
                'stretch_count': t.stretch_count,   # clock stretch 次數
                'write_data': write_data,           # 寫入的 byte
                'read_data': read_data,             # 讀回的 byte
                'write_len': len(t.write_data),     # 寫入 byte 數
                'read_len': len(t.read_data),       # 讀取 byte 數
                'addr_nack': t.addr_nack,           # address 是否 NACK
            })
        # Update-Mode：目前不輸出 frame
        return None

    # ------------------------------------------------------------------- decode
    def decode(self, frame: AnalyzerFrame):
        '''
        Logic2 會把 I2C Analyzer 解出的每個 frame 依時間順序丟進來。
        I2C Analyzer 的 frame type 有：start / address / data / stop。

        這裡只負責「收集」，直到收到 stop 才結算整筆交易並回傳結果；
        其餘 frame 一律回傳 None (不在波形上產生輸出)。
        '''
        if frame.type == 'start':
            if self.transaction is None:
                # 一般 START：開始一筆新交易
                self.transaction = _Transaction(frame.start_time)
            else:
                t = self.transaction
                if t.repeated_start_time is None:
                    # 交易尚未 STOP 又收到 START = repeated START (WriteRead 的寫讀切換點)
                    # 只記錄第一個 repeated START
                    t.repeated_start_time = frame.start_time
                # clock stretch：最後一個 byte 之後到 repeated START 之前 (③)，正常約 1.5T (low + setup)
                if t.last_byte_end is not None:
                    t.add_segment(_seconds(frame.start_time - t.last_byte_end), 1.5)
                    t.last_byte_end = None   # Sr 後的 address 不再跟前一個 byte 比較間隔

        elif frame.type in ('address', 'data'):
            if self.transaction is None:
                if frame.type == 'data':
                    return None
                # capture 從交易中間開始、漏掉 START 的情況，以 address 時間當作交易開始
                self.transaction = _Transaction(frame.start_time)
            t = self.transaction

            # clock stretch ②：上一個 byte 的 ACK 之後到這個 byte 開始，正常約 0.5T
            if t.last_byte_end is not None:
                t.add_segment(_seconds(frame.start_time - t.last_byte_end), 0.5)
            # clock stretch ①：這個 byte frame 內 (第 8 bit 之後、ACK 之前)，正常 frame 長度約 8.5T
            frame_len = _seconds(frame.end_time - frame.start_time)
            t.add_segment(frame_len, 8.5)
            if t.min_frame is None or frame_len < t.min_frame:
                t.min_frame = frame_len
            if frame.type == 'address' and t.start_gap is None and not t.phases:
                t.start_gap = _seconds(frame.start_time - t.start_time)
            t.last_byte_end = frame.end_time

            if frame.type == 'address':
                t.add_address(frame)
            else:
                t.add_data(frame)

        elif frame.type == 'stop':
            # STOP：結算並回傳這筆交易的 frame
            return self._finish_transaction(frame)

        return None

# =====================================================================================
#  CPU Load Capture (fork from CPU load analyzer)
# =====================================================================================
#  用途：
#    獲取 CPU 加載時間、最大加載、最小加載、平均加載、加載時間範圍
# =====================================================================================
from saleae.range_measurements import DigitalMeasurer

AVG_CPU_LOAD = 'cpu_load_avg'
MAX_CPU_LOAD = 'cpu_load_max'
MIN_CPU_LOAD = 'cpu_load_min'
MAX_TIMESTAMP = 'ts_max'
MIN_TIMESTAMP = 'ts_min'
CPU_LOAD_PERIOD = 1e-9

class CpuLoadMeasurer(DigitalMeasurer):
    supported_measurements = [AVG_CPU_LOAD, MAX_CPU_LOAD, MIN_CPU_LOAD, MAX_TIMESTAMP, MIN_TIMESTAMP]
    # Initialize your measurement extension here
    # Each measurement object will only be used once, so feel free to do all per-measurement initialization here
    def __init__(self, requested_measurements):
        super().__init__(requested_measurements)
        self.last_transition_time = None
        self.first_transition_time = None
        self.first_transition_type = None
        self.total_high_pulse_length = None
        self.total_low_pulse_length = None
        self.high_pulse_length = None
        self.low_pulse_length = None

        self.local_cpu_load_max = 0.0
        self.local_cpu_load_min = 100.0
        self.local_cpu_load_sum = 0.0
        self.local_cpu_load_num = 0.0
        self.max_ts = None
        self.min_ts = None
        self.td = 0.0

        self.partial_pulses = []

    # This method will be called one or more times per measurement with batches of data
    # data has the following interface
    #   * Iterate over to get transitions in the form of pairs of `Time`, Bitstate (`True` for high, `False` for low)
    # `Time` currently only allows taking a difference with another `Time`, to produce a `float` number of seconds
    def process_data(self, data):
        for t, bitstate in data:
            # Find the first transition type and time
            if self.first_transition_time == None:
                if bitstate:
                    self.first_transition_time = t
                    self.last_transition_time = t
                    self.first_transition_type = bitstate
                continue

            # Measure the length of the last pulse and save the current transition time for the next cycle
            if bitstate:
                self.low_pulse_length = t - self.last_transition_time
            else:
                self.high_pulse_length = t - self.last_transition_time
            self.last_transition_time = t

            # Measure sum of high and low pulses
            if bitstate == self.first_transition_type:
                # Check if our variable tallies are still valid, since we may be working on the next batch of data with variables reset
                self.partial_pulses.append([t, self.high_pulse_length, self.low_pulse_length])
                if ((self.total_high_pulse_length == None) and (self.total_low_pulse_length == None)):
                    self.total_high_pulse_length = self.high_pulse_length
                    self.total_low_pulse_length = self.low_pulse_length
                else:
                    # Now that entire period is complete, tally up the second pulse length
                    self.total_high_pulse_length += self.high_pulse_length

                    # Now that entire period is complete, tally up the first pulse length
                    self.total_low_pulse_length += self.low_pulse_length



                if float(t - self.first_transition_time) > CPU_LOAD_PERIOD:
                # Indexing starts from 1 because of trim the first sample after dt < CPU_LOAD_PERIOD
                    trim_idx = 0
                    partial_sum_high = 0.0
                    partial_sum_low = 0.0

                    for pulse_t, pulse_high, pulse_low in self.partial_pulses:
                        if float(t - pulse_t) > CPU_LOAD_PERIOD:
                            trim_idx += 1
                        else:
                            break

                    self.partial_pulses = self.partial_pulses[trim_idx:]
                    for pulse_t, pulse_high, pulse_low in self.partial_pulses:
                        partial_sum_high += float(pulse_high)
                        partial_sum_low += float(pulse_low)

                    # local_cpu_load = 100 * partial_sum_high / ((partial_sum_high + partial_sum_low) if partial_sum_high < CPU_LOAD_PERIOD else CPU_LOAD_PERIOD)
                    local_cpu_load = 100 * partial_sum_high / (partial_sum_high + partial_sum_low)
                    # local_cpu_load = 100 * partial_sum_high / CPU_LOAD_PERIOD
                    if self.local_cpu_load_max < local_cpu_load:
                        self.local_cpu_load_max = local_cpu_load
                        self.max_ts = t
                    if self.local_cpu_load_min - 1e-6 > local_cpu_load:
                        self.local_cpu_load_min = local_cpu_load
                        self.min_ts = t
                    self.local_cpu_load_num += 1
                    self.local_cpu_load_sum += local_cpu_load

    # This method is called after all the relevant data has been passed to `process_data`
    # It returns a dictionary of the request_measurements values
    def measure(self):
        values = {}

        if AVG_CPU_LOAD in self.requested_measurements:
            # At least one full period is needed to calculate average CPU load
            if self.total_low_pulse_length is not None:
                # If first transition type was a rising edge (i.e. boolean TRUE), then the CPU load will be the
                # total first pulse type length divided by the total length of all complete periods combined
                values[AVG_CPU_LOAD] = 100 * (float(self.total_high_pulse_length) / float(self.total_high_pulse_length + self.total_low_pulse_length))

        if self.local_cpu_load_max != 0.0:
            if MAX_CPU_LOAD in self.requested_measurements:
                values[MAX_CPU_LOAD] = self.local_cpu_load_max
            if MAX_TIMESTAMP in self.requested_measurements:
                values[MAX_TIMESTAMP] = float(self.max_ts - self.first_transition_time)
        if self.local_cpu_load_min != 100.0:
            if MIN_CPU_LOAD in self.requested_measurements:
                values[MIN_CPU_LOAD] = self.local_cpu_load_min
            if MIN_TIMESTAMP in self.requested_measurements:
                values[MIN_TIMESTAMP] = float(self.min_ts - self.first_transition_time)

        return values