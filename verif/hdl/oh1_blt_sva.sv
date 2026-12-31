// =============================================================================
// OH-1 BitBLT engine assertions + cover properties (bound into oh1_blt)
// Same convention as oh1_core_sva.sv: a_* assertion, c_* antecedent cover,
// s_* scenario cover, f_* FSM state / arc cover (st_q: IDLE 0, CHK 1, EVAL 2, RD 3, RW1 4, RW2 5, WR 6).
// =============================================================================
module oh1_blt_sva #(
  parameter int IW = 12
) (
  input logic          clk_i,
  input logic          rst_ni,
  input logic          start_i, copy_i, key_i, dir_i,
  input logic [IW-1:0] w_i, h_i, src_i, dst_i, spitch_i, dpitch_i,
  input logic [31:0]   color_i,
  input logic          busy_o, done_o, err_o,
  input logic          mem_req_o, mem_we_o, mem_gnt_i,
  input logic [IW-1:0] mem_addr_o,
  input logic [31:0]   mem_wdata_o, mem_rdata_i,
  input logic [2:0]    st_q,
  input logic [IW-1:0] xc_q, yc_q, sp_q, dp_q,
  input logic          last_x, last_y, skip, adv,
  input logic          wrap, overlap, alias_ok, reject
);
  default clocking cb @(posedge clk_i); endclocking
  default disable iff (!rst_ni);

  localparam logic [2:0] IDLE = 3'd0, CHK = 3'd1, EVAL = 3'd2, RD = 3'd3, RW1 = 3'd4, RW2 = 3'd5, WR = 3'd6;

  // ---- port protocol ----
  a_req_hold:   assert property (mem_req_o && !mem_gnt_i |=>
                                 mem_req_o && $stable(mem_we_o) && $stable(mem_addr_o) && $stable(mem_wdata_o));
  c_req_hold:   cover property (mem_req_o && !mem_gnt_i);
  a_req_busy:   assert property (mem_req_o |-> busy_o);
  a_we_req:     assert property (mem_we_o |-> mem_req_o);
  a_fill_noread: assert property (busy_o && !copy_i |-> !mem_req_o || mem_we_o);
  c_fill_noread: cover property (busy_o && !copy_i);
  a_read_lat:   assert property (st_q == RD && mem_gnt_i |=> st_q == RW1 ##1 st_q == RW2);
  c_read_lat:   cover property (st_q == RD && mem_gnt_i);
  // ---- job control ----
  a_done_pulse: assert property (done_o |=> !done_o);
  c_done_pulse: cover property (done_o);
  a_done_idle:  assert property (done_o |-> !busy_o);
  a_empty_job:  assert property (start_i && !busy_o && (w_i == '0 || h_i == '0) |=> done_o && !busy_o);
  c_empty_job:  cover property (start_i && !busy_o && (w_i == '0 || h_i == '0));
  a_start:      assert property (start_i && !busy_o && w_i != '0 && h_i != '0 |=>
                                 st_q == CHK && sp_q == $past(src_i) && dp_q == $past(dst_i));
  // alias contract: the check runs before any access and ends in reject or a clean start
  a_chk_noreq:  assert property (st_q == CHK || st_q == EVAL |-> !mem_req_o);
  a_err_done:   assert property (err_o |-> done_o);
  a_reject:     assert property (st_q == EVAL && reject |=> done_o && err_o && !busy_o);
  c_reject:     cover property (st_q == EVAL && reject);
  a_accept:     assert property (st_q == EVAL && !reject |=>
                                 busy_o && !err_o && sp_q == src_i && dp_q == dst_i);
  c_accept:     cover property (st_q == EVAL && !reject);
  a_alias_rule: assert property (st_q == EVAL && overlap && !reject |->
                                 alias_ok && copy_i && !wrap);
  c_alias_rule: cover property (st_q == EVAL && overlap && !reject);
  a_err_only_chk: assert property (err_o |-> $past(st_q) == EVAL);
  a_chk_eval:   assert property (st_q == CHK && last_y |=> st_q == EVAL);
  c_chk_eval:   cover property (st_q == CHK && last_y);
  c_start:      cover property (start_i && !busy_o && w_i != '0 && h_i != '0);
  a_cfg_stable: assert property (busy_o |-> $stable({copy_i, key_i, dir_i, w_i, h_i, spitch_i,
                                                      dpitch_i, color_i}));
  a_counters:   assert property (busy_o && st_q != CHK && st_q != EVAL |-> xc_q < w_i && yc_q < h_i);
  a_chk_rows:   assert property (st_q == CHK |-> yc_q < h_i);
  a_last:       assert property (adv && last_x && last_y |=> done_o && !busy_o);
  c_last:       cover property (adv && last_x && last_y);
  a_wdata_fill: assert property (mem_we_o && !copy_i |-> mem_wdata_o == color_i);
  c_wdata_fill: cover property (mem_we_o && !copy_i);
  a_skip_nowr:  assert property (st_q == RW2 && skip && !(last_x && last_y) |=> st_q == RD);
  c_skip_nowr:  cover property (st_q == RW2 && skip && !(last_x && last_y));

  // ---- FSM ----
  a_st_legal: assert property (st_q <= WR);
  f_st_idle: cover property (st_q == IDLE);
  f_st_chk:  cover property (st_q == CHK);
  f_st_eval: cover property (st_q == EVAL);
  f_st_rd:   cover property (st_q == RD);
  f_st_rw1:  cover property (st_q == RW1);
  f_st_rw2:  cover property (st_q == RW2);
  f_st_wr:   cover property (st_q == WR);
  f_idle_idle: cover property (st_q == IDLE ##1 st_q == IDLE);
  f_idle_chk:  cover property (st_q == IDLE ##1 st_q == CHK);
  f_chk_chk:   cover property (st_q == CHK ##1 st_q == CHK);
  f_chk_eval:  cover property (st_q == CHK ##1 st_q == EVAL);
  f_eval_rd:   cover property (st_q == EVAL ##1 st_q == RD);
  f_eval_wr:   cover property (st_q == EVAL ##1 st_q == WR);
  f_eval_idle: cover property (st_q == EVAL ##1 st_q == IDLE);
  f_rd_rd:     cover property (st_q == RD ##1 st_q == RD);
  f_rd_rw1:    cover property (st_q == RD ##1 st_q == RW1);
  f_rw1_rw2:   cover property (st_q == RW1 ##1 st_q == RW2);
  f_rw2_wr:    cover property (st_q == RW2 ##1 st_q == WR);
  f_rw2_rd:    cover property (st_q == RW2 ##1 st_q == RD);
  f_rw2_idle:  cover property (st_q == RW2 ##1 st_q == IDLE);
  f_wr_wr:     cover property (st_q == WR ##1 st_q == WR);
  f_wr_rd:     cover property (st_q == WR ##1 st_q == RD);
  f_wr_idle:   cover property (st_q == WR ##1 st_q == IDLE);
  f_busy_rst:  cover property (@(posedge clk_i) disable iff (1'b0) $past(st_q) != IDLE && !rst_ni);
  a_arcs_idle: assert property (st_q == IDLE |=> st_q == IDLE || st_q == CHK);
  a_arcs_chk:  assert property (st_q == CHK |=> st_q == CHK || st_q == EVAL);
  a_arcs_eval: assert property (st_q == EVAL |=> st_q == RD || st_q == WR || st_q == IDLE);
  a_arcs_rw2:  assert property (st_q == RW2 |=> st_q == WR || st_q == RD || st_q == IDLE);
  a_arcs_wr:   assert property (st_q == WR |=> st_q == WR || st_q == RD || st_q == IDLE);

  // ---- scenario covers ----
  s_desc_copy:   cover property (busy_o && copy_i && dir_i && st_q == WR && mem_gnt_i && last_x && !last_y);
  s_asc_rowjump: cover property (busy_o && !dir_i && adv && last_x && !last_y);
  s_rej_wrap_asc:  cover property (st_q == EVAL && wrap && !dir_i);
  s_rej_wrap_desc: cover property (st_q == EVAL && wrap && dir_i);
  s_rej_alias:     cover property (st_q == EVAL && !wrap && overlap && !alias_ok);
  s_acc_key_alias: cover property (st_q == EVAL && overlap && !reject && key_i);
  s_edge_low:      cover property (busy_o && adv && last_x && last_y && dir_i && dp_q == '0);
  s_edge_high:     cover property (busy_o && adv && last_x && last_y && !dir_i && dp_q == '1);
  s_key_last:    cover property (st_q == RW2 && skip && last_x && last_y);
endmodule

bind oh1_blt oh1_blt_sva #(.IW(IW)) u_blt_sva (.*);
