"""Benchmark Lab + auto-tuning tests.

Every engine here is an explicit mock/test double returning fixed numbers;
nothing in this file measures a real model and no result may be read as a
real benchmark figure.
"""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from arandu_llm.autotune import (
    CandidateConfig, Measurement, Preset, PresetStore, SearchConstraints,
    SearchSpace, generate_candidates, measurement_from_benchmark,
    rank_candidates, recommend,
)
from arandu_llm.benchmark import (
    BenchmarkHistory, BenchmarkMetadata, BenchmarkRunner, BenchmarkScenario,
    EngineOutcome, ResourceSample, default_scenarios, json_validity_evaluator,
    percentile, prompt_size_scenarios, ptbr_lexical_evaluator,
    summarize_values, tool_call_evaluator, voice_command_scenarios,
)

MOCK_METADATA = BenchmarkMetadata(
    engine="mock-engine", model="mock-model", quantization="Q4_K_M",
    hardware="mock-hardware", engine_version="0.0-test",
    software_versions={"python": "test"}, origin="mock_test_double")


class MockEngine:
    """Async test double: deterministic numbers, clearly not a real engine."""

    def __init__(self, fail_on=()):
        self.calls = []
        self.fail_on = set(fail_on)

    async def __call__(self, request):
        self.calls.append((request.scenario.id, request.phase,
                           request.repetition))
        if request.scenario.id in self.fail_on:
            raise RuntimeError("mock failure")
        prompt_tokens = request.scenario.target_prompt_tokens or 10
        return EngineOutcome(
            text='{"acao": "acender", "divisao": "sala"}',
            prompt_tokens=prompt_tokens, generated_tokens=20,
            ttft_s=0.1 + 0.01 * request.repetition,
            total_s=0.5 + 0.1 * request.repetition,
            energy_wh=0.01,
            tool_calls=({"name": "turn_on",
                         "arguments": {"room": "sala"}},),
            finish_reason="stop",
            resource_samples=(ResourceSample(ram_mb=500, vram_mb=0,
                                             cpu_percent=40, load_average=1.5),))


class MockSampler:
    """Cumulative-energy test double."""

    def __init__(self):
        self.energy = 10.0

    def __call__(self):
        self.energy += 0.02
        return ResourceSample(ram_mb=600, cpu_percent=55, load_average=2.0,
                              energy_wh=self.energy)


def small_scenarios():
    return [
        BenchmarkScenario(id="s-json", category="json", prompt="dá JSON",
                          target_prompt_tokens=32,
                          expected={"json_keys": ["acao", "divisao"]}),
        BenchmarkScenario(id="s-tool", category="tool", prompt="acende",
                          expected={"tool": "turn_on",
                                    "arguments": {"room": "sala"}}),
    ]


