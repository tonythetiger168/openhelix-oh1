#!/usr/bin/env python3
"""Mutation sanity check: does the environment catch real RTL bugs?

Each mutant is a one-line change applied to a fresh copy of rtl/. The sign-off regression
(8 seeds x 8 tests x SYNC_MEM 0/1, stopping at the first failing simulation) runs on it.

Classification (from the per-simulation results.xml and sim.log, never from the exit code alone):
  KILLED    a simulation logged a functional detection: a scoreboard error ("[cyc N] ...", which
            covers model compares, the snapshot oracle and the contract classifier) or a failed
            SVA ("Assertion failed"). The first such line is the "first detection".
  SURVIVED  every simulation ran and passed.
  TIMEOUT   the run hit --timeout, or a test failed on a timeout with no functional detection.
  INFRA     anything else: build/tool failure, simulator crash, missing results, a test error
            without a detection, or a non-zero exit with no failing simulation.
  NOT_RUN   not selected (partial runs only).

An unmutated control run must pass first, or nothing is classified. Each invocation writes a new
generation directory OUT/gen_<UTC>_<head>/ (report, per-mutant run.log, per-simulation
results.xml + sim.log, sha256 manifest); older generations are never touched. Only a COMPLETE
generation (every mutant id, control passed) also refreshes OUT/mutation.md.

  python verif/scripts/mutation_check.py [--out DIR] [--ids C1 B4 ...] [--jobs N] [--timeout S]
  python verif/scripts/mutation_check.py --selftest       (classifier / id checks, no simulation)

Exit: 0 COMPLETE with every mutant KILLED; 1 any SURVIVED / TIMEOUT / INFRA or failed control;
2 bad arguments (unknown, duplicate or empty ids); 3 PARTIAL (a subset; never a sign-off).
"""
import argparse
import datetime
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
ROOT = HERE.parent

SEEDS = [str(s) for s in range(1, 9)]     # the sign-off regression, stopping at the first failure
N_KERNELS = "40"
# simulation directories in run.py order (SYNC_MEM=0 seeds, then SYNC_MEM=1 seeds)
SIM_DIRS = [f"seed_{s}" for s in SEEDS] + [f"seed_{s}_sync" for s in SEEDS]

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
    ("C11 previous job's error wins over a same-cycle start", "oh1_axi_lite.sv",
     "if (blt_done)                irq_stat_q[2] <= 1'b1;",
     "if (blt_done)                irq_stat_q[2] <= 1'b1;\n      if (blt_err) blt_err_q <= 1'b1;"),
]


RE_SB = re.compile(r"\[cyc \d+\]")
RE_SVA = re.compile(r"Assertion failed|'assert' failed")
RE_TIMEOUT = re.compile(r"SimTimeoutError|[Tt]imeout|watchdog")


def mutant_ids():
    return [m[0].split()[0] for m in MUTANTS]


def select(args):
    """-> (ids to run in table order, complete?) ; raises ValueError on bad input."""
    known = mutant_ids()
    dup = sorted({k for k in known if known.count(k) > 1})
    if dup:
        raise ValueError(f"duplicate mutant ids in MUTANTS: {dup}")
    if args is None:
        return known, True
    if not args:
        raise ValueError("--ids given with no ids")
    dup = sorted({a for a in args if args.count(a) > 1})
    if dup:
        raise ValueError(f"duplicate ids on the command line: {dup}")
    bad = [a for a in args if a not in known]
    if bad:
        raise ValueError(f"unknown mutant ids: {bad} (known: {' '.join(known)})")
    return [k for k in known if k in args], set(args) == set(known)


