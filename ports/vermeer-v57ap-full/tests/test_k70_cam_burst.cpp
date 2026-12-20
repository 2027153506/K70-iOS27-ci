// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host ASan+UBSan unit test for K70CameraBurst continuous 30-frame state machine.
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
#include "K70CameraBurst.h"

using namespace K70Slot2;
using namespace K70Slot2::Burst;
namespace I = K70Imx::Irq780;

struct FakeIo {
    unsigned csidRegs[0x600 / 4]{};
    unsigned vfeBus = 0, vfeCons = 0, flt = 0;
    uint64_t nowTick = 1000;
    unsigned masked = 0, commits = 0, strobes = 0;
    std::vector<unsigned> enqueued;
    bool ok = true;

    bool valid() const { return ok && !flt; }
    unsigned faults() const { return flt; }
    uint64_t ticks() { return nowTick += 50; }
    unsigned csid(unsigned o) const { return csidRegs[o / 4]; }
    unsigned vfe(unsigned o) const { return o == I::Bus ? vfeBus : o == I::Consumed ? vfeCons : ~0u; }
    void setCsid(unsigned o, unsigned v) { csidRegs[o / 4] = v; }
    void setStamp(unsigned o, uint64_t v) { setCsid(o, unsigned(v)); setCsid(o + 4, unsigned(v >> 32)); }
    bool clear(unsigned i, unsigned bits) {
        const unsigned off = RdiIrq::status[i];
        csidRegs[off / 4] &= ~bits;
        return true;
    }
    bool commit() { ++commits; return true; }
    void strobe(unsigned v) { ++strobes; assert(v == 1); csidRegs[I::Rx / 4] |= StreamIrq::ResetDone; }
    void pushAddr(unsigned word) { enqueued.push_back(word); }
    int mask() { ++masked; return 0; }
};

static void testContinuous30x2() {
    const unsigned words[3] = {
        unsigned(M::base(0) >> 8),
        unsigned(M::base(1) >> 8),
        unsigned(M::base(2) >> 8)
    };
    const unsigned goodHdr = (K70Imx::spec.dt << 16) | K70Imx::Payload; // vc=0 dt=0x2b wc=4100
    unsigned pktBase = 0;
    for (unsigned sess = 0; sess < 2; sess++) {
        FakeIo io;
        Engine eng;
        const unsigned p0 = sess == 0 ? 0 : 1;
        const unsigned p1 = sess == 0 ? 1 : 2;
        eng.reset(words, p0, p1, true);
        assert(eng.open());
        std::vector<unsigned> fifo = {words[p0], words[p1]};
        size_t head = 0;
        uint64_t sof = 1000000 + sess * 50000000ULL;
        for (unsigned f = 0; f < 30; f++) {
            const unsigned crc = (0x1234 + sess * 100 + f) & 0xffff;
            // Simulate SOF firing before line 0 finishes on frame 16 (longSeen arrives on EOF).
            const bool lateLong = (sess == 0 && f == 16);
            io.setCsid(I::Top, I::TopPath);
            io.setCsid(I::Rx, io.csid(I::Rx) | (lateLong ? 0xff : 0x1ff) | (f == 0 ? FrameTag::Status : 0));
            io.setCsid(I::Rdi, 0xe11dd0);
            io.setCsid(I::Done, 0);
            io.setCsid(Packet::Header, goodHdr);
            io.setCsid(Packet::Footer, (crc << 16) | crc);
            io.setCsid(FrameTag::Head, f + 1);
            io.setCsid(FrameTag::Parity, 0x2a);
            io.setCsid(Packet::Total, pktBase + (lateLong ? 1 : 6));
            io.setStamp(RdiIrq::Qsof, sof);
            assert(eng.interrupt(io) == 0);
            assert(eng.sofCount == f + 1);
            assert(!(io.csid(I::Rx) & StreamIrq::ResetDone));

            // EOF + WM_DONE
            const unsigned curWord = fifo[head++];
            io.vfeCons = curWord;
            io.setCsid(I::Top, I::TopPath | I::TopDone);
            io.setCsid(I::Rx, lateLong ? 0x1ff : 0xff);
            io.setCsid(I::Rdi, 0xee8);
            io.setCsid(I::Done, I::Group12);
            pktBase += 2467;
            io.setCsid(Packet::Total, pktBase);
            io.setStamp(RdiIrq::Qeof, sof + 603170);
            const size_t prevEnq = io.enqueued.size();
            assert(eng.interrupt(io) == 0);
            assert(eng.count() == f + 1);
            assert(io.enqueued.size() == prevEnq + 1);
            fifo.push_back(io.enqueued.back());

            // Worker acquires and inspects the completed frame while next frame runs.
            unsigned sl = 99;
            assert(eng.acquireForCpu(f, sl));
            assert(words[sl] == curWord);
            eng.frames[f].inspected = 1;
            eng.frames[f].crcOk = 1;
            eng.frames[f].tailOk = 1;
            eng.frames[f].mean[0] = eng.frames[f].mean[1] = 64;
            eng.frames[f].mean[2] = eng.frames[f].mean[3] = 64;
            eng.frames[f].changed = f ? 1234 : 0;
            eng.releaseFromCpu();
            sof += 639907;
        }
        assert(eng.close());
        SessionLog log{};
        log.basePkt = sess == 0 ? 0 : 30 * 2467;
        log.crcPass = 30;
        log.inspected = 30;
        eng.summarize(log);
        assert(log.passed == 1);
        assert(log.doneCount == 30 && log.posted == 32 && log.minPeriod == 639907 && log.maxPeriod == 639907);
        assert(log.minActive == 603170 && log.maxActive == 603170);
        assert(log.shortSeen == 1 && log.shortHdr == 1 && log.rearmCount == 30);
        assert(io.masked == 0);
    }
}