class ScenarioTests(unittest.TestCase):
    def test_prompt_sizes_and_voice_commands_present(self):
        sizes = [s.target_prompt_tokens for s in prompt_size_scenarios()]
        self.assertEqual(sizes, [32, 128, 512, 2048, 4096])
        voice = voice_command_scenarios()
        self.assertTrue(all(s.category == "voice_ptbr" for s in voice))
        self.assertTrue(any("Acende a luz" in s.prompt for s in voice))
        ids = [s.id for s in default_scenarios()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_percentile_and_summary(self):
        self.assertIsNone(percentile([], 50))
        self.assertEqual(percentile([1, 2, 3, 4], 50), 2.5)
        summary = summarize_values([1.0, 2.0, 3.0, None])
        self.assertEqual(summary["count"], 3)
        self.assertEqual(summary["p50"], 2.0)
        self.assertGreater(summary["p99"], summary["p95"])
        self.assertEqual(summarize_values([])["count"], 0)

    def test_evaluators(self):
        json_scenario, tool_scenario = small_scenarios()
        outcome = EngineOutcome(
            text='{"acao": "acender"}',
            tool_calls=({"name": "turn_on", "arguments": {"room": "sala"}},))
        self.assertEqual(json_validity_evaluator(json_scenario, outcome).score, 0.5)
        self.assertEqual(
            json_validity_evaluator(json_scenario, EngineOutcome(text="nope")).score, 0.0)
        self.assertEqual(tool_call_evaluator(tool_scenario, outcome).score, 1.0)
        self.assertEqual(
            tool_call_evaluator(tool_scenario, EngineOutcome(text="x")).score, 0.0)
        ptbr = ptbr_lexical_evaluator(
            BenchmarkScenario(id='ptbr',category='quality_ptbr',prompt='teste'),
            EngineOutcome(text="A luz da sala está acesa, obrigado."))
        self.assertGreater(ptbr.score, 0)
        self.assertEqual(ptbr.details["heuristic"], "ptbr_lexical")
        self.assertIsNone(tool_call_evaluator(json_scenario, outcome))
        self.assertIsNone(json_validity_evaluator(tool_scenario, outcome))
        self.assertEqual(tool_call_evaluator(tool_scenario, EngineOutcome(tool_calls=({
            'type': 'function', 'function': {'name': 'turn_on',
                                             'arguments': '{"room":"sala"}'}} ,))).score, 1.0)


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_cold_warm_warmup_and_metrics(self):
        engine = MockEngine()
        resets = []
        runner = BenchmarkRunner(
            engine, MOCK_METADATA,
            evaluators={"json": json_validity_evaluator,
                        "tool": tool_call_evaluator,
                        "ptbr": ptbr_lexical_evaluator},
            resource_sampler=MockSampler(), prepare_cold=lambda: resets.append(True))
        report = await runner.run(small_scenarios(), repetitions=3,
                                  warmup_repetitions=1, cold_start=True)
        phases = [r.phase for r in report.records if r.scenario_id == "s-json"]
        self.assertEqual(phases, ["warmup", "cold", "warm", "warm"])
        self.assertTrue(report.cold_start_asserted)
        self.assertEqual(len(resets), 2)
        measured = report.measured_records
        self.assertEqual(len(measured), 6)
        first = measured[0]
        self.assertTrue(first.success)
        # pp = 32 tokens / ttft 0.1; tg = 20 / (0.5 - 0.1)
        self.assertAlmostEqual(first.pp_tokens_per_s, 320.0)
        self.assertAlmostEqual(first.tg_tokens_per_s, 50.0)
        self.assertEqual(first.ram_peak_mb, 600)   # sampler beats engine sample
        self.assertEqual(first.vram_peak_mb, 0)
        self.assertEqual(first.energy_wh, 0.01)    # engine figure wins
        self.assertEqual(first.quality["json"], 1.0)
        summary = report.summary()
        self.assertEqual(summary["overall"]["success_rate"], 1.0)
        self.assertEqual(summary["overall"]["runs"], 6)  # warmups excluded
        self.assertIn("cold", summary["by_scenario"]["s-json"])
        self.assertIn("warm", summary["by_scenario"]["s-json"])
        self.assertIsNotNone(summary["overall"]["stability"]["total_s_cv"])
        self.assertEqual(report.to_dict()["metadata"]["origin"],
                         "mock_test_double")

    async def test_sync_engine_string_outcome_unknowns_stay_none(self):
        runner = BenchmarkRunner(lambda request: "olá", MOCK_METADATA)
        report = await runner.run(small_scenarios()[:1], repetitions=2,
                                  warmup_repetitions=0)
        record = report.records[0]
        self.assertTrue(record.success)
        self.assertIsNone(record.ttft_s)
        self.assertIsNone(record.pp_tokens_per_s)
        self.assertIsNone(record.tg_tokens_per_s)
        self.assertIsNotNone(record.total_s)  # wall clock around the call

    async def test_failures_recorded_and_fail_fast(self):
        runner = BenchmarkRunner(MockEngine(fail_on={"s-tool"}), MOCK_METADATA)
        report = await runner.run(small_scenarios(), repetitions=2,
                                  warmup_repetitions=0)
        self.assertEqual(report.summary()["overall"]["success_rate"], 0.5)
        failed = [r for r in report.records if not r.success][0]
        self.assertEqual(failed.error_type, "RuntimeError")
        with self.assertRaises(RuntimeError):
            await runner.run(small_scenarios(), repetitions=1,
                             warmup_repetitions=0, fail_fast=True)

    async def test_energy_from_cumulative_sampler(self):
        def engine(request):  # mock: reports no energy itself
            return EngineOutcome(text="ok", prompt_tokens=10,
                                 generated_tokens=5, ttft_s=0.1, total_s=0.3)

        runner = BenchmarkRunner(engine, MOCK_METADATA,
                                 resource_sampler=MockSampler())
        report = await runner.run(small_scenarios()[:1], repetitions=1,
                                  warmup_repetitions=0)
        self.assertAlmostEqual(report.records[0].energy_wh, 0.02, places=6)

    async def test_export_json_csv_and_history(self):
        runner = BenchmarkRunner(MockEngine(), MOCK_METADATA,
                                 evaluators={"json": json_validity_evaluator})
        report = await runner.run(small_scenarios(), repetitions=2,
                                  warmup_repetitions=0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            json_path = report.export_json(root / "report.json")
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], "arandu-llm-benchmark/1")
            self.assertEqual(len(data["records"]), 4)
            csv_path = report.export_csv(root / "report.csv")
            rows = list(csv.DictReader(io.StringIO(
                csv_path.read_text(encoding="utf-8"))))
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[0]["engine"], "mock-engine")
            self.assertIn("quality.json", rows[0])
            history = BenchmarkHistory(root / "history.json")
            history.append(report)
            history.append(report)
            self.assertEqual(len(history.load()), 2)
            flat = history.export_csv(root / "history.csv")
            flat_rows = list(csv.DictReader(io.StringIO(
                flat.read_text(encoding="utf-8"))))
            self.assertEqual(len(flat_rows), 8)
            # No temp files left behind by atomic writes.
            self.assertEqual([p for p in root.iterdir()
                              if p.suffix == ".tmp"], [])


