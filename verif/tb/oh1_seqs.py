"""OH-1 sequences: AXI register/memory access, kernel launch, side traffic, faults."""
import random

import cocotb
from pyuvm import uvm_sequence, ConfigDB

from oh1_env import BusItem
from oh1_isa import MEM_WORDS, enc_i, enc_c3, enc_csrr, enc_sw, K, F3_TEXIT, CSR_TID
from oh1_progen import ProgGen, Knobs

REG = dict(CTRL=0x00, STATUS=0x04, PROG_BASE=0x08, DATA_BASE=0x0C, PROG_LEN=0x10,
           IRQ_STAT=0x14, VERSION=0x18, CAP=0x1C)
BLT = dict(CTRL=0x20, SRC=0x24, DST=0x28, SIZE=0x2C, PITCH=0x30, COLOR=0x34)
UNMAPPED = [0x38, 0x3C, 0x40, 0x80, 0xFC, 0x02, 0x05]
IMEM, DMEM = 0x1000_0000, 0x2000_0000


class BaseSeq(uvm_sequence):
    def __init__(self, name="base", rng=None, timing=0.3):
        super().__init__(name)
        self.rng = rng or random.Random(cocotb.RANDOM_SEED)
        self.timing = timing          # probability of random handshake delays

    def _t(self):
        r = self.rng
        if r.random() < self.timing:
            return dict(aw_dly=r.randint(0, 3), w_dly=r.randint(0, 3), resp_dly=r.randint(0, 3))
        return {}

    async def item(self, **kw):
        it = BusItem(**kw)
        await self.start_item(it)
        await self.finish_item(it)
        return it

    async def write(self, addr, data, strb=0xF):
        return await self.item(op="write", addr=addr, data=data, strb=strb, **self._t())

    async def read(self, addr):
        return await self.item(op="read", addr=addr, **self._t())

    async def write_read(self, waddr, data, raddr, strb=0xF):
        return await self.item(op="write_read", addr=waddr, data=data, strb=strb, raddr=raddr,
                               **self._t())

    async def idle(self, n):
        return await self.item(op="idle", cycles=n)

    async def reset(self, n=3):
        return await self.item(op="reset", cycles=n)

    async def inject(self):
        return await self.item(op="inject")

    def sb(self):
        return ConfigDB().get(None, "", "SCOREBOARD")


class RegAccessSeq(BaseSeq):
    """Random register-page and window accesses, including error responses."""

    def __init__(self, name="reg_access", n=60, **kw):
        super().__init__(name, **kw)
        self.n = n

    def rand_addr(self):
        r = self.rng
        c = r.randrange(8)
        if c < 3:
            return r.choice(list(REG.values()))
        if c == 3:
            return r.choice(UNMAPPED)                                      # unmapped / unaligned
        if c == 4:
            return r.choice([IMEM, DMEM]) | (r.randrange(MEM_WORDS) << 2)
        if c == 5:
            return r.choice([IMEM, DMEM]) | (r.randrange(MEM_WORDS, 1 << 26) << 2)   # out of range
        if c == 6:
            return r.choice([0x100, 0x0100_0000, 0x3000_0000, 0xF000_0000, r.getrandbits(32)])
        if c == 7 and r.random() < 0.5:
            return r.choice(list(BLT.values()))
        return r.choice([REG["PROG_BASE"], REG["DATA_BASE"], REG["PROG_LEN"]])

    async def body(self):
        r = self.rng
        for _ in range(self.n):
            a = self.rand_addr()
            if a in (REG["CTRL"], BLT["CTRL"]):
                d = r.getrandbits(32) & ~1        # never start a kernel / BitBLT from here
            elif a == REG["IRQ_STAT"]:
                d = r.getrandbits(32)
            else:
                d = r.getrandbits(32)
            if (a >> 28) == 1 and r.random() < 0.8:
                continue                          # keep imem mostly intact
            op = r.randrange(5)
            strb = r.choice([0xF, 0xF, 0x0, 0x1, 0x2, 0x4, 0x8, 0x3, 0xC, 0x5, 0xA, 0x7, 0xE])
            if op < 2:
                await self.write(a, d, strb)
            elif op < 4:
                await self.read(a)
            else:
                await self.write_read(a, d, self.rand_addr(), strb)