static void testCollisionAndErrorMasking() {
    const unsigned words[3] = {unsigned(M::base(0) >> 8), unsigned(M::base(1) >> 8), unsigned(M::base(2) >> 8)};
    // 1. cpuBusySlot collision on slot 2 prevents DMA enqueue and masks SPI.
    {
        FakeIo io; Engine eng;
        eng.reset(words, 0, 1, false);
        eng.open();
        eng.cpuBusySlot = 2;
        io.vfeCons = words[0];
        io.setCsid(I::Top, I::TopPath | I::TopDone);
        io.setCsid(I::Rdi, 0xee8);
        io.setCsid(I::Done, I::Group12);
        io.setStamp(RdiIrq::Qsof, 100); io.setStamp(RdiIrq::Qeof, 200);
        assert(eng.interrupt(io) == -21);
        assert(eng.busyHits == 1 && io.enqueued.empty() && io.masked == 1);
    }
    // 2. Unsolicited ResetDone without strobe is rejected and masked.
    {
        FakeIo io; Engine eng;
        eng.reset(words, 0, 1, false);
        eng.open();
        io.setCsid(I::Top, I::TopPath);
        io.setCsid(I::Rx, StreamIrq::ResetDone);
        io.setCsid(I::Rdi, 0x10);
        assert(eng.interrupt(io) == -12);
        assert(io.masked == 1 && eng.errRx == StreamIrq::ResetDone);
    }
    // 3. RDI error bit (frame drop bit 18) is rejected and masked.
    {
        FakeIo io; Engine eng;
        eng.reset(words, 0, 1, false);
        eng.open();
        io.setCsid(I::Top, I::TopPath);
        io.setCsid(I::Rdi, 0x40010);
        assert(eng.interrupt(io) == -12);
        assert(io.masked == 1);
    }
    // 4. Late IRQ after close increments late and masks.
    {
        FakeIo io; Engine eng;
        eng.reset(words, 0, 1, false);
        assert(eng.interrupt(io) == -9);
        assert(eng.late == 1 && io.masked == 1);
    }
    // 5. Unknown consumed address rejected.
    {
        FakeIo io; Engine eng;
        eng.reset(words, 0, 1, false);
        eng.open();
        io.vfeCons = 0xdead00;
        io.setCsid(I::Top, I::TopDone);
        io.setCsid(I::Done, I::Group12);
        assert(eng.interrupt(io) == -14);
        assert(io.masked == 1);
    }
    // 6. Worker acquire refuses active in-flight slot.
    {
        Engine eng;
        eng.reset(words, 0, 1, false);
        eng.frames[0].slot = 1;
        eng.done = 1;
        unsigned sl = 99;
        assert(!eng.acquireForCpu(0, sl));
        assert(eng.cpuBusySlot == -1);
    }
}

static void testRaw10Sampler() {
    std::vector<uint8_t> buf(K70Imx::Bytes, 0);
    // Pack constant 10-bit 64 (0x10 << 2 | 0) into row 0 and 1, change 4 pixels at (0,0).
    for (unsigned y = 0; y < SubH; y++) {
        for (unsigned dy = 0; dy < 2; dy++) {
            uint8_t *row = buf.data() + size_t(y * SubStep + dy) * K70Imx::Stride;
            for (unsigned c = 0; c < SubW; c++) {
                row[c * 125 + 0] = 0x10;
                row[c * 125 + 1] = 0x10;
                row[c * 125 + 4] = 0x00;
            }
        }
    }
    uint16_t prev[SubPixels]{};
    SampleOut a{}, b{};
    sampleRaw10(buf.data(), prev, false, a);
    assert(a.mean[0] == 64 && a.mean[3] == 64 && a.changed == 0 && a.padBad == 0);
    buf[4] = 0x03; // pixel (0,0) -> 67 (+3)
    buf[K70Imx::Payload] = 0xaa; // pad violation
    sampleRaw10(buf.data(), prev, true, b);
    assert(b.changed == 1 && b.diffSum == 3 && b.padBad == 1);
}

int main() {
    testContinuous30x2();
    testCollisionAndErrorMasking();
    testRaw10Sampler();
    std::printf("host burst 30x2: 60 frames, 2 stop/start sessions, 6 fault/race gates, RAW10 sampler ok\n");
    return 0;
}
