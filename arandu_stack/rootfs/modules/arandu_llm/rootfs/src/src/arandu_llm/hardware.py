"""Deteção de hardware e presets de inferência LLM (multi-backend).

Módulo puro e testável: todos os parsers recebem texto/estruturas já lidas e
a deteção real aceita raízes de ``/proc``/``/sys`` e um *runner* de comandos
injetáveis, para os testes usarem fixtures sem tocar na máquina.

Nada aqui presume hardware concreto (ex.: não assume uma iGPU HD 530): o que
não for detetado fica ``None``/vazio e é registado em ``warnings``.

Regra de segurança: AVX-512/VNNI/AMX nunca são ativados em Skylake cliente, mesmo que
as flags apareçam (hipervisor a mascarar CPUID, cpuinfo adulterado, etc.).
"""
from __future__ import annotations

import platform
import re
import subprocess
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

# Um runner executa um comando e devolve o stdout, ou None em qualquer falha.
Runner = Callable[[Sequence[str]], Optional[str]]

GIB = 1024 ** 3
MIB = 1024 ** 2

PRESET_CPU_LEGACY_AVX2 = "cpu_legacy_avx2"
PRESET_CPU_MODERN = "cpu_modern"
PRESET_CPU_LOW_LATENCY = "cpu_low_latency"
PRESET_CPU_MAX_THROUGHPUT = "cpu_max_throughput"
PRESET_LOW_VRAM_GPU = "low_vram_gpu"
PRESET_NVIDIA_PASCAL = "nvidia_pascal"
PRESET_HYBRID_CPU_GPU = "hybrid_cpu_gpu"
PRESET_MULTI_GPU = "multi_gpu"
PRESET_CUSTOM = "custom"

PRESETS = (
    PRESET_CPU_LEGACY_AVX2,
    PRESET_CPU_MODERN,
    PRESET_CPU_LOW_LATENCY,
    PRESET_CPU_MAX_THROUGHPUT,
    PRESET_LOW_VRAM_GPU,
    PRESET_NVIDIA_PASCAL,
    PRESET_HYBRID_CPU_GPU,
    PRESET_MULTI_GPU,
    PRESET_CUSTOM,
)

# Features que um preset pode pedir ao backend, por ordem de preferência.
FEATURE_NAMES = ("avx", "avx2", "avx512", "fma", "vnni", "amx")


# --------------------------------------------------------------------------- #
# Tipos
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CpuFeatures:
    """Conjunto de extensões SIMD/IA relevantes para inferência local."""

    avx: bool = False
    avx2: bool = False
    avx512: bool = False
    fma: bool = False
    vnni: bool = False
    amx: bool = False

    def enabled(self) -> tuple[str, ...]:
        return tuple(name for name in FEATURE_NAMES if getattr(self, name))


@dataclass(frozen=True)
class CpuInfo:
    model_name: str = "unknown"
    vendor_id: Optional[str] = None
    architecture: str = "unknown"
    family: Optional[int] = None
    model: Optional[int] = None
    stepping: Optional[int] = None
    microarch: Optional[str] = None
    physical_cores: int = 1
    logical_cores: int = 1
    features: CpuFeatures = field(default_factory=CpuFeatures)
    flags: frozenset = frozenset()

    @property
    def is_skylake(self) -> bool:
        # Client Skylake (models 78/94), not Skylake-X/server (model 85),
        # which may expose AVX-512.
        return self.microarch == "skylake"


@dataclass(frozen=True)
class MemoryInfo:
    total_bytes: Optional[int] = None
    available_bytes: Optional[int] = None
    free_bytes: Optional[int] = None
    swap_total_bytes: Optional[int] = None


@dataclass(frozen=True)
class NumaNode:
    node_id: int
    cpus: tuple[int, ...] = ()
    distances: tuple[int, ...] = ()


@dataclass(frozen=True)
class NumaInfo:
    nodes: tuple[NumaNode, ...] = ()

    @property
    def node_count(self) -> int:
        return len(self.nodes)