def read_sim(d):
    """One simulation directory -> (state, detail).
    state: missing | pass | sb | sva | timeout | error"""
    log = (d / "sim.log").read_text(errors="replace") if (d / "sim.log").is_file() else ""
    xml = d / "results.xml"
    if not xml.is_file():
        for ln in log.splitlines():                  # an SVA $stop can end the simulator early
            if RE_SVA.search(ln):
                return "sva", ln.strip()
        return "missing", "no results.xml"
    try:
        root = ET.parse(xml).getroot()
    except ET.ParseError as e:
        return "missing", f"unreadable results.xml: {e}"
    cases = list(root.iter("testcase"))
    if not cases:
        return "missing", "results.xml lists no tests"
    msgs = [(c.get("name"), f.get("message") or (f.text or "").strip())
            for c in cases for f in list(c) if f.tag in ("failure", "error")]
    if not msgs:
        return "pass", f"{len(cases)} tests passed"
    for ln in log.splitlines():
        if RE_SVA.search(ln):
            return "sva", ln.strip()
        if "ERROR" in ln and RE_SB.search(ln):
            return "sb", ln.strip()
    name, msg = msgs[0]
    if RE_TIMEOUT.search(msg):
        return "timeout", f"{name}: {msg}"
    return "error", f"{name}: {msg}"


def classify(rc, timed_out, simroot):
    """-> (result, failing simulation, detail)"""
    states = []
    for name in SIM_DIRS:
        d = simroot / name
        if d.is_dir():
            states.append((name, *read_sim(d)))
    for name, st, det in states:                     # first non-passing simulation in run order
        if st in ("sb", "sva"):
            return "KILLED", name, det
        if st != "pass":
            if timed_out or st == "timeout":
                return "TIMEOUT", name, det
            return "INFRA", name, det
    if timed_out:
        return "TIMEOUT", "", f"run exceeded the timeout after {len(states)} simulations"
    if rc != 0:
        return "INFRA", "", f"exit code {rc} with no failing simulation ({len(states)} ran)"
    if len(states) != len(SIM_DIRS):
        ran = {s[0] for s in states}
        return "INFRA", "", f"exit 0 but simulations missing: {[n for n in SIM_DIRS if n not in ran]}"
    return "SURVIVED", "", f"{len(states)}/{len(SIM_DIRS)} simulations passed"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_one(name, f, old, new, gdir, timeout):
    """Run the regression on one mutant (name None = unmutated control)."""
    tag = name.split()[0] if name else "CONTROL"
    mdir = gdir / tag
    if mdir.exists():
        shutil.rmtree(mdir)
    mdir.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as td:
        rtl = Path(td) / "rtl"
        shutil.copytree(ROOT / "rtl", rtl)
        if name:
            src = (rtl / f).read_text()
            if src.count(old) != 1:
                (mdir / "run.log").write_text(f"pattern found {src.count(old)} times in {f}\n")
                return tag, f, "INFRA", "", f"pattern not unique ({src.count(old)}x) in {f}", ""
            (rtl / f).write_text(src.replace(old, new))
            (mdir / "mutant.txt").write_text(
                f"{name}\nfile: rtl/{f}\n- {old}\n+ {new}\nmutated file sha256: {sha(rtl / f)}\n")
        out = Path(td) / "out"
        cmd = [sys.executable, str(HERE / "run.py"), "--seeds", *SEEDS, "--n", N_KERNELS,
               "--no-report", "--fail-fast", "--rtl-dir", str(rtl), "--out", str(out)]
        timed_out = False
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            rc, log = r.returncode, r.stdout + r.stderr
        except subprocess.TimeoutExpired as e:
            timed_out, rc = True, None
            log = (e.stdout or b"").decode(errors="replace") + (e.stderr or b"").decode(errors="replace")
        (mdir / "run.log").write_text(f"$ {' '.join(cmd[1:])}\nexit: {rc}\n\n{log}")
        for b in ("build.log", "build_sync.log"):
            if (out / b).is_file():
                shutil.copy2(out / b, mdir / b)
        for s in SIM_DIRS:
            if (out / s).is_dir():
                (mdir / s).mkdir()
                for fn in ("results.xml", "sim.log"):
                    if (out / s / fn).is_file():
                        shutil.copy2(out / s / fn, mdir / s / fn)
        res, where, det = classify(rc, timed_out, mdir)
    files = sorted(p for p in mdir.rglob("*") if p.is_file())
    h = hashlib.sha256()
    for p in files:
        h.update(str(p.relative_to(mdir)).encode() + b"\0" + p.read_bytes())
    (mdir / "SHA256SUMS").write_text("".join(f"{sha(p)}  {p.relative_to(mdir)}\n" for p in files))
    return tag, f, res, where, det, h.hexdigest()


