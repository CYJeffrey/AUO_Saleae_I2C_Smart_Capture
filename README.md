# I2C Smart Capture (IIC Latency Capture)

Saleae Logic2 擴充套件，包含兩個功能：

| 擴充名稱 | 類型 | 用途 |
|---|---|---|
| **IIC Latency Capture** | High Level Analyzer (HLA) | 把 I2C Analyzer 的 frame 組成完整交易，量測每筆 Write / Read / WriteRead 的時間、Cmd ID 與 clock stretch，並輸出 CSV |
| **CPU Load Capture** | Digital Measurement | 以一個數位訊號的 high 時間比例計算 CPU 負載 (平均 / 最大 / 最小與發生時間) |

另附 `export_excel.py`，把 HLA 輸出的 CSV 轉成 Excel 彙整報表。

---

## 目錄

- [檔案結構](#檔案結構)
- [安裝](#安裝)
- [IIC Latency Capture (HLA)](#iic-latency-capture-hla)
  - [設定](#設定)
  - [模式](#模式)
  - [交易分類與 Cmd ID](#交易分類與-cmd-id)
  - [時間定義](#時間定義)
  - [Clock Stretch](#clock-stretch)
  - [SCL 自動偵測](#scl-自動偵測)
  - [輸出檔 (CSV)](#輸出檔-csv)
- [export_excel.py (Excel 彙整報表)](#export_excelpy-excel-彙整報表)
- [CPU Load Capture](#cpu-load-capture)
- [準確度與限制](#準確度與限制)
- [版本紀錄](#版本紀錄)

---

## 檔案結構

| 檔案 | 說明 |
|---|---|
| `extension.json` | Logic2 擴充套件描述檔 (名稱、版本、entry point、measurement metrics) |
| `HighLevelAnalyzer.py` | HLA (`Hla`) 與 CPU Load 量測 (`CpuLoadMeasurer`) 的實作 |
| `export_excel.py` | 在電腦上執行的 CSV → Excel 轉換與統計工具 |

## 安裝

1. Logic2 → 右側 **Extensions** 面板 → 右上角 `⋮` → **Load Existing Extension...**
2. 選擇本專案的 `extension.json`。
3. 修改 `HighLevelAnalyzer.py` 後，需在 Extensions 面板重新載入本擴充 (或移除後重新加入 HLA) 才會套用新程式。

---

## IIC Latency Capture (HLA)

使用方式：

1. 先加入 Logic2 內建的 **I2C** Analyzer，設定正確的 SDA / SCL 通道。
2. 再加入 **IIC Latency Capture**，Input Analyzer 選擇上一步的 I2C Analyzer。
3. 依需求調整下列設定。有設定 Output file 時，分析完成後輸出檔即為完整的交易清單。

### 設定

| 設定 | 預設 | 說明 |
|---|---|---|
| Output file | 空白 = **不輸出檔案** | 輸出 CSV 路徑，例如 `D:\total_periods.txt`。資料夾不存在會自動建立；留空或無法開檔時 HLA 仍正常執行，只是不寫檔 (frame 照常顯示在波形與 Data Table) |
| Mode | `Capture-Mode` | 見 [模式](#模式) |
| SCL frequency kHz | `0` = 自動偵測 | 推算 clock stretch 用的 SCL 頻率。**建議維持 0**，見 [SCL 自動偵測](#scl-自動偵測) |

> 透過 MCP / Automation API 加入 HLA 時，設定的 key 是變數名稱：
> `my_string_setting` (Output file)、`my_choices_setting` (Mode)、`my_number_setting` (SCL)。

### 模式

| 模式 | 波形上的輸出 | 寫檔 (有設定 Output file 時) |
|---|---|---|
| **Capture-Mode** | 每筆交易一個 frame，type 為 `I2C_Write` / `I2C_Read` / `I2C_WriteRead`，附帶下表欄位 | ✔ |
| **Diagnosis-Mode** | 每筆交易一個 `hi2c` frame，顯示 address 與所有 data byte | ✔ |
| **Update-Mode** | 保留，不輸出 frame | ✔ |

Capture-Mode frame 欄位 (可在 Logic2 Data Table 中排序 / 搜尋 / 匯出)：

| 欄位 | 說明 |
|---|---|
| `addr` | 7-bit slave address |
| `cmd_id` | Cmd ID (見下節) |
| `duration_us` / `gap_us` / `period_us` / `turnaround_us` | 見 [時間定義](#時間定義) |
| `stretch_total_us` / `stretch_max_us` / `stretch_count` | 見 [Clock Stretch](#clock-stretch) |
| `write_data` / `read_data` / `write_len` / `read_len` | 寫入 / 讀回的 byte (hex) 與長度 |
| `addr_nack` | 任何一個 address 沒有被 ACK 即為 True |

在 Data Table 搜尋 type (例如 `I2C_WriteRead`) 或 `cmd_id` (例如 `0x20`) 即可只看同一類交易。

### 交易分類與 Cmd ID

一筆交易 = START 到 STOP。每遇到一個 address frame 開始一個「階段」：

| 類型 | 條件 | Cmd ID |
|---|---|---|
| `I2C_Write` | 全部階段都是寫入 | 第一個寫入 byte |
| `I2C_Read` | 全部階段都是讀取 | 第一個讀回 byte |
| `I2C_WriteRead` | 寫入 → repeated START → 讀取 | 第一個寫入 byte (Sr 之前) |
| `I2C_Other` | 其他組合 | 第一個 data byte |

沒有任何 data byte 的交易，Cmd ID 顯示為 `--`。

### 時間定義

```
        前一筆交易                          這一筆交易
    |S ... P|                         |S  Addr(W) Data.. Sr  Addr(R) Data.. P|
    ^       ^                         ^                ^ ^                   ^
    |       |<-------- gap ---------->|                | |                   |
    |<------------ period ----------->|                |-| turnaround        |
                                      |<------------- duration ------------->|

    S = START, Sr = repeated START, P = STOP
```

| 項目 | 定義 (單位 µs) |
|---|---|
| duration | 這筆 START → STOP |
| gap | 前一筆 STOP → 這筆 START (bus 閒置時間)；第一筆為 0 |
| period | 前一筆 START → 這筆 START (交易週期)；第一筆為 0 |
| turnaround | (僅 WriteRead) 寫入階段最後一個 byte 結束 → repeated START |

### Clock Stretch

HLA 只拿得到 I2C Analyzer 的 frame 起訖時間，拿不到原始 SCL 波形，因此以 SCL 週期 T 推算「比正常多出來的 SCL low 時間」：

```
        |<-- address / data frame -->|          |<-- 下一個 frame ...
        | b7 b6 ... b0 [stretch①] ACK|[stretch②]| b7 ...
                                     ^          ^
                                   frame end    next frame start
```

| 位置 | 多出來的時間 = |
|---|---|
| ① byte frame 內 (第 8 bit 之後、ACK 之前) | frame 長度 − 8.5T |
| ② frame 之間 (ACK 之後、下一個 byte 之前) | 間隔 − 0.5T |
| ③ 最後一個 byte 之後、STOP / repeated START 之前 | 間隔 − 1.5T |

- 每一段多出來的時間 **大於 0.5T** 才算一次 clock stretch (濾掉 duty / 量測誤差)。
- 每筆交易輸出：
  - `stretch_total_us`：所有 clock stretch 的累計時間
  - `stretch_max_us`：單次最長的 clock stretch (Excel 報表中稱 StretchSingle)
  - `stretch_count`：clock stretch 次數
- ③ 中 repeated START 前的 SCL low 也算 clock stretch，因此對 WriteRead 而言
  **Sr 前那段 stretch = Turnaround − 1.5T**。兩者量的是同一段時間：
  Turnaround 是整段長度 (含正常協定時間，隨 SCL 速度而變)，stretch 只算超出正常的部分，
  不同 SCL 速度的命令之間比較時用 stretch 較公平。

**為什麼 ③ 用 1.5T**

frame 結束點是 ACK 的 SCL 下降，到 STOP / Sr 之間正常有「SCL low」+「SCL 拉高後到 SDA 動作的 setup 時間」。
50% duty 理想值為 1T，但實測 master 落在 1.0T ~ 1.57T：

| 實測 SCL | 正常 SCL low | setup | 合計 |
|---|---|---|---|
| 770 kHz | 0.96 µs ≈ 0.74T | ≈ 0.83T | ≈ 1.57T |
| 390 kHz | 1.6 ~ 1.76 µs ≈ 0.69T | 1.6 µs ≈ 0.63T | ≈ 1.32T |
| 95 kHz | 5.28 µs ≈ 0.5T | ≈ 0.5T | ≈ 1.0T |

取 1.5T 偏保守：寧可略為低估，也不把正常時間誤判成 stretch (用 1T 時 770 kHz capture 有 427 / 721 筆次數誤判)。
代價是 duty 接近 50% 的 master 在 ③ 會固定少算約 0.5T，屬固定偏差，不影響標準差與筆與筆之間的比較。

### SCL 自動偵測

`SCL frequency kHz = 0` (預設) 時，**每筆交易各自判斷 SCL 週期**：

- 依據「START → 第一個 address frame 開始」的間隔 (START hold ≈ 0.5T + SCL low ≈ 0.5T，合計約 1T)。
  這一段 slave 無法拉長，比常含有 stretch 的 frame 長度可靠。
  實測：770 kHz → 1.2 ~ 1.32 µs、390 kHz → 2.56 µs、95 kHz → 10.5 µs。
- 相近 (±15%) 的間隔歸為同一個「速度等級」取平均，降低單筆量測誤差。
- master 依命令切換速度 (例如大部分命令 390 kHz、某個命令 95 kHz) 也能各自正確推算。
- 間隔不合理時 (capture 從交易中間開始沒有 START、glitch 造成的超長間隔)，改用這筆交易最短的 frame 推回 T。
- 每筆交易實際使用的 SCL 頻率寫在輸出檔的 `SCL(kHz)` 欄位，可用來確認偵測結果。

設定 **大於 0** 時所有交易都用固定值；若波形與設定值相差超過 25%，會在 Logic2 HLA Terminal 印出一次警告：

```
Warning: SCL setting 100kHz, but transaction No.1 looks like 390kHz; clock stretch values may be wrong. Set SCL frequency to 0 (auto detect).
```

> ⚠ 固定值設錯的影響很大：例如實際 390 kHz 卻設 100 kHz，T 被高估 4 倍，
> byte 內 (①) 的 stretch 幾乎全部漏算 (WriteRead 0x00 實測 430 µs / 13 次，只算出 147 µs / 4 次)。

### 輸出檔 (CSV)

只有在 Output file 設定了路徑時才會輸出。HLA 初始化時開檔 (覆寫舊內容)，每完成一筆交易寫一行並 flush，Logic2 未正常結束 HLA 時資料也不會遺失。
檔案開頭有 4 行版本標頭，之後為 CSV：

```
/******************
*I2C Smart Capture*
*****Ver.01.01*****
******************/
No,Type,Addr,CmdID,RelStart(s),Duration(us),Gap(us),Period(us),Turnaround(us),StretchTotal(us),StretchMax(us),StretchCount,WriteData,ReadData,AddrNACK,SCL(kHz)
1,I2C_Write,0x71,0x02,0.000000000,346.4,0.0,0.0,0.0,203.52,37.44,7,02 00 00 14 0E,,False,390.6
```

| 欄位 | 說明 |
|---|---|
| No | 交易序號 (從 1 開始) |
| Type | `I2C_Write` / `I2C_Read` / `I2C_WriteRead` / `I2C_Other` |
| Addr | 7-bit slave address |
| CmdID | Cmd ID |
| RelStart(s) | 相對於第一筆交易 START 的時間 (秒) |
| Duration / Gap / Period / Turnaround (us) | 見 [時間定義](#時間定義) |
| StretchTotal / StretchMax (us), StretchCount | 見 [Clock Stretch](#clock-stretch) |
| WriteData / ReadData | 寫入 / 讀回 byte (hex，空白分隔) |
| AddrNACK | address 未被 ACK |
| SCL(kHz) | 這筆交易推算 stretch 所用的 SCL 頻率 |

---

## export_excel.py (Excel 彙整報表)

在 **電腦上的 Python** 執行 (不是 Logic2 內建的 Python)，需要 openpyxl：

```powershell
pip install openpyxl
```

```powershell
python export_excel.py
```

```powershell
python export_excel.py <輸入檔.txt> -o <輸出檔.xlsx>
```

- 不帶參數：讀 `D:\total_periods.txt`，輸出 `D:\total_periods.xlsx`。
- 請等 HLA 分析完成再執行 (HLA 執行中仍會持續寫檔；寫到一半的最後一行會被略過)。
- 輸出的 xlsx 正被 Excel 開啟時會提示先關閉檔案。

產生的工作表：

| 工作表 | 內容 |
|---|---|
| **Summary** | 依 Type + CmdID 一組一列 (格式見下表)，標題列與前三欄固定、可篩選 |
| **By Type** | 依交易類型：筆數，以及 Duration / Gap / Period / Turnaround / Stretch 的 min / avg / max / P99 |
| **By Cmd ID** | 同上，依 Type + Cmd ID 分組 |
| **Anomaly** | 需要注意的交易 (條件見下) |
| **Raw** | 全部交易明細 (可篩選，標題列固定) |
| **Info** | 來源檔、交易總數、Capture 長度、需注意交易數 |

Summary 欄位：

| 欄位 | 說明 |
|---|---|
| Type, CmdID | 分類 |
| 次數 | 該組交易筆數 |
| Duration(P95 / Max / Min) | 交易長度 (µs) |
| StretchSingle(P95 / Max / Min) | 每筆交易單次最長 stretch，即 CSV 的 `StretchMax(us)` |
| 標準差 | StretchSingle 的樣本標準差 (同 Excel `STDEV.S`，只有 1 筆時為 0) |
| StretchTotal(P95 / Max / Min) | 每筆交易 stretch 累計，即 CSV 的 `StretchTotal(us)` |

P95 / P99 以線性內插計算 (同 Excel `PERCENTILE.INC`)。Gap / Period 不含第一筆交易，Turnaround 只統計 WriteRead。

Anomaly 判斷條件：

| 條件 | 參數 (可在檔案開頭調整) |
|---|---|
| 罕見命令：同一 Type + CmdID 出現次數 ≤ 2 | `RARE_CMD_MAX_COUNT` |
| Duration 或 StretchTotal 偏離同組平均超過 3σ，且偏離量 ≥ 平均值 5% (組內 ≥ 10 筆才判斷) | `OUTLIER_SIGMA`、`OUTLIER_MIN_RATIO`、`MIN_GROUP_FOR_OUTLIER` |
| Address NACK | — |

---

## CPU Load Capture

Logic2 的 Digital Measurement 擴充 (fork 自 CPU load analyzer)。
在波形上選取一段範圍 (Measurement)，對一個數位通道計算 high 時間比例，訊號 high 代表 CPU 忙碌。

| Metric | 說明 |
|---|---|
| Avg CPU Load (%) | 範圍內所有完整週期的 high 時間 / (high + low) |
| Max CPU Load (1ms / 10ms / 100ms) (%) | 該長度滑動視窗負載的最大值 |
| Min CPU Load (1ms / 10ms / 100ms) (%) | 該長度滑動視窗負載的最小值 |
| Max Load Time Position (1ms / 10ms / 100ms) (s) | 最大負載視窗的結束時間 (相對於範圍內第一個上升緣) |
| Min Load Time Position (1ms / 10ms / 100ms) (s) | 最小負載視窗的結束時間 |

視窗負載的計算方式：

- 以上升緣為週期邊界 (一個週期 = high + 接著的 low)，從範圍內第一個上升緣開始計算。
- 每到一個上升緣，把「結束於最近 W 秒內的完整週期」加總：負載 = Σhigh / Σ(high + low)。
- 量測範圍需大於 W，該視窗的 Max / Min 才會出現 (例如範圍只有 50 ms 時不會有 100 ms 的值)。
- 視窗長度定義在 `HighLevelAnalyzer.py` 的 `CPU_LOAD_WINDOWS`；修改時 `extension.json` 的 metrics 也要一起改。

**訊號是 low = 忙碌時**：用 100% 減去量測值，且最大 / 最小要對調：

| 想要的值 (low 忙碌) | 換算 |
|---|---|
| 平均負載 | 100 − Avg |
| 最大負載 / 發生時間 | 100 − **Min**，時間取 **Min** Load Time Position |
| 最小負載 / 發生時間 | 100 − **Max**，時間取 **Max** Load Time Position |

平均值完全相等；視窗值因週期邊界從上升緣變成下降緣，最多差一個週期的量 (以 100 µs 週期實測：1 ms 視窗差 ≤ 0.12%，10 / 100 ms 視窗差 ≤ 0.02%)。

---

## 準確度與限制

- Clock stretch 是由 frame 時間推算的 **估算值**；每段約有 ±(實際 duty 與 50% 的差) 的誤差。
- 驗證結果 (與原始 SCL 波形逐筆比對)：

  | Capture | 自動偵測 SCL | 結果 |
  |---|---|---|
  | 770 kHz (slave 0x12) | ≈ 831 kHz | 721 筆中 stretch 次數 1 筆不同；單次最大誤差 ≤ 0.5 µs；累計平均偏高約 5 µs |
  | 390 kHz / 95 kHz 混用 (slave 0x71) | 388 / 95 kHz | 各命令 stretch 次數全部吻合；390 kHz 單次誤差 ≤ 0.5 µs；95 kHz 的 ③ 固定少算約 0.5T (≈ 5 µs) |

- 從波形無法分辨是 master 或 slave 把 SCL 拉低，所有超出正常的 SCL low 都計為 clock stretch。
- bus 斷電或雜訊可能產生異常交易 (例如 address 0x00、長達數秒)，會出現在輸出中，可由 Anomaly 工作表找到。
- HLA 沒有「capture 結束」的 callback，最後一筆沒有 STOP 的交易不會輸出。

---

## 版本紀錄

版本號格式為 `Ver.XX.YY`，寫在 `HighLevelAnalyzer.py` 的 `VERSION` 與輸出檔表頭；
`extension.json` 的 `version` 對應為 `X.Y.Z`，第 3 位 `Z` 為測試過渡版本 (例如 Ver.01.01 = 1.1.0)。

### Ver.01.01
1. **SCL 自動偵測** (設定 0 為預設)：每筆交易依 START → 第一個 bit 的間隔判斷 SCL，支援 master 依命令切換速度；
   固定設定與波形不符時印出警告。
2. 輸出檔新增 `SCL(kHz)` 欄位。
3. Excel **Summary** 改為依 Type + CmdID 一組一列：次數、Duration / StretchSingle / StretchTotal 的 P95 / Max / Min 與 StretchSingle 標準差；
   原本的摘要資訊移到 **Info** 工作表。
4. 新增 **CPU Load Capture** (Digital Measurement)。
5. HLA 擴充名稱改為 **IIC Latency Capture**。
6. Output file 留空改為 **不輸出檔案** (原本留空會寫到 `D:\total_periods.txt`)。
7. CPU Load Capture 的 Max / Min 改為 1 ms / 10 ms / 100 ms 三種滑動視窗 (原本視窗 1 ns，等於逐週期計算)。

### Ver.01.00
1. Capture-Mode：每筆交易一個 frame，分類為 I2C_Write / I2C_Read / I2C_WriteRead，附 duration / gap / period / turnaround。
2. Cmd ID：每筆交易的第一個 data byte。
3. 輸出檔改為 CSV，可指定路徑；只開檔一次、每筆 flush。
4. 每筆交易的 clock stretch (累計、最大、次數)。
5. 新增 `export_excel.py`：CSV → Excel 彙整報表。

### Ver.00.05
1. Fix create file bug.
2. Fix file write issue.

### Ver.00.04
1. Modify txt file output format.

### Ver.00.03
1. Export all I2C command period to local path: `D:/total_periods.txt`

### Ver.00.02
1. Only suitable for SGM 30.45 diagnostic use.
2. PASS will result: diagnostic 0x1C check = PASS `b'\x00'`
3. FAIL will result: diagnostic 0x1C check = FAIL `b'\xXX'`
4. You can find total result by searching the data table with keyword: "FAIL"