class RegStrobeSweepSeq(BaseSeq):
    """Every register offset (and an unmapped one) written with every strobe class."""

    async def body(self):
        r = self.rng
        for off in list(REG.values()) + list(BLT.values()) + [0x40]:
            for strb in (0xF, 0x0, 0x1, 0x3, 0x5, 0x2, 0x4, 0x8, 0xC):
                if strb in (0x2, 0x4, 0x8, 0xC) and off not in BLT.values():
                    continue
                d = r.getrandbits(32)
                if off in (REG["CTRL"], BLT["CTRL"]):
                    d &= ~1                       # do not start a kernel / BitBLT
                await self.write(off, d, strb)
                await self.read(off)


class KernelSeq(BaseSeq):
    """Load a random program over AXI, launch it, generate side traffic while it
    runs, wait for completion (STATUS polling or IRQ) with a watchdog, clean up."""

    def __init__(self, name="kernel", knobs=None, side=0.5, watchdog=4000, prog=None,
                 blt_ctrl=None, **kw):
        super().__init__(name, **kw)
        self.blt_ctrl = blt_ctrl      # start this BitBLT right after the kernel launch
        self.knobs = knobs or Knobs()
        self.side = side
        self.wd = watchdog
        self.prog = prog

    async def load(self, p):
        r = self.rng
        for i, w in enumerate(p.words):
            a = IMEM | ((((p.base >> 2) + i) & (MEM_WORDS - 1)) << 2)
            if r.random() < 0.1:                  # split into two half-word strobed writes
                await self.write(a, w, 0x3)
                await self.write(a, w, 0xC)
            else:
                await self.write(a, w)
        for idx, v in p.dinit.items():
            await self.write(DMEM | (idx << 2), v, r.choice([0xF, 0xF, 0xF, 0x1, 0x6, 0x8]))

    async def side_traffic(self):
        r = self.rng
        c = r.randrange(12)
        if c == 9:
            await self.write(r.choice([0x3000_0000, 0x100, IMEM | (5000 << 2), DMEM | (1 << 27)]),
                             r.getrandbits(32))                                      # DECERR / SLVERR
        elif c == 10:
            await self.read(r.choice([0xF000_0000, 0x200, IMEM | (4096 << 2), DMEM | (9999 << 2)]))
        elif c == 11:
            await self.item(op="write_pair", addr=DMEM | (r.randrange(64, 128) << 2),
                            data=r.getrandbits(32), raddr=DMEM | (r.randrange(128, 192) << 2),
                            resp_dly=r.randint(1, 3))
        elif c == 0:
            await self.write(IMEM | (r.randrange(MEM_WORDS) << 2), r.getrandbits(32))  # SLVERR while busy
        elif c == 1:
            await self.write(REG["CTRL"], r.getrandbits(2))                           # start ignored
        elif c == 2:
            await self.inject()                                                       # pin-level start
        elif c == 3:
            await self.read(DMEM | (r.randrange(64) << 2))
        elif c == 4:
            await self.write(DMEM | (r.randrange(64, MEM_WORDS) << 2), r.getrandbits(32))
        elif c == 5:
            await self.read(IMEM | (r.randrange(MEM_WORDS) << 2))
        elif c == 6:
            await self.write_read(REG["PROG_LEN"], r.getrandbits(32), REG["STATUS"])
        else:
            await self.read(REG["STATUS"])

    async def body(self):
        r = self.rng
        sb = self.sb()
        p = self.prog or ProgGen(r, self.knobs).gen()
        await self.load(p)
        if r.random() < 0.2:
            for b in range(4):
                await self.write(REG["PROG_BASE"], p.base, 1 << b)
        else:
            await self.write(REG["PROG_BASE"], p.base)
        irq_en = r.random() < 0.5
        await self.write(REG["CTRL"], 1 | (int(irq_en) << 1))
        if self.blt_ctrl is not None:
            await self.write(0x20, self.blt_ctrl)
        top = cocotb.top
        t0 = sb.cycles
        while True:
            if sb.cycles - t0 > self.wd:
                sb.watchdog()
                if r.random() < 0.5:
                    await self.reset(r.randint(1, 4))
                else:
                    # the kernel cannot be stopped from the bus; recover with a reset
                    await self.reset()
                return
            if r.random() < self.side:
                await self.side_traffic()
            if irq_en:
                await self.idle(r.randint(1, 8))
                if not int(top.irq.value):
                    continue
            it = await self.read(REG["STATUS"])
            if not (it.rdata >> 2) & 1 and not (it.rdata >> 4) & 1:   # kernel and BitBLT idle
                break
        if r.random() < 0.05:
            await self.reset()                    # reset straight after completion
            return
        await self.read(REG["STATUS"])
        await self.read(REG["IRQ_STAT"])
        await self.write(REG["IRQ_STAT"], r.choice([1, 2, 3, 3, 0]), r.choice([0xF, 0xF, 0x1, 0x2]))
        await self.read(REG["IRQ_STAT"])
        for _ in range(r.randint(0, 4)):
            await self.read(DMEM | (r.randrange(64) << 2))


