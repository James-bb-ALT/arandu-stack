"""Common multi-backend LLM engine interface.

Selection is always explicit.  An unavailable engine is an error; this module
never silently substitutes llama.cpp (or any other engine).  Strata is listed
only as an unavailable, documented descriptor: it has no adapter because the
round-1 research found no useful CPU-only/Pascal/small-model path for the
target machines.  BitNet models are accepted only through ik_llama.cpp with
the validated ``iq2_bn_r4`` conversion; upstream BitNet.cpp ``main`` is never
launched by Arandu.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field, replace
import json
import math
import os
from pathlib import Path
import shutil
import time
import threading
from typing import Any, AsyncIterator, Iterable, Mapping

DEFAULT_ENGINE = "llama.cpp"
DEVICES = ("cpu", "gpu", "hybrid")
KV_CACHE_TYPES = ("f16", "q8_0", "q4_0")
SPECULATIVE_MODES = ("off", "ngram", "draft")
PRESETS = (
    "cpu_legacy_avx2", "cpu_modern", "cpu_low_latency",
    "cpu_max_throughput", "low_vram_gpu", "nvidia_pascal",
    "hybrid_cpu_gpu", "multi_gpu", "custom",
)


class EngineError(ValueError):
    """Explicit engine/configuration failure (never a silent fallback)."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class EngineCapabilities:
    engine_id: str
    name: str
    status: str  # available | experimental | unavailable
    formats: tuple[str, ...]
    architectures: tuple[str, ...]
    quantizations: tuple[str, ...]
    devices: tuple[str, ...]
    streaming: bool
    tool_calling: bool | str
    structured_output: bool | str
    prompt_caching: bool | str
    kv_cache_quantization: bool | str
    speculative_decoding: bool | str
    tensor_repacking: bool
    max_context: int | None
    license: str
    upstream: str
    pinned_version: str
    executable_env: str | None
    executable_names: tuple[str, ...]
    notes: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


CAPABILITIES: dict[str, EngineCapabilities] = {
    "llama.cpp": EngineCapabilities(
        "llama.cpp", "llama.cpp", "available", ("gguf",), ("dense", "moe"),
        ("Q4_K_M", "Q8_0", "Q4_0", "IQ4_XS", "F16"), DEVICES, True, True,
        True, True, True, True, False, 131072, "MIT",
        "https://github.com/ggml-org/llama.cpp", "pinned in Dockerfile",
        "ARANDU_LLAMA_SERVER", ("llama-server",),
        "Reference backend; existing production path."),
    "ik_llama.cpp": EngineCapabilities(
        "ik_llama.cpp", "ik_llama.cpp", "experimental", ("gguf",),
        ("dense", "moe", "bitnet"), ("Q4_K_M", "IQK", "iq2_bn_r4", "Q8_0"),
        DEVICES, True, "inherited-2024-unconfirmed", True, "partial", "partial",
        True, True, 131072, "MIT", "https://github.com/ikawrakow/ik_llama.cpp",
        "operator-pinned build required", "ARANDU_IK_LLAMA_SERVER",
        ("ik-llama-server",),
        "-rtr only for CPU-only; hybrid k-quants can regress badly."),
    "bitnet": EngineCapabilities(
        "bitnet", "BitNet via ik_llama.cpp", "experimental", ("gguf",),
        ("bitnet",), ("iq2_bn_r4",), ("cpu",), True, False, True,
        "unknown", "unknown", False, True, 4096, "MIT",
        "https://github.com/microsoft/BitNet", "never upstream main",
        "ARANDU_IK_LLAMA_SERVER", ("ik-llama-server",),
        "Only iq2_bn_r4 through ik_llama.cpp; upstream main has a silent "
        "correctness regression and is refused."),
    "pithos": EngineCapabilities(
        "pithos", "Pithos", "experimental", ("gguf",),
        ("lfm2", "lfm2-moe", "lfm3"), ("Q4_K_M", "Q8_K", "Q6_K"), DEVICES,
        "unconfirmed", "agent-only-not-openai-standard", "unconfirmed", True,
        "unknown", "unknown", False, 32768, "MIT",
        "https://github.com/benmaster82/Pithos", "operator-pinned build required",
        "ARANDU_PITHOS_EXECUTABLE", ("pithos",),
        "Requires explicit ARANDU_PITHOS_COMMAND JSON template; agent/shell "
        "features must remain disabled/confined. LFM2.5-1.2B is unvalidated."),
    "prism": EngineCapabilities(
        "prism", "Prism (llama.cpp fork)", "experimental", ("gguf",),
        ("bonsai", "qwen3", "dense"), ("Q1_0", "PQ2_0", "Q2_0_g64"), DEVICES, True,
        True, True, True, True, True, False, 131072, "MIT",
        "https://github.com/PrismML-Eng/llama.cpp",
        "operator-pinned prism build required", "ARANDU_PRISM_SERVER",
        ("prism-llama-server",),
        "AVX2 Q1_0 depends on the pinned build containing PR #233."),
    "strata": EngineCapabilities(
        "strata", "Strata", "unavailable", ("gguf", "safetensors"), ("moe",),
        (), ("gpu", "hybrid"), True, "model-dependent", True, True, True,
        True, False, None, "MIT", "https://github.com/Niko1221/Strata",
        "not integrated", None, (),
        "Infeasible for target hardware: no useful CPU-only mode, no Pascal "
        "in standard binaries, catalogue requires large MoE models."),
    "openvino": EngineCapabilities(
        "openvino", "OpenVINO GenAI", "experimental", ("openvino-ir",),
        ("dense",), ("INT4", "INT8", "FP16"), ("cpu", "gpu"), True,
        "ovms-parser-dependent", "model-dependent", True, True, True, False,
        131072, "Apache-2.0", "https://github.com/openvinotoolkit/openvino",
        "2026.5.0 recommended pin", None, (),
        "Intel CPU/iGPU only; HD 530 must be validated on the mini-PC. "
        "Does not read GGUF and does not use NVIDIA GPUs."),
}

