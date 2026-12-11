"""Benchmark Lab backend for Arandu LLM engines.

This module measures whatever engine callable the caller injects.  It never
fabricates inference results: every timing/token figure in a report comes
either from the injected callable's return value or from wall-clock timing
around that call, and figures the engine does not expose (for example TTFT
for a non-streaming engine) stay ``None`` instead of being estimated.

The runner is sequential on purpose: concurrent runs would contaminate the
latency/throughput numbers a benchmark exists to produce.

Engine callable contract
------------------------
``engine(request)`` where ``request`` is a :class:`BenchmarkRequest`.  It may
be a plain callable, a coroutine function, or an object exposing
``benchmark_generate(request)``.  It should return an :class:`EngineOutcome`,
a mapping with the same field names, or a plain string (text only; token
counts and TTFT then remain unknown unless the string is wrapped).

Cold/warm semantics
-------------------
The runner cannot restart an engine, so "cold" is a label the caller asserts
by passing ``cold_start=True`` (meaning: the engine really is cold for the
first measured run of each scenario).  The report records that assertion so
readers do not mistake a labelled run for a guaranteed cold start.
"""
from __future__ import annotations

import asyncio
import csv
import inspect
import io
import json
import math
import os
import statistics
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence, Union

__all__ = [
    "BenchmarkHistory",
    "BenchmarkMetadata",
    "BenchmarkReport",
    "BenchmarkRequest",
    "BenchmarkRunner",
    "BenchmarkScenario",
    "EngineOutcome",
    "QualityScore",
    "ResourceSample",
    "RunRecord",
    "default_scenarios",
    "json_validity_evaluator",
    "keyword_evaluator",
    "percentile",
    "prompt_size_scenarios",
    "ptbr_lexical_evaluator",
    "quality_scenarios",
    "summarize_values",
    "tool_call_evaluator",
    "voice_command_scenarios",
]

PROMPT_SIZES = (32, 128, 512, 2048, 4096)
PHASES = ("warmup", "cold", "warm")


