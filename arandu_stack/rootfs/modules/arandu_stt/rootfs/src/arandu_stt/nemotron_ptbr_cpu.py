"""CPU capability detection for the Nemotron PT-BR INT4 backend.

**Answer to "does it support AVX-512?": yes — already, with no code change
needed in the inference path.** The official ONNX Runtime wheel
(``onnxruntime>=1.19,<2``; measured here with 1.23.2) ships a single binary
whose MLAS kernels are selected at runtime by CPUID, not at build time:

- ``onnxruntime/core/mlas/lib/platform.cpp`` (v1.23.2, ``MLAS_PLATFORM``):
  baseline SSE2 -> AVX -> AVX2/FMA3 (``QNBitGemmDispatch = Avx2``) ->
  AVX-VNNI (``Avx2vnni``) -> AVX512F (``GemmFloatKernel = Avx512F``) ->
  AVX512BW/DQ/VL (``QNBitGemmDispatch = Avx512``) -> AVX512-VNNI
  (``QNBitGemmDispatch = Avx512vnni``).
- The INT4 encoder's ``MatMulNBits`` nodes run through that QNBit GEMM
  dispatch, so on a CPU with AVX-512F/BW/DQ/VL + VNNI they already use the
  AVX-512-VNNI kernels; on the i5-6500T (AVX2 only, no AVX-512/VNNI) the
  same binary falls back to the AVX2 kernels. Nothing is compiled or
  loaded conditionally on AVX-512, so the mini PC can never break from it.

Evidence gathered on this VM (AMD EPYC 9D25, 2026-12-07):

- The shipped wheel contains AVX-512 code: ``objdump -d`` on the wheel's
  ``.so`` finds 27,549 instructions using ``%zmm`` registers and 1,595
  ``vpdpbusd`` (AVX-512 VNNI) instructions.
- A standalone CPUID probe (``benchmarks/cpuid_probe.c``, replicating the
  MLAS decision tree above, including the XCR0 AVX-512 state check) reports
  ``mlas_sgemm_kernel: avx512f`` and ``mlas_qnbit_gemm_dispatch:
  avx512vnni`` on this host, and executes a ``zmm`` add and a ``vpdpbusd``
  without fault — proving the OS saves AVX-512 state.
- What could **not** be proven with the tools on this VM (no ``perf``,
  no ``gdb``, no Intel SDE, no QEMU): a per-instruction trace showing a
  specific encoder ``MatMulNBits`` node executing the AVX-512 kernel
  rather than the AVX2 one. The dispatch decision is deterministic from
  CPUID + XCR0 (both verified), but a hardware-counter trace on a real
  AVX-512 machine remains the definitive check.

Consequences:

- There is deliberately **no way to force AVX-512** here. ``cpu_features``
  accepts only ``'auto'``: ONNX Runtime dispatches by CPUID, and any
  "force AVX-512" switch would be fake — it could not change the kernel
  MLAS picks, and on an AVX2-only CPU it would only risk an illegal
  instruction. ``validate_cpu_features()`` rejects anything else.
- AVX-512 (especially VNNI) accelerates INT8 GEMM most; INT4
  ``MatMulNBits`` benefits via the QNBit path, but the encoder is also
  bounded by memory bandwidth, attention and the FP32 decoder/joint, so
  do not expect a fixed speedup factor — measure on the target machine.
- AVX-512 downclocking / thermals: on older server Xeons, sustained
  512-bit ops can lower turbo clocks and raise temperature. The i5-6500T
  has no AVX-512 at all, so this does not affect the target hardware;
  on AVX-512 machines, watch temperature and RTF under sustained load
  (the benchmark harness records ``thermal_c`` when available).
"""
from __future__ import annotations

from pathlib import Path

# MLAS-relevant x86 feature flags (names as they appear in /proc/cpuinfo).
FEATURE_FLAGS = (
    'avx',
    'avx2',
    'fma',
    'avx_vnni',
    'avx512f',
    'avx512bw',
    'avx512dq',
    'avx512vl',
    'avx512_vnni',
    'avx512_bf16',
)

CPUINFO_PATH = Path('/proc/cpuinfo')