def candidate(**overrides):
    base = {"engine": "llama.cpp", "model": "mock-model"}
    base.update(overrides)
    return CandidateConfig(**base)


class AutotuneTests(unittest.TestCase):
    def test_candidate_validation_and_id(self):
        with self.assertRaises(ValueError):
            candidate(batch_size=128, ubatch_size=256)
        with self.assertRaises(ValueError):
            candidate(threads=0)
        self.assertEqual(candidate().candidate_id, candidate().candidate_id)
        self.assertNotEqual(candidate().candidate_id,
                            candidate(threads=2).candidate_id)
        restored = CandidateConfig.from_dict(candidate(threads=2).to_dict())
        self.assertEqual(restored, candidate(threads=2))

    def test_generate_candidates_valid_limited_deterministic(self):
        space = SearchSpace(
            engines=("llama.cpp", "openvino"), models=("m1", "m2"),
            threads=(1, 2, 4, 8), batch_sizes=(128, 512),
            ubatch_sizes=(128, 256, 512), quantizations=("Q4_K_M", "Q8_0"),
            repacking=(True, False), kv_cache_types=(None, "q8_0"),
            prompt_cache=(False, True), speculative=(False, True),
            devices=("cpu", "cuda"))
        first = generate_candidates(space, max_candidates=25)
        second = generate_candidates(space, max_candidates=25)
        self.assertEqual(len(first), 25)
        self.assertEqual([c.candidate_id for c in first],
                         [c.candidate_id for c in second])
        self.assertTrue(all(c.ubatch_size <= c.batch_size for c in first))
        self.assertEqual(len({c.candidate_id for c in first}), 25)
        # Coverage spans more than the first corner of the space.
        self.assertGreater(len({c.engine for c in first}), 1)

    def test_generate_candidates_constraints(self):
        space = SearchSpace(engines=("llama.cpp",), models=("m1",),
                            threads=(1, 2, 4, 8), devices=("cpu", "cuda"),
                            speculative=(False, True),
                            prompt_cache=(False, True))
        constraints = SearchConstraints(
            cpu_cores=4, allowed_devices=("cpu",), allow_speculative=False,
            require_prompt_cache=True,
            memory_estimator=lambda c: 100.0 * c.threads,
            max_estimated_ram_mb=200.0)
        result = generate_candidates(space, constraints, max_candidates=100)
        self.assertTrue(result)
        self.assertTrue(all(c.threads <= 2 and c.device == "cpu"
                            and not c.speculative and c.prompt_cache
                            for c in result))

    def measurements(self):
        fast = Measurement(candidate=candidate(threads=4), ttft_s=0.1,
                           total_s=0.5, latency_p95_s=0.6,
                           pp_tokens_per_s=300, tg_tokens_per_s=40,
                           ram_peak_mb=900, quality=0.9, success_rate=1.0)
        lean = Measurement(candidate=candidate(threads=1, quantization="Q4_K_M"),
                           ttft_s=0.3, total_s=1.2, latency_p95_s=1.4,
                           pp_tokens_per_s=120, tg_tokens_per_s=15,
                           ram_peak_mb=400, quality=0.9, success_rate=1.0)
        return fast, lean

    def test_ranking_objectives_and_filters(self):
        fast, lean = self.measurements()
        latency = rank_candidates([lean, fast], "latency")
        self.assertEqual(latency[0].candidate, fast.candidate)
        self.assertEqual(latency[0].rank, 1)
        memory = rank_candidates([fast, lean], "memory")
        self.assertEqual(memory[0].candidate, lean.candidate)
        for objective in ("throughput", "balance", "voice", "complex"):
            ranked = rank_candidates([fast, lean], objective)
            self.assertEqual(len(ranked), 2)
            self.assertTrue(0 <= ranked[0].score <= 1)
        filtered = rank_candidates([fast, lean], "balance",
                                   max_ram_peak_mb=500)
        self.assertEqual([r.candidate for r in filtered], [lean.candidate])
        self.assertEqual(rank_candidates([fast], "balance",
                                         min_quality=0.99), [])
        with self.assertRaises(ValueError):
            rank_candidates([fast], "nonsense")

    def test_recommendation_never_applies(self):
        fast, lean = self.measurements()
        recommendation = recommend([lean, fast], "voice")
        self.assertFalse(recommendation.applied)
        self.assertEqual(recommendation.candidate, fast.candidate)
        self.assertIn("not applied", recommendation.rationale)
        self.assertFalse(recommendation.to_dict()["applied"])
        with self.assertRaises(ValueError):
            recommend([], "balance")

    def test_measurement_from_benchmark_report_dict(self):
        report = {"summary": {"overall": {
            "runs": 6, "success_rate": 1.0,
            "ttft_s": {"p50": 0.12}, "total_s": {"p50": 0.5, "p95": 0.7},
            "pp_tokens_per_s": {"mean": 250.0},
            "tg_tokens_per_s": {"mean": 35.0},
            "ram_peak_mb": {"max": 800.0}, "vram_peak_mb": {"max": None},
            "energy_wh": {"mean": 0.01},
            "quality": {"json": {"mean": 1.0}, "ptbr": {"mean": 0.5}}}}}
        measurement = measurement_from_benchmark(report, candidate())
        self.assertEqual(measurement.ttft_s, 0.12)
        self.assertEqual(measurement.latency_p95_s, 0.7)
        self.assertEqual(measurement.quality, 0.75)
        named = measurement_from_benchmark(report, candidate(),
                                           quality_name="json")
        self.assertEqual(named.quality, 1.0)

    def test_preset_store_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "presets.json"
            store = PresetStore(path)
            self.assertIsNone(store.get("mini-pc", "llama.cpp", "mock-model"))
            fast, _lean = self.measurements()
            saved = store.save_recommendation(
                "mini-pc", recommend([fast], "voice"),
                metadata={"note": "mock"})
            self.assertEqual(saved.machine_id, "mini-pc")
            loaded = store.get("mini-pc", "llama.cpp", "mock-model")
            self.assertEqual(loaded.candidate, fast.candidate)
            self.assertEqual(loaded.objective, "voice")
            store.save(Preset(machine_id="server", candidate=candidate(
                engine="openvino", device="cpu"), objective="balance"))
            self.assertEqual(len(store.list()), 2)
            self.assertEqual(len(store.list("mini-pc")), 1)
            self.assertTrue(store.delete("server", "openvino", "mock-model"))
            self.assertFalse(store.delete("server", "openvino", "mock-model"))
            self.assertEqual([p for p in Path(tmp).iterdir()
                              if p.suffix == ".tmp"], [])
            # Corrupt file raises instead of being silently overwritten.
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ValueError):
                store.list()


if __name__ == "__main__":
    unittest.main()