# Model metadata compatibility is deliberately conservative.  Existing pinned
# GGUF models may run on llama-family engines; Pithos only gets the Liquid
# models it is designed for (1.2B remains explicitly unvalidated), Prism only
# Bonsai-format models, OpenVINO only IR models, BitNet only iq2_bn_r4.
MODEL_ENGINE_COMPATIBILITY = {
    "tucano": ("llama.cpp", "ik_llama.cpp"),
    "qwen3": ("llama.cpp", "ik_llama.cpp"),
    "lfm2.5-1.2b": ("llama.cpp", "ik_llama.cpp", "pithos"),
    "lfm3-1.7b": ("llama.cpp", "ik_llama.cpp", "pithos"),
    "qwen3-1.7b": ("llama.cpp", "ik_llama.cpp"),
    "bonsai-1.7b": ("prism",),
}


@dataclass
class EngineConfig:
    engine_id: str = DEFAULT_ENGINE
    device: str = "cpu"
    preset: str = "custom"
    threads: int = 2
    threads_batch: int | None = None
    context_size: int = 4096
    batch_size: int = 2048
    micro_batch_size: int = 512
    gpu_layers: int = 0
    kv_cache_type: str = "f16"
    flash_attention: bool | None = None
    prompt_cache: bool = False
    tensor_repacking: bool = False
    repack_mode: str = "auto"  # ik_llama.cpp -rtr: 0 | 1 | auto
    speculative_mode: str = "off"
    draft_model: str | None = None
    ram_limit_mb: int = 0
    vram_limit_mb: int = 0
    keep_alive_seconds: int = 0
    executable: str | None = None
    endpoint: str | None = None
    extra_options: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any] | None, *, base=None):
        data = dict(base or {})
        if value:
            aliases = {
                "llm_engine": "engine_id", "engine": "engine_id",
                "llm_device": "device", "llm_preset": "preset",
                "llm_batch_size": "batch_size",
                "llm_micro_batch_size": "micro_batch_size",
                "llm_gpu_layers": "gpu_layers",
                "llm_kv_cache_type": "kv_cache_type",
                "llm_prompt_cache": "prompt_cache",
                "llm_tensor_repacking": "tensor_repacking",
                "llm_speculative_mode": "speculative_mode",
                "llm_ram_limit_mb": "ram_limit_mb",
                "llm_vram_limit_mb": "vram_limit_mb",
                "llm_keep_alive_seconds": "keep_alive_seconds",
            }
            for key, item in value.items():
                key = aliases.get(key, key)
                if key in cls.__dataclass_fields__:
                    data[key] = item
        config = cls(**data)
        config.validate()
        return config

    def validate(self) -> "EngineConfig":
        if self.engine_id not in CAPABILITIES:
            raise EngineError("unknown_engine", f"Engine LLM desconhecida: {self.engine_id}")
        cap = CAPABILITIES[self.engine_id]
        if cap.status == "unavailable":
            raise EngineError("engine_unavailable", f"{cap.name} indisponível: {cap.notes}")
        if self.device not in DEVICES or self.device not in cap.devices:
            raise EngineError("device_unsupported", f"Dispositivo {self.device} não suportado por {cap.name}")
        if self.preset not in PRESETS:
            raise EngineError("unknown_preset", f"Preset LLM desconhecido: {self.preset}")
        ints = {
            "threads": (1, 64), "context_size": (512, 131072),
            "batch_size": (1, 16384), "micro_batch_size": (1, 16384),
            "gpu_layers": (0, 999), "ram_limit_mb": (0, 1048576),
            "vram_limit_mb": (0, 1048576), "keep_alive_seconds": (0, 86400),
        }
        for name, (low, high) in ints.items():
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise EngineError("invalid_engine_config", f"{name} fora do intervalo {low}–{high}")
        if self.threads_batch is not None and (type(self.threads_batch) is not int or not 1 <= self.threads_batch <= 64):
            raise EngineError("invalid_engine_config", "threads_batch fora do intervalo 1–64")
        if self.micro_batch_size > self.batch_size:
            raise EngineError("invalid_engine_config", "micro_batch_size não pode exceder batch_size")
        if self.device == "cpu" and self.gpu_layers:
            raise EngineError("invalid_engine_config", "gpu_layers exige device gpu/hybrid")
        if self.kv_cache_type not in KV_CACHE_TYPES:
            raise EngineError("invalid_engine_config", "kv_cache_type inválido")
        if self.speculative_mode not in SPECULATIVE_MODES:
            raise EngineError("invalid_engine_config", "speculative_mode inválido")
        if self.speculative_mode == "draft" and not self.draft_model:
            raise EngineError("invalid_engine_config", "speculative draft exige draft_model")
        for name in ("prompt_cache", "tensor_repacking"):
            if type(getattr(self, name)) is not bool:
                raise EngineError("invalid_engine_config", f"{name} deve ser booleano")
        if self.flash_attention is not None and type(self.flash_attention) is not bool:
            raise EngineError("invalid_engine_config", "flash_attention deve ser booleano ou ausente")
        if self.tensor_repacking and not cap.tensor_repacking:
            raise EngineError("repacking_unsupported", f"{cap.name} não suporta tensor repacking")
        if self.tensor_repacking and self.device != "cpu":
            raise EngineError("repacking_hybrid_unsafe",
                              "Tensor repacking (-rtr) só é permitido em CPU-only")
        if str(self.repack_mode) not in {"0", "1", "auto"}:
            raise EngineError("invalid_engine_config", "repack_mode deve ser 0, 1 ou auto")
        if self.endpoint and not self.endpoint.startswith(("http://127.0.0.1:", "http://localhost:")):
            raise EngineError("endpoint_not_loopback", "Endpoint de engine deve ser loopback")
        if not isinstance(self.extra_options, dict) or len(self.extra_options) > 32:
            raise EngineError("invalid_engine_config", "extra_options inválido")
        return self

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def compatible_engines(model_id: str, model_info: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    info = dict(model_info or {})
    declared = info.get("compatible_engines")
    if declared:
        return tuple(e for e in declared if e in CAPABILITIES)
    if model_id in MODEL_ENGINE_COMPATIBILITY:
        return MODEL_ENGINE_COMPATIBILITY[model_id]
    fmt = str(info.get("format", "gguf")).lower()
    arch = str(info.get("architecture", "")).lower()
    quant = str(info.get("quantization", "")).lower()
    if fmt in {"openvino-ir", "ir"}:
        return ("openvino",)
    if arch == "bitnet" or quant == "iq2_bn_r4":
        return ("bitnet", "ik_llama.cpp")
    if arch == "bonsai" or quant in {"q1_0", "pq2_0", "q2_0_g64"}:
        return ("prism", "ik_llama.cpp")
    if arch.startswith("lfm"):
        return ("llama.cpp", "ik_llama.cpp", "pithos")
    if fmt == "gguf":
        return ("llama.cpp", "ik_llama.cpp")
    return ()


def validate_model_engine(model_id: str, engine_id: str,
                          model_info: Mapping[str, Any] | None = None) -> None:
    if engine_id not in CAPABILITIES:
        raise EngineError("unknown_engine", f"Engine LLM desconhecida: {engine_id}")
    cap = CAPABILITIES[engine_id]
    if cap.status == "unavailable":
        raise EngineError("engine_unavailable", f"{cap.name} indisponível: {cap.notes}")
    info = dict(model_info or {})
    fmt = str(info.get("format", "gguf")).lower()
    if fmt == "ir":
        fmt = "openvino-ir"
    if fmt not in cap.formats:
        raise EngineError("model_format_incompatible",
                          f"Modelo {model_id} ({fmt}) incompatível com {cap.name} ({', '.join(cap.formats)})")
    allowed = compatible_engines(model_id, info)
    if allowed and engine_id not in allowed:
        raise EngineError("model_engine_incompatible",
                          f"Modelo {model_id} não validado para {cap.name}; engines compatíveis: {', '.join(allowed)}")
    if engine_id == "bitnet" and str(info.get("quantization", "")).lower() != "iq2_bn_r4":
        raise EngineError("bitnet_format_refused",
                          "BitNet só é aceite convertido para iq2_bn_r4 via ik_llama.cpp")
    if engine_id == "prism" and str(info.get("quantization", "")).upper() not in {"Q1_0", "PQ2_0", "Q2_0_G64"} and model_id not in MODEL_ENGINE_COMPATIBILITY:
        raise EngineError("prism_format_refused", "Prism exige modelo Bonsai Q1_0/PQ2_0/Q2_0_g64")


def resolve_executable(config: EngineConfig, default: str | None = None) -> str | None:
    cap = CAPABILITIES[config.engine_id]
    candidates: list[str | None] = [config.executable]
    if cap.executable_env:
        candidates.append(os.environ.get(cap.executable_env))
    if config.engine_id == DEFAULT_ENGINE:
        candidates.append(default)
    candidates.extend(shutil.which(name) for name in cap.executable_names)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def apply_hardware_preset(config: EngineConfig, hardware) -> EngineConfig:
    """Translate the supported preset fields into actual process settings."""
    if config.preset == 'custom':
        return config.validate()
    from .hardware import preset_config
    preset = preset_config(config.preset, hardware)
    gpu_preset = config.preset in {'low_vram_gpu', 'nvidia_pascal', 'hybrid_cpu_gpu', 'multi_gpu'}
    if gpu_preset and not hardware.gpus:
        raise EngineError('preset_hardware_unavailable', 'O preset exige GPU detectada')
    if config.preset == 'nvidia_pascal' and not any(gpu.is_pascal for gpu in hardware.gpus):
        raise EngineError('preset_hardware_unavailable', 'O preset Pascal exige GPU NVIDIA Pascal')
    if config.preset == 'multi_gpu' and len(hardware.discrete_gpus) < 2:
        raise EngineError('preset_hardware_unavailable', 'O preset multi-GPU exige duas GPUs discretas')
    device = ('hybrid' if config.preset == 'hybrid_cpu_gpu' else 'gpu') if gpu_preset else 'cpu'
    if preset.gpu_layers is None:
        if config.gpu_layers <= 0:
            raise EngineError('preset_gpu_layers_required', 'Defina o número de camadas GPU para este preset')
        layers = config.gpu_layers
    else:
        layers = 999 if preset.gpu_layers == -1 else preset.gpu_layers
    # The pinned llama.cpp CLI supports --flash-attn on/off. Experimental
    # fork builds may use different options, so keep their cache conservative.
    flash = preset.flash_attention if config.engine_id == 'llama.cpp' else None
    cache = (preset.kv_cache_type_k if flash and
             preset.kv_cache_type_k == preset.kv_cache_type_v else 'f16')
    return replace(config, device=device, threads=min(64, preset.threads),
                   threads_batch=min(64, preset.threads_batch),
                   context_size=preset.context_size, batch_size=preset.batch_size,
                   micro_batch_size=preset.ubatch_size, gpu_layers=layers,
                   kv_cache_type=cache, flash_attention=flash,
                   prompt_cache=preset.prompt_cache).validate()


def build_command(config: EngineConfig, executable: str, model_path: str | Path,
                  port: int) -> list[str]:
    """Build a process command without inventing undocumented CLIs."""
    config.validate()
    model = str(model_path)
    if config.engine_id in {"llama.cpp", "ik_llama.cpp", "bitnet", "prism"}:
        command = [executable, "-m", model, "--host", "127.0.0.1", "--port", str(port),
                   "-t", str(config.threads), "-tb", str(config.threads_batch or config.threads),
                   "--poll", "0", "--poll-batch", "0", "-c", str(config.context_size),
                   "-b", str(config.batch_size), "-ub", str(config.micro_batch_size),
                   "-ngl", str(config.gpu_layers), "--parallel", "1", "--jinja",
                   "--no-context-shift"]
        if config.kv_cache_type != "f16":
            command += ["--cache-type-k", config.kv_cache_type,
                        "--cache-type-v", config.kv_cache_type]
        if config.flash_attention is not None:
            if config.engine_id != 'llama.cpp':
                raise EngineError('flash_attention_unverified', 'Opção de flash attention não validada para esta engine')
            command += ['--flash-attn', 'on' if config.flash_attention else 'off']
        if config.prompt_cache:
            command.append("--cache-prompt")
        if config.engine_id in {"ik_llama.cpp", "bitnet"} and config.tensor_repacking:
            command += ["-rtr", str(config.repack_mode)]
        if config.speculative_mode == "ngram":
            command += ["--spec-type", "ngram-simple"]
        elif config.speculative_mode == "draft":
            command += ["--model-draft", str(config.draft_model)]
        return command
    if config.engine_id == "pithos":
        raw = os.environ.get("ARANDU_PITHOS_COMMAND")
        if not raw:
            raise EngineError(
                "pithos_command_unconfigured",
                "Pithos exige ARANDU_PITHOS_COMMAND (JSON list) validado para o "
                "build pinado; placeholders: {executable} {model} {port} "
                "{threads} {context}. O agente/shell deve ficar desativado.")
        try:
            template = json.loads(raw)
        except ValueError as exc:
            raise EngineError("pithos_command_invalid", "ARANDU_PITHOS_COMMAND não é JSON válido") from exc
        if not isinstance(template, list) or not template or not all(isinstance(x, str) for x in template):
            raise EngineError("pithos_command_invalid", "ARANDU_PITHOS_COMMAND deve ser uma lista JSON de strings")
        values = {"executable": executable, "model": model, "port": str(port),
                  "threads": str(config.threads), "context": str(config.context_size)}
        command = []
        for part in template:
            for key, value in values.items():
                part = part.replace("{" + key + "}", value)
            command.append(part)
        if Path(command[0]).name != Path(executable).name and command[0] != executable:
            raise EngineError("pithos_command_invalid", "Comando Pithos deve começar pelo executável configurado")
        return command
    raise EngineError("engine_not_process_based", f"{config.engine_id} não é lançado como subprocesso OpenAI")


@dataclass
class GenerationResult:
    text: str
    finish_reason: str | None
    prompt_tokens: int | None
    generated_tokens: int | None
    first_token_ms: float | None
    total_ms: float
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def tokens_per_second(self) -> float | None:
        if self.generated_tokens and self.total_ms > 0:
            return self.generated_tokens / (self.total_ms / 1000)
        return None


class Engine:
    """Abstract common interface required by the objective (§4)."""

    def __init__(self, root: str | Path, config: EngineConfig | None = None):
        self.root = Path(root)
        self.config = (config or EngineConfig()).validate()
        self.active_model: str | None = None
        self._abort = threading.Event()
        self.metrics: dict[str, Any] = {"generations": 0, "aborts": 0, "errors": 0}

    @property
    def capabilities(self) -> EngineCapabilities:
        return CAPABILITIES[self.config.engine_id]

    async def install(self) -> dict[str, Any]:
        raise NotImplementedError

    async def update(self) -> dict[str, Any]:
        # Updating a pinned native artifact is an explicit operator action;
        # Arandu never downloads/replaces engine binaries implicitly.
        return {"engine": self.config.engine_id, "update_available": None,
                "action": "operator_pinned", "pinned_version": self.capabilities.pinned_version}

    async def detect_capabilities(self, hardware: Mapping[str, Any] | None = None) -> dict[str, Any]:
        result = self.capabilities.as_dict()
        result["installed"] = bool(resolve_executable(self.config)) or self.config.engine_id == "openvino"
        result["hardware"] = dict(hardware or {})
        result["compatible_with_hardware"] = self._hardware_compatible(hardware)
        return result

    def _hardware_compatible(self, hardware: Mapping[str, Any] | None) -> bool | None:
        if not hardware:
            return None
        flags = {str(x).lower() for x in hardware.get("cpu_flags", [])}
        if self.config.engine_id in {"llama.cpp", "ik_llama.cpp", "bitnet", "pithos", "prism", "openvino"}:
            if flags and "avx2" not in flags:
                return False
        if self.config.device in {"gpu", "hybrid"} and not hardware.get("gpus"):
            return False
        return True

    async def validate_model(self, model_id: str, model_info=None) -> dict[str, Any]:
        validate_model_engine(model_id, self.config.engine_id, model_info)
        return {"model": model_id, "engine": self.config.engine_id, "valid": True}

    async def load_model(self, model_id: str, model_info=None) -> dict[str, Any]:
        raise NotImplementedError

    async def unload_model(self) -> dict[str, Any]:
        self.active_model = None
        return {"unloaded": True, "engine": self.config.engine_id}

    async def generate(self, messages: list[dict[str, Any]], **options) -> GenerationResult:
        raise NotImplementedError

    async def stream_generate(self, messages: list[dict[str, Any]], **options) -> AsyncIterator[str]:
        result = await self.generate(messages, **options)
        if result.text:
            yield result.text

    async def abort_generation(self) -> dict[str, Any]:
        self._abort.set()
        self.metrics["aborts"] += 1
        return {"aborted": True, "engine": self.config.engine_id}

    async def health_check(self) -> dict[str, Any]:
        return {"engine": self.config.engine_id, "healthy": self.active_model is not None,
                "active_model": self.active_model}

    async def get_metrics(self) -> dict[str, Any]:
        return {"engine": self.config.engine_id, "active_model": self.active_model, **self.metrics}

    async def benchmark(self, prompts: Iterable[str], **options) -> dict[str, Any]:
        # Delegates to benchmark.py when present; never fabricates numbers.
        from .benchmark import run_engine_benchmark
        return await run_engine_benchmark(self, list(prompts), **options)


class OpenAIProcessEngine(Engine):
    """Real OpenAI-compatible subprocess engine (llama-family/Pithos)."""

    def __init__(self, root, config=None, *, default_executable=None, process_factory=None):
        super().__init__(root, config)
        self.default_executable = default_executable
        self.process_factory = process_factory or asyncio.create_subprocess_exec
        self.process = None
        self.port: int | None = None
        self.endpoint = config.endpoint if config else None

    async def install(self):
        executable = resolve_executable(self.config, self.default_executable)
        if not executable and not self.endpoint:
            raise EngineError("engine_not_installed",
                              f"{self.capabilities.name} não instalado; instale o artefacto pinado explicitamente")
        return {"engine": self.config.engine_id, "installed": True,
                "executable": executable, "endpoint": self.endpoint,
                "version": self.capabilities.pinned_version}

    async def load_model(self, model_id, model_info=None):
        await self.validate_model(model_id, model_info)
        info = dict(model_info or {})
        if self.endpoint:
            self.active_model = model_id
            return {"loaded": True, "model": model_id, "engine": self.config.engine_id,
                    "endpoint": self.endpoint, "load_ms": 0.0}
        executable = resolve_executable(self.config, self.default_executable)
        if not executable:
            raise EngineError("engine_not_installed", f"{self.capabilities.name} não instalado")
        path = Path(info.get("path") or (self.root / model_id / info.get("file", "")))
        if not path.is_file():
            raise EngineError("model_weights_missing", f"Pesos ausentes para {model_id}: {path}")
        await self.unload_model()
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        command = build_command(self.config, executable, path, self.port)
        started = time.perf_counter()
        self.process = await self.process_factory(*command)
        self.endpoint = f"http://127.0.0.1:{self.port}"
        try:
            await self._wait_health()
        except BaseException:
            await self.unload_model()
            raise
        self.active_model = model_id
        return {"loaded": True, "model": model_id, "engine": self.config.engine_id,
                "load_ms": (time.perf_counter() - started) * 1000}

    async def _wait_health(self, timeout=90):
        import aiohttp
        deadline = time.monotonic() + timeout
        async with aiohttp.ClientSession(trust_env=False) as session:
            while time.monotonic() < deadline:
                if self.process is not None and self.process.returncode is not None:
                    raise EngineError("engine_crashed", f"{self.capabilities.name} encerrou durante a carga")
                for suffix in ("/health", "/v1/models"):
                    try:
                        async with session.get(self.endpoint + suffix,
                                               timeout=aiohttp.ClientTimeout(total=1)) as response:
                            if response.status == 200:
                                return
                    except Exception:
                        pass
                await asyncio.sleep(0.1)
        raise EngineError("engine_load_timeout", f"Carga {self.capabilities.name} excedeu {timeout}s")

    async def unload_model(self):
        if self.process is not None and self.process.returncode is None:
            self.process.kill()
            await self.process.wait()
        self.process = None
        self.port = None
        if not self.config.endpoint:
            self.endpoint = None
        self.active_model = None
        return {"unloaded": True, "engine": self.config.engine_id}

    def _request(self, messages, options, stream=False):
        request = {"messages": messages, "stream": stream,
                   "temperature": options.get("temperature", 0.0),
                   "max_tokens": options.get("max_tokens", 384)}
        for key in ("tools", "tool_choice", "response_format", "chat_template_kwargs"):
            if key in options:
                request[key] = options[key]
        if self.config.prompt_cache:
            request["cache_prompt"] = True
        return request

    async def generate(self, messages, **options):
        if not self.endpoint or not self.active_model:
            raise EngineError("engine_not_loaded", "Engine sem modelo carregado")
        self._abort.clear()
        import aiohttp
        started = time.perf_counter()
        try:
            async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=180)) as session:
                async with session.post(self.endpoint + "/v1/chat/completions",
                                        json=self._request(messages, options)) as response:
                    if response.status != 200:
                        raise EngineError("engine_rejected", f"{self.capabilities.name} recusou a geração (HTTP {response.status})")
                    raw = await response.json()
        except BaseException:
            self.metrics["errors"] += 1
            raise
        choice = (raw.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = raw.get("usage") or {}
        self.metrics["generations"] += 1
        return GenerationResult(
            text=message.get("content") or "", finish_reason=choice.get("finish_reason"),
            prompt_tokens=usage.get("prompt_tokens"), generated_tokens=usage.get("completion_tokens"),
            first_token_ms=None, total_ms=(time.perf_counter() - started) * 1000,
            tool_calls=message.get("tool_calls") or [], raw=raw)

    async def stream_generate(self, messages, **options):
        if not self.endpoint or not self.active_model:
            raise EngineError("engine_not_loaded", "Engine sem modelo carregado")
        self._abort.clear()
        import aiohttp
        async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=180)) as session:
            async with session.post(self.endpoint + "/v1/chat/completions",
                                    json=self._request(messages, options, stream=True)) as response:
                if response.status != 200:
                    raise EngineError("engine_rejected", f"{self.capabilities.name} recusou streaming (HTTP {response.status})")
                async for line in response.content:
                    if self._abort.is_set():
                        break
                    if len(line) > 65536:
                        raise EngineError("stream_line_too_large", "Linha SSE excede limite")
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]":
                        break
                    chunk = json.loads(payload)
                    delta = ((chunk.get("choices") or [{}])[0].get("delta") or {})
                    piece = delta.get("content") or ""
                    if piece:
                        yield piece
        self.metrics["generations"] += 1

    async def generate_measured(self, messages, **options):
        """Collect SSE output and token usage with a measured first-token time."""
        if not self.endpoint or not self.active_model:
            raise EngineError('engine_not_loaded', 'Engine sem modelo carregado')
        import aiohttp
        self._abort.clear()
        started = time.perf_counter()
        first = None
        chunks = []
        size = 0
        usage = {}
        finish = None
        request = self._request(messages, options, stream=True)
        request['stream_options'] = {'include_usage': True}
        async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=180)) as session:
            async with session.post(self.endpoint + '/v1/chat/completions', json=request) as response:
                if response.status != 200:
                    raise EngineError('engine_rejected', f'Engine recusou streaming (HTTP {response.status})')
                async for line in response.content:
                    if self._abort.is_set():
                        raise EngineError('generation_aborted', 'Geração cancelada')
                    if len(line) > 65536:
                        raise EngineError('stream_line_too_large', 'Linha SSE excede limite')
                    if not line.startswith(b'data:'):
                        continue
                    payload = line[5:].strip()
                    if payload == b'[DONE]':
                        break
                    row = json.loads(payload)
                    if row.get('usage'):
                        usage = row['usage']
                    for choice in row.get('choices') or []:
                        delta = choice.get('delta') or {}
                        piece = delta.get('content') or ''
                        if not isinstance(piece, str):
                            raise EngineError('invalid_stream', 'Conteúdo SSE inválido')
                        if piece:
                            if first is None:
                                first = time.perf_counter()
                            size += len(piece.encode('utf-8'))
                            if size > 32768:
                                raise EngineError('stream_too_large', 'Geração excedeu limite')
                            chunks.append(piece)
                        if choice.get('finish_reason'):
                            finish = choice['finish_reason']
        if finish not in {'stop', 'length'}:
            raise EngineError('stream_incomplete', 'A engine não confirmou o fim da geração')
        self.metrics['generations'] += 1
        return GenerationResult(text=''.join(chunks), finish_reason=finish,
                                prompt_tokens=usage.get('prompt_tokens'),
                                generated_tokens=usage.get('completion_tokens'),
                                first_token_ms=(first-started)*1000 if first else None,
                                total_ms=(time.perf_counter()-started)*1000)

    async def health_check(self):
        healthy = bool(self.endpoint and self.active_model and
                       (self.process is None or self.process.returncode is None))
        return {"engine": self.config.engine_id, "healthy": healthy,
                "active_model": self.active_model, "endpoint": self.endpoint,
                "pid": self.process.pid if self.process else None}


