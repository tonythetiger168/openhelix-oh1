#!/usr/bin/env python3
"""Mutation sanity check: does the environment catch real RTL bugs?

Each mutant is a one-line change applied to a temporary copy of rtl/. The
sign-off regression (8 seeds, stopping at the first failing seed) must FAIL for every mutant. Results are
written to verif/out/mutation.md.

  python verif/scripts/mutation_check.py [OUT_DIR [ID ...]]   (IDs such as C1 B4: only those)
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
ROOT = HERE.parent

SEEDS = [str(s) for s in range(1, 9)]     # the sign-off regression, stopping at the first failure

MUTANTS = [
    ("M1 SLTU compares signed", "oh1_core.sv",
     "I_SLTU: if (act_mask_q[l]) wb_data_c[l] = (rs1_iso <  rs2_iso) ? 32'd1 : 32'd0;",
     "I_SLTU: if (act_mask_q[l]) wb_data_c[l] = ($signed(rs1_iso) <  $signed(rs2_iso)) ? 32'd1 : 32'd0;"),
    ("M2 branch taken if ANY active lane agrees", "oh1_core.sv",
     "if ((act_mask_q & ~cond_vec) == '0) begin",
     "if ((act_mask_q & cond_vec) != '0) begin"),
    ("M3 stack-full check off by one", "oh1_core.sv",
     "(32'(stk_ptr_q) + 2 > STK_P)", "(32'(stk_ptr_q) + 2 > STK_P + 1)"),
    ("M4 masked-off lanes also store", "oh1_core.sv",
     "dmem_wmask_o = ex_live_c ? act_mask_q : '0;", "dmem_wmask_o = ex_live_c ? '1 : '0;"),
    ("M5 vdot4 drops the accumulator", "oh1_core.sv",
     "wb_data_c[l] = rd_data[l] + dot4_i8(rs1_iso, rs2_iso);",
     "wb_data_c[l] = dot4_i8(rs1_iso, rs2_iso);"),
    ("M6 IRQ_STAT write-1-to-clear inverted", "oh1_axi_lite.sv",
     "irq_stat_q <= irq_stat_q & ~w_data_q[2:0];", "irq_stat_q <= irq_stat_q & w_data_q[2:0];"),
    ("M7 imem writable while busy", "oh1_axi_lite.sv",
     "== T_IMEM && busy_q) begin", "== T_IMEM && 1'b0) begin"),
    ("M8 STATUS.done not masked by busy", "oh1_axi_lite.sv",
     "core_done_i && !busy_q};", "core_done_i};"),
    ("M9 SRAI decoded as SRLI", "oh1_decode.sv",
     "if (instr_i[31:25]==7'b0100000) begin kind = I_SRAI;",
     "if (instr_i[31:25]==7'b0100001) begin kind = I_SRAI;"),
    ("M10 JALR divergence not flagged", "oh1_core.sv",
     "if (ill_d || (kind == I_JALR && jalr_div_c)) ill_q <= 1'b1;",
     "if (ill_d) ill_q <= 1'b1;"),
    ("M11 TMC argument masked by lane 0's active bit", "oh1_core.sv",
     "assign tmc_rs1_w = rs1_data[0];", "assign tmc_rs1_w = act_mask_q[0] ? rs1_data[0] : 32'b0;"),
    ("M12 SYNC fetch-ahead ignores the LW stall", "oh1_core.sv",
     "else if (lw_stall_c)                    if_pc_next_c = if_pc_q;",
     "else if (lw_stall_c)                    if_pc_next_c = if_pc_q + 32'd4;"),
    # BitBLT engine and its registers
    ("B1 descending copy walks the source upwards", "oh1_blt.sv",
     "assign sp_n   = dir_i ? sp_q - soff : sp_q + soff;", "assign sp_n   = sp_q + soff;"),
    ("B2 source row jump off by one", "oh1_blt.sv",
     "assign soff   = last_x ? spitch_i - w_i + IW'(1) : IW'(1);",
     "assign soff   = last_x ? spitch_i - w_i : IW'(1);"),
    ("B3 destination rows use the source pitch", "oh1_blt.sv",
     "assign doff   = last_x ? dpitch_i - w_i + IW'(1) : IW'(1);",
     "assign doff   = last_x ? spitch_i - w_i + IW'(1) : IW'(1);"),
    ("B4 colour key ignored", "oh1_blt.sv",
     "assign skip   = key_i && (mem_rdata_i == color_i);", "assign skip   = 1'b0;"),
    ("B5 fill writes the copy register", "oh1_blt.sv",
     "assign mem_wdata_o = copy_i ? data_q : color_i;", "assign mem_wdata_o = data_q;"),
    ("B6 write does not wait for the grant", "oh1_blt.sv",
     "assign adv    = ((st_q == B_WR) && mem_gnt_i) ||", "assign adv    = ((st_q == B_WR)) ||"),
    ("B7 read data sampled one cycle early", "oh1_blt.sv",
     "B_RD:  if (mem_gnt_i) st_q <= B_RW1;", "B_RD:  if (mem_gnt_i) st_q <= B_RW2;"),
    ("B8 zero-height job runs", "oh1_blt.sv",
     "if (w_i == '0 || h_i == '0) begin", "if (w_i == '0) begin"),
    ("B9 job ends at the first word of the last row", "oh1_blt.sv",
     "if (last_x && last_y) begin", "if (last_y) begin"),
    ("B10 BitBLT registers writable while busy", "oh1_axi_lite.sv",
     "if (blt_lock) begin", "if (1'b0) begin"),
    ("B11 no BitBLT done event", "oh1_axi_lite.sv",
     "if (blt_done)                irq_stat_q[2] <= 1'b1;", "if (1'b0)                   irq_stat_q[2] <= 1'b1;"),
    ("B12 STATUS.blt_busy stuck at 0", "oh1_axi_lite.sv",
     "rdata_o <= {26'b0, blt_err_q || blt_err, blt_busy, core_stk_ovf_i,",
     "rdata_o <= {26'b0, blt_err_q || blt_err, 1'b0, core_stk_ovf_i,"),
    ("B13 BLT_SIZE height field misplaced", "oh1_axi_lite.sv",
     "blt_h_q <= IW'(apply_strb(pair_word(blt_h_q, blt_w_q), w_data_q, w_strb_q) >> 16);",
     "blt_h_q <= IW'(apply_strb(pair_word(blt_h_q, blt_w_q), w_data_q, w_strb_q) >> 15);"),
    ("B14 BLT_CTRL key bit taken from bit 3", "oh1_axi_lite.sv",
     "blt_key_q   <= w_data_q[2];", "blt_key_q   <= w_data_q[3];"),
    # BitBLT alias / wrap contract (B_CHK)
    ("C1 wrap check ignores the source corner step", "oh1_blt.sv",
     "swrap_q <= swrap_q || cs_sum[IW];", "swrap_q <= swrap_q || (cs_sum[IW] && !last_y);"),
    ("C2 destination row-step wrap not accumulated", "oh1_blt.sv",
     "dwrap_q <= dwrap_q || cd_sum[IW];", "dwrap_q <= dwrap_q;"),
    ("C3 alias accepted in either direction", "oh1_blt.sv",
     "(dir_i ? (dst_i >= src_i) : (dst_i <= src_i))", "1'b1"),
    ("C4 alias accepted with different pitches", "oh1_blt.sv",
     "(spitch_i == dpitch_i && spitch_i >= w_i)", "(spitch_i >= w_i)"),
    ("C5 alias accepted with pitch < width", "oh1_blt.sv",
     "(spitch_i == dpitch_i && spitch_i >= w_i)", "(spitch_i == dpitch_i)"),
    ("C6 touching spans counted as overlap", "oh1_blt.sv",
     "!(s_hi < d_lo || d_hi < s_lo)", "!(s_hi <= d_lo || d_hi < s_lo)"),
    ("C7 STATUS.blt_err not cleared by a start", "oh1_axi_lite.sv",
     "if (w_data_q[0]) blt_err_q <= 1'b0;", "if (1'b0) blt_err_q <= 1'b0;"),
    ("C8 check corner adds a pitch instead of width - 1", "oh1_blt.sv",
     "assign cs_inc = last_y ? w_i - IW'(1) : spitch_i;", "assign cs_inc = spitch_i;"),
    ("C10 STATUS.blt_err lags busy by a cycle", "oh1_axi_lite.sv",
     "{26'b0, blt_err_q || blt_err,", "{26'b0, blt_err_q,"),
    ("C9 single-row overlap exemption removed", "oh1_blt.sv",
     "(h_i == IW'(1) ||", "(1'b0 ||"),
]


def main():
    rows = []
    only = [a for a in sys.argv[2:]]              # optional: mutant ids (e.g. C1 B4) to run
    for name, f, old, new in MUTANTS:
        if only and name.split()[0] not in only:
            continue
        with tempfile.TemporaryDirectory() as td:
            rtl = Path(td) / "rtl"
            shutil.copytree(ROOT / "rtl", rtl)
            src = (rtl / f).read_text()
            assert src.count(old) == 1, f"{name}: pattern not unique in {f}"
            (rtl / f).write_text(src.replace(old, new))
            out = Path(td) / "out"
            r = subprocess.run([sys.executable, str(HERE / "run.py"), "--seeds", *SEEDS, "--n", "40",
                                "--no-report", "--fail-fast", "--rtl-dir", str(rtl), "--out", str(out)],
                               capture_output=True, text=True)
            log = r.stdout + r.stderr
            killed = r.returncode != 0
            first = next((ln.strip() for ln in log.splitlines()
                          if "ERROR" in ln and ("dut=" in ln or "Assertion" in ln)
                          or "Assertion failed" in ln), "")
            rows.append((name, f, "killed" if killed else "SURVIVED", first[:160]))
            print(rows[-1][:3], flush=True)
    md = ["# Mutation sanity check\n", "| Mutant | File | Result | First detection |",
          "|---|---|---|---|"]
    md += [f"| {n} | {f} | {res} | `{d}` |" for n, f, res, d in rows]
    dst = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "out"
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "mutation.md").write_text("\n".join(md) + "\n")
    survived = [r for r in rows if r[2] != "killed"]
    print(f"{len(rows) - len(survived)}/{len(rows)} mutants killed")
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
