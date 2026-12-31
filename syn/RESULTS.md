# OH-1 synthesis and static timing (rev 3, BitBLT with alias / range check)

`python3 syn/run_syn.py --sta /path/to/sta`: yosys-slang front end (pip `yowasp-yosys`), Yosys
0.33 synth + ABC, OpenSTA (built from source). NanGate 45 nm open cell library, typical corner,
no wire load, clock target 1250 ps (800 MHz), input / output delay 20% of the period, reset false
path, no fanout repair. Logic and flops only; the 16 KB imem / dmem are outside these blocks.

| block | top | area (um2) | cells | flops | WNS (ns) | fmax (MHz) |
|---|---|---:|---:|---:|---:|---:|
| blt | oh1_blt (engine + alias / range check) | 2,707 | 2,319 | 87 | 0 | >800 |
| axi | oh1_axi_lite rev 3 (wrapper + BitBLT registers + engine) | 6,822 | 4,255 | 513 | -0.072 | 756 |
| axi_rev2 | oh1_axi_lite rev 2 (main before this change) | 3,152 | 1,541 | 316 | 0 | 1,212 |
| core | oh1_core, 4 lanes | 121,871 | 93,394 | 4,501 | -10.16 | 89 |

**Cost of the BitBLT: +3,670 um2 and +197 flops** (axi minus axi_rev2), **3.0% of oh1_core**.
The first version without the alias / range check was +2,831 um2 (2.3%); the check (corner walk
with carry, span compare, pitch / direction rule) adds about 840 um2.

Timing: the engine alone meets 800 MHz. In the wrapper the worst path (-0.07 ns, 756 MHz) starts
at a high-fanout register output (0.61 ns on an unbuffered DFFR_X1; this flow has no fanout
repair) into the BitBLT next-state logic. It is far above the core's own 89 MHz in this flow (its
pre-existing single-cycle MUL / vdot4 datapath), so the BitBLT does not limit OH-1. The alias
check compare was split into B_CHK (corner walk) and B_EVAL (compare) to keep it off that path.