class LlamaCppEngine(OpenAIProcessEngine):
    def __init__(self, root, config=None, **kwargs):
        config = config or EngineConfig(engine_id="llama.cpp")
        if config.engine_id != "llama.cpp":
            raise EngineError("wrong_engine", "LlamaCppEngine exige engine_id=llama.cpp")
        super().__init__(root, config, **kwargs)


class OpenVinoEngine(Engine):
    """OpenVINO GenAI in-process adapter (lazy import; IR models only)."""

    def __init__(self, root, config=None, *, pipeline_factory=None, history_factory=None):
        config = config or EngineConfig(engine_id="openvino")
        if config.engine_id != "openvino":
            raise EngineError("wrong_engine", "OpenVinoEngine exige engine_id=openvino")
        super().__init__(root, config)
        self.pipeline = None
        self.pipeline_factory = pipeline_factory
        self.history_factory = history_factory

    async def install(self):
        if self.pipeline_factory is None:
            try:
                import openvino_genai  # noqa: F401
            except ImportError as exc:
                raise EngineError("engine_not_installed",
                                  "OpenVINO GenAI não instalado (pip install openvino-genai, versão pinada)") from exc
        return {"engine": "openvino", "installed": True,
                "version": self.capabilities.pinned_version}

    async def detect_capabilities(self, hardware=None):
        result = await super().detect_capabilities(hardware)
        devices = []
        try:
            import openvino as ov
            devices = list(ov.Core().available_devices)
        except Exception:
            devices = []
        result["openvino_devices"] = devices
        result["installed"] = bool(devices) or self.pipeline_factory is not None
        return result

    async def load_model(self, model_id, model_info=None):
        await self.install()
        await self.validate_model(model_id, model_info)
        info = dict(model_info or {})
        path = Path(info.get("path") or (self.root / model_id))
        if not path.is_dir() or not list(path.glob("*.xml")):
            raise EngineError("model_weights_missing",
                              f"Modelo OpenVINO IR ausente (diretório com .xml/.bin): {path}")
        device = "GPU" if self.config.device == "gpu" else "CPU"
        started = time.perf_counter()
        if self.pipeline_factory is not None:
            self.pipeline = await asyncio.to_thread(self.pipeline_factory, str(path), device)
        else:
            def build():
                import openvino_genai as ov_genai
                options = {'INFERENCE_NUM_THREADS': self.config.threads} if device == 'CPU' else {}
                return ov_genai.LLMPipeline(str(path), device, **options)
            self.pipeline = await asyncio.to_thread(build)
        self.active_model = model_id
        return {"loaded": True, "model": model_id, "engine": "openvino",
                "device": device, "load_ms": (time.perf_counter() - started) * 1000}

    async def unload_model(self):
        self.pipeline = None
        self.active_model = None
        return {"unloaded": True, "engine": "openvino"}

    def _history(self, messages, extra_context=None):
        if not isinstance(messages, list) or any(
                not isinstance(m, dict) or m.get('role') not in {'system', 'user', 'assistant'}
                or not isinstance(m.get('content'), str) for m in messages):
            raise EngineError('invalid_messages', 'Mensagens OpenVINO inválidas')
        if self.history_factory is not None:
            return self.history_factory(messages, extra_context or {})
        import openvino_genai as ov_genai
        history = ov_genai.ChatHistory(messages)
        if extra_context:
            history.set_extra_context(extra_context)
        return history

    async def generate(self, messages, **options):
        if self.pipeline is None:
            raise EngineError("engine_not_loaded", "OpenVINO sem modelo carregado")
        started = time.perf_counter()
        pieces = [piece async for piece in self.stream_generate(messages, **options)]
        if self._abort.is_set():
            raise EngineError("generation_aborted", "Geração OpenVINO cancelada")
        text = "".join(pieces)
        return GenerationResult(text=text, finish_reason="stop", prompt_tokens=None,
                                generated_tokens=None, first_token_ms=None,
                                total_ms=(time.perf_counter() - started) * 1000)

    async def stream_generate(self, messages, **options):
        # GenAI streamer callbacks run in a worker thread; bridge via queue.
        if self.pipeline is None:
            raise EngineError("engine_not_loaded", "OpenVINO sem modelo carregado")
        if options.get('reset_abort', True):
            self._abort.clear()
        history = self._history(messages, options.get('chat_template_kwargs'))
        queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def streamer(piece):
            loop.call_soon_threadsafe(queue.put_nowait, str(piece))
            return self._abort.is_set()

        async def run():
            try:
                temperature = options.get('temperature', 0.0)
                generation_options = {'max_new_tokens': options.get('max_tokens', 384),
                                      'do_sample': temperature > 0, 'streamer': streamer}
                if temperature > 0:
                    generation_options['temperature'] = temperature
                response_format = options.get('response_format')
                if response_format:
                    import openvino_genai as ov_genai
                    if response_format.get('type') != 'json_schema':
                        raise EngineError('unsupported_schema', 'Formato estruturado OpenVINO inválido')
                    schema = response_format['json_schema']['schema']
                    generation_options['structured_output_config'] = ov_genai.StructuredOutputConfig(
                        json_schema=json.dumps(schema, ensure_ascii=False))
                await asyncio.to_thread(self.pipeline.generate, history, **generation_options)
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        task = asyncio.create_task(run())
        try:
            while True:
                piece = await queue.get()
                if piece is None:
                    break
                yield piece
            await task
        finally:
            if not task.done():
                self._abort.set()
                await asyncio.gather(task, return_exceptions=True)
        self.metrics["generations"] += 1


