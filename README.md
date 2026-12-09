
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

Ver.00.06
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
   No,Type,Addr,CmdID,RelStart(s),Duration(us),Gap(us),Period(us),Turnaround(us),WriteData,ReadData,AddrNACK
3. File is opened once and flushed per transaction (no more re-open on every frame).