@dataclass(frozen=True)
class GpuInfo:
    index: int
    name: str
    vendor: str  # "nvidia" | "intel" | "amd" | "unknown"
    vram_total_bytes: Optional[int] = None
    vram_free_bytes: Optional[int] = None
    cuda_capability: Optional[tuple[int, int]] = None
    driver_version: Optional[str] = None
    backends: tuple[str, ...] = ()
    integrated: bool = False
    pci_id: Optional[str] = None

    @property
    def is_pascal(self) -> bool:
        return self.vendor == "nvidia" and bool(
            self.cuda_capability and self.cuda_capability[0] == 6
        )


@dataclass(frozen=True)
class HardwareInfo:
    cpu: CpuInfo = field(default_factory=CpuInfo)
    memory: MemoryInfo = field(default_factory=MemoryInfo)
    numa: NumaInfo = field(default_factory=NumaInfo)
    gpus: tuple[GpuInfo, ...] = ()
    system: str = "unknown"
    warnings: tuple[str, ...] = ()

    @property
    def discrete_gpus(self) -> tuple[GpuInfo, ...]:
        return tuple(g for g in self.gpus if not g.integrated)

    @property
    def best_gpu(self) -> Optional[GpuInfo]:
        """GPU discreta com mais VRAM (None se só houver iGPU/nenhuma)."""
        discrete = self.discrete_gpus
        if not discrete:
            return None
        return max(discrete, key=lambda g: g.vram_total_bytes or 0)

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


@dataclass(frozen=True)
class PresetConfig:
    """Configuração de runtime derivada de um preset.

    ``gpu_layers``: ``0`` = só CPU, ``-1`` = todas as camadas na GPU,
    ``None`` = auto-fit à VRAM disponível (decisão do backend/modelo).
    """

    name: str
    threads: int
    threads_batch: int
    batch_size: int
    ubatch_size: int
    gpu_layers: Optional[int]
    context_size: int
    kv_cache_type_k: str
    kv_cache_type_v: str
    prompt_cache: bool
    prompt_cache_bytes: int
    flash_attention: bool
    mmap: bool = True
    mlock: bool = False
    numa_strategy: str = "none"  # none | distribute | isolate
    split_mode: str = "none"  # none | layer | row
    main_gpu: int = 0
    tensor_split: tuple[float, ...] = ()
    cpu_features_enabled: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


def _jsonable(value):
    if isinstance(value, Mapping):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    return value


# --------------------------------------------------------------------------- #
# CPU
# --------------------------------------------------------------------------- #
# Intel family 6: model -> microarquitetura (subconjunto relevante).
_INTEL_FAMILY6 = {
    60: "haswell", 63: "haswell", 69: "haswell", 70: "haswell",
    61: "broadwell", 71: "broadwell", 79: "broadwell", 86: "broadwell",
    78: "skylake", 94: "skylake", 85: "skylake_x",
    142: "kaby_lake", 158: "coffee_lake",
    165: "comet_lake", 166: "comet_lake",
    167: "rocket_lake",
    151: "alder_lake", 154: "alder_lake",
    183: "raptor_lake", 186: "raptor_lake", 191: "raptor_lake",
    197: "arrow_lake", 198: "arrow_lake",
    106: "ice_lake", 108: "ice_lake", 125: "ice_lake", 126: "ice_lake",
    143: "sapphire_rapids", 207: "granite_rapids",
}


def detect_microarch(vendor_id: Optional[str], family: Optional[int],
                     model: Optional[int], model_name: str = "") -> Optional[str]:
    """Microarquitetura aproximada; None quando não é conhecida."""
    if vendor_id == "GenuineIntel" and family == 6 and model is not None:
        micro = _INTEL_FAMILY6.get(model)
        if micro:
            return micro
    name = model_name.lower()
    if "skylake" in name:
        return "skylake"
    if vendor_id == "AuthenticAMD" and family is not None:
        # Zen 1..5 por family (17h/19h/1Ah); suficiente para presets.
        return {0x17: "zen", 0x19: "zen3_zen4", 0x1A: "zen5"}.get(family)
    return None