class EngineRegistry:
    """Factory + descriptors.  No AUTO mode exists by design."""

    @staticmethod
    def list_engines(hardware=None, executables=None) -> list[dict[str, Any]]:
        rows = []
        for engine_id, cap in CAPABILITIES.items():
            config = EngineConfig(engine_id=engine_id) if cap.status != "unavailable" else None
            installed = False
            if config is not None:
                installed = bool(resolve_executable(config, (executables or {}).get(engine_id)))
                if engine_id == "openvino":
                    try:
                        import openvino_genai  # noqa: F401
                        installed = True
                    except ImportError:
                        installed = False
            rows.append({**cap.as_dict(), "installed": installed,
                         "selectable": cap.status != "unavailable"})
        return rows

    @staticmethod
    def create(root, config: EngineConfig, **kwargs) -> Engine:
        config.validate()
        if config.engine_id == "llama.cpp":
            return LlamaCppEngine(root, config, **kwargs)
        if config.engine_id == "openvino":
            return OpenVinoEngine(root, config, **{k: v for k, v in kwargs.items()
                                                  if k == "pipeline_factory"})
        return OpenAIProcessEngine(root, config, **{k: v for k, v in kwargs.items()
                                                    if k in {"default_executable", "process_factory"}})


class ResourceManager:
    """One resident engine, explicit fallback, crash/keep-alive bookkeeping."""

    def __init__(self, root, *, fallback_engine: str | None = None,
                 max_ram_mb: int = 0, max_vram_mb: int = 0):
        if fallback_engine is not None and fallback_engine not in CAPABILITIES:
            raise EngineError("unknown_engine", "fallback_engine desconhecido")
        self.root = Path(root)
        self.fallback_engine = fallback_engine
        self.max_ram_mb = max_ram_mb
        self.max_vram_mb = max_vram_mb
        self.current: Engine | None = None
        self.last_good: tuple[EngineConfig, str] | None = None
        self._last_good_info = None
        self._last_estimates = (0.0, 0.0)
        self.last_used = 0.0
        self.lock = asyncio.Lock()
        self.recoveries = 0

    async def switch(self, config: EngineConfig, model_id: str, model_info=None,
                     *, estimated_ram_mb: float = 0, estimated_vram_mb: float = 0):
        async with self.lock:
            if self.max_ram_mb and estimated_ram_mb <= 0:
                raise EngineError("ram_estimate_required", "Limite de RAM exige estimativa positiva")
            if self.max_vram_mb and config.device != 'cpu' and estimated_vram_mb <= 0:
                raise EngineError("vram_estimate_required", "Limite de VRAM exige estimativa positiva")
            if self.max_ram_mb and estimated_ram_mb > self.max_ram_mb:
                raise EngineError("ram_limit", "Modelo excede limite de RAM configurado")
            if self.max_vram_mb and estimated_vram_mb > self.max_vram_mb:
                raise EngineError("vram_limit", "Modelo excede limite de VRAM configurado")
            previous = self.current
            candidate = EngineRegistry.create(self.root, config)
            if previous is not None:
                await previous.unload_model()
                self.current = None
            try:
                try:
                    result = await candidate.load_model(model_id, model_info)
                except asyncio.CancelledError:
                    await candidate.unload_model()
                    raise
                except Exception:
                    await candidate.unload_model()
                    if not self.fallback_engine or self.fallback_engine == config.engine_id:
                        raise
                    fb_config = EngineConfig.from_mapping(
                        {**config.as_dict(), "engine_id": self.fallback_engine})
                    candidate = EngineRegistry.create(self.root, fb_config)
                    try:
                        result = await candidate.load_model(model_id, model_info)
                    except BaseException:
                        await candidate.unload_model()
                        raise
                    result = {**result, "fallback_used": True,
                              "fallback_from": config.engine_id}
            except BaseException:
                if previous is not None and self.last_good is not None:
                    try:
                        await previous.load_model(self.last_good[1], self._last_good_info)
                        self.current = previous
                    except Exception:
                        await previous.unload_model()
                raise
            self.current = candidate
            self.last_good = (candidate.config, model_id)
            self._last_good_info = model_info
            self._last_estimates = (estimated_ram_mb, estimated_vram_mb)
            self.last_used = time.monotonic()
            return result

    async def recover(self, model_info=None):
        if not self.last_good:
            raise EngineError("no_last_good", "Sem configuração boa anterior para recuperar")
        config, model_id = self.last_good
        self.recoveries += 1
        return await self.switch(config, model_id,
                                 self._last_good_info if model_info is None else model_info,
                                 estimated_ram_mb=self._last_estimates[0],
                                 estimated_vram_mb=self._last_estimates[1])

    async def unload_if_idle(self, now: float | None = None) -> bool:
        async with self.lock:
            if self.current is None:
                return False
            keep = self.current.config.keep_alive_seconds
            if keep and (time.monotonic() if now is None else now) - self.last_used >= keep:
                await self.current.unload_model()
                self.current = None
                return True
            return False
