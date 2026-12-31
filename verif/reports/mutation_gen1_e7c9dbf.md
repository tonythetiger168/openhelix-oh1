# Mutation sanity check: generation 1 (e7c9dbf, superseded)

Kept for history. Produced by the old mutation_check.py, which counted any non-zero exit of
the regression as killed; generation 2 (`verif/mutation_report.md`) classifies from the logs.

| Mutant | File | Result | First detection |
|---|---|---|---|
| M1 SLTU compares signed | oh1_core.sv | killed | `84890.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 8329] wb_data[0]: dut=0x1 model=0x0` |
| M2 branch taken if ANY active lane agrees | oh1_core.sv | killed | `31010.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 2941] exec_pc: dut=0x1c0c model=0x1c04` |
| M3 stack-full check off by one | oh1_core.sv | killed | `1228600.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 16014] core_stk_ovf: dut=0x0 model=0x1` |
| M4 masked-off lanes also store | oh1_core.sv | killed | `30560.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 2896] dmem_wmask: dut=0xf model=0x2` |
| M5 vdot4 drops the accumulator | oh1_core.sv | killed | `8320.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 672] wb_data[0]: dut=0x0 model=0xffffffe3` |
| M6 IRQ_STAT write-1-to-clear inverted | oh1_axi_lite.sv | killed | `8930.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 733] irq: dut=0x1 model=0x0` |
| M7 imem writable while busy | oh1_axi_lite.sv | killed | `8380.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 678] bresp: dut=0x0 model=0x2` |
| M8 STATUS.done not masked by busy | oh1_axi_lite.sv | killed | `720.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 73] rdata: dut=0x5 model=0x4` |
| M9 SRAI decoded as SRLI | oh1_decode.sv | killed | `424240.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 12636] wb_data[0]: dut=0x7ffff model=0xffffffff` |
| M10 JALR divergence not flagged | oh1_core.sv | killed | `587320.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 3774] core_illegal: dut=0x0 model=0x1` |
| M11 TMC argument masked by lane 0's active bit | oh1_core.sv | killed | `79720.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 7812] exec_mask: dut=0x0 model=0xf` |
| M12 SYNC fetch-ahead ignores the LW stall | oh1_core.sv | killed | `[710000] %Error: oh1_core_sva.sv:222: Assertion failed in oh1_tb_top.u_core.u_core_sva.g_sync.a_fetch_next: 'assert' failed.` |
| B1 descending copy walks the source upwards | oh1_blt.sv | killed | `1069790.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 133] blt_mem_addr: dut=0xfd8 model=0xfd6` |
| B2 source row jump off by one | oh1_blt.sv | killed | `1069960.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 150] blt_mem_addr: dut=0xfd4 model=0xfd3` |
| B3 destination rows use the source pitch | oh1_blt.sv | killed | `1074240.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 578] blt_mem_addr: dut=0x253 model=0x255` |
| B4 colour key ignored | oh1_blt.sv | killed | `1073050.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 459] blt_mem_we: dut=0x1 model=0x0` |
| B5 fill writes the copy register | oh1_blt.sv | killed | `768200.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 2318] blt_mem_wdata: dut=0x0 model=0xa6ba839` |
| B6 write does not wait for the grant | oh1_blt.sv | killed | `1069840.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 138] blt_mem_we: dut=0x0 model=0x1` |
| B7 read data sampled one cycle early | oh1_blt.sv | killed | `[1069770000] %Error: oh1_blt_sva.sv:36: Assertion failed in oh1_tb_top.u_axi.u_blt.u_blt_sva.a_read_lat: 'assert' failed.` |
| B8 zero-height job runs | oh1_blt.sv | killed | `1797360.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 36058] blt_mem_addr: dut=0x373 model=0x315` |
| B9 job ends at the first word of the last row | oh1_blt.sv | killed | `1071990.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 353] blt_mem_req: dut=0x0 model=0x1` |
| B10 BitBLT registers writable while busy | oh1_axi_lite.sv | killed | `1069900.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 144] bresp: dut=0x0 model=0x2` |
| B11 no BitBLT done event | oh1_axi_lite.sv | killed | `1072170.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 371] irq: dut=0x0 model=0x1` |
| B12 STATUS.blt_busy stuck at 0 | oh1_axi_lite.sv | killed | `1069720.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 126] rdata: dut=0x0 model=0x10` |
| B13 BLT_SIZE height field misplaced | oh1_axi_lite.sv | killed | `753170.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 815] rdata: dut=0xaf8021f model=0xd7c021f` |
| B14 BLT_CTRL key bit taken from bit 3 | oh1_axi_lite.sv | killed | `749940.00ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 492] rdata: dut=0x0 model=0x4` |
| C1 wrap check ignores the source corner step | oh1_blt.sv | killed | `2294320.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 43902] blt_mem_req: dut=0x1 model=0x0` |
| C2 destination row-step wrap not accumulated | oh1_blt.sv | killed | `1307990.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 23953] blt_mem_req: dut=0x1 model=0x0` |
| C3 alias accepted in either direction | oh1_blt.sv | killed | `1382440.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 31398] blt_mem_req: dut=0x1 model=0x0` |
| C4 alias accepted with different pitches | oh1_blt.sv | killed | `1294980.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 22652] blt_mem_req: dut=0x1 model=0x0` |
| C5 alias accepted with pitch < width | oh1_blt.sv | killed | `2296970.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 44167] blt_mem_req: dut=0x1 model=0x0` |
| C6 touching spans counted as overlap | oh1_blt.sv | killed | `1754940.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 64032] blt_mem_req: dut=0x1 model=0x0` |
| C7 STATUS.blt_err not cleared by a start | oh1_axi_lite.sv | killed | `1295990.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 22753] rdata: dut=0x30 model=0x10` |
| C8 check corner adds a pitch instead of width - 1 | oh1_blt.sv | killed | `1069740.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 128] blt_mem_addr: dut=0xfab model=0xfac` |
| C10 STATUS.blt_err lags busy by a cycle | oh1_axi_lite.sv | killed | `1308000.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 23954] rdata: dut=0x4 model=0x24` |
| C9 single-row overlap exemption removed | oh1_blt.sv | killed | `2305310.01ns ERROR    ..lix-oh1/verif/tb/oh1_env.py(243) [uvm_test_top.env.sb]: [cyc 45001] blt_mem_req: dut=0x0 model=0x1` |