def features_from_flags(flags: frozenset | set | Sequence[str]) -> CpuFeatures:
    """Traduz flags de cpuinfo (x86) / Features (ARM) para CpuFeatures."""
    f = {str(x).lower() for x in flags}
    avx512 = "avx512f" in f
    return CpuFeatures(
        avx="avx" in f or "asimd" in f,  # NEON é o baseline SIMD em ARM64
        avx2="avx2" in f,
        avx512=avx512,
        fma="fma" in f or "fphp" in f,
        # VNNI existe como AVX512-VNNI e como AVX-VNNI (sem AVX-512).
        vnni="avx512_vnni" in f or "avx_vnni" in f or "i8mm" in f,
        amx=any(x.startswith("amx") for x in f),
    )


def safe_cpu_features(cpu: CpuInfo) -> CpuFeatures:
    """Features que podem ser ativadas com segurança neste CPU.

    Nunca AVX-512/VNNI/AMX em Skylake cliente (o i5-6500T não os tem; se as flags
    aparecerem, são um erro de deteção/hipervisor e são ignoradas).
    """
    feats = cpu.features
    if cpu.is_skylake:
        feats = replace(feats, avx512=False, vnni=False, amx=False)
    if feats.vnni and not (feats.avx512 or "avx_vnni" in cpu.flags
                           or cpu.architecture.startswith("aarch")):
        feats = replace(feats, vnni=False)
    if feats.amx and not feats.avx512:
        feats = replace(feats, amx=False)
    return feats


def _parse_int(value: Optional[str]) -> Optional[int]:
    try:
        return int(str(value).strip(), 0)
    except (TypeError, ValueError):
        return None


def parse_cpuinfo(text: str, architecture: str = "x86_64") -> CpuInfo:
    """Parser puro de /proc/cpuinfo (x86 e ARM)."""
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in (text or "").splitlines():
        if not line.strip():
            if current:
                blocks.append(current)
                current = {}
            continue
        if ":" in line:
            key, _, value = line.partition(":")
            current[key.strip().lower()] = value.strip()
    if current:
        blocks.append(current)
    # Em ARM o bloco final pode ser só de identificação (Hardware/Model).
    cpu_blocks = [b for b in blocks if "processor" in b] or blocks
    if not cpu_blocks:
        return CpuInfo(architecture=normalize_architecture(architecture))

    first = cpu_blocks[0]
    # Intersecção de flags: em sistemas heterogéneos só o comum é seguro.
    flag_sets = []
    for block in cpu_blocks:
        raw = block.get("flags") or block.get("features") or ""
        if raw:
            flag_sets.append({x.lower() for x in raw.split()})
    flags = frozenset(set.intersection(*flag_sets)) if flag_sets else frozenset()

    physical_pairs = {
        (b.get("physical id"), b.get("core id"))
        for b in cpu_blocks if b.get("core id") is not None
    }
    if physical_pairs:
        physical = len(physical_pairs)
    else:
        physical = _parse_int(first.get("cpu cores")) or len(cpu_blocks)
    logical = len(cpu_blocks)
    physical = max(1, min(physical, logical))

    model_name = (
        first.get("model name") or first.get("model")
        or first.get("hardware") or "unknown"
    )
    vendor = first.get("vendor_id")
    family = _parse_int(first.get("cpu family"))
    model = _parse_int(first.get("model")) if vendor else None
    return CpuInfo(
        model_name=model_name,
        vendor_id=vendor,
        architecture=normalize_architecture(architecture),
        family=family,
        model=model,
        stepping=_parse_int(first.get("stepping")),
        microarch=detect_microarch(vendor, family, model, model_name),
        physical_cores=physical,
        logical_cores=logical,
        features=features_from_flags(flags),
        flags=flags,
    )


def normalize_architecture(machine: Optional[str]) -> str:
    m = (machine or "").strip().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m or "unknown")


# --------------------------------------------------------------------------- #
# Memória e NUMA
# --------------------------------------------------------------------------- #
def parse_meminfo(text: str) -> MemoryInfo:
    """Parser puro de /proc/meminfo (valores em kB)."""
    values: dict[str, int] = {}
    for line in (text or "").splitlines():
        match = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
        if match:
            values[match.group(1)] = int(match.group(2)) * 1024
    return MemoryInfo(
        total_bytes=values.get("MemTotal"),
        available_bytes=values.get("MemAvailable", values.get("MemFree")),
        free_bytes=values.get("MemFree"),
        swap_total_bytes=values.get("SwapTotal"),
    )


