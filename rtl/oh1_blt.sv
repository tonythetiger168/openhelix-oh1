// =============================================================================
// OpenHelix OH-1 classic BitBLT engine (rectangle copy / solid fill)
//
// A deliberately small 2D block for the OH-1 data memory. One pixel = one 32-bit
// dmem word (ARGB8888, or 4 packed 8-bit pixels). Rectangles are given as word
// indices and word pitches; there is no scaling, blending, format conversion or
// warp (those live in the OH-G2D engine of OH-2 and later chips).
//
//   copy_i = 0  FILL      every destination word = color_i
//   copy_i = 1  COPY      destination = source, word by word
//   key_i       (COPY only) transparent colour key: a source word equal to color_i
//               is not written (sprite blit). Ignored for FILL.
//   dir_i  = 0  ascending: src_i / dst_i are the top-left words, rows go down
//   dir_i  = 1  descending: src_i / dst_i are the bottom-right words, the engine
//               walks right-to-left and bottom-to-top.
//
// Alias contract (checked in hardware, B_CHK, before any memory access). A job is
// rejected (done_o with err_o, nothing written) when
//   * a rectangle it touches (the destination; the source too for COPY) leaves the
//     memory [0, 2^IW) at either end: no modulo wrap-around, or
//   * COPY and the linear address spans of source and destination intersect, unless
//     the job is one row or spitch == dpitch >= w (then the traversal visits source words
//     in address order), and the direction protects every source word not yet read:
//     ascending with dst <= src, descending with dst >= src (the memmove rule).
// Every accepted COPY therefore produces dst = the source as it was at the start,
// keyed words left untouched. The span test is conservative (interleaved rectangles
// whose spans intersect are rejected). w_i or h_i = 0: done at once, no error.
// The check costs h + 1 cycles (B_CHK walks to the far corners, B_EVAL compares). The configuration inputs must be stable while busy_o
// (oh1_axi_lite locks them).
//
// Memory port: one word per request. A request (mem_req_o) is held, with stable
// address / write data, until mem_gnt_i. A granted read returns its data two cycles
// later (sampled in B_RW2), so combinational and 1-cycle synchronous memories both
// work, the same rule as the AXI wrapper's own memory reads. Cost: FILL 1 cycle per
// word, COPY 4 cycles per word (1 for a keyed-out word less) at full grant.
// =============================================================================
module oh1_blt #(
  parameter int IW = 12                      // word index bits (dmem = 2^IW words)
)(
  input  logic          clk_i,
  input  logic          rst_ni,
  // job
  input  logic          start_i,             // pulse; ignored while busy
  input  logic          copy_i,
  input  logic          key_i,
  input  logic          dir_i,
  input  logic [IW-1:0] src_i,
  input  logic [IW-1:0] dst_i,
  input  logic [IW-1:0] w_i,                 // words per row
  input  logic [IW-1:0] h_i,                 // rows
  input  logic [IW-1:0] spitch_i,            // words from one source row to the next
  input  logic [IW-1:0] dpitch_i,
  input  logic [31:0]   color_i,             // fill colour / colour key
  output logic          busy_o,
  output logic          done_o,              // one-cycle pulse at the end of a job
  output logic          err_o,               // with done_o: the job was rejected
  // memory port (word addressed)
  output logic          mem_req_o,
  output logic          mem_we_o,
  output logic [IW-1:0] mem_addr_o,
  output logic [31:0]   mem_wdata_o,
  input  logic          mem_gnt_i,
  input  logic [31:0]   mem_rdata_i
);

  typedef enum logic [2:0] {B_IDLE, B_CHK, B_EVAL, B_RD, B_RW1, B_RW2, B_WR} bst_e;
  bst_e          st_q;
  logic [IW-1:0] sp_q, dp_q;                 // current source / destination word
  logic [IW-1:0] xc_q, yc_q;                 // words left in the row / rows left (minus 1)
  logic [31:0]   data_q;                     // source word being copied
  logic          swrap_q, dwrap_q;           // B_CHK: a row step left the memory

  assign busy_o      = (st_q != B_IDLE);
  assign mem_req_o   = (st_q == B_RD) || (st_q == B_WR);
  assign mem_we_o    = (st_q == B_WR);
  assign mem_addr_o  = (st_q == B_WR) ? dp_q : sp_q;
  assign mem_wdata_o = copy_i ? data_q : color_i;

  // next word: +-1 inside a row; at the row end jump by pitch - (w - 1) to the
  // first word of the next row (ascending) / last word of the previous row (descending)
  logic          last_x, last_y, skip, adv;
  logic [IW-1:0] soff, doff, sp_n, dp_n;
  assign last_x = (xc_q == '0);
  assign last_y = (yc_q == '0);
  assign soff   = last_x ? spitch_i - w_i + IW'(1) : IW'(1);
  assign doff   = last_x ? dpitch_i - w_i + IW'(1) : IW'(1);
  assign sp_n   = dir_i ? sp_q - soff : sp_q + soff;
  assign dp_n   = dir_i ? dp_q - doff : dp_q + doff;
  assign skip   = key_i && (mem_rdata_i == color_i);
  assign adv    = ((st_q == B_WR) && mem_gnt_i) || ((st_q == B_RW2) && skip);

  // ---- B_CHK: walk sp_q / dp_q to the far corner (one row step per cycle, then the
  //      last w - 1 words), with carry / borrow out of the IW bits = left the memory
  logic [IW-1:0] cs_inc, cd_inc;
  logic [IW:0]   cs_sum, cd_sum;             // {carry or borrow, corner}
  assign cs_inc = last_y ? w_i - IW'(1) : spitch_i;
  assign cd_inc = last_y ? w_i - IW'(1) : dpitch_i;
  assign cs_sum = dir_i ? {1'b0, sp_q} - {1'b0, cs_inc} : {1'b0, sp_q} + {1'b0, cs_inc};
  assign cd_sum = dir_i ? {1'b0, dp_q} - {1'b0, cd_inc} : {1'b0, dp_q} + {1'b0, cd_inc};
  // B_EVAL: sp_q / dp_q hold the far corners; the spans run between them and src / dst
  logic [IW-1:0] s_lo, s_hi, d_lo, d_hi;
  assign s_lo = dir_i ? sp_q : src_i;
  assign s_hi = dir_i ? src_i : sp_q;
  assign d_lo = dir_i ? dp_q : dst_i;
  assign d_hi = dir_i ? dst_i : dp_q;
  logic wrap, overlap, alias_ok, reject;
  assign wrap     = (copy_i && swrap_q) || dwrap_q;
  assign overlap  = copy_i && !(s_hi < d_lo || d_hi < s_lo);
  assign alias_ok = (h_i == IW'(1) || (spitch_i == dpitch_i && spitch_i >= w_i)) &&
                    (dir_i ? (dst_i >= src_i) : (dst_i <= src_i));
  assign reject   = wrap || (overlap && !alias_ok);

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      st_q    <= B_IDLE;
      sp_q    <= '0;
      dp_q    <= '0;
      xc_q    <= '0;
      yc_q    <= '0;
      data_q  <= '0;
      swrap_q <= 1'b0;
      dwrap_q <= 1'b0;
      done_o  <= 1'b0;
      err_o   <= 1'b0;
    end else begin
      done_o <= 1'b0;
      err_o  <= 1'b0;
      unique case (st_q)
        B_IDLE: if (start_i) begin
          if (w_i == '0 || h_i == '0) begin
            done_o <= 1'b1;
          end else begin
            sp_q    <= src_i;
            dp_q    <= dst_i;
            yc_q    <= h_i - IW'(1);
            swrap_q <= 1'b0;
            dwrap_q <= 1'b0;
            st_q    <= B_CHK;
          end
        end
        B_CHK: begin
          sp_q    <= cs_sum[IW-1:0];
          dp_q    <= cd_sum[IW-1:0];
          swrap_q <= swrap_q || cs_sum[IW];
          dwrap_q <= dwrap_q || cd_sum[IW];
          if (!last_y) yc_q <= yc_q - IW'(1);
          else         st_q <= B_EVAL;
        end
        B_EVAL: begin
          if (reject) begin
            done_o <= 1'b1;
            err_o  <= 1'b1;
            st_q   <= B_IDLE;
          end else begin
            sp_q <= src_i;
            dp_q <= dst_i;
            xc_q <= w_i - IW'(1);
            yc_q <= h_i - IW'(1);
            st_q <= copy_i ? B_RD : B_WR;
          end
        end
        B_RD:  if (mem_gnt_i) st_q <= B_RW1;
        B_RW1: st_q <= B_RW2;
        B_RW2: begin
          data_q <= mem_rdata_i;
          if (!skip) st_q <= B_WR;
        end
        B_WR: ;                                // leaves through adv below
        default: st_q <= B_IDLE;
      endcase
      if (adv) begin
        if (last_x && last_y) begin
          done_o <= 1'b1;
          st_q   <= B_IDLE;
        end else begin
          sp_q <= sp_n;
          dp_q <= dp_n;
          xc_q <= last_x ? w_i - IW'(1) : xc_q - IW'(1);
          if (last_x) yc_q <= yc_q - IW'(1);
          st_q <= copy_i ? B_RD : B_WR;
        end
      end
    end
  end

endmodule