def _finite_nonnegative(name: str, value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number or None")
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and >= 0")
    return value


def _positive_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _optional_count(name: str, value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer or None")
    return value


def percentile(values: Sequence[float], pct: float) -> Optional[float]:
    """Linear-interpolation percentile; ``None`` for an empty sample."""
    if not 0 <= pct <= 100:
        raise ValueError("pct must be within [0, 100]")
    ordered = sorted(float(v) for v in values if v is not None)
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[int(rank)]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def summarize_values(values: Sequence[Optional[float]]) -> dict[str, Any]:
    """count/mean/min/max/p50/p95/p99/stdev/cv for the non-None values."""
    present = [float(v) for v in values if v is not None]
    if not present:
        return {"count": 0, "mean": None, "min": None, "max": None,
                "p50": None, "p95": None, "p99": None, "stdev": None, "cv": None}
    mean = statistics.fmean(present)
    stdev = statistics.pstdev(present) if len(present) > 1 else 0.0
    return {
        "count": len(present),
        "mean": mean,
        "min": min(present),
        "max": max(present),
        "p50": percentile(present, 50),
        "p95": percentile(present, 95),
        "p99": percentile(present, 99),
        "stdev": stdev,
        "cv": (stdev / mean) if mean > 0 else None,
    }


@dataclass(frozen=True)
class BenchmarkMetadata:
    """Provenance recorded verbatim in every report.

    ``origin`` lets callers label test doubles honestly (tests in this repo
    pass ``origin="mock_test_double"``); the default makes no claim that a
    particular physical engine produced the numbers.
    """

    engine: str
    model: str
    quantization: Optional[str] = None
    hardware: Optional[str] = None
    engine_version: Optional[str] = None
    model_version: Optional[str] = None
    software_versions: Mapping[str, str] = field(default_factory=dict)
    origin: str = "engine_callable"
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("engine", "model", "origin"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f"metadata.{name} must be a non-empty string")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BenchmarkScenario:
    id: str
    category: str
    prompt: str
    target_prompt_tokens: Optional[int] = None
    max_tokens: int = 128
    temperature: float = 0.0
    tags: tuple[str, ...] = ()
    expected: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.category.strip() or not self.prompt.strip():
            raise ValueError("scenario id, category and prompt must be non-empty")
        if self.target_prompt_tokens is not None:
            _positive_int("target_prompt_tokens", self.target_prompt_tokens)
        _positive_int("max_tokens", self.max_tokens)
        if not math.isfinite(self.temperature) or not 0 <= self.temperature <= 2:
            raise ValueError("temperature must be within [0, 2]")


@dataclass(frozen=True)
class BenchmarkRequest:
    scenario: BenchmarkScenario
    repetition: int
    phase: str  # one of PHASES

    @property
    def prompt(self) -> str:
        return self.scenario.prompt

    @property
    def max_tokens(self) -> int:
        return self.scenario.max_tokens


@dataclass
class ResourceSample:
    """One resource observation.  ``energy_wh`` is cumulative when sampled."""

    ram_mb: Optional[float] = None
    vram_mb: Optional[float] = None
    cpu_percent: Optional[float] = None
    load_average: Optional[float] = None
    energy_wh: Optional[float] = None
    power_w: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("ram_mb", "vram_mb", "cpu_percent", "load_average",
                     "energy_wh", "power_w"):
            setattr(self, name, _finite_nonnegative(name, getattr(self, name)))

    @classmethod
    def coerce(cls, value: Any) -> Optional["ResourceSample"]:
        if value is None or isinstance(value, cls):
            return value
        if isinstance(value, Mapping):
            known = {k: value[k] for k in cls.__dataclass_fields__ if k in value}
            return cls(**known)
        raise ValueError("resource sample must be a ResourceSample, mapping or None")


@dataclass
class EngineOutcome:
    """What an engine callable reports about one generation.

    All timing/token fields are optional because engines differ in what
    they expose; missing fields stay unknown in the report.
    """

    text: str = ""
    prompt_tokens: Optional[int] = None
    generated_tokens: Optional[int] = None
    ttft_s: Optional[float] = None
    total_s: Optional[float] = None
    prompt_processing_s: Optional[float] = None
    generation_s: Optional[float] = None
    energy_wh: Optional[float] = None
    tool_calls: tuple[Mapping[str, Any], ...] = ()
    finish_reason: Optional[str] = None
    resource_samples: tuple[ResourceSample, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise ValueError("outcome text must be a string")
        self.prompt_tokens = _optional_count("prompt_tokens", self.prompt_tokens)
        self.generated_tokens = _optional_count("generated_tokens", self.generated_tokens)
        for name in ("ttft_s", "total_s", "prompt_processing_s", "generation_s", "energy_wh"):
            setattr(self, name, _finite_nonnegative(name, getattr(self, name)))
        self.tool_calls = tuple(dict(c) for c in self.tool_calls)
        self.resource_samples = tuple(
            s for s in (ResourceSample.coerce(s) for s in self.resource_samples)
            if s is not None
        )

    @classmethod
    def coerce(cls, value: Any) -> "EngineOutcome":
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            return cls(text=value)
        if isinstance(value, Mapping):
            data = dict(value)
            # Accept a few common aliases without inventing values.
            aliases = {"output": "text", "completion_tokens": "generated_tokens",
                       "input_tokens": "prompt_tokens", "elapsed_s": "total_s"}
            for alias, canonical in aliases.items():
                if alias in data and canonical not in data:
                    data[canonical] = data.pop(alias)
                else:
                    data.pop(alias, None)
            known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
            unknown = {k: v for k, v in data.items() if k not in known}
            if unknown:
                known.setdefault("extra", {}).update(unknown)
            return cls(**known)
        raise ValueError("engine must return EngineOutcome, mapping or string")


@dataclass(frozen=True)
class QualityScore:
    score: float  # 0..1
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not math.isfinite(self.score) or not 0 <= self.score <= 1:
            raise ValueError("quality score must be within [0, 1]")


Evaluator = Callable[[BenchmarkScenario, EngineOutcome],
                     Union[float, Mapping[str, Any], QualityScore, None]]
ResourceSampler = Callable[[], Union[ResourceSample, Mapping[str, Any], None,
                                     Awaitable[Any]]]


# ---------------------------------------------------------------------------
# Built-in scenarios
# ---------------------------------------------------------------------------

_FILLER = (
    "A casa inteligente registra o estado das luzes da sala, da cozinha e do "
    "quarto, assim como a temperatura e a umidade de cada cômodo durante o dia. "
)


def _sized_prompt(target_tokens: int) -> str:
    """Deterministic prompt of roughly ``target_tokens`` words.

    Word count is only a target: real token counts depend on the model's
    tokenizer and are taken from the engine outcome, never from this text.
    """
    instruction = "Resuma o texto a seguir em uma frase curta em português brasileiro.\n"
    words: list[str] = []
    filler_words = _FILLER.split()
    while len(words) < target_tokens:
        words.extend(filler_words)
    return instruction + " ".join(words[:target_tokens])


def prompt_size_scenarios(sizes: Sequence[int] = PROMPT_SIZES) -> list[BenchmarkScenario]:
    return [
        BenchmarkScenario(
            id=f"prompt-{size}", category="prompt_size",
            prompt=_sized_prompt(size), target_prompt_tokens=size,
            max_tokens=64, tags=("prompt_size", f"tokens_{size}"),
        )
        for size in sizes
    ]


_VOICE_COMMANDS = (
    ("voice-luz-sala", "Acende a luz da sala.", "turn_on"),
    ("voice-apaga-cozinha", "Apaga a luz da cozinha.", "turn_off"),
    ("voice-temperatura", "Qual é a temperatura da sala?", "get_temperature"),
    ("voice-timer", "Cria um temporizador de dez minutos.", "set_timer"),
    ("voice-estores", "Feche as persianas do quarto.", "close_cover"),
    ("voice-musica", "Põe música relaxante na sala de estar.", "play_media"),
)


def voice_command_scenarios() -> list[BenchmarkScenario]:
    return [
        BenchmarkScenario(
            id=scenario_id, category="voice_ptbr", prompt=prompt,
            max_tokens=64, tags=("voice", "pt-BR"),
            expected={"intent": intent},
        )
        for scenario_id, prompt, intent in _VOICE_COMMANDS
    ]


def quality_scenarios() -> list[BenchmarkScenario]:
    return [
        BenchmarkScenario(
            id="quality-ptbr", category="quality_ptbr",
            prompt="Explique em português brasileiro, em duas frases, como economizar energia em casa.",
            max_tokens=160, tags=("quality", "pt-BR"),
        ),
        BenchmarkScenario(
            id="quality-json", category="json",
            prompt=('Responde apenas com JSON válido no formato '
                    '{"acao": "acender", "divisao": "sala"} para o pedido: acende a luz da sala.'),
            max_tokens=96, tags=("quality", "json"),
            expected={"json_keys": ["acao", "divisao"]},
        ),
        BenchmarkScenario(
            id="quality-tool", category="tool",
            prompt="Usa a ferramenta disponível para acender a luz da sala.",
            max_tokens=96, tags=("quality", "tool"),
            expected={"tool": "turn_on", "arguments": {"room": "sala"}},
        ),
    ]


def default_scenarios() -> list[BenchmarkScenario]:
    """Prompt sizes 32..4096 + pt-BR voice commands + quality probes."""
    return prompt_size_scenarios() + voice_command_scenarios() + quality_scenarios()


# ---------------------------------------------------------------------------
# Built-in quality evaluators (injectable; heuristics are labelled as such)
# ---------------------------------------------------------------------------

def json_validity_evaluator(scenario: BenchmarkScenario,
                            outcome: EngineOutcome) -> Optional[QualityScore]:
    if scenario.category != 'json':
        return None
    text = outcome.text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return QualityScore(0.0, {"valid_json": False})
    required = list(scenario.expected.get("json_keys", ()))
    if required and isinstance(parsed, Mapping):
        present = [k for k in required if k in parsed]
        return QualityScore(len(present) / len(required),
                            {"valid_json": True, "keys_present": present})
    return QualityScore(1.0, {"valid_json": True})


def tool_call_evaluator(scenario: BenchmarkScenario,
                        outcome: EngineOutcome) -> Optional[QualityScore]:
    if scenario.category != 'tool':
        return None
    expected_tool = scenario.expected.get("tool")
    expected_args = dict(scenario.expected.get("arguments", {}))
    for call in outcome.tool_calls:
        function = call.get('function') if isinstance(call.get('function'), Mapping) else call
        name = function.get("name") or function.get("tool")
        args = function.get("arguments") or function.get("args") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if expected_tool is not None and name != expected_tool:
            continue
        if not expected_args:
            return QualityScore(1.0, {"tool": name})
        matched = sum(1 for k, v in expected_args.items()
                      if isinstance(args, Mapping) and args.get(k) == v)
        # Half credit for choosing the right tool, half for its arguments.
        return QualityScore(0.5 + 0.5 * matched / len(expected_args),
                            {"tool": name, "arguments_matched": matched})
    return QualityScore(0.0, {"tool": None})


def keyword_evaluator(keywords: Sequence[str]) -> Evaluator:
    wanted = [k.casefold() for k in keywords if k.strip()]
    if not wanted:
        raise ValueError("keyword_evaluator needs at least one keyword")

    def evaluate(scenario: BenchmarkScenario, outcome: EngineOutcome) -> QualityScore:
        text = outcome.text.casefold()
        found = [k for k in wanted if k in text]
        return QualityScore(len(found) / len(wanted), {"found": found})

    return evaluate


_PTBR_MARKERS = ("ção", "ões", "não", "está", "para", "com", "uma", "luz",
                 "sala", "temperatura", "obrigado", "por favor")


def ptbr_lexical_evaluator(scenario: BenchmarkScenario,
                           outcome: EngineOutcome) -> Optional[QualityScore]:
    """Cheap lexical heuristic only -- not a language-quality judgement.

    Inject a real evaluator (reference-based or model-graded) for quality
    claims; this exists so the pipeline has a deterministic default probe.
    """
    if scenario.category not in {'quality_ptbr', 'voice_ptbr'}:
        return None
    text = outcome.text.casefold()
    if not text.strip():
        return QualityScore(0.0, {"heuristic": "ptbr_lexical", "markers": []})
    found = [m for m in _PTBR_MARKERS if m in text]
    return QualityScore(min(1.0, len(found) / 4.0),
                        {"heuristic": "ptbr_lexical", "markers": found})


# ---------------------------------------------------------------------------
# Records and report
# ---------------------------------------------------------------------------

@dataclass
class RunRecord:
    scenario_id: str
    category: str
    phase: str
    repetition: int
    success: bool
    target_prompt_tokens: Optional[int] = None
    prompt_tokens: Optional[int] = None
    generated_tokens: Optional[int] = None
    ttft_s: Optional[float] = None
    total_s: Optional[float] = None
    wall_total_s: Optional[float] = None
    prompt_processing_s: Optional[float] = None
    generation_s: Optional[float] = None
    pp_tokens_per_s: Optional[float] = None
    tg_tokens_per_s: Optional[float] = None
    ram_peak_mb: Optional[float] = None
    ram_mean_mb: Optional[float] = None
    vram_peak_mb: Optional[float] = None
    vram_mean_mb: Optional[float] = None
    cpu_mean_percent: Optional[float] = None
    cpu_peak_percent: Optional[float] = None
    load_mean: Optional[float] = None
    load_peak: Optional[float] = None
    energy_wh: Optional[float] = None
    power_mean_w: Optional[float] = None
    quality: dict[str, float] = field(default_factory=dict)
    quality_details: dict[str, Any] = field(default_factory=dict)
    output_chars: int = 0
    finish_reason: Optional[str] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_METRIC_FIELDS = (
    "ttft_s", "total_s", "pp_tokens_per_s", "tg_tokens_per_s",
    "ram_peak_mb", "ram_mean_mb", "vram_peak_mb", "vram_mean_mb",
    "cpu_mean_percent", "load_mean", "energy_wh",
)


def _summarize_records(records: Sequence[RunRecord]) -> dict[str, Any]:
    measured = [r for r in records if r.phase != "warmup"]
    ok = [r for r in measured if r.success]
    summary: dict[str, Any] = {
        "runs": len(measured),
        "successes": len(ok),
        "failures": len(measured) - len(ok),
        "success_rate": (len(ok) / len(measured)) if measured else None,
    }
    for name in _METRIC_FIELDS:
        summary[name] = summarize_values([getattr(r, name) for r in ok])
    quality_names = sorted({k for r in ok for k in r.quality})
    summary["quality"] = {
        name: summarize_values([r.quality.get(name) for r in ok])
        for name in quality_names
    }
    # Stability: spread of the headline numbers across repetitions.
    summary["stability"] = {
        "total_s_cv": summary["total_s"]["cv"],
        "tg_tokens_per_s_cv": summary["tg_tokens_per_s"]["cv"],
        "ttft_s_cv": summary["ttft_s"]["cv"],
        "success_rate": summary["success_rate"],
    }
    return summary


def _atomic_write_text(path: Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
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


@dataclass
class BenchmarkReport:
    metadata: BenchmarkMetadata
    records: list[RunRecord]
    started_at: str
    finished_at: str
    cold_start_asserted: bool = False
    repetitions: int = 1
    warmup_repetitions: int = 0

    @property
    def measured_records(self) -> list[RunRecord]:
        return [r for r in self.records if r.phase != "warmup"]

    def summary(self) -> dict[str, Any]:
        by_scenario: dict[str, Any] = {}
        for scenario_id in dict.fromkeys(r.scenario_id for r in self.records):
            rows = [r for r in self.records if r.scenario_id == scenario_id]
            entry = _summarize_records(rows)
            entry["category"] = rows[0].category
            entry["target_prompt_tokens"] = rows[0].target_prompt_tokens
            for phase in ("cold", "warm"):
                phase_rows = [r for r in rows if r.phase == phase]
                if phase_rows:
                    entry[phase] = _summarize_records(phase_rows)
            by_scenario[scenario_id] = entry
        return {"overall": _summarize_records(self.records),
                "by_scenario": by_scenario}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "arandu-llm-benchmark/1",
            "metadata": self.metadata.to_dict(),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "cold_start_asserted_by_caller": self.cold_start_asserted,
            "repetitions": self.repetitions,
            "warmup_repetitions": self.warmup_repetitions,
            "records": [r.to_dict() for r in self.records],
            "summary": self.summary(),
        }

    def export_json(self, path: Union[str, Path]) -> Path:
        return _atomic_write_text(
            Path(path),
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n")

    def export_csv(self, path: Union[str, Path]) -> Path:
        return _atomic_write_text(Path(path), self.to_csv())

    def to_csv(self) -> str:
        buffer = io.StringIO()
        fields = [f for f in RunRecord.__dataclass_fields__
                  if f not in ("quality", "quality_details")]
        quality_names = sorted({k for r in self.records for k in r.quality})
        writer = csv.DictWriter(buffer, fieldnames=fields +
                                [f"quality.{n}" for n in quality_names] +
                                ["engine", "model", "quantization", "hardware"])
        writer.writeheader()
        for record in self.records:
            row = {k: getattr(record, k) for k in fields}
            row.update({f"quality.{n}": record.quality.get(n)
                        for n in quality_names})
            row.update({"engine": self.metadata.engine,
                        "model": self.metadata.model,
                        "quantization": self.metadata.quantization,
                        "hardware": self.metadata.hardware})
            writer.writerow(row)
        return buffer.getvalue()


class BenchmarkHistory:
    """Append-only JSON history (one report object per entry) + CSV export."""

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError("benchmark history must contain a JSON list")
        return data

    def append(self, report: BenchmarkReport) -> Path:
        entries = self.load()
        entries.append(report.to_dict())
        return _atomic_write_text(
            self.path,
            json.dumps(entries, ensure_ascii=False, indent=2) + "\n")

    def export_csv(self, path: Union[str, Path]) -> Path:
        """Flatten every record of every stored report into one CSV."""
        rows: list[dict[str, Any]] = []
        for entry in self.load():
            meta = entry.get("metadata", {})
            for record in entry.get("records", []):
                row = {k: v for k, v in record.items()
                       if k not in ("quality", "quality_details")}
                row.update({f"quality.{k}": v
                            for k, v in record.get("quality", {}).items()})
                row.update({"engine": meta.get("engine"),
                            "model": meta.get("model"),
                            "started_at": entry.get("started_at")})
                rows.append(row)
        fieldnames = list(dict.fromkeys(k for row in rows for k in row))
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        return _atomic_write_text(Path(path), buffer.getvalue())


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _resource_aggregates(samples: Sequence[ResourceSample]) -> dict[str, Any]:
    def peak(name: str) -> Optional[float]:
        vals = [getattr(s, name) for s in samples if getattr(s, name) is not None]
        return max(vals) if vals else None

    def mean(name: str) -> Optional[float]:
        vals = [getattr(s, name) for s in samples if getattr(s, name) is not None]
        return statistics.fmean(vals) if vals else None

    energy = None
    cumulative = [s.energy_wh for s in samples if s.energy_wh is not None]
    if len(cumulative) >= 2:
        delta = cumulative[-1] - cumulative[0]
        energy = delta if delta >= 0 else None  # counter reset: unknown
    return {
        "ram_peak_mb": peak("ram_mb"), "ram_mean_mb": mean("ram_mb"),
        "vram_peak_mb": peak("vram_mb"), "vram_mean_mb": mean("vram_mb"),
        "cpu_mean_percent": mean("cpu_percent"),
        "cpu_peak_percent": peak("cpu_percent"),
        "load_mean": mean("load_average"), "load_peak": peak("load_average"),
        "energy_wh": energy, "power_mean_w": mean("power_w"),
    }


class BenchmarkRunner:
    """Async sequential runner over an injected engine callable.

    ``evaluators`` maps a name to a callable ``(scenario, outcome)`` returning
    a 0..1 score, a mapping, a :class:`QualityScore` or ``None`` (skip).
    ``resource_sampler`` is called before and after each run (sync or async);
    samples the engine itself returns are merged in.  Energy is optional:
    it is reported only when the engine reports it or the sampler exposes a
    cumulative ``energy_wh`` counter.
    """

    def __init__(self, engine: Any, metadata: BenchmarkMetadata, *,
                 evaluators: Optional[Mapping[str, Evaluator]] = None,
                 resource_sampler: Optional[ResourceSampler] = None,
                 prepare_cold: Optional[Callable[[], Any]] = None,
                 clock: Callable[[], float] = time.monotonic):
        if not callable(engine) and not callable(
                getattr(engine, "benchmark_generate", None)):
            raise ValueError("engine must be callable or expose benchmark_generate")
        self._engine = engine
        self.metadata = metadata
        self.evaluators = dict(evaluators or {})
        self.resource_sampler = resource_sampler
        self.prepare_cold = prepare_cold
        self._clock = clock

    async def _call_engine(self, request: BenchmarkRequest) -> EngineOutcome:
        fn = getattr(self._engine, "benchmark_generate", None) or self._engine
        result = fn(request)
        if inspect.isawaitable(result):
            result = await result
        return EngineOutcome.coerce(result)

    async def _sample(self) -> Optional[ResourceSample]:
        if self.resource_sampler is None:
            return None
        try:
            value = self.resource_sampler()
            if inspect.isawaitable(value):
                value = await value
            return ResourceSample.coerce(value)
        except Exception:
            return None  # a broken probe must not kill the benchmark

    def _evaluate(self, scenario: BenchmarkScenario,
                  outcome: EngineOutcome) -> tuple[dict[str, float], dict[str, Any]]:
        quality: dict[str, float] = {}
        details: dict[str, Any] = {}
        for name, evaluator in self.evaluators.items():
            try:
                raw = evaluator(scenario, outcome)
            except Exception as exc:  # evaluator bugs are recorded, not fatal
                details[name] = {"error": f"{type(exc).__name__}: {exc}"}
                continue
            if raw is None:
                continue
            if isinstance(raw, QualityScore):
                quality[name] = raw.score
                details[name] = dict(raw.details)
            elif isinstance(raw, Mapping):
                score = QualityScore(float(raw["score"]),
                                     dict(raw.get("details", {})))
                quality[name] = score.score
                details[name] = dict(score.details)
            else:
                quality[name] = QualityScore(float(raw)).score
        return quality, details

    async def _run_once(self, scenario: BenchmarkScenario, repetition: int,
                        phase: str) -> RunRecord:
        request = BenchmarkRequest(scenario=scenario, repetition=repetition,
                                   phase=phase)
        samples: list[ResourceSample] = []
        before = await self._sample()
        if before is not None:
            samples.append(before)
        started = self._clock()
        try:
            outcome = await self._call_engine(request)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return RunRecord(
                scenario_id=scenario.id, category=scenario.category,
                phase=phase, repetition=repetition, success=False,
                target_prompt_tokens=scenario.target_prompt_tokens,
                wall_total_s=max(0.0, self._clock() - started),
                error_type=type(exc).__name__, error_message=str(exc))
        wall = max(0.0, self._clock() - started)
        after = await self._sample()
        if after is not None:
            samples.append(after)
        samples.extend(outcome.resource_samples)

        total = outcome.total_s if outcome.total_s is not None else wall
        pp_s = outcome.prompt_processing_s
        if pp_s is None and outcome.ttft_s is not None:
            pp_s = outcome.ttft_s  # time to first token bounds prompt processing
        gen_s = outcome.generation_s
        if gen_s is None and outcome.ttft_s is not None and total is not None:
            gen_s = max(0.0, total - outcome.ttft_s)
        pp_rate = (outcome.prompt_tokens / pp_s
                   if outcome.prompt_tokens and pp_s else None)
        tg_rate = (outcome.generated_tokens / gen_s
                   if outcome.generated_tokens and gen_s else None)
        aggregates = _resource_aggregates(samples)
        if outcome.energy_wh is not None:
            aggregates["energy_wh"] = outcome.energy_wh
        quality, details = self._evaluate(scenario, outcome)
        return RunRecord(
            scenario_id=scenario.id, category=scenario.category, phase=phase,
            repetition=repetition, success=True,
            target_prompt_tokens=scenario.target_prompt_tokens,
            prompt_tokens=outcome.prompt_tokens,
            generated_tokens=outcome.generated_tokens,
            ttft_s=outcome.ttft_s, total_s=total, wall_total_s=wall,
            prompt_processing_s=pp_s, generation_s=gen_s,
            pp_tokens_per_s=pp_rate, tg_tokens_per_s=tg_rate,
            quality=quality, quality_details=details,
            output_chars=len(outcome.text),
            finish_reason=outcome.finish_reason, **aggregates)

    async def run(self, scenarios: Optional[Sequence[BenchmarkScenario]] = None,
                  *, repetitions: int = 3, warmup_repetitions: int = 1,
                  cold_start: bool = False,
                  fail_fast: bool = False) -> BenchmarkReport:
        """Run warmups, then measured repetitions, scenario by scenario.

        With ``cold_start=True`` the first measured repetition of each
        scenario is labelled ``cold`` and the rest ``warm``; without it every
        measured repetition is ``warm``.  Warmup records are kept in the
        report but excluded from summaries.
        """
        _positive_int("repetitions", repetitions)
        if isinstance(warmup_repetitions, bool) or warmup_repetitions < 0:
            raise ValueError("warmup_repetitions must be >= 0")
        if cold_start and self.prepare_cold is None:
            raise ValueError("cold_start requires a real engine reset callback")
        chosen = list(scenarios) if scenarios is not None else default_scenarios()
        if not chosen:
            raise ValueError("at least one scenario is required")
        ids = [s.id for s in chosen]
        if len(set(ids)) != len(ids):
            raise ValueError("scenario ids must be unique")

        started_at = datetime.now(timezone.utc).isoformat()
        records: list[RunRecord] = []
        for scenario in chosen:
            for rep in range(warmup_repetitions):
                record = await self._run_once(scenario, rep, "warmup")
                records.append(record)
                if fail_fast and not record.success:
                    raise RuntimeError(
                        f"benchmark warmup failed for {scenario.id}: "
                        f"{record.error_type}: {record.error_message}")
            for rep in range(repetitions):
                phase = "cold" if (cold_start and rep == 0) else "warm"
                if phase == "cold":
                    prepared = self.prepare_cold()
                    if inspect.isawaitable(prepared):
                        await prepared
                record = await self._run_once(scenario, rep, phase)
                records.append(record)
                if fail_fast and not record.success:
                    raise RuntimeError(
                        f"benchmark run failed for {scenario.id}: "
                        f"{record.error_type}: {record.error_message}")
        return BenchmarkReport(
            metadata=self.metadata, records=records,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).isoformat(),
            cold_start_asserted=cold_start, repetitions=repetitions,
            warmup_repetitions=warmup_repetitions)


async def run_engine_benchmark(engine, prompts, *, repetitions=1,
                               warmup_repetitions=0, origin="engine_callable"):
    """Benchmark an arandu_llm.engine.Engine through its generate() API."""
    scenarios = [BenchmarkScenario(id=f"prompt-{i}", category="custom",
                                   prompt=str(prompt))
                 for i, prompt in enumerate(prompts)]
    if not scenarios:
        scenarios = default_scenarios()

    async def call(request):
        result = await engine.generate(
            [{"role": "user", "content": request.prompt}],
            max_tokens=request.max_tokens,
            temperature=request.scenario.temperature)
        return EngineOutcome(
            text=result.text, prompt_tokens=result.prompt_tokens,
            generated_tokens=result.generated_tokens,
            ttft_s=(result.first_token_ms / 1000
                    if result.first_token_ms is not None else None),
            total_s=result.total_ms / 1000,
            tool_calls=tuple(result.tool_calls),
            finish_reason=result.finish_reason)

    metadata = BenchmarkMetadata(
        engine=engine.config.engine_id, model=engine.active_model or "unknown",
        engine_version=engine.capabilities.pinned_version, origin=origin)
    runner = BenchmarkRunner(call, metadata, evaluators={
        "json": json_validity_evaluator,
        "tool_call": tool_call_evaluator,
        "ptbr": ptbr_lexical_evaluator,
    })
    report = await runner.run(scenarios, repetitions=repetitions,
                              warmup_repetitions=warmup_repetitions)
    return report.to_dict()