class MidRunResetSeq(BaseSeq):
    """Launch a long kernel and reset while it is running."""

    async def body(self):
        r = self.rng
        words = [enc_csrr(1, CSR_TID), enc_i(K.ADDI, 10, 0, 50)]
        loop = len(words)
        words += [enc_i(K.ADDI, 3, 3, 1), enc_sw(3, 0, 0x40), enc_i(K.ADDI, 10, 10, -1)]
        from oh1_isa import enc_b
        words += [enc_b(K.BNE, 10, 0, (loop - len(words)) * 4), enc_c3(F3_TEXIT)]
        base = r.randrange(MEM_WORDS) << 2
        for i, w in enumerate(words):
            await self.write(IMEM | ((((base >> 2) + i) & (MEM_WORDS - 1)) << 2), w)
        await self.write(REG["PROG_BASE"], base)
        await self.write(REG["CTRL"], 1)
        await self.idle(r.randint(5, 60))
        if r.random() < 0.5:
            await self.item(op="read_reset", addr=DMEM | (r.randrange(64) << 2), cycles=r.randint(1, 3))
        else:
            await self.reset(r.randint(1, 3))


class DmemSweepSeq(BaseSeq):
    """Read back a dmem region over AXI (every read is checked by the scoreboard)."""

    def __init__(self, name="dmem_sweep", lo=0, hi=MEM_WORDS, **kw):
        super().__init__(name, **kw)
        self.lo, self.hi = lo, hi

    async def body(self):
        for i in range(self.lo, self.hi):
            await self.read(DMEM | (i << 2))


class IdleResetSeq(BaseSeq):
    """Reset while no kernel is running."""

    async def body(self):
        await self.idle(self.rng.randint(1, 4))
        await self.reset(self.rng.randint(1, 3))


# =============================================================================
# BitBLT
# =============================================================================
def blt_reference(mem, cfg):
    """High-level BitBLT semantics (independent of the cycle model): rows and words in
    traversal order, reads see earlier writes of the same job, word indices wrap."""
    M = MEM_WORDS - 1
    out = list(mem)
    s = -1 if cfg["dir"] else 1
    for y in range(cfg["h"]):
        for x in range(cfg["w"]):
            d = (cfg["dst"] + s * (y * cfg["dp"] + x)) & M
            if cfg["copy"]:
                v = out[(cfg["src"] + s * (y * cfg["sp"] + x)) & M]
                if cfg["key"] and v == cfg["color"]:
                    continue
                out[d] = v
            else:
                out[d] = cfg["color"]
    return out


