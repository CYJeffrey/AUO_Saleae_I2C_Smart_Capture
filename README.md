
  # I2C Smart Capture
  
## Getting started

Ver.00.02
1. Only suitable for SGM 30.45 diagnostic use.
2. PASS will result: dignositic 0x1C check = PASS  b'\x00'
3. FAIL will result: dignositic 0x1C check = FAIL  b'\xXX'
4. You Can find total result by search data table with key work : "FAIL"
5. Enjoy your debugging.
  
Ver.00.03
1. Export all i2c command period to local path: D:/total_periods.txt

Ver.00.04
1. Modify txt file output format.

Ver.00.05
1. Fix create file bug.
2. Fix file write issue.

Ver.01.00
1. Capture-Mode: one frame per I2C transaction, classified as I2C_Write / I2C_Read / I2C_WriteRead
   (repeated START). Each frame carries:
   - duration_us   : START -> STOP of this transaction
   - gap_us        : previous STOP -> this START (bus idle interval)
   - period_us     : previous START -> this START
   - turnaround_us : (WriteRead only) last write byte end -> repeated START
   - cmd_id        : Cmd ID = first data byte of the transaction
                     (Write/WriteRead: first write byte, Read: first read byte)
   - addr / write_data / read_data / write_len / read_len / addr_nack
   Filter the Logic2 data table by type (e.g. "I2C_WriteRead") to look at one kind only.
2. Output file is set by the string setting (empty = D:\total_periods.txt) and is written as CSV:
   No,Type,Addr,CmdID,RelStart(s),Duration(us),Gap(us),Period(us),Turnaround(us),
   StretchTotal(us),StretchMax(us),StretchCount,WriteData,ReadData,AddrNACK,SCL(kHz)
3. File is opened once and flushed per transaction (no more re-open on every frame).
4. Clock stretch per transaction (estimated from I2C frame timing):
   - stretch_total_us / stretch_max_us / stretch_count
   - "SCL frequency kHz" = 0 (default): SCL is auto-detected per transaction from the
     START -> first bit interval (about 1T, cannot be stretched by the slave). Buses where the
     master switches speed per command (e.g. 400 kHz and 100 kHz mixed) are handled.
     The SCL used for each transaction is written to the SCL(kHz) column.
     A value > 0 forces a fixed SCL; a warning is printed if the waveform disagrees.
     Stretch is the SCL low
     time beyond nominal at: inside a byte before ACK, between bytes after ACK, and before
     STOP / repeated START. Only excess > 0.5 * SCL period is counted.
5. export_excel.py: convert the HLA CSV output into an Excel report (run after the HLA finishes,
   with the PC's Python + openpyxl, not Logic2's Python):
       pip install openpyxl
       python export_excel.py                          # D:\total_periods.txt -> D:\total_periods.xlsx
       python export_excel.py <input.txt> -o <output.xlsx>
   Sheets:
   - Summary   : one row per Type + CmdID:
                 Type,CmdID,次數,Duration(P95),Duration(Max),Duration(Min),
                 StretchSingle(P95),StretchSingle(Max),StretchSingle(Min),標準差,
                 StretchTotal(P95),StretchTotal(Max),StretchTotal(Min)
                 (StretchSingle = longest single stretch per transaction,
                  StretchTotal = summed stretch per transaction,
                  標準差 = sample std-dev of StretchSingle)
   - By Type   : count + min / avg / max / P99 of duration, gap, period, turnaround, stretch
   - By Cmd ID : same, grouped by type + Cmd ID
   - Anomaly   : rare Cmd IDs (<= 2 times), duration / stretch outliers (> 3 sigma and > 5 %
                 from the Cmd average), address NACK
   - Raw       : every transaction, with filter and frozen header
   - Info      : source file, transaction count, capture length, anomaly count