# OH-1 synthesis and static timing (rev 3, BitBLT)

`python3 syn/run_syn.py --sta /path/to/sta`: yosys-slang front end (pip `yowasp-yosys`), Yosys
0.33 synth + ABC, OpenSTA (built from source). NanGate 45 nm open cell library, typical corner,
no wire load, clock target 1250 ps (800 MHz), input / output delay 20% of the period, reset false
path. Logic and flops only; the 16 KB imem / dmem are outside these blocks.

| block | top | area (um2) | cells | flops | WNS (ns) | min period (ns) | fmax (MHz) |
|---|---|---:|---:|---:|---:|---:|---:|
| blt | oh1_blt (engine alone) | 1,856 | 1,439 | 84 | 0 | 0.75 | 1,327 |
| axi | oh1_axi_lite rev 3 (wrapper + BitBLT registers + engine) | 5,983 | 3,484 | 509 | 0 | 1.02 | 977 |
| axi_rev2 | oh1_axi_lite rev 2 (main before this change) | 3,152 | 1,541 | 316 | 0 | 0.83 | 1,212 |
| core | oh1_core, 4 lanes | 121,871 | 93,394 | 4,501 | -10.16 | 11.23 | 89 |

**Cost of the BitBLT: +2,831 um2 and +193 flops** (axi minus axi_rev2: the engine plus its
109 register bits and read mux), which is **2.3% of oh1_core** and about 2.2% of core + wrapper
logic. The engine meets 800 MHz with margin; it does not touch the core's critical path (the
core's own 89 MHz in this flow is its pre-existing single-cycle MUL / vdot4 datapath).

Worst BitBLT path: pitch input -> row-jump subtract (pitch - width + 1) -> address add -> sp_q / dp_q.
