#!/usr/bin/env python3
"""OH-1 synthesis (Yosys) and static timing (OpenSTA) on the NanGate 45 nm open library.

    python3 syn/run_syn.py [blocks..] [--period 2500] [--sta /path/to/sta]

Blocks: blt (oh1_blt alone), axi (oh1_axi_lite with the BitBLT, this tree), axi_rev2 (the
wrapper as merged before the BitBLT, from git `main`, for the area delta), core (oh1_core,
4 lanes, for scale).

Flow: yosys-slang (pip yowasp-yosys) reads the SystemVerilog and writes flat Verilog; native
Yosys (>= 0.33) runs synth -flatten, dfflibmap and ABC with a delay target; OpenSTA reads the
netlist with the same Liberty, one clock on clk_i, inputs arriving / outputs required at 20%
of the period, reset as a false path. Logic and flops only: memories are outside these blocks.
Liberty: NangateOpenCellLibrary_typical.lib (OpenROAD-flow-scripts), typical, no wire load.
Results: syn/out/<block>/ and syn/out/report.md.
"""
import argparse
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "out"
LIB_URL = ("https://raw.githubusercontent.com/The-OpenROAD-Project/OpenROAD-flow-scripts/master/"
           "flow/platforms/nangate45/lib/NangateOpenCellLibrary_typical.lib")
LIB = OUT / "nangate45_typical.lib"
BLOCKS = {
    "blt": dict(top="oh1_blt", files=["rtl/oh1_blt.sv"], params={"IW": 12}),
    "axi": dict(top="oh1_axi_lite", files=["rtl/oh1_blt.sv", "rtl/oh1_axi_lite.sv"], params={}),
    "axi_rev2": dict(top="oh1_axi_lite", files=["git:main:rtl/oh1_axi_lite.sv"], params={}),
    "core": dict(top="oh1_core", files=["rtl/oh1_pkg.sv", "rtl/oh1_decode.sv", "rtl/oh1_core.sv"],
                 params={}),
}


def sh(cmd, log, cwd):
    with open(log, "w") as f:
        r = subprocess.run(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT)
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} failed ({r.returncode}), see {log}\n{Path(log).read_text()[-1500:]}")


def run(name, cfg, period, tools):
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "rtl").mkdir(exist_ok=True)
    names = []
    for f in cfg["files"]:                            # yowasp sees the working directory only
        if f.startswith("git:"):
            _, rev, path = f.split(":", 2)
            txt = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT, check=True,
                                 capture_output=True, text=True).stdout
            (d / "rtl" / Path(path).name).write_text(txt)
            names.append(f"rtl/{Path(path).name}")
        else:
            shutil.copy(ROOT / f, d / "rtl")
            names.append(f"rtl/{Path(f).name}")
    gs = " ".join(f"-G {k}={v}" for k, v in cfg["params"].items())
    sh([tools["yowasp"], "-q", "-p", f"read_slang -j 1 {' '.join(names)} --top {cfg['top']} {gs}; "
        f"proc; flatten; bwmuxmap; opt_clean; write_verilog -noattr {name}_rtl.v"], d / "frontend.log", d)
    lib = str(LIB)
    for mode, abc in (("sized", f"+strash;dretime;map,-D,{period};buffer,-p;upsize,-D,{period};"
                                f"dnsize,-D,{period};stime,-p"),
                      ("plain", f"+strash;dretime;map,-D,{period};topo;stime,-p")):
        script = (f"read_verilog {name}_rtl.v; synth -top {cfg['top']} -flatten; "
                  f"dfflibmap -liberty {lib}; abc -liberty {lib} -D {period} -script {abc}; "
                  f"setundef -zero; hilomap -hicell LOGIC1_X1 Z -locell LOGIC0_X1 Z; opt_clean; "
                  f"stat -liberty {lib}; write_verilog -noattr -noexpr -nohex -nodec {name}_net.v")
        try:
            sh([tools["yosys"], "-q", "-l", "synth.log", "-p", script], d / "yosys.out", d)
            break
        except RuntimeError:
            if mode == "plain":
                raise
    log = (d / "synth.log").read_text()
    area = float(re.findall(r"Chip area for (?:top )?module.*?:\s*([\d.]+)", log)[-1])
    cells = int(re.findall(r"Number of cells:\s*(\d+)", log)[-1])
    ffs = sum(int(n) for _, n in re.findall(r"\s(DFF\w*)\s+(\d+)", log.split("Chip area")[-2][-30000:]))
    res = dict(block=name, top=cfg["top"], area=area, cells=cells, ffs=ffs, mode=mode)
    if tools.get("sta"):
        io = period * 0.2 / 1000.0
        tcl = d / "sta.tcl"
        tcl.write_text(f"""read_liberty {lib}
read_verilog {name}_net.v
link_design {cfg['top']}
create_clock -name clk -period {period / 1000.0} [get_ports clk_i]
set_input_delay {io} -clock clk [delete_from_list [all_inputs] [get_ports clk_i]]
set_output_delay {io} -clock clk [all_outputs]
set_false_path -from [get_ports rst_ni]
report_checks -path_delay max -digits 3
report_wns -digits 3
report_tns -digits 3
report_clock_min_period
exit
""")
        sh([tools["sta"], "-no_init", "-exit", str(tcl)], d / "sta.log", d)
        s = (d / "sta.log").read_text()
        res["wns"] = float(re.search(r"wns\s+(?:max\s+)?(-?[\d.]+)", s).group(1))
        res["tns"] = float(re.search(r"tns\s+(?:max\s+)?(-?[\d.]+)", s).group(1))
        m = re.search(r"period_min\s*=\s*([\d.]+)\s*fmax\s*=\s*([\d.]+)", s)
        res["pmin"], res["fmax"] = (float(m.group(1)), float(m.group(2))) if m else (None, None)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("blocks", nargs="*", default=list(BLOCKS))
    ap.add_argument("--period", type=int, default=1250, help="clock period, ps (1250 = 800 MHz)")
    ap.add_argument("--yowasp", default=shutil.which("yowasp-yosys") or "yowasp-yosys")
    ap.add_argument("--yosys", default=shutil.which("yosys") or "yosys")
    ap.add_argument("--sta", default=shutil.which("sta"))
    a = ap.parse_args(argv)
    OUT.mkdir(exist_ok=True)
    if not LIB.exists():
        urllib.request.urlretrieve(LIB_URL, LIB)
    tools = dict(yowasp=a.yowasp, yosys=a.yosys, sta=a.sta)
    rows = []
    for b in a.blocks:
        try:
            r = run(b, BLOCKS[b], a.period, tools)
        except RuntimeError as e:
            print(f"{b}: FAILED: {e}", file=sys.stderr)
            continue
        rows.append(r)
        print(r)
    lines = [f"Clock target {a.period} ps ({1e6 / a.period:.0f} MHz), NanGate45 typical.\n",
             "| block | top | area (um2) | cells | flops | WNS (ns) | TNS (ns) | min period (ns) | fmax (MHz) |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for r in rows:
        lines.append(f"| {r['block']} | {r['top']} | {r['area']:.0f} | {r['cells']} | {r['ffs']} | "
                     f"{r.get('wns', '-')} | {r.get('tns', '-')} | {r.get('pmin', '-')} | {r.get('fmax', '-')} |")
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    return 0 if len(rows) == len(a.blocks) else 1


if __name__ == "__main__":
    sys.exit(main())