class BltSeq(BaseSeq):
    """Program and run BitBLT jobs on dmem: random mode (fill / copy / keyed copy),
    direction, rectangle, pitches (incl. overlapping and wrapping rectangles), colour
    keys that hit some source words; side traffic while the engine runs (locked register
    writes, dmem writes, reads, kernel starts); completion by STATUS polling or IRQ."""

    def __init__(self, name="blt", n=4, big=False, side=0.5, reset_p=0.0, key_fill=0.3,
                 with_kernel=False, **kw):
        super().__init__(name, **kw)
        self.n, self.big, self.side, self.reset_p = n, big, side, reset_p
        self.key_fill = key_fill
        self.with_kernel = with_kernel

    def rand_job(self):
        r = self.rng
        M = MEM_WORDS - 1
        mode = r.choice(["fill", "copy", "copy", "key", "key"])
        if r.random() < 0.15:
            mode = "fill_key"                     # key bit set on a fill: ignored
        d = r.random() < 0.4
        c = r.random()
        if self.big:
            w, h = r.choice([(4095, 1), (1, 4095), (64, 64), (r.randint(1, 4095), 1),
                             (1, r.randint(1, 4095)), (2048, 2), (2, 2048)])
        elif c < 0.06:
            w, h = r.choice([(0, r.randint(0, 9)), (r.randint(0, 9), 0)])
        elif c < 0.2:
            w, h = 1, r.randint(1, 12)
        elif c < 0.3:
            w, h = r.randint(1, 12), 1
        else:
            w, h = r.randint(1, 24), r.randint(1, 12)
        pc = r.random()
        if pc < 0.4:
            sp, dp = w + r.randint(0, 8), w + r.randint(0, 8)
        elif pc < 0.6:
            sp, dp = w, w                         # contiguous
        elif pc < 0.8:
            sp, dp = r.randrange(MEM_WORDS), r.randrange(MEM_WORDS)
        else:
            sp, dp = r.randint(0, w), r.randint(0, w)   # rows overlap / reversed
        src = r.randrange(MEM_WORDS)
        oc = r.random()
        if oc < 0.25:
            dst = (src + r.randint(-6, 6)) & M    # overlapping source and destination
        elif oc < 0.35:
            dst = r.choice([0, M, M - r.randint(0, 8), r.randint(0, 8)])
            src = r.choice([0, M, M - r.randint(0, 8), r.randint(0, 8), src])
        else:
            dst = r.randrange(MEM_WORDS)
        return dict(mode=mode, dir=d, w=w, h=h, sp=sp & M, dp=dp & M, src=src, dst=dst)

    async def program(self, j):
        r = self.rng
        sb = self.sb()
        key = 0
        if j["mode"] in ("key", "fill_key"):
            # pick a colour that occurs in the source (keyed-out words), sometimes not
            m = sb.m.dmem
            cand = [m[(j["src"] + i) & (MEM_WORDS - 1)] for i in range(min(8, max(1, j["w"])))]
            key = r.choice(cand) if r.random() < 0.8 else r.getrandbits(32)
        color = key if j["mode"] in ("key", "fill_key") else r.choice(
            [r.getrandbits(32), 0, 0xFFFFFFFF, 0x5555AAAA])
        regs = [(BLT["SRC"], j["src"] | (r.getrandbits(20) << 12)),
                (BLT["DST"], j["dst"] | (r.getrandbits(20) << 12)),
                (BLT["SIZE"], (j["h"] << 16) | j["w"] | (r.getrandbits(4) << 12) | (r.getrandbits(4) << 28)),
                (BLT["PITCH"], (j["dp"] << 16) | j["sp"] | (r.getrandbits(4) << 12)),
                (BLT["COLOR"], color)]
        r.shuffle(regs)
        for a, v in regs:
            await self.write(a, v)
        ctrl = 1 | (int(j["mode"] != "fill" and j["mode"] != "fill_key") << 1) \
            | (int(j["mode"] in ("key", "fill_key")) << 2) | (int(j["dir"]) << 3)
        return ctrl | (r.getrandbits(28) << 4)

    async def side_traffic(self):
        r = self.rng
        c = r.randrange(8)
        if c == 0:
            await self.write(r.choice(list(BLT.values())), r.getrandbits(32))   # locked: SLVERR
        elif c == 1:
            await self.write(DMEM | (r.randrange(MEM_WORDS) << 2), r.getrandbits(32))
        elif c == 2:
            await self.read(DMEM | (r.randrange(MEM_WORDS) << 2))
        elif c == 3:
            await self.read(r.choice(list(BLT.values())))
        elif c == 4:
            await self.write(BLT["CTRL"], r.getrandbits(4) | 1)               # start while busy
        elif c == 5:
            await self.write(REG["IRQ_STAT"], r.choice([4, 7, 3]))
        else:
            await self.read(REG["STATUS"])

    async def body(self):
        r = self.rng
        sb = self.sb()
        top = cocotb.top
        for _ in range(self.n):
            j = self.rand_job()
            ctrl = await self.program(j)
            irq_en = r.random() < 0.4
            await self.write(REG["CTRL"], int(irq_en) << 1)
            if self.with_kernel:
                await KernelSeq("kb", knobs=Knobs(), side=0.0, rng=r, watchdog=3000,
                                blt_ctrl=ctrl).start(self.sequencer)
                continue
            quiet = r.random() < 0.3 and not irq_en
            snap = list(sb.m.dmem) if quiet else None
            await self.write(BLT["CTRL"], ctrl)
            if quiet:
                cfg = sb.m.axi.blt_cfg()
                while True:
                    await self.idle(r.randint(4, 40))
                    it = await self.read(REG["STATUS"])
                    if not (it.rdata >> 4) & 1:
                        break
                ref = blt_reference(snap, cfg)
                bad = [i for i in range(MEM_WORDS) if ref[i] != sb.m.dmem[i]]
                if bad:
                    sb.err(f"BitBLT result differs from the reference at {len(bad)} words, "
                           f"first {bad[0]:#x}: {sb.m.dmem[bad[0]]:#x} != {ref[bad[0]]:#x} cfg={cfg}")
                sb.n_blt_ref = getattr(sb, "n_blt_ref", 0) + 1
                continue
            if r.random() < self.reset_p:
                await self.idle(r.randint(1, 30))
                await self.reset(r.randint(1, 3))
                continue
            while True:
                if r.random() < self.side:
                    await self.side_traffic()
                if irq_en:
                    await self.idle(r.randint(1, 16))
                    if not int(top.irq.value):
                        continue
                it = await self.read(REG["STATUS"])
                if not (it.rdata >> 4) & 1:
                    break
            await self.read(REG["IRQ_STAT"])
            await self.write(REG["IRQ_STAT"], r.choice([4, 7, 7, 0]), r.choice([0xF, 0xF, 0x1, 0x2]))
            for _ in range(r.randint(0, 3)):
                await self.read(DMEM | (((j["dst"] + r.randint(0, 8)) & (MEM_WORDS - 1)) << 2))


class DmemFillSeq(BaseSeq):
    """Write random values to random dmem words (makes BitBLT copies visible)."""

    def __init__(self, name="dmem_fill", n=64, **kw):
        super().__init__(name, **kw)
        self.n = n

    async def body(self):
        r = self.rng
        for _ in range(self.n):
            await self.write(DMEM | (r.randrange(MEM_WORDS) << 2), r.getrandbits(32))
