// =============================================================================
// OpenHelix OH-1 AXI4-Lite Slave Wrapper (M2.0 Phase 0 hardening)
//
// Register page (addr[31:28] == 4'h0, addr[27:8] == 0):
//   0x00 CTRL      [0]=start (W1, self-clearing, ignored while busy), [1]=irq_en
//   0x04 STATUS    RO  [0]=done [1]=illegal [2]=busy [3]=stk_ovf [4]=blt_busy
//                  [5]=blt_err (last BitBLT job rejected; cleared by the next start)
//   0x08 PROG_BASE RW  start PC (byte address) used on the next start
//   0x0C DATA_BASE RW  reserved for DMA (scratch today)
//   0x10 PROG_LEN  RW  reserved for DMA (scratch today)
//   0x14 IRQ_STAT  R: [0]=done event [1]=fault event (illegal or stk_ovf)
//                  [2]=BitBLT done event (also for a rejected job); W1C
//   0x18 VERSION   RO  OH1_VERSION
//   0x1C CAP       RO  {MEM_WORDS[15:0], STK_P[7:0], LANES_P[7:0]}
//   0x20 BLT_CTRL  RW  [0]=start (W1, self-clearing), [1]=copy (0 = fill), [2]=key, [3]=dir
//   0x24 BLT_SRC   RW  [IW-1:0] source word index (IW = log2 MEM_WORDS)
//   0x28 BLT_DST   RW  [IW-1:0] destination word index
//   0x2C BLT_SIZE  RW  [IW-1:0] width (words), [16+IW-1:16] height (rows)
//   0x30 BLT_PITCH RW  [IW-1:0] source pitch, [16+IW-1:16] destination pitch (words)
//   0x34 BLT_COLOR RW  fill colour / colour key
//   BLT_* writes return SLVERR while the BitBLT engine is busy (STATUS[4]).
// Memory windows (word-indexed, byte address >> 2):
//   0x1xxx_xxxx = imem (writes rejected with SLVERR while busy)
//   0x2xxx_xxxx = dmem
//
// AXI4-Lite compliance:
//   - AW and W are accepted independently, in either order or together
//   - WSTRB honoured for registers (byte lanes) and forwarded to memory (mem_wstrb_o)
//   - BRESP/RRESP: OKAY, SLVERR (unmapped register, RO write, out-of-range index,
//     imem write while busy), DECERR (address outside the register page and windows)
//   - One outstanding transaction per channel; writes have priority over reads
//   - Memory reads tolerate either combinational or 1-cycle synchronous memories
// IRQ: level, irq_o = irq_en & |IRQ_STAT. Events are captured on rising edges of
//   core done / illegal / stk_ovf and on the BitBLT done pulse, and cleared by
//   writing 1s to IRQ_STAT.
// BitBLT: oh1_blt (rectangle copy / fill on dmem) lives here and has its own word
//   port to dmem (blt_mem_*), held until blt_mem_gnt_i; see rtl/oh1_blt.sv.
// =============================================================================
module oh1_axi_lite #(
  parameter int          LANES_P     = 4,
  parameter int          STK_P       = 8,
  parameter int          MEM_WORDS   = 4096,
  parameter int          ADDR_W      = 32,
  parameter int          DATA_W      = 32,
  parameter logic [31:0] OH1_VERSION = 32'h0002_0003,  // M2.0, rev 3 (rev 2 + BitBLT)
  localparam int         IW          = $clog2(MEM_WORDS)
)(
  input  logic                     clk_i,
  input  logic                     rst_ni,

  input  logic [ADDR_W-1:0]        awaddr_i,
  input  logic                     awvalid_i,
  output logic                     awready_o,
  input  logic [DATA_W-1:0]        wdata_i,
  input  logic [DATA_W/8-1:0]      wstrb_i,
  input  logic                     wvalid_i,
  output logic                     wready_o,
  output logic [1:0]               bresp_o,
  output logic                     bvalid_o,
  input  logic                     bready_i,
  input  logic [ADDR_W-1:0]        araddr_i,
  input  logic                     arvalid_i,
  output logic                     arready_o,
  output logic [DATA_W-1:0]        rdata_o,
  output logic [1:0]               rresp_o,
  output logic                     rvalid_o,
  input  logic                     rready_i,

  output logic                     core_start_o,
  output logic [31:0]              core_start_pc_o,
  input  logic                     core_done_i,
  input  logic                     core_illegal_i,
  input  logic                     core_stk_ovf_i,

  output logic                     irq_o,

  output logic                     mem_we_o,
  output logic [3:0]               mem_wstrb_o,
  output logic                     mem_is_imem_o,
  output logic [31:0]              mem_addr_o,
  output logic [31:0]              mem_wdata_o,
  input  logic [31:0]              mem_rdata_i,

  // BitBLT engine word port to dmem
  output logic                     blt_mem_req_o,
  output logic                     blt_mem_we_o,
  output logic [IW-1:0]            blt_mem_addr_o,
  output logic [31:0]              blt_mem_wdata_o,
  input  logic                     blt_mem_gnt_i,
  input  logic [31:0]              blt_mem_rdata_i
);

  localparam logic [1:0] RESP_OKAY   = 2'b00;
  localparam logic [1:0] RESP_SLVERR = 2'b10;
  localparam logic [1:0] RESP_DECERR = 2'b11;

  localparam logic [7:0] REG_CTRL      = 8'h00;
  localparam logic [7:0] REG_STATUS    = 8'h04;
  localparam logic [7:0] REG_PROG_BASE = 8'h08;
  localparam logic [7:0] REG_DATA_BASE = 8'h0C;
  localparam logic [7:0] REG_PROG_LEN  = 8'h10;
  localparam logic [7:0] REG_IRQ_STAT  = 8'h14;
  localparam logic [7:0] REG_VERSION   = 8'h18;
  localparam logic [7:0] REG_CAP       = 8'h1C;
  localparam logic [7:0] REG_BLT_CTRL  = 8'h20;
  localparam logic [7:0] REG_BLT_SRC   = 8'h24;
  localparam logic [7:0] REG_BLT_DST   = 8'h28;
  localparam logic [7:0] REG_BLT_SIZE  = 8'h2C;
  localparam logic [7:0] REG_BLT_PITCH = 8'h30;
  localparam logic [7:0] REG_BLT_COLOR = 8'h34;

  localparam logic [31:0] CAP_VALUE = {16'(MEM_WORDS), 8'(STK_P), 8'(LANES_P)};

  // The BitBLT (and the 16-bit CAP field) need a power-of-two memory of at most 2^16 words:
  // its word indices are IW = log2(MEM_WORDS) bits and its fields are at bits [IW-1:0] and
  // [16+IW-1:16] of BLT_SIZE / BLT_PITCH.
  if (MEM_WORDS < 2 || MEM_WORDS > 65536 || MEM_WORDS != (1 << IW)) begin : g_bad_mem_words
    $fatal(1, "oh1_axi_lite: MEM_WORDS must be a power of two in [2, 65536]");
  end

  // ---------------------------------------------------------------------------
  // Address decode helpers
  // ---------------------------------------------------------------------------
  typedef enum logic [1:0] {T_REG, T_IMEM, T_DMEM, T_NONE} target_e;

  function automatic target_e decode_target(input logic [31:8] a);
    if (a[31:28] == 4'h0 && a[27:8] == '0) return T_REG;
    if (a[31:28] == 4'h1)                  return T_IMEM;
    if (a[31:28] == 4'h2)                  return T_DMEM;
    return T_NONE;
  endfunction

  function automatic logic [31:0] word_index(input logic [27:2] a);
    return {6'b0, a};
  endfunction

  function automatic logic [31:0] apply_strb(input logic [31:0] old_v,
                                             input logic [31:0] new_v,
                                             input logic [3:0]  strb);
    logic [31:0] r;
    for (int b = 0; b < 4; b++) r[b*8 +: 8] = strb[b] ? new_v[b*8 +: 8] : old_v[b*8 +: 8];
    return r;
  endfunction

  // ---------------------------------------------------------------------------
  // Registers and core status tracking
  // ---------------------------------------------------------------------------
  logic        ctrl_irq_en;
  logic [31:0] prog_base, data_base, prog_len;
  logic        busy_q;
  logic [2:0]  irq_stat_q;           // [0]=done event, [1]=fault event, [2]=BitBLT done
  logic        done_d1, fault_d1;
  logic        fault_c;
  assign fault_c = core_illegal_i | core_stk_ovf_i;

  // BitBLT registers, locked while the engine runs. The start pulse needs no lock of its
  // own: it is issued by a write, whose B response blocks the next write for that cycle.
  logic          blt_start_q, blt_copy_q, blt_key_q, blt_dir_q;
  logic [IW-1:0] blt_src_q, blt_dst_q, blt_w_q, blt_h_q, blt_sp_q, blt_dp_q;
  logic [31:0]   blt_color_q;
  logic          blt_busy, blt_done, blt_err, blt_lock, blt_err_q;
  assign blt_lock = blt_busy;
  // a register field pair {hi[IW-1:0] at bit 16, lo[IW-1:0] at bit 0} as a 32-bit word
  function automatic logic [31:0] pair_word(input logic [IW-1:0] hi, input logic [IW-1:0] lo);
    logic [31:0] r;
    r = '0;
    r[16 +: IW] = hi;
    r[IW-1:0]   = lo;
    return r;
  endfunction

  // ---------------------------------------------------------------------------
  // Write channel: independent AW / W holding registers
  // ---------------------------------------------------------------------------
  logic        aw_full, w_full;
  logic [31:0] aw_addr_q, w_data_q;
  logic [3:0]  w_strb_q;

  assign awready_o = !aw_full;
  assign wready_o  = !w_full;

  // ---------------------------------------------------------------------------
  // Read channel
  // ---------------------------------------------------------------------------
  typedef enum logic [1:0] {RD_IDLE, RD_MEM_WAIT, RD_MEM_SAMPLE} rd_state_e;
  rd_state_e   rd_state;
  logic        ar_full;
  logic [31:0] ar_addr_q;

  assign arready_o = !ar_full && !rvalid_o && (rd_state == RD_IDLE);

  // A write executes when both halves are held, B is free, and no read owns the memory port
  logic do_write;
  assign do_write = aw_full && w_full && !bvalid_o && (rd_state == RD_IDLE);
  // A read starts when AR is held, R is free, and no write uses the memory port this cycle
  logic do_read;
  assign do_read  = ar_full && !rvalid_o && (rd_state == RD_IDLE) && !do_write;

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      aw_full       <= 1'b0;
      w_full        <= 1'b0;
      aw_addr_q     <= '0;
      w_data_q      <= '0;
      w_strb_q      <= '0;
      ar_full       <= 1'b0;
      ar_addr_q     <= '0;
      rd_state      <= RD_IDLE;
      bvalid_o      <= 1'b0;
      bresp_o       <= RESP_OKAY;
      rvalid_o      <= 1'b0;
      rresp_o       <= RESP_OKAY;
      rdata_o       <= '0;
      mem_we_o      <= 1'b0;
      mem_wstrb_o   <= '0;
      mem_is_imem_o <= 1'b0;
      mem_addr_o    <= '0;
      mem_wdata_o   <= '0;
      core_start_o  <= 1'b0;
      blt_start_q   <= 1'b0;
      blt_copy_q    <= 1'b0;
      blt_key_q     <= 1'b0;
      blt_dir_q     <= 1'b0;
      blt_src_q     <= '0;
      blt_dst_q     <= '0;
      blt_w_q       <= '0;
      blt_h_q       <= '0;
      blt_sp_q      <= '0;
      blt_dp_q      <= '0;
      blt_color_q   <= '0;
      blt_err_q     <= 1'b0;
      ctrl_irq_en   <= 1'b0;
      prog_base     <= '0;
      data_base     <= '0;
      prog_len      <= '0;
      busy_q        <= 1'b0;
      irq_stat_q    <= '0;
      done_d1       <= 1'b0;
      fault_d1      <= 1'b0;
    end else begin
      core_start_o <= 1'b0;
      blt_start_q  <= 1'b0;
      mem_we_o     <= 1'b0;
      // sticky BitBLT error; a start written in this same cycle (below) clears it, so a new
      // job accepted while the previous one's err pulse is out does not inherit its error
      if (blt_err) blt_err_q <= 1'b1;

      // ---- capture AW / W independently ----
      if (awvalid_i && awready_o) begin
        aw_full   <= 1'b1;
        aw_addr_q <= awaddr_i;
      end
      if (wvalid_i && wready_o) begin
        w_full   <= 1'b1;
        w_data_q <= wdata_i;
        w_strb_q <= wstrb_i;
      end
      if (arvalid_i && arready_o) begin
        ar_full   <= 1'b1;
        ar_addr_q <= araddr_i;
      end

      // ---- B handshake ----
      if (bvalid_o && bready_i) bvalid_o <= 1'b0;

      // ---- execute a write ----
      if (do_write) begin
        aw_full  <= 1'b0;
        w_full   <= 1'b0;
        bvalid_o <= 1'b1;
        bresp_o  <= RESP_OKAY;
        unique case (decode_target(aw_addr_q[31:8]))
          T_IMEM, T_DMEM: begin
            if (word_index(aw_addr_q[27:2]) >= MEM_WORDS) begin
              bresp_o <= RESP_SLVERR;
            end else if (decode_target(aw_addr_q[31:8]) == T_IMEM && busy_q) begin
              bresp_o <= RESP_SLVERR;      // do not rewrite code under a running kernel
            end else begin
              mem_we_o      <= 1'b1;
              mem_wstrb_o   <= w_strb_q;
              mem_is_imem_o <= (decode_target(aw_addr_q[31:8]) == T_IMEM);
              mem_addr_o    <= word_index(aw_addr_q[27:2]);
              mem_wdata_o   <= w_data_q;
            end
          end
          T_REG: begin
            unique case (aw_addr_q[7:0])
              REG_CTRL: begin
                if (w_strb_q[0]) begin
                  ctrl_irq_en <= w_data_q[1];
                  if (w_data_q[0] && !busy_q) begin
                    core_start_o <= 1'b1;
                    busy_q       <= 1'b1;
                  end
                end
              end
              REG_PROG_BASE: prog_base <= apply_strb(prog_base, w_data_q, w_strb_q);
              REG_DATA_BASE: data_base <= apply_strb(data_base, w_data_q, w_strb_q);
              REG_PROG_LEN:  prog_len  <= apply_strb(prog_len,  w_data_q, w_strb_q);
              REG_IRQ_STAT:  if (w_strb_q[0]) irq_stat_q <= irq_stat_q & ~w_data_q[2:0];
              REG_BLT_CTRL, REG_BLT_SRC, REG_BLT_DST, REG_BLT_SIZE, REG_BLT_PITCH,
              REG_BLT_COLOR: begin
                if (blt_lock) begin
                  bresp_o <= RESP_SLVERR;  // do not change a running BitBLT
                end else begin
                  unique case (aw_addr_q[7:0])
                    REG_BLT_CTRL: if (w_strb_q[0]) begin
                      blt_start_q <= w_data_q[0];
                      if (w_data_q[0]) blt_err_q <= 1'b0;
                      blt_copy_q  <= w_data_q[1];
                      blt_key_q   <= w_data_q[2];
                      blt_dir_q   <= w_data_q[3];
                    end
                    REG_BLT_SRC: blt_src_q <= IW'(apply_strb(32'(blt_src_q), w_data_q, w_strb_q));
                    REG_BLT_DST: blt_dst_q <= IW'(apply_strb(32'(blt_dst_q), w_data_q, w_strb_q));
                    REG_BLT_SIZE: begin
                      blt_w_q <= IW'(apply_strb(pair_word(blt_h_q, blt_w_q), w_data_q, w_strb_q));
                      blt_h_q <= IW'(apply_strb(pair_word(blt_h_q, blt_w_q), w_data_q, w_strb_q) >> 16);
                    end
                    REG_BLT_PITCH: begin
                      blt_sp_q <= IW'(apply_strb(pair_word(blt_dp_q, blt_sp_q), w_data_q, w_strb_q));
                      blt_dp_q <= IW'(apply_strb(pair_word(blt_dp_q, blt_sp_q), w_data_q, w_strb_q) >> 16);
                    end
                    default: blt_color_q <= apply_strb(blt_color_q, w_data_q, w_strb_q);
                  endcase
                end
              end
              REG_STATUS, REG_VERSION, REG_CAP: bresp_o <= RESP_SLVERR;  // read-only
              default:       bresp_o <= RESP_SLVERR;
            endcase
          end
          default: bresp_o <= RESP_DECERR;
        endcase
      end

      // ---- R handshake ----
      if (rvalid_o && rready_i) rvalid_o <= 1'b0;

      // ---- execute a read ----
      unique case (rd_state)
        RD_IDLE: begin
          if (do_read) begin
            ar_full <= 1'b0;
            rresp_o <= RESP_OKAY;
            unique case (decode_target(ar_addr_q[31:8]))
              T_IMEM, T_DMEM: begin
                if (word_index(ar_addr_q[27:2]) >= MEM_WORDS) begin
                  rresp_o  <= RESP_SLVERR;
                  rdata_o  <= '0;
                  rvalid_o <= 1'b1;
                end else begin
                  mem_is_imem_o <= (decode_target(ar_addr_q[31:8]) == T_IMEM);
                  mem_addr_o    <= word_index(ar_addr_q[27:2]);
                  rd_state      <= RD_MEM_WAIT;
                end
              end
              T_REG: begin
                rvalid_o <= 1'b1;
                unique case (ar_addr_q[7:0])
                  REG_CTRL:      rdata_o <= {30'b0, ctrl_irq_en, 1'b0};
                  REG_STATUS:    rdata_o <= {26'b0, blt_err_q || blt_err, blt_busy, core_stk_ovf_i, busy_q,
                                             core_illegal_i, core_done_i && !busy_q};
                  REG_PROG_BASE: rdata_o <= prog_base;
                  REG_DATA_BASE: rdata_o <= data_base;
                  REG_PROG_LEN:  rdata_o <= prog_len;
                  REG_IRQ_STAT:  rdata_o <= {29'b0, irq_stat_q};
                  REG_VERSION:   rdata_o <= OH1_VERSION;
                  REG_CAP:       rdata_o <= CAP_VALUE;
                  REG_BLT_CTRL:  rdata_o <= {28'b0, blt_dir_q, blt_key_q, blt_copy_q, 1'b0};
                  REG_BLT_SRC:   rdata_o <= 32'(blt_src_q);
                  REG_BLT_DST:   rdata_o <= 32'(blt_dst_q);
                  REG_BLT_SIZE:  rdata_o <= pair_word(blt_h_q, blt_w_q);
                  REG_BLT_PITCH: rdata_o <= pair_word(blt_dp_q, blt_sp_q);
                  REG_BLT_COLOR: rdata_o <= blt_color_q;
                  default: begin
                    rdata_o <= '0;
                    rresp_o <= RESP_SLVERR;
                  end
                endcase
              end
              default: begin
                rdata_o  <= '0;
                rresp_o  <= RESP_DECERR;
                rvalid_o <= 1'b1;
              end
            endcase
          end
        end
        // mem_addr_o became valid at the end of RD_IDLE; a synchronous memory
        // registers its output at the end of this cycle
        RD_MEM_WAIT:   rd_state <= RD_MEM_SAMPLE;
        RD_MEM_SAMPLE: begin
          rdata_o  <= mem_rdata_i;
          rvalid_o <= 1'b1;
          rd_state <= RD_IDLE;
        end
        default: rd_state <= RD_IDLE;
      endcase

      // ---- core status tracking and IRQ events ----
      done_d1  <= core_done_i;
      fault_d1 <= fault_c;
      if (busy_q && !core_start_o && core_done_i && !done_d1) busy_q <= 1'b0;
      if (core_done_i && !done_d1) irq_stat_q[0] <= 1'b1;
      if (fault_c && !fault_d1)    irq_stat_q[1] <= 1'b1;
      if (blt_done)                irq_stat_q[2] <= 1'b1;
    end
  end

  assign irq_o           = ctrl_irq_en && (irq_stat_q != '0);
  assign core_start_pc_o = prog_base;

  oh1_blt #(.IW(IW)) u_blt (
    .clk_i, .rst_ni,
    .start_i(blt_start_q), .copy_i(blt_copy_q), .key_i(blt_key_q), .dir_i(blt_dir_q),
    .src_i(blt_src_q), .dst_i(blt_dst_q), .w_i(blt_w_q), .h_i(blt_h_q),
    .spitch_i(blt_sp_q), .dpitch_i(blt_dp_q), .color_i(blt_color_q),
    .busy_o(blt_busy), .done_o(blt_done), .err_o(blt_err),
    .mem_req_o(blt_mem_req_o), .mem_we_o(blt_mem_we_o), .mem_addr_o(blt_mem_addr_o),
    .mem_wdata_o(blt_mem_wdata_o), .mem_gnt_i(blt_mem_gnt_i), .mem_rdata_i(blt_mem_rdata_i));

endmodule
