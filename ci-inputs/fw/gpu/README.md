# K70 public GPU microcode inputs for cloud builds

These files are generic Qualcomm Adreno 740 / GMU firmware blobs extracted read-only from the
local Redmi K70 HyperOS OS3.0.318.0.WNKCNXM firmware partitions. They contain no device serial
numbers, no partition data and no personal information.

| file | bytes | sha256 | source |
| --- | --- | --- | --- |
| gmu_gen70200.bin | 66,844 | 1a2a419c39046d3141fc5fed5aa7f971de2db40cc7a1d89693c3e26fad64dd98 | /vendor/firmware/gmu_gen70200.bin (identical to upstream pin) |
| a740_sqe.fw | 76,724 | 96fee336424b139100fc60b5b45a907360e4b3936d7e1d00406b9bd80ca48473 | /vendor/firmware/a740_sqe.fw (identical to upstream pin) |
| a740_zap.mbn | 12,088 | e657da0d1ac47025caefef1c52e802e51491613476692975008616aaf9e2b4ec | /odm/firmware/a740_zap.mbn (official Xiaomi OEM-signed) |

`a740_zap.mbn` must be the `/odm/firmware/` blob. Its embedded X.509 certificates are Xiaomi's
production chain (`Generated Xiaomi Attestation CA`, `Xiaomi third-level cert`,
`Generated Xiaomi Root CA`, `General Use for Xiaomi Secureboot`), and retail K70 TrustZone
accepts it. The earlier synthesized file from `/vendor/firmware/a740_zap.{mdt,b00,b01,b02}`
(`2015e9bb...`) embeds `QUALCOMM / General Use Test Key 0 (for testing only)` and would be
rejected by TZ on a retail device; it is retired and must not be used.

Layout (validated against `K70GpuPowerProbe.cpp` zapAndSecure): ELF32, e_machine 0xa4,
e_phoff 52, 3 program headers of 32 B; ph0 (not PT_LOAD, 148 B at 0x0) carries the ELF header
and program headers, ph1 (PT_LOAD, paddr 0x1000, 1,072 B at 0x1000, relocatable) is the loadable
segment, ph2 (p_flags type 2 hash segment, 3,896 B at 0x2000) is the hash table. Checks pass:
`ehdr + hashBytes = 4,044 <= 0x4000`, loadable span 4,096 B <= `kZapBytes` 0x2000, segment copy
bounds valid. `ports/vermeer-v57ap-full/scripts/build_k70_adreno740_kits.py` pins this SHA-256.