def parse_cpulist(text: str) -> tuple[int, ...]:
    """'0-3,8,10-11' -> (0, 1, 2, 3, 8, 10, 11)."""
    cpus: list[int] = []
    for part in (text or "").strip().split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, _, hi = part.partition("-")
            try:
                cpus.extend(range(int(lo), int(hi) + 1))
            except ValueError:
                continue
        else:
            value = _parse_int(part)
            if value is not None:
                cpus.append(value)
    return tuple(cpus)


def parse_numa_sysfs(sysfs_root: str | Path) -> NumaInfo:
    """Lê <sysfs>/devices/system/node/node*/{cpulist,distance}."""
    base = Path(sysfs_root) / "devices" / "system" / "node"
    nodes: list[NumaNode] = []
    try:
        entries = sorted(base.glob("node[0-9]*"),
                         key=lambda p: int(p.name[4:]) if p.name[4:].isdigit() else 0)
    except OSError:
        return NumaInfo()
    for entry in entries:
        node_id = _parse_int(entry.name[4:])
        if node_id is None or not entry.is_dir():
            continue
        cpus = parse_cpulist(_read_text(entry / "cpulist") or "")
        distances = tuple(
            int(x) for x in (_read_text(entry / "distance") or "").split()
            if x.isdigit()
        )
        nodes.append(NumaNode(node_id=node_id, cpus=cpus, distances=distances))
    return NumaInfo(nodes=tuple(nodes))


# --------------------------------------------------------------------------- #
# GPUs
# --------------------------------------------------------------------------- #
NVIDIA_SMI_QUERY = (
    "nvidia-smi",
    "--query-gpu=index,name,memory.total,memory.free,compute_cap,"
    "driver_version,pci.bus_id",
    "--format=csv,noheader,nounits",
)


def parse_nvidia_smi_csv(text: str) -> tuple[GpuInfo, ...]:
    """Parser puro da saída CSV de ``nvidia-smi --query-gpu=...`` (MiB)."""
    gpus: list[GpuInfo] = []
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5 or not parts[0].isdigit():
            continue
        capability = None
        match = re.match(r"^(\d+)\.(\d+)$", parts[4])
        if match:
            capability = (int(match.group(1)), int(match.group(2)))
        total_mib = _parse_int(parts[2])
        free_mib = _parse_int(parts[3])
        gpus.append(GpuInfo(
            index=int(parts[0]),
            name=parts[1] or "NVIDIA GPU",
            vendor="nvidia",
            vram_total_bytes=total_mib * MIB if total_mib else None,
            vram_free_bytes=free_mib * MIB if free_mib else None,
            cuda_capability=capability,
            driver_version=parts[5] if len(parts) > 5 and parts[5] else None,
            backends=("cuda", "vulkan"),
            integrated=False,
            pci_id=parts[6] if len(parts) > 6 and parts[6] else None,
        ))
    return tuple(gpus)


# vendor PCI -> (nome, backends prováveis)
_PCI_VENDORS = {
    "0x8086": ("intel", ("vulkan", "sycl", "openvino")),
    "0x1002": ("amd", ("rocm", "vulkan")),
    "0x10de": ("nvidia", ("cuda", "vulkan")),
}


