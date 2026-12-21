# K70 public GPU microcode inputs for cloud builds

These three files are generic Qualcomm Adreno 740 / GMU firmware blobs extracted from the
local Redmi K70 HyperOS OS3.0.318.0.WNKCNXM vendor partition. They contain no device serial
numbers, no partition data and no personal information.

| file | bytes | sha256 | source |
| --- | --- | --- | --- |
| gmu_gen70200.bin | 66,844 | 1a2a419c39046d3141fc5fed5aa7f971de2db40cc7a1d89693c3e26fad64dd98 | /vendor/firmware/gmu_gen70200.bin (identical to upstream pin) |
| a740_sqe.fw | 76,724 | 96fee336424b139100fc60b5b45a907360e4b3936d7e1d00406b9bd80ca48473 | /vendor/firmware/a740_sqe.fw (identical to upstream pin) |
| a740_zap.mbn | 12,088 | 2015e9bb81b1f6efed11fdab0a5884b3f308ca41d50f4315e3ed2e36ee5e57f1 | Synthesized from this phone's TZ-signed a740_zap.{mdt,b00,b01,b02} |

`a740_zap.mbn` layout follows the ELF32 program headers in `a740_zap.b00` (which starts with
the 148-byte ELF header + three program headers; `a740_zap.mdt` == b00 + b02):
segment 0 (0x94 B) at file offset 0x0, segment 1 (0x430 B, b01) at 0x1000, segment 2 (0xf38 B,
b02) at 0x2000 -> total 12,088 B. The TZ signature bytes differ from the upstream author's
device (`66e9f3d4...`), so `ports/vermeer-v57ap-full/scripts/build_k70_adreno740_kits.py`
pins this phone's real SHA-256 instead.
