# OH-1 AXI4-Lite register map

Applies to `rtl/oh1_axi_lite.sv` (VERSION `0x0002_0003`). All registers are 32-bit.

## Address windows

| Address | Target | Notes |
| --- | --- | --- |
| `0x0000_0000`–`0x0000_00FF` | Registers | Unmapped offsets return SLVERR |
| `0x1xxx_xxxx` | imem, word index = `addr[27:2]` | Index ≥ MEM_WORDS → SLVERR; writes while busy → SLVERR |
| `0x2xxx_xxxx` | dmem, word index = `addr[27:2]` | Index ≥ MEM_WORDS → SLVERR |
| anything else | — | DECERR |

## Registers

| Offset | Name | Access | Bits |
| --- | --- | --- | --- |
| `0x00` | CTRL | RW | `[0]` start (write 1; ignored while busy), `[1]` irq_en |
| `0x04` | STATUS | RO | `[0]` done, `[1]` illegal, `[2]` busy, `[3]` stk_ovf, `[4]` blt_busy, `[5]` blt_err (last BitBLT job rejected, cleared by the next start, including a start written in the cycle the rejection lands) |
| `0x08` | PROG_BASE | RW | Start PC (byte address) used by the next start |
| `0x0C` | DATA_BASE | RW | Reserved for DMA (scratch) |
| `0x10` | PROG_LEN | RW | Reserved for DMA (scratch) |
| `0x14` | IRQ_STAT | R/W1C | `[0]` done event, `[1]` fault event (illegal or stk_ovf), `[2]` BitBLT done event (also for a rejected job) |
| `0x18` | VERSION | RO | `0x0002_0003` (rev 2 adds MUL, JAL/JALR, vdot4.i8; rev 3 adds the BitBLT) |
| `0x1C` | CAP | RO | `{MEM_WORDS[15:0], STK_P[7:0], LANES_P[7:0]}` |
| `0x20` | BLT_CTRL | RW | `[0]` start (write 1, reads 0), `[1]` copy (0 = fill), `[2]` key, `[3]` dir (1 = descending) |
| `0x24` | BLT_SRC | RW | `[11:0]` source word index (first word processed) |
| `0x28` | BLT_DST | RW | `[11:0]` destination word index (first word processed) |
| `0x2C` | BLT_SIZE | RW | `[11:0]` width in words, `[27:16]` height in rows |
| `0x30` | BLT_PITCH | RW | `[11:0]` source pitch, `[27:16]` destination pitch (words) |
| `0x34` | BLT_COLOR | RW | fill colour, or the transparent colour of a keyed copy |

BLT field widths are log2(MEM_WORDS) bits (12 for 16 KB); unused bits read 0. Writes to any
BLT register while STATUS.blt_busy return SLVERR and change nothing.

Writes to RO registers return SLVERR. WSTRB is honoured on RW registers and forwarded to memory as `mem_wstrb_o`.

## Behaviour

- AW and W are accepted independently, in any order. One write and one read can be outstanding.
- `irq_o = irq_en & |IRQ_STAT`. Events are latched on the rising edge of core done / fault, so clearing IRQ_STAT drops the line even while the core still reports done.
- A start after done relaunches the core without reset: control state, done, illegal and stk_ovf are cleared; the register files keep their contents.
- Memory reads wait two cycles after driving `mem_addr_o`, so both combinational and 1-cycle synchronous (BRAM) memories work.

## Typical driver sequence

1. Write the program into the imem window, data into the dmem window.
2. Write PROG_BASE, then CTRL = `0x3` (start + irq_en).
3. On IRQ: read STATUS (check illegal / stk_ovf), write IRQ_STAT = `0x3`, read results from dmem.

## BitBLT (rev 3)

A classic rectangle engine on dmem (`rtl/oh1_blt.sv`, about 3.7k um2 in NanGate 45, see
`syn/RESULTS.md`). One pixel is one 32-bit dmem word: ARGB8888, or four packed 8-bit pixels
with the width counted in words. No scaling, blending, format conversion or warp: those are
in the OH-G2D engine of OH-2 and later.

| BLT_CTRL[2:1] | Operation |
| --- | --- |
| copy = 0 | FILL: every destination word = BLT_COLOR (the key bit is ignored) |
| copy = 1, key = 0 | COPY: destination = source |
| copy = 1, key = 1 | keyed COPY: source words equal to BLT_COLOR are not written (sprites) |

- Traversal: row by row, word by word. dir = 0 starts at the top-left word and walks right
  and down; dir = 1 starts at the bottom-right word (BLT_SRC / BLT_DST point at it) and
  walks left and up.
- Width or height 0 finishes at once (done event, no write, no error).

### Alias and range contract

Before touching memory the engine checks the job (h cycles). It is **rejected** (done
event, STATUS.blt_err = 1, nothing written) when:

1. a rectangle it touches (the destination; for COPY also the source) does not lie inside
   dmem `[0, MEM_WORDS)`: there is no modulo wrap-around; or
2. COPY, and the linear address spans `[lowest, highest]` word of source and destination
   intersect, unless **both** hold:
   - the job is one row (h = 1), or BLT_PITCH has src pitch = dst pitch >= width
     (then the engine reads source words in address order), and
   - the direction protects the source words not yet read: dir = 0 with dst <= src, or
     dir = 1 with dst >= src (indices of the first word processed).

Every accepted COPY writes each destination word with the source word as it was when the
job started (memmove semantics; keyed words are left untouched), even when the rectangles
overlap. The span test is conservative: interleaved rectangles whose spans intersect but
whose words do not are rejected, so drivers should stage such copies (copy to a free area
first) or split them. Rectangles whose rows overlap each other (pitch < width) are fine
without aliasing; the later row wins.

`MEM_WORDS` must be a power of two in [2, 65536] (elaboration `$fatal` otherwise), so word
indices are exactly log2(MEM_WORDS) <= 16 bits and fit the 16-bit BLT_SIZE / BLT_PITCH fields.
- Speed at full grant: h cycles of checking, then FILL 1 cycle per word, COPY 4 cycles per word (3 for a keyed-out word).
- The engine has its own dmem word port `blt_mem_*` (request held until `blt_mem_gnt_i`,
  read data two cycles after the grant, so combinational and BRAM memories both work).
  Integrators give it a dmem port or arbitrate it with another one through the grant.
  Kernels, AXI and the BitBLT may all run at once; there is no ordering between them
  beyond the memory's own write order.

Driver sequence: write BLT_SRC, BLT_DST, BLT_SIZE, BLT_PITCH, BLT_COLOR, then BLT_CTRL with
start = 1; wait for STATUS.blt_busy = 0 or the IRQ (IRQ_STAT[2], with CTRL.irq_en), check
STATUS.blt_err, then clear IRQ_STAT[2].
