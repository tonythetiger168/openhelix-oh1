// =============================================================================
// OpenHelix OH-1 AXI4-Lite + Core 整合驗證（tb/tb_axi_integration.sv）
// - AXI wrapper 連接真實 oh1_core（非 stub）
// - 流程：AXI 載入程式到 imem → 寫 CTRL start → 輪詢 STATUS done →
//         驗證 RF/dmem 結果與 tb_smoke 期望值一致
// =============================================================================
`timescale 1ns/1ps

module tb_axi_integration #(parameter int SYNC_MEM = 0);
  import oh1_pkg::*;

  logic clk;
  initial clk = 1'b0;
  always #5 clk = ~clk;
  logic rst_n;

  // AXI
  logic [31:0] awaddr; logic awvalid; logic awready;
  logic [31:0] wdata; logic [3:0] wstrb; logic wvalid; logic wready;
  logic [1:0] bresp; logic bvalid; logic bready;
  logic [31:0] araddr; logic arvalid; logic arready;
  logic [31:0] rdata; logic [1:0] rresp; logic rvalid; logic rready;

  // Core
  logic        core_start; logic [31:0] core_start_pc;
  logic        core_done, core_illegal;
  logic        irq;
  logic        mem_we; logic mem_is_imem; logic [31:0] mem_addr, mem_wdata, mem_rdata;
  logic [3:0]  mem_wstrb;
  logic        core_stk_ovf;
  // BitBLT word port (granted every cycle here)
  logic        blt_req, blt_we; logic [11:0] blt_addr; logic [31:0] blt_wdata, blt_rdata;

  // Core native memory interface
  logic [31:0] imem_addr, imem_rdata;
  logic        dmem_ren, dmem_wen;
  oh1_pkg::lane_mask_t dmem_wmask;   // per-lane store strobe
  logic [31:0] dmem_raddr [LANES], dmem_rdata [LANES];
  logic [31:0] dmem_waddr [LANES], dmem_wdata [LANES];
  logic        exec_valid; logic [31:0] exec_pc; lane_mask_t exec_mask, wb_lane_mask;
  logic        wb_valid; logic [4:0] wb_rd; logic [31:0] wb_data [LANES];

  // Memory model（與 tb_smoke 相同）
  logic [31:0] pmem [4096];
  logic [31:0] dmem [4096];

  if (SYNC_MEM != 0) begin : g_imem_sync
    always_ff @(posedge clk) imem_rdata <= pmem[imem_addr[31:2] & 32'hFFF];
  end else begin : g_imem_comb
    always_comb imem_rdata = pmem[imem_addr[31:2] & 32'hFFF];
  end
  for (genvar g = 0; g < LANES; g++) begin : g_dmem_rd
    if (SYNC_MEM != 0) begin : g_sync
      always_ff @(posedge clk) dmem_rdata[g] <= dmem[dmem_raddr[g][13:2] & 32'hFFF];
    end else begin : g_comb
      always_comb dmem_rdata[g] = dmem[dmem_raddr[g][13:2] & 32'hFFF];
    end
  end
  always_ff @(posedge clk) begin
    if (dmem_wen)
      for (int l = 0; l < LANES; l++)
        if (dmem_wmask[l]) dmem[dmem_waddr[l][13:2] & 32'hFFF] <= dmem_wdata[l];
    // AXI backdoor 寫入（mem_addr 已是 word index，與 core 的 [31:2] 一致）
    if (mem_we) begin
      for (int b = 0; b < 4; b++)
        if (mem_wstrb[b]) begin
          if (mem_is_imem) pmem[mem_addr & 32'hFFF][b*8 +: 8] <= mem_wdata[b*8 +: 8];
          else             dmem[mem_addr & 32'hFFF][b*8 +: 8] <= mem_wdata[b*8 +: 8];
        end
    end
  end
  assign mem_rdata = mem_is_imem ? pmem[mem_addr & 32'hFFF] : dmem[mem_addr & 32'hFFF];
  assign blt_rdata = dmem[blt_addr];
  always_ff @(posedge clk) if (blt_req && blt_we) dmem[blt_addr] <= blt_wdata;

  // DUTs
  oh1_axi_lite #(.LANES_P(LANES)) axi (
    .clk_i(clk), .rst_ni(rst_n),
    .awaddr_i(awaddr), .awvalid_i(awvalid), .awready_o(awready),
    .wdata_i(wdata), .wstrb_i(wstrb), .wvalid_i(wvalid), .wready_o(wready),
    .bresp_o(bresp), .bvalid_o(bvalid), .bready_i(bready),
    .araddr_i(araddr), .arvalid_i(arvalid), .arready_o(arready),
    .rdata_o(rdata), .rresp_o(rresp), .rvalid_o(rvalid), .rready_i(rready),
    .core_start_o(core_start), .core_start_pc_o(core_start_pc),
    .core_done_i(core_done), .core_illegal_i(core_illegal), .core_stk_ovf_i(core_stk_ovf),
    .irq_o(irq),
    .mem_we_o(mem_we), .mem_wstrb_o(mem_wstrb), .mem_is_imem_o(mem_is_imem),
    .mem_addr_o(mem_addr), .mem_wdata_o(mem_wdata), .mem_rdata_i(mem_rdata),
    .blt_mem_req_o(blt_req), .blt_mem_we_o(blt_we), .blt_mem_addr_o(blt_addr),
    .blt_mem_wdata_o(blt_wdata), .blt_mem_gnt_i(1'b1), .blt_mem_rdata_i(blt_rdata));

  oh1_core #(.LANES_P(LANES), .SYNC_MEM(SYNC_MEM)) core (
    .clk_i(clk), .rst_ni(rst_n),
    .start_i(core_start), .start_pc_i(core_start_pc),
    .imem_addr_o(imem_addr), .imem_rdata_i(imem_rdata),
    .dmem_ren_o(dmem_ren), .dmem_raddr_o(dmem_raddr), .dmem_rdata_i(dmem_rdata),
    .dmem_wen_o(dmem_wen), .dmem_wmask_o(dmem_wmask), .dmem_waddr_o(dmem_waddr), .dmem_wdata_o(dmem_wdata),
    .exec_valid_o(exec_valid), .exec_pc_o(exec_pc), .exec_mask_o(exec_mask),
    .wb_valid_o(wb_valid), .wb_rd_o(wb_rd), .wb_lane_mask_o(wb_lane_mask),
    .wb_data_o(wb_data), .done_o(core_done), .illegal_o(core_illegal), .stk_ovf_o(core_stk_ovf));

  // start 脈衝觀察旗標（non-blocking，不干擾任何握手）
  logic start_seen = 1'b0;
  always @(posedge clk) begin
    if (core_start) begin
      start_seen <= 1'b1;
      $display("[DBG] core_start RISE at t=%0t", $time);
    end
  end

  // Debug：core 執行觀測（三合一判死 monitor）
  logic done_d = 1'b0;
  int dbg_cyc = 0;
  always @(posedge clk) begin
    done_d <= core_done;
    dbg_cyc++;
    if (core.active_q && !core.done_q && dbg_cyc < 60)
      $display("[DBG] ACTIVE exec pc=%08x mask=%04b vld=%b", exec_pc, exec_mask, exec_valid);
    if (core_done && !done_d)
      $display("[DBG] core_done RISE at t=%0t", $time);
  end

  // AXI BFM（與 tb_axi_smoke 相同，修正版）
  task axi_write(input [31:0] addr, input [31:0] data);
    begin
      @(negedge clk);
      awaddr = addr; awvalid = 1;
      wdata = data; wstrb = 4'hF; wvalid = 1;
      @(posedge clk);
      @(negedge clk);
      awvalid = 0; wvalid = 0;
      wait (bvalid === 1'b1);
      @(negedge clk); bready = 1;
      @(posedge clk); #1;
      @(negedge clk); bready = 0;
      wait (awready === 1'b1);
    end
  endtask

  task axi_read(input [31:0] addr, output [31:0] data);
    begin
      @(negedge clk);
      araddr = addr; arvalid = 1;
      @(posedge clk);
      @(negedge clk);
      arvalid = 0;
      wait (rvalid === 1'b1);
      @(posedge clk); #2 data = rdata;
      @(negedge clk); rready = 1;
      @(posedge clk); #1;
      @(negedge clk); rready = 0;
      wait (arready === 1'b1);
    end
  endtask

  // Smoke program（與 tb_smoke 相同）
  logic [31:0] smoke_prog [15];
  function automatic void load_smoke();
    smoke_prog[0]  = enc_itype(I_CSRR, 5'd1, 5'd0, CSR_TID);
    smoke_prog[1]  = enc_split(5'd1, 12'd6);
    smoke_prog[2]  = enc_itype(I_ADDI, 5'd2, 5'd0, 12'd99);
    smoke_prog[3]  = enc_custom3(F3_JOIN, 5'd0, 5'd0);
    smoke_prog[4]  = enc_itype(I_ADDI, 5'd2, 5'd0, 12'd20);
    smoke_prog[5]  = enc_custom3(F3_JOIN, 5'd0, 5'd0);
    smoke_prog[6]  = enc_itype(I_SLLI, 5'd6, 5'd1, 12'd2);
    smoke_prog[7]  = enc_sw(5'd1, 5'd6, 12'd64);
    smoke_prog[8]  = enc_itype(I_LW, 5'd3, 5'd6, 12'd64);
    smoke_prog[9]  = enc_btype(I_BEQ, 5'd1, 5'd0, 12'd4);
    smoke_prog[10] = enc_itype(I_ADDI, 5'd4, 5'd0, 12'd7);
    smoke_prog[11] = enc_btype(I_BEQ, 5'd0, 5'd0, 12'd4);
    smoke_prog[12] = enc_itype(I_ADDI, 5'd5, 5'd0, 12'd111);
    smoke_prog[13] = enc_itype(I_ADDI, 5'd5, 5'd0, 12'd99);
    smoke_prog[14] = enc_custom3(F3_TEXIT, 5'd0, 5'd0);
  endfunction

  // Divergent-store program: lane 0 stores 0x55 at byte 128, lanes 1..3 masked off
  logic [31:0] div_prog [10];
  function automatic void load_div_store();
    div_prog[0] = enc_itype(I_CSRR,  5'd1, 5'd0, CSR_TID);   // x1 = tid
    div_prog[1] = enc_itype(I_SLTIU, 5'd8, 5'd1, 12'd1);     // x8 = (tid == 0)
    div_prog[2] = enc_itype(I_SLLI,  5'd6, 5'd1, 12'd2);     // x6 = tid*4
    div_prog[3] = enc_itype(I_ADDI,  5'd7, 5'd0, 12'h55);    // x7 = 0x55
    div_prog[4] = enc_split(5'd8, 12'd6);                     // else at +12 bytes (idx 7)
    div_prog[5] = enc_sw(5'd7, 5'd6, 12'd128);                // then: sw x7, 128(x6)
    div_prog[6] = enc_custom3(F3_JOIN, 5'd0, 5'd0);
    div_prog[7] = enc_itype(I_ADDI,  5'd0, 5'd0, 12'd0);      // else: nop
    div_prog[8] = enc_custom3(F3_JOIN, 5'd0, 5'd0);
    div_prog[9] = enc_custom3(F3_TEXIT, 5'd0, 5'd0);
  endfunction

  int errors = 0;
  logic [31:0] rd;

  initial begin
    // Reset
    rst_n = 0;
    awvalid = 0; wvalid = 0; bready = 0; arvalid = 0; rready = 0;
    repeat (6) @(posedge clk);
    rst_n = 1;
    repeat (2) @(posedge clk);

    // 準備程式陣列
    load_smoke();
    for (int i = 0; i < 4096; i++) begin pmem[i] = '0; dmem[i] = '0; end

    // 透過 AXI 載入程式到 imem
    for (int i = 0; i < 15; i++) begin
      $display("[DBG] loading pmem[%0d] = %08x", i, smoke_prog[i]);
      axi_write(32'h1000_0000 + i*4, smoke_prog[i]);
    end

    // 驗證 imem 載入正確（讀回第一個和最後一個）
    axi_read(32'h1000_0000, rd);
    $display("[DBG] readback imem[0] = %08x", rd);
    if (rd !== smoke_prog[0]) begin $display("[TB_AXI_INT] FAIL: imem[0] rd=%08x exp=%08x", rd, smoke_prog[0]); errors++; end
    axi_read(32'h1000_0038, rd);
    if (rd !== smoke_prog[14]) begin $display("[TB_AXI_INT] FAIL: imem[14] rd=%08x exp=%08x", rd, smoke_prog[14]); errors++; end

    // Start（non-blocking 觀察，不干擾握手）
    begin
      automatic logic saw_start = 0;
      // 觀察區塊：每 posedge 檢查（獨立 always 不行在 task 內，用旗標+延後檢查）
      axi_write(32'h00, 32'h0000_0001);   // CTRL: start=1, irq_en=0
      saw_start = start_seen;
      if (!saw_start) begin
        $display("[TB_AXI_INT] FAIL: no core_start pulse"); errors++;
      end
    end

    // 等 core 完成（wire 等待已證明 done 會升起），再驗 STATUS register 正確反映
    wait (core_done === 1'b1);
    $display("[TB_AXI_INT] core done (wire) at t=%0t", $time);
    axi_read(32'h04, rd);
    if (rd[0] !== 1'b1) begin
      $display("[TB_AXI_INT] FAIL: STATUS done bit not set, rd=%08x", rd); errors++;
    end else begin
      $display("[TB_AXI_INT] STATUS done bit verified");
    end

    // 驗證核心結果（與 tb_smoke 相同期望值）
    for (int l = 0; l < LANES; l++) begin
      if (core.rf_q[l][2] !== ((l == 0) ? 32'd20 : 32'd99)) begin
        $display("[TB_AXI_INT] FAIL: rf[%0d][2]=%0d exp=%0d", l, core.rf_q[l][2], (l==0)?20:99);
        errors++;
      end
      if (dmem[16+l] !== 32'(l)) begin
        $display("[TB_AXI_INT] FAIL: dmem[%0d]=%0d exp=%0d", 16+l, dmem[16+l], l);
        errors++;
      end
    end

    // ================= Run 2: relaunch without reset ==================
    // Divergent store: only lane 0 is active inside the split, so only
    // dmem[32] may change. Before the store-mask fix lanes 1..3 also wrote.
    load_div_store();
    for (int i = 0; i < 10; i++) axi_write(32'h1000_0100 + i*4, div_prog[i]);   // imem word 64
    for (int l = 0; l < LANES; l++) axi_write(32'h2000_0080 + l*4, 32'hA5A5_0000 + l);
    axi_write(32'h08, 32'h0000_0100);           // PROG_BASE = byte 0x100
    axi_write(32'h14, 32'h0000_0003);           // clear events left over from run 1
    axi_write(32'h00, 32'h0000_0003);           // start + irq_en
    axi_read(32'h04, rd);
    if (rd[2] !== 1'b1) begin $display("[TB_AXI_INT] FAIL: STATUS.busy not set after start, rd=%08x", rd); errors++; end
    wait (irq === 1'b1);
    $display("[TB_AXI_INT] run 2 IRQ at t=%0t", $time);
    axi_read(32'h04, rd);
    if (rd[2:0] !== 3'b001) begin $display("[TB_AXI_INT] FAIL: STATUS after run 2 = %08x", rd); errors++; end
    axi_read(32'h14, rd);
    if (rd[1:0] !== 2'b01) begin $display("[TB_AXI_INT] FAIL: IRQ_STAT=%08x exp done event", rd); errors++; end
    axi_write(32'h14, 32'h0000_0001);           // W1C
    @(posedge clk); #1;
    if (irq !== 1'b0) begin $display("[TB_AXI_INT] FAIL: IRQ still high after W1C"); errors++; end
    axi_read(32'h2000_0080, rd);
    if (rd !== 32'h0000_0055) begin $display("[TB_AXI_INT] FAIL: lane0 store dmem[32]=%08x", rd); errors++; end
    for (int l = 1; l < LANES; l++) begin
      axi_read(32'h2000_0080 + l*4, rd);
      if (rd !== 32'hA5A5_0000 + l) begin
        $display("[TB_AXI_INT] FAIL: inactive lane %0d stored, dmem[%0d]=%08x", l, 32+l, rd); errors++;
      end
    end
    if (errors == 0) $display("[TB_AXI_INT] relaunch + divergent store + IRQ W1C verified");

    // BitBLT: fill a 4x3 rectangle (pitch 8) at word 256, copy it to word 512,
    // keyed copy over a pre-filled area, then an overlapping descending copy.
    axi_write(32'h14, 32'h0000_0007);
    axi_write(32'h28, 32'd256);                 // BLT_DST
    axi_write(32'h2C, (32'd3 << 16) | 32'd4);   // 4 words x 3 rows
    axi_write(32'h30, (32'd8 << 16) | 32'd8);   // pitches
    axi_write(32'h34, 32'hCAFE_0001);           // colour
    axi_write(32'h20, 32'h1);                   // start FILL
    axi_write(32'h34, 32'h0);                   // locked while busy -> SLVERR (not checked here)
    do axi_read(32'h04, rd); while (rd[4]);
    axi_read(32'h14, rd);
    if (rd[2] !== 1'b1) begin $display("[TB_AXI_INT] FAIL: no BitBLT done event"); errors++; end
    for (int y = 0; y < 4; y++)
      for (int x = 0; x < 8; x++)
        if ((dmem[256 + 8*y + x] === 32'hCAFE_0001) !== (y < 3 && x < 4)) begin
          $display("[TB_AXI_INT] FAIL: fill dmem[%0d]=%08x", 256 + 8*y + x, dmem[256 + 8*y + x]); errors++;
        end
    for (int i = 0; i < 12; i++) dmem[256 + (i/4)*8 + i%4] = 32'h100 + i;
    dmem[256 + 9] = 32'h0;                      // keyed out below
    for (int i = 0; i < 24; i++) dmem[512 + i] = 32'hEEEE_0000 + i;
    axi_write(32'h34, 32'h0);                   // key = 0
    axi_write(32'h24, 32'd256);                 // BLT_SRC
    axi_write(32'h28, 32'd512);
    axi_write(32'h20, 32'h7);                   // start COPY + key
    do axi_read(32'h04, rd); while (rd[4]);
    for (int i = 0; i < 12; i++)
      if (dmem[512 + (i/4)*8 + i%4] !== ((i == 5) ? 32'hEEEE_0000 + 9 : dmem[256 + (i/4)*8 + i%4])) begin
        $display("[TB_AXI_INT] FAIL: keyed copy word %0d = %08x", i, dmem[512 + (i/4)*8 + i%4]); errors++;
      end
    for (int i = 0; i < 16; i++) dmem[768 + i] = i;
    axi_write(32'h24, 32'd768 + 32'd9);         // descending: last word of 10-word src
    axi_write(32'h28, 32'd768 + 32'd12);        // dst overlaps at +3
    axi_write(32'h2C, (32'd1 << 16) | 32'd10);
    axi_write(32'h20, 32'hB);                   // start COPY, descending
    do axi_read(32'h04, rd); while (rd[4]);
    for (int i = 0; i < 10; i++)
      if (dmem[771 + i] !== i) begin $display("[TB_AXI_INT] FAIL: memmove word %0d = %08x", i, dmem[771 + i]); errors++; end
    axi_read(32'h04, rd);
    if (rd[5] !== 1'b0) begin $display("[TB_AXI_INT] FAIL: blt_err after a legal job"); errors++; end
    // the same overlap ascending: unsafe -> rejected, nothing written, STATUS.blt_err
    axi_write(32'h24, 32'd768);
    axi_write(32'h28, 32'd770);
    axi_write(32'h20, 32'h3);
    do axi_read(32'h04, rd); while (rd[4]);
    if (rd[5] !== 1'b1) begin $display("[TB_AXI_INT] FAIL: unsafe overlap not rejected"); errors++; end
    for (int i = 0; i < 10; i++)
      if (dmem[771 + i] !== i) begin $display("[TB_AXI_INT] FAIL: rejected job wrote word %0d", i); errors++; end
    // a fill that would wrap past the end of dmem: rejected, word 0 untouched
    dmem[0] = 32'h1234_5678;
    dmem[4094] = 32'hAAAA_5555;
    axi_write(32'h28, 32'd4094);
    axi_write(32'h2C, (32'd1 << 16) | 32'd4);
    axi_write(32'h20, 32'h1);
    do axi_read(32'h04, rd); while (rd[4]);
    if (rd[5] !== 1'b1 || dmem[0] !== 32'h1234_5678 || dmem[4094] !== 32'hAAAA_5555)
      begin $display("[TB_AXI_INT] FAIL: wrapping fill not rejected"); errors++; end
    if (errors == 0) $display("[TB_AXI_INT] BitBLT fill / keyed copy / overlapping copy verified");

    if (errors == 0) $display("[TB_AXI_INT] PASS: AXI + core integration verified");
    else             $fatal(1, "[TB_AXI_INT] FAIL: %0d errors", errors);
    $finish;
  end

  initial begin
    #200000;
    $fatal(1, "[TB_AXI_INT] watchdog timeout");
  end

endmodule