# Only value the backend accepts. Anything else is rejected loudly instead
# of silently pretending to force an instruction set ONNX Runtime does not
# let callers force.
CPU_FEATURES_MODES = ('auto',)


def validate_cpu_features(value: str | None) -> str:
    """Accept only ``'auto'``; reject any attempt to force an ISA tier."""
    if value is None:
        return 'auto'
    norm = str(value).strip().lower()
    if norm in CPU_FEATURES_MODES:
        return norm
    raise ValueError(
        f"cpu_features={value!r} inválido: somente 'auto' é suportado. "
        "O ONNX Runtime escolhe os kernels AVX2/AVX-512 por CPUID em tempo de "
        "execução e não permite forçar AVX-512; forçar seria falso e poderia "
        "quebrar CPUs sem AVX-512 (como o i5-6500T). Use 'auto'."
    )


def detect_cpu_features(cpuinfo_text: str | None = None) -> dict[str, bool]:
    """Detect x86 SIMD features from /proc/cpuinfo (Linux) or given text.

    Returns False for every flag when the info is unavailable (non-x86,
    non-Linux, unreadable file) — detection never raises, and the backend
    keeps working with the AVX2 baseline assumption.
    """
    features = {flag: False for flag in FEATURE_FLAGS}
    try:
        text = cpuinfo_text if cpuinfo_text is not None else CPUINFO_PATH.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return features
    for line in text.splitlines():
        if line.startswith('flags'):
            parts = line.split(':', 1)
            if len(parts) == 2:
                present = set(parts[1].split())
                for flag in FEATURE_FLAGS:
                    features[flag] = flag in present
            break
    return features


def read_cpu_model(cpuinfo_text: str | None = None) -> str | None:
    """First 'model name' line of /proc/cpuinfo, or None when unavailable."""
    try:
        text = cpuinfo_text if cpuinfo_text is not None else CPUINFO_PATH.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        if line.startswith('model name'):
            parts = line.split(':', 1)
            if len(parts) == 2:
                return parts[1].strip()
    return None


def mlas_dispatch_tier(features: dict[str, bool]) -> dict[str, str]:
    """Expected MLAS kernel tier for ORT 1.23.2, mirroring platform.cpp.

    ``sgemm`` is the FP32 GEMM kernel, ``qnbit`` the MatMulNBits (INT4/INT8)
    dispatch. On Linux, flags listed in /proc/cpuinfo imply the kernel
    exposes the feature and the OS saves the state (the XCR0 gate in
    platform.cpp); the AVX512F tier additionally requires XCR0 bits 5-7,
    which a CPU advertising avx512f in cpuinfo has on any usable Linux.
    """
    if not features.get('avx2'):
        return {'sgemm': 'avx' if features.get('avx') else 'sse',
                'qnbit': 'avx' if features.get('avx') else 'sse2'}
    sgemm, qnbit = 'fma3', 'avx2'
    if features.get('avx_vnni'):
        qnbit = 'avx2vnni'
    if features.get('avx512f'):
        sgemm = 'avx512f'
        if features.get('avx512bw') and features.get('avx512dq') and features.get('avx512vl'):
            qnbit = 'avx512vnni' if features.get('avx512_vnni') else 'avx512'
    return {'sgemm': sgemm, 'qnbit': qnbit}


def has_avx512(features: dict[str, bool]) -> bool:
    """True when the full AVX-512 core set (F/BW/DQ/VL) is present."""
    return bool(
        features.get('avx512f')
        and features.get('avx512bw')
        and features.get('avx512dq')
        and features.get('avx512vl')
    )


def describe_cpu_features(features: dict[str, bool], cpu_model: str | None = None) -> str:
    """One-line human summary, e.g. for startup logs and health output."""
    tier = mlas_dispatch_tier(features)
    present = [f.upper() for f in FEATURE_FLAGS if features.get(f)]
    isa = '+'.join(present) if present else 'sem AVX detectado'
    model = cpu_model or 'CPU desconhecida'
    return (
        f'{model} | {isa} | MLAS SGEMM {tier["sgemm"]}, '
        f'QNBit {tier["qnbit"]} (AVX-512 automático por CPUID; '
        'fallback AVX2 em CPUs sem AVX-512)'
    )
