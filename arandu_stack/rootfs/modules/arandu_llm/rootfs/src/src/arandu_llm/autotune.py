"""Auto-tuning search space, ranking and preset storage for Arandu LLM.

This module only *recommends*.  Nothing here applies a configuration to a
running engine, restarts a service or edits live config: a recommendation is
data the caller (or the user) may choose to apply through the normal config
path.  Ranking is computed exclusively from measurements the caller supplies
(typically produced by :mod:`arandu_llm.benchmark`); no performance figure is
invented or extrapolated.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, Union

__all__ = [
    "OBJECTIVES",
    "CandidateConfig",
    "Measurement",
    "Preset",
    "PresetStore",
    "RankedCandidate",
    "Recommendation",
    "SearchConstraints",
    "SearchSpace",
    "generate_candidates",
    "measurement_from_benchmark",
    "rank_candidates",
    "recommend",
]

OBJECTIVES = ("latency", "throughput", "memory", "balance", "voice", "complex")
_OBJECTIVE_ALIASES = {"balanced": "balance", "complex_tasks": "complex",
                      "voice_assistant": "voice"}

# Metric direction: True = higher is better.
_HIGHER_BETTER = {
    "ttft_s": False,
    "total_s": False,
    "latency_p95_s": False,
    "pp_tokens_per_s": True,
    "tg_tokens_per_s": True,
    "ram_peak_mb": False,
    "vram_peak_mb": False,
    "energy_wh": False,
    "quality": True,
    "success_rate": True,
}

# Relative weights per objective.  Missing metrics are dropped and the
# remaining weights renormalised, so a partial measurement can still rank --
# but see ``require_metrics`` in rank_candidates for stricter behaviour.
_OBJECTIVE_WEIGHTS: dict[str, dict[str, float]] = {
    "latency": {"ttft_s": 3.0, "latency_p95_s": 3.0, "total_s": 2.0,
                "tg_tokens_per_s": 1.0, "quality": 1.0, "success_rate": 1.0},
    "throughput": {"tg_tokens_per_s": 4.0, "pp_tokens_per_s": 2.0,
                   "total_s": 1.0, "quality": 1.0, "success_rate": 1.0},
    "memory": {"ram_peak_mb": 4.0, "vram_peak_mb": 2.0, "tg_tokens_per_s": 1.0,
               "quality": 1.0, "success_rate": 1.0},
    "balance": {"ttft_s": 1.0, "total_s": 1.0, "tg_tokens_per_s": 1.0,
                "pp_tokens_per_s": 1.0, "ram_peak_mb": 1.0, "quality": 1.0,
                "success_rate": 1.0, "energy_wh": 0.5},
    # Voice assistant: time-to-first-audio and correctness dominate.
    "voice": {"ttft_s": 4.0, "latency_p95_s": 2.0, "quality": 3.0,
              "success_rate": 2.0, "tg_tokens_per_s": 1.0, "ram_peak_mb": 0.5},
    # Complex tasks: quality and prompt processing matter most.
    "complex": {"quality": 4.0, "pp_tokens_per_s": 2.0, "tg_tokens_per_s": 2.0,
                "success_rate": 2.0, "total_s": 1.0, "ram_peak_mb": 0.5},
}


def normalize_objective(objective: str) -> str:
    key = str(objective).strip().lower()
    key = _OBJECTIVE_ALIASES.get(key, key)
    if key not in OBJECTIVES:
        raise ValueError(f"objective must be one of {OBJECTIVES}")
    return key


def _check_number(name: str, value: Any, *, minimum: float = 0.0,
                  allow_none: bool = True) -> Optional[float]:
    if value is None:
        if allow_none:
            return None
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    value = float(value)
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"{name} must be finite and >= {minimum}")
    return value


@dataclass(frozen=True)
class CandidateConfig:
    """One point in the tuning space.  Immutable and hashable."""

    engine: str
    model: str
    threads: int = 4
    batch_size: int = 512
    ubatch_size: int = 512
    quantization: Optional[str] = None
    repacking: Optional[bool] = None
    kv_cache_type: Optional[str] = None
    prompt_cache: bool = False
    speculative: bool = False
    speculative_model: Optional[str] = None
    device: str = "cpu"
    context_size: Optional[int] = None

    def __post_init__(self) -> None:
        for name in ("engine", "model", "device"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"candidate.{name} must be a non-empty string")
        object.__setattr__(self, "device", self.device.strip().lower())
        for name, low, high in (("threads", 1, 256), ("batch_size", 1, 65536),
                                ("ubatch_size", 1, 65536)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) \
                    or not low <= value <= high:
                raise ValueError(f"candidate.{name} must be an int in [{low}, {high}]")
        if self.ubatch_size > self.batch_size:
            raise ValueError("ubatch_size must not exceed batch_size")
        if self.context_size is not None and (
                isinstance(self.context_size, bool)
                or not isinstance(self.context_size, int)
                or self.context_size <= 0):
            raise ValueError("context_size must be a positive integer or None")
        if self.speculative_model and not self.speculative:
            raise ValueError("speculative_model requires speculative=True")

    @property
    def candidate_id(self) -> str:
        canonical = json.dumps(asdict(self), sort_keys=True,
                               ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["candidate_id"] = self.candidate_id
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CandidateConfig":
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
        return cls(**known)


@dataclass(frozen=True)
class SearchConstraints:
    max_threads: Optional[int] = None
    cpu_cores: Optional[int] = None
    allowed_devices: Optional[tuple[str, ...]] = None
    allowed_engines: Optional[tuple[str, ...]] = None
    allowed_models: Optional[tuple[str, ...]] = None
    require_prompt_cache: bool = False
    allow_speculative: bool = True
    max_batch_size: Optional[int] = None
    # Caller-supplied estimator: candidate -> estimated peak RAM in MB.
    # Without it no memory estimate is guessed.
    memory_estimator: Optional[Callable[[CandidateConfig], Optional[float]]] = None
    max_estimated_ram_mb: Optional[float] = None
    validators: tuple[Callable[[CandidateConfig], bool], ...] = ()

    def accepts(self, candidate: CandidateConfig) -> bool:
        if self.max_threads is not None and candidate.threads > self.max_threads:
            return False
        if self.cpu_cores is not None and candidate.threads > self.cpu_cores:
            return False
        if self.allowed_devices is not None and candidate.device not in \
                {d.lower() for d in self.allowed_devices}:
            return False
        if self.allowed_engines is not None and candidate.engine not in self.allowed_engines:
            return False
        if self.allowed_models is not None and candidate.model not in self.allowed_models:
            return False
        if self.require_prompt_cache and not candidate.prompt_cache:
            return False
        if not self.allow_speculative and candidate.speculative:
            return False
        if self.max_batch_size is not None and candidate.batch_size > self.max_batch_size:
            return False
        if self.max_estimated_ram_mb is not None and self.memory_estimator is not None:
            estimate = self.memory_estimator(candidate)
            if estimate is not None and estimate > self.max_estimated_ram_mb:
                return False
        return all(validator(candidate) for validator in self.validators)


@dataclass(frozen=True)
class SearchSpace:
    """Dimensions to combine.  Empty optional dimensions mean "unset"."""

    engines: tuple[str, ...]
    models: tuple[str, ...]
    threads: tuple[int, ...] = (2, 4)
    batch_sizes: tuple[int, ...] = (256, 512)
    ubatch_sizes: tuple[int, ...] = (128, 256, 512)
    quantizations: tuple[Optional[str], ...] = (None,)
    repacking: tuple[Optional[bool], ...] = (None,)
    kv_cache_types: tuple[Optional[str], ...] = (None,)
    prompt_cache: tuple[bool, ...] = (False, True)
    speculative: tuple[bool, ...] = (False,)
    devices: tuple[str, ...] = ("cpu",)
    context_sizes: tuple[Optional[int], ...] = (None,)

    def __post_init__(self) -> None:
        for name in ("engines", "models", "threads", "batch_sizes",
                     "ubatch_sizes", "devices"):
            if not getattr(self, name):
                raise ValueError(f"search space dimension {name} must not be empty")


def generate_candidates(space: SearchSpace,
                        constraints: Optional[SearchConstraints] = None,
                        *, max_candidates: int = 64) -> list[CandidateConfig]:
    """Valid combinations, deterministically capped at ``max_candidates``.

    Invalid points (ubatch > batch, constraint violations, duplicates) are
    pruned.  When the valid set exceeds the cap, an evenly spaced subset of
    the sorted-by-id list is kept so coverage spans the whole space instead
    of only its first corner; the result is sorted by candidate_id, so the
    same space always yields the same list.
    """
    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int) \
            or max_candidates <= 0:
        raise ValueError("max_candidates must be a positive integer")
    constraints = constraints or SearchConstraints()
    seen: dict[str, CandidateConfig] = {}
    for combo in itertools.product(
            space.engines, space.models, space.threads, space.batch_sizes,
            space.ubatch_sizes, space.quantizations, space.repacking,
            space.kv_cache_types, space.prompt_cache, space.speculative,
            space.devices, space.context_sizes):
        (engine, model, threads, batch, ubatch, quant, repacking, kv,
         prompt_cache, speculative, device, context) = combo
        if ubatch > batch:
            continue
        try:
            candidate = CandidateConfig(
                engine=engine, model=model, threads=threads,
                batch_size=batch, ubatch_size=ubatch, quantization=quant,
                repacking=repacking, kv_cache_type=kv,
                prompt_cache=prompt_cache, speculative=speculative,
                device=device, context_size=context)
        except ValueError:
            continue
        if constraints.accepts(candidate):
            seen.setdefault(candidate.candidate_id, candidate)
    ordered = [seen[key] for key in sorted(seen)]
    if len(ordered) <= max_candidates:
        return ordered
    step = len(ordered) / max_candidates
    picked = [ordered[int(i * step)] for i in range(max_candidates)]
    # int() spacing cannot repeat when step >= 1, but keep the guarantee explicit.
    unique = list(dict.fromkeys(c.candidate_id for c in picked))
    by_id = {c.candidate_id: c for c in picked}
    return [by_id[key] for key in unique]


@dataclass
class Measurement:
    """Caller-supplied measured figures for one candidate (None = unknown)."""

    candidate: CandidateConfig
    ttft_s: Optional[float] = None
    total_s: Optional[float] = None
    latency_p95_s: Optional[float] = None
    pp_tokens_per_s: Optional[float] = None
    tg_tokens_per_s: Optional[float] = None
    ram_peak_mb: Optional[float] = None
    vram_peak_mb: Optional[float] = None
    energy_wh: Optional[float] = None
    quality: Optional[float] = None
    success_rate: Optional[float] = None
    runs: Optional[int] = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in _HIGHER_BETTER:
            setattr(self, name, _check_number(name, getattr(self, name)))
        for name in ("quality", "success_rate"):
            value = getattr(self, name)
            if value is not None and value > 1:
                raise ValueError(f"{name} must be within [0, 1]")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Measurement":
        candidate = data["candidate"]
        if not isinstance(candidate, CandidateConfig):
            candidate = CandidateConfig.from_dict(candidate)
        known = {k: data[k] for k in cls.__dataclass_fields__
                 if k in data and k != "candidate"}
        return cls(candidate=candidate, **known)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["candidate"] = self.candidate.to_dict()
        return data


def measurement_from_benchmark(report: Any, candidate: CandidateConfig,
                               *, quality_name: Optional[str] = None) -> Measurement:
    """Build a Measurement from a BenchmarkReport (or its ``to_dict()``).

    Uses p50 for ttft/total, p95 for latency, mean rates/resources, and the
    mean of one named quality evaluator (or of all evaluators when unnamed).
    """
    data = report.to_dict() if hasattr(report, "to_dict") else report
    overall = data["summary"]["overall"]

    def pick(metric: str, stat: str) -> Optional[float]:
        return overall.get(metric, {}).get(stat)

    quality = None
    quality_block = overall.get("quality", {})
    if quality_name is not None:
        if quality_name in quality_block:
            quality = quality_block[quality_name].get("mean")
    elif quality_block:
        means = [v["mean"] for v in quality_block.values()
                 if v.get("mean") is not None]
        quality = sum(means) / len(means) if means else None
    return Measurement(
        candidate=candidate,
        ttft_s=pick("ttft_s", "p50"),
        total_s=pick("total_s", "p50"),
        latency_p95_s=pick("total_s", "p95"),
        pp_tokens_per_s=pick("pp_tokens_per_s", "mean"),
        tg_tokens_per_s=pick("tg_tokens_per_s", "mean"),
        ram_peak_mb=pick("ram_peak_mb", "max"),
        vram_peak_mb=pick("vram_peak_mb", "max"),
        energy_wh=pick("energy_wh", "mean"),
        quality=quality,
        success_rate=overall.get("success_rate"),
        runs=overall.get("runs"),
    )


@dataclass(frozen=True)
class RankedCandidate:
    rank: int
    candidate: CandidateConfig
    measurement: Measurement
    score: float  # 0..1, higher is better for the chosen objective
    breakdown: Mapping[str, float]  # metric -> normalised 0..1 contribution input

    def to_dict(self) -> dict[str, Any]:
        return {"rank": self.rank, "score": self.score,
                "candidate": self.candidate.to_dict(),
                "measurement": self.measurement.to_dict(),
                "breakdown": dict(self.breakdown)}


def rank_candidates(measurements: Sequence[Union[Measurement, Mapping[str, Any]]],
                    objective: str = "balance", *,
                    weights: Optional[Mapping[str, float]] = None,
                    require_metrics: Sequence[str] = (),
                    min_success_rate: Optional[float] = None,
                    min_quality: Optional[float] = None,
                    max_ram_peak_mb: Optional[float] = None,
                    max_ttft_s: Optional[float] = None) -> list[RankedCandidate]:
    """Rank measured candidates for one objective (min-max normalised).

    Candidates failing a hard filter are excluded.  A metric present in only
    some measurements still contributes for those that have it (weights are
    renormalised per candidate); pass ``require_metrics`` to exclude
    candidates missing a metric instead.  Ties break by candidate_id so the
    ranking is deterministic.
    """
    objective = normalize_objective(objective)
    effective_weights = dict(_OBJECTIVE_WEIGHTS[objective])
    if weights:
        for name, weight in weights.items():
            if name not in _HIGHER_BETTER:
                raise ValueError(f"unknown metric {name!r}")
            if not math.isfinite(weight) or weight < 0:
                raise ValueError("weights must be finite and >= 0")
            effective_weights[name] = float(weight)
    for name in require_metrics:
        if name not in _HIGHER_BETTER:
            raise ValueError(f"unknown metric {name!r}")

    rows = [m if isinstance(m, Measurement) else Measurement.from_dict(m)
            for m in measurements]

    def eligible(m: Measurement) -> bool:
        if any(getattr(m, name) is None for name in require_metrics):
            return False
        if min_success_rate is not None and (
                m.success_rate is None or m.success_rate < min_success_rate):
            return False
        if min_quality is not None and (m.quality is None or m.quality < min_quality):
            return False
        if max_ram_peak_mb is not None and (
                m.ram_peak_mb is None or m.ram_peak_mb > max_ram_peak_mb):
            return False
        if max_ttft_s is not None and (m.ttft_s is None or m.ttft_s > max_ttft_s):
            return False
        return True

    rows = [m for m in rows if eligible(m)]
    if not rows:
        return []

    bounds: dict[str, tuple[float, float]] = {}
    for name, weight in effective_weights.items():
        if weight <= 0:
            continue
        values = [getattr(m, name) for m in rows if getattr(m, name) is not None]
        if values:
            bounds[name] = (min(values), max(values))

    scored: list[tuple[float, Measurement, dict[str, float]]] = []
    for measurement in rows:
        breakdown: dict[str, float] = {}
        weighted = 0.0
        total_weight = 0.0
        for name, (low, high) in bounds.items():
            value = getattr(measurement, name)
            if value is None:
                continue
            if high == low:
                normalised = 1.0  # no spread: nobody is penalised
            elif _HIGHER_BETTER[name]:
                normalised = (value - low) / (high - low)
            else:
                normalised = (high - value) / (high - low)
            breakdown[name] = normalised
            weighted += effective_weights[name] * normalised
            total_weight += effective_weights[name]
        score = weighted / total_weight if total_weight else 0.0
        scored.append((score, measurement, breakdown))

    scored.sort(key=lambda item: (-item[0], item[1].candidate.candidate_id))
    return [RankedCandidate(rank=index + 1, candidate=m.candidate,
                            measurement=m, score=score, breakdown=breakdown)
            for index, (score, m, breakdown) in enumerate(scored)]


@dataclass(frozen=True)
class Recommendation:
    objective: str
    ranked: tuple[RankedCandidate, ...]
    rationale: str
    applied: bool = False  # always False: recommending never applies anything

    @property
    def candidate(self) -> Optional[CandidateConfig]:
        return self.ranked[0].candidate if self.ranked else None

    def to_dict(self) -> dict[str, Any]:
        return {"objective": self.objective, "applied": self.applied,
                "rationale": self.rationale,
                "candidate": self.candidate.to_dict() if self.candidate else None,
                "ranked": [r.to_dict() for r in self.ranked]}


def recommend(measurements: Sequence[Union[Measurement, Mapping[str, Any]]],
              objective: str = "balance", **rank_kwargs: Any) -> Recommendation:
    """Best candidate for the objective, without applying it anywhere."""
    objective = normalize_objective(objective)
    ranked = rank_candidates(measurements, objective, **rank_kwargs)
    if not ranked:
        raise ValueError(
            "no measured candidate satisfies the filters; "
            "run benchmarks or relax the constraints before recommending")
    best = ranked[0]
    strongest = sorted(best.breakdown.items(), key=lambda kv: -kv[1])[:3]
    detail = ", ".join(f"{name}={value:.2f}" for name, value in strongest)
    rationale = (
        f"Best of {len(ranked)} measured candidate(s) for objective "
        f"'{objective}' (score {best.score:.3f}; strongest normalised "
        f"metrics: {detail}). Recommendation only -- not applied.")
    return Recommendation(objective=objective, ranked=tuple(ranked),
                          rationale=rationale, applied=False)


# ---------------------------------------------------------------------------
# Presets per machine / engine / model (atomic JSON file)
# ---------------------------------------------------------------------------

@dataclass
class Preset:
    machine_id: str
    candidate: CandidateConfig
    objective: str = "balance"
    score: Optional[float] = None
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.machine_id, str) or not self.machine_id.strip():
            raise ValueError("machine_id must be a non-empty string")
        self.objective = normalize_objective(self.objective)
        self.score = _check_number("score", self.score)
        if self.score is not None and self.score > 1:
            raise ValueError("score must be within [0, 1]")

    @property
    def engine(self) -> str:
        return self.candidate.engine

    @property
    def model(self) -> str:
        return self.candidate.model

    def to_dict(self) -> dict[str, Any]:
        return {"machine_id": self.machine_id, "engine": self.engine,
                "model": self.model, "objective": self.objective,
                "score": self.score, "created_at": self.created_at,
                "candidate": self.candidate.to_dict(),
                "metadata": dict(self.metadata)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Preset":
        return cls(machine_id=data["machine_id"],
                   candidate=CandidateConfig.from_dict(data["candidate"]),
                   objective=data.get("objective", "balance"),
                   score=data.get("score"),
                   created_at=data.get("created_at") or
                   datetime.now(timezone.utc).isoformat(),
                   metadata=dict(data.get("metadata", {})))


def _atomic_write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


class PresetStore:
    """JSON file of presets keyed by (machine_id, engine, model).

    Writes are atomic (temp file in the same directory + fsync + replace),
    so a crash mid-save cannot truncate the previous presets.  A corrupt
    existing file raises instead of being silently overwritten.
    """

    SCHEMA = "arandu-llm-presets/1"

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)

    def _load_raw(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema": self.SCHEMA, "presets": {}}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("presets"), dict):
            raise ValueError("preset file is corrupt: expected {presets: {...}}")
        return data

    @staticmethod
    def _key(machine_id: str, engine: str, model: str) -> str:
        # Unit separator cannot appear in normal identifiers; ids stay opaque.
        return "\x1f".join((machine_id, engine, model))

    def save(self, preset: Preset) -> Preset:
        data = self._load_raw()
        key = self._key(preset.machine_id, preset.engine, preset.model)
        data["presets"][key] = preset.to_dict()
        data["schema"] = self.SCHEMA
        _atomic_write_json(self.path, data)
        return preset

    def save_recommendation(self, machine_id: str,
                            recommendation: Recommendation,
                            metadata: Optional[Mapping[str, Any]] = None) -> Preset:
        """Persist a recommendation as a preset.  Still applies nothing."""
        if recommendation.candidate is None:
            raise ValueError("recommendation has no candidate to save")
        best = recommendation.ranked[0]
        return self.save(Preset(
            machine_id=machine_id, candidate=best.candidate,
            objective=recommendation.objective, score=best.score,
            metadata=dict(metadata or {})))

    def get(self, machine_id: str, engine: str, model: str) -> Optional[Preset]:
        entry = self._load_raw()["presets"].get(self._key(machine_id, engine, model))
        return Preset.from_dict(entry) if entry is not None else None

    def list(self, machine_id: Optional[str] = None) -> list[Preset]:
        presets = [Preset.from_dict(entry)
                   for entry in self._load_raw()["presets"].values()]
        if machine_id is not None:
            presets = [p for p in presets if p.machine_id == machine_id]
        return sorted(presets, key=lambda p: (p.machine_id, p.engine, p.model))

    def delete(self, machine_id: str, engine: str, model: str) -> bool:
        data = self._load_raw()
        key = self._key(machine_id, engine, model)
        if key not in data["presets"]:
            return False
        del data["presets"][key]
        _atomic_write_json(self.path, data)
        return True