def parse_drm_sysfs(sysfs_root: str | Path,
                    skip_vendors: frozenset = frozenset()) -> tuple[GpuInfo, ...]:
    """GPUs via <sysfs>/class/drm/card*/device (Intel iGPU/Arc, AMD, ...).

    O sysfs não expõe o nome comercial: usa-se o device PCI, sem presumir
    modelo. Sem ``mem_info_vram_total`` assume-se memória partilhada
    (integrada); com VRAM dedicada, é discreta.
    """
    base = Path(sysfs_root) / "class" / "drm"
    gpus: list[GpuInfo] = []
    try:
        cards = sorted(p for p in base.glob("card[0-9]*") if "-" not in p.name)
    except OSError:
        return ()
    seen_devices: set[str] = set()
    for card in cards:
        device = card / "device"
        vendor_hex = (_read_text(device / "vendor") or "").strip().lower()
        if vendor_hex not in _PCI_VENDORS:
            continue
        vendor, backends = _PCI_VENDORS[vendor_hex]
        if vendor in skip_vendors:
            continue
        device_hex = (_read_text(device / "device") or "").strip().lower()
        # O mesmo dispositivo pode aparecer em vários cards (conectores).
        key = f"{vendor_hex}:{device_hex}:{device.resolve() if device.exists() else card.name}"
        if key in seen_devices:
            continue
        seen_devices.add(key)
        vram = _parse_int(_read_text(device / "mem_info_vram_total"))
        vram_free = None
        if vram:
            used = _parse_int(_read_text(device / "mem_info_vram_used"))
            if used is not None:
                vram_free = max(0, vram - used)
        label = vendor.capitalize() if vendor != "amd" else "AMD"
        gpus.append(GpuInfo(
            index=len(gpus),
            name=f"{label} GPU ({device_hex or 'unknown device'})",
            vendor=vendor,
            vram_total_bytes=vram or None,
            vram_free_bytes=vram_free,
            backends=backends,
            integrated=not vram,
            pci_id=device_hex or None,
        ))
    return tuple(gpus)


