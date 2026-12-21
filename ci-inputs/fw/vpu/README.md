# K70 public VPU microcode input for cloud builds

| file | bytes | sha256 | source |
| --- | --- | --- | --- |
| vpu30_4v.mbn | 2,306,664 | 6f108aec761938fab73de940d3f41280cdfcd7ac5d08a195cae79278f9ba23cc | /odm/firmware/vpu30_4v.mbn (official Xiaomi OEM-signed) |

Generic Qualcomm Adreno VPU30 firmware from the Redmi K70 (vermeer) HyperOS OS3.0.318.0.WNKCNXM
`/odm/firmware/` partition, captured read-only via adb. Embedding certificates identify Xiaomi's
production attestation chain (`Generated Xiaomi Attestation CA`, `Xiaomi Root CA`,
`General Use for Xiaomi Secureboot`), matching the OEM-verified GMU/ZAP microcode. Contains no
device serial numbers, no partition data and no personal information.

Used by `ports/vermeer-v57ap-full/scripts/build_k70_gpu_addon.py` when VPU packaging is enabled
(no `--no-vpu`): copied to `firmware/qcom/sm8550/vermeer/vpu30_4v.mbn` in the NGPUADD2 gpuaddon,
where `K70VideoProbe.cpp` expects `/private/var/ngpu/firmware/qcom/sm8550/vermeer/vpu30_4v.mbn`.

Note: `/vendor/firmware/vpu30_4v_16mb.mbn` (2,294,376 B, sha256
`e74abee84a3c99416687a24d4617fd9ce9015a50a7ee8484a18815fd89f5e2ff`) also exists on the device
but is not used; the `/odm/firmware/vpu30_4v.mbn` image is the standard signed VPU30 firmware.