def tool_versions():
    v = []
    for cmd in (["verilator", "--version"],
                [sys.executable, "-c", "import cocotb, pyuvm; print('cocotb', cocotb.__version__)"]):
        try:
            v.append(subprocess.run(cmd, capture_output=True, text=True).stdout.strip())
        except OSError as e:
            v.append(f"{cmd[0]}: {e}")
    try:
        from importlib.metadata import version
        v.append(f"pyuvm {version('pyuvm')}")
    except Exception as e:                         # noqa: BLE001
        v.append(f"pyuvm: {e}")
    return "; ".join(v)


def git(*a):
    return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True).stdout.strip()


def selftest():
    import os
    fails = []

    def check(what, got, exp):
        if got != exp:
            fails.append(f"{what}: got {got!r}, expected {exp!r}")

    known = mutant_ids()
    check("ids unique", len(set(known)), len(known))
    check("full", select(None), (known, True))
    check("subset", select([known[1], known[0]]), ([known[0], known[1]], False))
    check("all named", select(list(reversed(known)))[1], True)
    for bad in (["ZZ9"], [], [known[0], known[0]], [known[0], "zz"]):
        try:
            select(bad)
            fails.append(f"select({bad}) accepted")
        except ValueError:
            pass

    xml_pass = '<testsuites><testsuite tests="1"><testcase name="t"/></testsuite></testsuites>'

    def xml_fail(msg):
        return ('<testsuites><testsuite tests="1" failures="1"><testcase name="t">'
                f'<failure message="{msg}"/></testcase></testsuite></testsuites>')

    def case(sims, rc=1, timed_out=False):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name, (xml, log) in sims.items():
                (root / name).mkdir()
                if xml is not None:
                    (root / name / "results.xml").write_text(xml)
                (root / name / "sim.log").write_text(log)
            return classify(rc, timed_out, root)[0]

    allpass = {n: (xml_pass, "ok") for n in SIM_DIRS}
    check("clean run", case(allpass, rc=0), "SURVIVED")
    check("rc!=0, nothing ran (build failure)", case({}, rc=1), "INFRA")
    check("rc!=0, all passed", case(allpass, rc=1), "INFRA")
    check("rc 0, one simulation missing", case({n: v for n, v in allpass.items()
                                                 if n != SIM_DIRS[-1]}, rc=0), "INFRA")
    check("process timeout", case({SIM_DIRS[0]: (xml_pass, "")}, rc=None, timed_out=True), "TIMEOUT")
    check("scoreboard", case({SIM_DIRS[0]: (xml_fail("AssertionError: 3 scoreboard mismatches"),
                                            "1.0ns ERROR uvm [cyc 12] pc: dut=0x4 model=0x8")}),
          "KILLED")
    check("sva, no xml", case({SIM_DIRS[0]: (None, "%Error: x.sv:3: Assertion failed in TOP.u")}),
          "KILLED")
    check("crash, no xml", case({SIM_DIRS[0]: (None, "Segmentation fault")}), "INFRA")
    check("python error", case({SIM_DIRS[0]: (xml_fail("AttributeError: x"), "Traceback")}), "INFRA")
    check("test timeout", case({SIM_DIRS[0]: (xml_fail("SimTimeoutError"), "")}), "TIMEOUT")
    check("empty xml", case({SIM_DIRS[0]: ("<testsuites/>", "")}), "INFRA")
    check("scoreboard after pass", case({SIM_DIRS[0]: (xml_pass, ""), SIM_DIRS[1]: (
        xml_fail("scoreboard mismatches"), "ERROR [cyc 5] blt_mem_addr: dut=0x1 model=0x2")}), "KILLED")
    del os
    for f_ in fails:
        print("SELFTEST FAIL:", f_)
    print(f"selftest: {'PASS' if not fails else 'FAIL'} ({len(fails)} failures)")
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(HERE / "out"))
    ap.add_argument("--ids", nargs="*", default=None, help="run only these mutant ids (PARTIAL)")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--timeout", type=int, default=3600, help="seconds per regression run")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(selftest())
    try:
        ids, complete = select(a.ids)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)

    head = git("rev-parse", "HEAD")
    dirty = git("status", "--porcelain", "--", "rtl", "verif")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    gdir = Path(a.out) / f"gen_{stamp}_{head[:7]}"
    gdir.mkdir(parents=True)
    print(f"generation {gdir.name}: {len(ids)} mutants, {'COMPLETE' if complete else 'PARTIAL'}",
          flush=True)

    ctl = run_one(None, None, None, None, gdir, a.timeout)
    print("control:", ctl[2], ctl[4], flush=True)
    rows = []
    if ctl[2] == "SURVIVED":
        todo = [m for m in MUTANTS if m[0].split()[0] in ids]
        with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
            futs = [ex.submit(run_one, *m, gdir, a.timeout) for m in todo]
            for fu in futs:
                rows.append(fu.result())
                print(rows[-1][:4], flush=True)
    got = {r[0] for r in rows}
    for m in MUTANTS:                              # every unselected / unrun mutant is listed
        t = m[0].split()[0]
        if t not in got:
            rows.append((t, m[1], "NOT_RUN", "", "not selected" if t not in ids else
                         "control failed", ""))
    order = {t: i for i, t in enumerate(mutant_ids())}
    rows.sort(key=lambda r: order[r[0]])
    count = {k: sum(r[2] == k for r in rows) for k in
             ("KILLED", "SURVIVED", "TIMEOUT", "INFRA", "NOT_RUN")}
    ok_ctl = ctl[2] == "SURVIVED"
    status = "COMPLETE" if complete and ok_ctl and count["NOT_RUN"] == 0 else "PARTIAL"
    signoff = status == "COMPLETE" and count["KILLED"] == len(MUTANTS)

    md = [f"# Mutation sanity check: generation {gdir.name}\n",
          f"- Status: **{status}**{' / sign-off PASS' if signoff else ' / not a sign-off'}: "
          + ", ".join(f"{k} {v}" for k, v in count.items()) + f" of {len(MUTANTS)} mutants",
          f"- Head: `{head}`{' (rtl/ or verif/ dirty)' if dirty else ''}",
          f"- Selected: {'all' if complete else ' '.join(ids)}",
          f"- Regression per mutant: run.py --seeds {' '.join(SEEDS)} --n {N_KERNELS} --fail-fast, "
          f"all 8 tests, SYNC_MEM 0 then 1 ({len(SIM_DIRS)} simulations max), timeout {a.timeout} s",
          f"- Control (unmutated): **{ctl[2]}**, {ctl[4]}, digest `{ctl[5][:16]}`",
          f"- Tools: {tool_versions()}",
          "- KILLED needs a scoreboard error or failed SVA in the log; infrastructure failures,"
          " timeouts and unselected mutants are listed separately and never count as killed.",
          "- Per-mutant logs: `<id>/run.log`, `<id>/seed_*/{results.xml,sim.log}`, `<id>/SHA256SUMS`"
          " (digest = sha256 over those files).\n",
          "| Mutant | File | Result | Failing sim | First detection | Digest |",
          "|---|---|---|---|---|---|"]
    md += [f"| {t} | {f} | {res} | {w} | `{d[:150].replace('|', '/')}` | `{h[:16]}` |"
           for t, f, res, w, d, h in rows]
    text = "\n".join(md) + "\n"
    (gdir / "mutation.md").write_text(text)
    if status == "COMPLETE":
        (Path(a.out) / "mutation.md").write_text(text)
    print(f"{status}: " + ", ".join(f"{k} {v}" for k, v in count.items()) + f" -> {gdir / 'mutation.md'}")
    if not ok_ctl or any(count[k] for k in ("SURVIVED", "TIMEOUT", "INFRA")):
        sys.exit(1)
    sys.exit(0 if signoff else 3)


if __name__ == "__main__":
    main()