def default_runner(command: Sequence[str], timeout: float = 5.0) -> Optional[str]:
    """Runner real: devolve stdout ou None (nunca levanta exceção)."""
    try:
        result = subprocess.run(
            list(command), capture_output=True, text=True, timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


# --------------------------------------------------------------------------- #
# Deteção completa (injetável)
# --------------------------------------------------------------------------- #
def _read_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def detect_hardware(
    *,
    cpuinfo_text: Optional[str] = None,
    meminfo_text: Optional[str] = None,
    proc_root: str | Path = "/proc",
    sysfs_root: str | Path = "/sys",
    runner: Optional[Runner] = None,
    architecture: Optional[str] = None,
    system: Optional[str] = None,
) -> HardwareInfo:
    """Deteta CPU/RAM/NUMA/GPUs; falhas viram warnings, nunca exceções."""
    warnings: list[str] = []
    arch = normalize_architecture(architecture or platform.machine())

    if cpuinfo_text is None:
        cpuinfo_text = _read_text(Path(proc_root) / "cpuinfo")
    if cpuinfo_text:
        cpu = parse_cpuinfo(cpuinfo_text, arch)
    else:
        warnings.append("cpuinfo indisponível; CPU assumido mínimo")
        cpu = CpuInfo(architecture=arch)

    if meminfo_text is None:
        meminfo_text = _read_text(Path(proc_root) / "meminfo")
    memory = parse_meminfo(meminfo_text or "")
    if memory.total_bytes is None:
        warnings.append("meminfo indisponível; RAM desconhecida")

    numa = parse_numa_sysfs(sysfs_root)
    if numa.node_count == 0:
        numa = NumaInfo(nodes=(NumaNode(
            node_id=0, cpus=tuple(range(cpu.logical_cores))),))

    run = runner if runner is not None else default_runner
    gpus: list[GpuInfo] = []
    nvidia_text = None
    try:
        nvidia_text = run(NVIDIA_SMI_QUERY)
    except Exception:  # runner injetado defeituoso não pode partir a deteção
        nvidia_text = None
    if nvidia_text:
        gpus.extend(parse_nvidia_smi_csv(nvidia_text))
    # sysfs cobre Intel/AMD sempre, e NVIDIA só como fallback sem nvidia-smi.
    skip = frozenset({"nvidia"}) if gpus else frozenset()
    for gpu in parse_drm_sysfs(sysfs_root, skip_vendors=skip):
        gpus.append(replace(gpu, index=len(gpus)))
    if not gpus:
        warnings.append("nenhuma GPU detetada (nvidia-smi/sysfs)")

    return HardwareInfo(
        cpu=cpu, memory=memory, numa=numa, gpus=tuple(gpus),
        system=system or platform.system() or "unknown",
        warnings=tuple(warnings),
    )


# --------------------------------------------------------------------------- #
# Presets
# --------------------------------------------------------------------------- #
def recommend_preset(hardware: HardwareInfo) -> str:
    """Preset automático. low_latency/max_throughput/custom são escolha do
    utilizador (intenção), nunca recomendados automaticamente."""
    discrete = hardware.discrete_gpus
    if len(discrete) >= 2:
        return PRESET_MULTI_GPU
    gpu = hardware.best_gpu
    if gpu is not None:
        if gpu.is_pascal:
            return PRESET_NVIDIA_PASCAL
        if (gpu.vram_total_bytes or 0) < 6 * GIB:
            return PRESET_LOW_VRAM_GPU
        return PRESET_HYBRID_CPU_GPU
    # Só CPU (iGPU partilhada não muda o preset: memória e largura de banda
    # são as do sistema; pode ser usada via custom/vulkan se o utilizador quiser).
    cpu = hardware.cpu
    ram = hardware.memory.total_bytes or 0
    if (not safe_cpu_features(cpu).avx2 or cpu.physical_cores <= 4
            or (ram and ram <= 8 * GIB)):
        return PRESET_CPU_LEGACY_AVX2
    return PRESET_CPU_MODERN


def preset_config(
    name: str,
    hardware: Optional[HardwareInfo] = None,
    *,
    overrides: Optional[Mapping] = None,
) -> PresetConfig:
    """Configuração de um preset, ajustada ao hardware quando fornecido.

    ``custom`` parte do preset recomendado (ou cpu_modern sem hardware) e
    aplica ``overrides``. Overrides desconhecidos são erro, não ignorados.
    """
    if name not in PRESETS:
        raise ValueError(f"preset desconhecido: {name!r} (válidos: {PRESETS})")
    hw = hardware or HardwareInfo()
    physical = max(1, hw.cpu.physical_cores)
    logical = max(physical, hw.cpu.logical_cores)
    notes: list[str] = []

    base_name = name
    if name == PRESET_CUSTOM:
        base_name = recommend_preset(hw) if hardware else PRESET_CPU_MODERN
        notes.append(f"custom baseado em {base_name}")

    templates: dict[str, dict] = {
        PRESET_CPU_LEGACY_AVX2: dict(
            threads=physical, threads_batch=logical, batch_size=512,
            ubatch_size=128, gpu_layers=0, context_size=4096,
            kv_cache_type_k="q8_0", kv_cache_type_v="q8_0",
            prompt_cache=True, prompt_cache_bytes=256 * MIB,
            flash_attention=False),
        PRESET_CPU_MODERN: dict(
            threads=physical, threads_batch=logical, batch_size=2048,
            ubatch_size=512, gpu_layers=0, context_size=8192,
            kv_cache_type_k="q8_0", kv_cache_type_v="q8_0",
            prompt_cache=True, prompt_cache_bytes=512 * MIB,
            flash_attention=True),
        PRESET_CPU_LOW_LATENCY: dict(
            # Menos threads/ubatch: menos sincronização e primeiro token
            # mais cedo em modelos pequenos, à custa de throughput.
            threads=min(physical, 4), threads_batch=min(logical, 8),
            batch_size=256, ubatch_size=64, gpu_layers=0, context_size=4096,
            kv_cache_type_k="q8_0", kv_cache_type_v="q8_0",
            prompt_cache=True, prompt_cache_bytes=512 * MIB,
            flash_attention=True),
        PRESET_CPU_MAX_THROUGHPUT: dict(
            threads=logical, threads_batch=logical, batch_size=4096,
            ubatch_size=1024, gpu_layers=0, context_size=16384,
            kv_cache_type_k="q8_0", kv_cache_type_v="q8_0",
            prompt_cache=False, prompt_cache_bytes=0,
            flash_attention=True,
            numa_strategy="distribute" if hw.numa.node_count > 1 else "none"),
        PRESET_LOW_VRAM_GPU: dict(
            threads=physical, threads_batch=logical, batch_size=1024,
            ubatch_size=256, gpu_layers=None, context_size=8192,
            kv_cache_type_k="q8_0", kv_cache_type_v="q8_0",
            prompt_cache=True, prompt_cache_bytes=256 * MIB,
            flash_attention=True),
        PRESET_NVIDIA_PASCAL: dict(
            # Pascal (CC 6.x): sem tensor cores/FA2; KV quantizado em V
            # exige flash attention no llama.cpp, logo KV fica em f16.
            threads=physical, threads_batch=logical, batch_size=1024,
            ubatch_size=256, gpu_layers=-1, context_size=8192,
            kv_cache_type_k="f16", kv_cache_type_v="f16",
            prompt_cache=True, prompt_cache_bytes=512 * MIB,
            flash_attention=False),
        PRESET_HYBRID_CPU_GPU: dict(
            threads=physical, threads_batch=logical, batch_size=2048,
            ubatch_size=512, gpu_layers=None, context_size=16384,
            kv_cache_type_k="q8_0", kv_cache_type_v="q8_0",
            prompt_cache=True, prompt_cache_bytes=512 * MIB,
            flash_attention=True),
        PRESET_MULTI_GPU: dict(
            threads=physical, threads_batch=logical, batch_size=2048,
            ubatch_size=512, gpu_layers=-1, context_size=16384,
            kv_cache_type_k="q8_0", kv_cache_type_v="q8_0",
            prompt_cache=True, prompt_cache_bytes=512 * MIB,
            flash_attention=True, split_mode="layer", main_gpu=0,
            tensor_split=tuple(
                1.0 for _ in (hw.discrete_gpus or (1, 1)))),
    }
    values = dict(templates[base_name])
    values["name"] = name

    if overrides:
        valid = set(PresetConfig.__dataclass_fields__) - {"name"}
        unknown = set(overrides) - valid
        if unknown:
            raise ValueError(f"overrides desconhecidos: {sorted(unknown)}")
        values.update(overrides)

    config = PresetConfig(**values)
    return _apply_safety(config, hw, notes)


def _apply_safety(config: PresetConfig, hw: HardwareInfo,
                  notes: list[str]) -> PresetConfig:
    """Clamps e regras duras que nenhum preset/override pode violar."""
    logical = max(1, hw.cpu.logical_cores)
    updates: dict = {}
    if config.threads > logical:
        updates["threads"] = logical
        notes.append(f"threads limitado a {logical} (núcleos lógicos)")
    if config.threads_batch > logical:
        updates["threads_batch"] = logical
    updates["threads"] = max(1, updates.get("threads", config.threads))
    updates["threads_batch"] = max(
        1, updates.get("threads_batch", config.threads_batch))
    if config.ubatch_size > config.batch_size:
        updates["ubatch_size"] = config.batch_size
        notes.append("ubatch limitado ao batch")

    gpu = hw.best_gpu
    flash = config.flash_attention
    if gpu is not None and gpu.cuda_capability and gpu.cuda_capability < (7, 0):
        if flash:
            notes.append("flash attention desativado: CUDA capability < 7.0")
        flash = False
    updates["flash_attention"] = flash
    # KV-V quantizado sem flash attention não é suportado pelo llama.cpp.
    if not flash and config.kv_cache_type_v not in ("f16", "f32"):
        updates["kv_cache_type_v"] = "f16"
        notes.append("kv_cache_type_v forçado a f16 (sem flash attention)")

    available = hw.memory.available_bytes or hw.memory.total_bytes
    if available and config.prompt_cache_bytes > available // 8:
        updates["prompt_cache_bytes"] = max(0, available // 8)
        notes.append("prompt cache limitado a 1/8 da RAM disponível")

    if hw.numa.node_count <= 1 and config.numa_strategy != "none":
        updates["numa_strategy"] = "none"

    updates["cpu_features_enabled"] = safe_cpu_features(hw.cpu).enabled()
    if hw.cpu.is_skylake and (hw.cpu.features.avx512 or hw.cpu.features.vnni):
        notes.append("AVX-512/VNNI ignorados no Skylake cliente")
    updates["notes"] = tuple(notes) + tuple(
        n for n in config.notes if n not in notes)
    return replace(config, **updates)


__all__ = [
    "CpuFeatures", "CpuInfo", "MemoryInfo", "NumaInfo", "NumaNode",
    "GpuInfo", "HardwareInfo", "PresetConfig", "PRESETS",
    "parse_cpuinfo", "parse_meminfo", "parse_cpulist", "parse_numa_sysfs",
    "parse_nvidia_smi_csv", "parse_drm_sysfs", "features_from_flags",
    "safe_cpu_features", "detect_microarch", "detect_hardware",
    "recommend_preset", "preset_config", "default_runner",
    "NVIDIA_SMI_QUERY",
]
