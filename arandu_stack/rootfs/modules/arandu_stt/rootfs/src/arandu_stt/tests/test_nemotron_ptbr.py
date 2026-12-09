"""Lightweight tests for the Nemotron PT-BR INT4 backend.

No model download, no ONNX Runtime, no network: ONNX sessions are faked
in-process and the feature code runs on NumPy only. Full-model integration
benchmarks live in benchmarks/nemotron_bench.py (run on the mini PC).
"""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from nemotron_ptbr_backend import (
    BLANK_ID,
    NemotronPtbrBackend,
    detokenize,
    validate_fixed_language,
)
from nemotron_ptbr_cpu import (
    describe_cpu_features,
    detect_cpu_features,
    has_avx512,
    mlas_dispatch_tier,
    validate_cpu_features,
)
from nemotron_ptbr_features import MelExtractor, StreamingMel, compute_mel_offline


# ---------------------------------------------------------------------------
# Fake ONNX Runtime
# ---------------------------------------------------------------------------
class _FakeSessionOptions:
    def __init__(self):
        self.intra_op_num_threads = 1
        self.inter_op_num_threads = 1
        self.enable_cpu_mem_arena = False
        self.graph_optimization_level = None


class _FakeGraphOptimizationLevel:
    ORT_ENABLE_ALL = 'all'


class _FakeEncoder:
    """Cache-aware stub: 7 output frames per step; frame value encodes its index."""

    def __init__(self):
        self.calls = []
        self.block_index = 0

    def run(self, _output_names, inputs):
        self.calls.append({k: (v.copy() if hasattr(v, 'copy') else v) for k, v in inputs.items()})
        length = int(inputs['length'][0])
        valid_new = length - 9
        enc_len = min(7, max(0, (valid_new + 7) // 8))
        outputs = np.zeros((1, 7, 1024), dtype=np.float32)
        for t in range(enc_len):
            outputs[0, t, 0] = float((self.block_index * 7 + t) % 50 + 1)
        self.block_index += 1
        cache_len = int(inputs['cache_last_channel_len'][0]) + enc_len
        return [outputs, np.array([enc_len], dtype=np.int64),
                np.zeros((1, 24, 56, 1024), dtype=np.float32),
                np.zeros((1, 24, 1024, 8), dtype=np.float32),
                np.array([min(cache_len, 56)], dtype=np.int64)]


class _FakeDecoder:
    def __init__(self, ort=None):
        self.calls = []
        self._ort = ort

    def run(self, _output_names, inputs):
        self.calls.append(dict(inputs))
        # A BLANK prime marks a new utterance (backend _new_state): reset the
        # test doubles' per-utterance memory, modelling fresh decoder state.
        if int(np.asarray(inputs['targets']).reshape(-1)[0]) == BLANK_ID and self._ort is not None:
            if getattr(self._ort, 'joint', None) is not None:
                self._ort.joint._emitted_for_frame.clear()
            if getattr(self._ort, 'encoder', None) is not None:
                self._ort.encoder.block_index = 0
        return [np.zeros((1, 640, 1), dtype=np.float32),
                np.zeros((2, 1, 640), dtype=np.float32),
                np.zeros((2, 1, 640), dtype=np.float32)]


class _FakeJoint:
    """RNNT-shaped stub: first call per encoder frame emits its token, then blank."""

    def __init__(self):
        self.calls = 0
        self._emitted_for_frame: set[float] = set()

    def run(self, _output_names, inputs):
        self.calls += 1
        frame_value = float(np.asarray(inputs['encoder_output']).reshape(-1)[0])
        logits = np.zeros((1, 1, 1, 13088), dtype=np.float32)
        if frame_value not in self._emitted_for_frame and 0 < frame_value < 100:
            self._emitted_for_frame.add(frame_value)
            logits[0, 0, 0, int(frame_value)] = 10.0
        else:
            logits[0, 0, 0, BLANK_ID] = 10.0
        return [logits]


class _FakeOrt:
    SessionOptions = _FakeSessionOptions
    GraphOptimizationLevel = _FakeGraphOptimizationLevel

    def __init__(self):
        self.sessions = {}
        self.encoder = None
        self.decoder = None
        self.joint = None

    def InferenceSession(self, path, sess_options=None, providers=None):  # noqa: N802 - mirrors ORT API
        name = Path(path).stem
        self.sessions[name] = {'path': path, 'providers': providers,
                               'threads': sess_options.intra_op_num_threads if sess_options else None}
        if name == 'encoder':
            self.encoder = _FakeEncoder()
            return self.encoder
        if name == 'decoder':
            self.decoder = _FakeDecoder(self)
            return self.decoder
        self.joint = _FakeJoint()
        return self.joint


def make_model_dir(root: Path) -> Path:
    """Minimal model dir: required files exist with plausible (sparse) sizes."""
    model_dir = root / 'nemotron_ptbr_int4'
    model_dir.mkdir(parents=True, exist_ok=True)
    for name in ('encoder.onnx', 'decoder.onnx', 'joint.onnx'):
        (model_dir / name).write_bytes(b'fake onnx')
    with open(model_dir / 'encoder.onnx.data', 'wb') as fh:
        fh.truncate(150_000_000)
    with open(model_dir / 'decoder.onnx.data', 'wb') as fh:
        fh.truncate(2_000_000)
    with open(model_dir / 'joint.onnx.data', 'wb') as fh:
        fh.truncate(2_000_000)
    vocab = '\n'.join(f'tok{i}' for i in range(13088))
    (model_dir / 'vocab.txt').write_text(vocab + '\n', encoding='utf-8')
    return model_dir


def make_backend(tmp: Path, **kwargs) -> NemotronPtbrBackend:
    return NemotronPtbrBackend(make_model_dir(tmp), threads=2, **kwargs)


def load_backend(tmp: Path, **kwargs):
    fake = _FakeOrt()
    backend = make_backend(tmp, **kwargs)
    with patch.dict(sys.modules, {'onnxruntime': fake}):
        backend.load()
    backend._fake_ort = fake  # noqa: SLF001 - test introspection
    return backend, fake


class TestFixedLanguage(unittest.TestCase):
    def test_accepts_pt_br_variants(self):
        self.assertEqual(validate_fixed_language(None), 'pt-BR')
        self.assertEqual(validate_fixed_language('pt-BR'), 'pt-BR')
        self.assertEqual(validate_fixed_language('pt_br'), 'pt-BR')
        self.assertEqual(validate_fixed_language('pt'), 'pt-BR')

    def test_rejects_everything_else(self):
        for bad in ('en', 'en-US', 'auto', '', 'es', 'pt-PT'):
            with self.assertRaises(ValueError, msg=bad):
                validate_fixed_language(bad)

    def test_detokenize(self):
        vocab = ['\u2581ola', '\u2581mundo', 'x']
        self.assertEqual(detokenize([0, 1], vocab), 'ola mundo')
        self.assertEqual(detokenize([0, 1], vocab + ['<pt-BR>']), 'ola mundo')
        self.assertEqual(detokenize([0, 1, 3], vocab + ['<pt-BR>']), 'ola mundo')
        self.assertEqual(detokenize([], vocab), '')


class TestChunkConfig(unittest.TestCase):
    def test_only_560_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, '560'):
                NemotronPtbrBackend(make_model_dir(Path(tmp)), chunk_ms=320)
            ok = NemotronPtbrBackend(make_model_dir(Path(tmp)), chunk_ms=560)
            self.assertEqual(ok.chunk_ms, 560)

    def test_env_override_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'ARANDU_NEMOTRON_PTBR_CHUNK_MS': '160'}):
            with self.assertRaises(ValueError):
                NemotronPtbrBackend(make_model_dir(Path(tmp)))


class TestMelFeatures(unittest.TestCase):
    def test_frame_count(self):
        ext = MelExtractor()
        self.assertEqual(ext.frame_count(0), 0)
        self.assertEqual(ext.frame_count(160), 2)
        self.assertEqual(ext.frame_count(16000), 101)
        self.assertEqual(ext.frame_count(8960), 57)  # 560 ms chunk

    def test_streaming_matches_offline(self):
        rng = np.random.default_rng(7)
        ext = MelExtractor()
        for n_samples, splits in ((100, (100,)), (257, (100, 157)), (16000, (3200, 3200, 3200, 3200, 3200)),
                                  (71040, (997, 1, 4096, 65946)), (159, (159,)), (16001, (16001,))):
            audio = rng.normal(0, 0.2, n_samples).astype(np.float32)
            offline = compute_mel_offline(audio, ext)
            stream = StreamingMel(ext)
            frames = []
            pos = 0
            for size in splits:
                frames.extend(stream.push(audio[pos:pos + size]))
                pos += size
            frames.extend(stream.flush())
            self.assertEqual(len(frames), len(offline), f'n={n_samples}')
            if len(offline):
                stacked = np.stack(frames)
                np.testing.assert_allclose(stacked, offline, atol=0, rtol=0)

    def test_empty_audio(self):
        ext = MelExtractor()
        self.assertEqual(compute_mel_offline(np.zeros(0, dtype=np.float32), ext).shape, (0, 128))
        stream = StreamingMel(ext)
        self.assertEqual(stream.push(np.zeros(0, dtype=np.float32)), [])
        self.assertEqual(stream.flush(), [])

    def test_deterministic(self):
        rng = np.random.default_rng(3)
        audio = rng.normal(0, 0.3, 8000).astype(np.float32)
        a = compute_mel_offline(audio)
        b = compute_mel_offline(audio)
        np.testing.assert_array_equal(a, b)


class TestBackendLoad(unittest.TestCase):
    def test_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = NemotronPtbrBackend(Path(tmp) / 'empty', threads=2)
            with self.assertRaises(FileNotFoundError):
                backend.load()

    def test_truncated_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            model_dir = make_model_dir(Path(tmp))
            with open(model_dir / 'encoder.onnx.data', 'wb') as fh:
                fh.truncate(1000)
            backend = NemotronPtbrBackend(model_dir, threads=2)
            with self.assertRaisesRegex(ValueError, 'truncado'):
                backend.load()

    def test_load_fake_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend, fake = load_backend(Path(tmp))
            self.assertTrue(backend._loaded)
            self.assertGreater(backend.load_ms, 0)
            self.assertGreater(backend.warmup_ms, 0)
            enc = backend._sessions['encoder']
            self.assertEqual(len(enc.calls), 1)  # warm-up step only
            self.assertEqual(enc.calls[0]['lang_id'].tolist(), [12])
            self.assertEqual(enc.calls[0]['audio_signal'].shape, (1, 65, 128))
            health = backend.health()
            self.assertEqual(health['language'], 'pt-BR')
            self.assertTrue(health['language_fixed'])
            self.assertEqual(health['chunk_ms'], 560)
            self.assertEqual(health['runtime'], 'onnxruntime-cpu')
            backend.close()
            self.assertFalse(backend._loaded)


class TestBackendInference(unittest.TestCase):
    def test_silence_returns_empty_without_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend, _ = load_backend(Path(tmp))
            enc = backend._sessions['encoder']
            calls_before = len(enc.calls)
            text, ms = backend.recognize(np.zeros(16000, dtype=np.float32))
            self.assertEqual((text, ms), ('', 0.0))
            self.assertEqual(len(enc.calls), calls_before)
            text, ms = backend.recognize(np.zeros(0, dtype=np.float32))
            self.assertEqual((text, ms), ('', 0.0))

    def test_streaming_matches_offline_fake(self):
        rng = np.random.default_rng(11)
        audio = rng.normal(0, 0.25, 32000).astype(np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            backend, _ = load_backend(Path(tmp))
            offline_text, _ = backend.recognize(audio)
            self.assertTrue(offline_text)
            session = backend.create_stream()
            partials = []
            for i in range(0, len(audio), 3200):
                resp = backend.feed_chunk(session, audio[i:i + 3200])
                partials.append(resp['partial_text'])
            fin = backend.finish_stream(session)
            self.assertEqual(fin['text'], offline_text)
            # Partials grow monotonically (never shrink, never contradict final).
            for prev, cur in zip(partials, partials[1:]):
                self.assertTrue(cur.startswith(prev))
            self.assertTrue(fin['text'].startswith(partials[-1]))
            self.assertEqual(fin['chunks_processed'], 4)  # 32000 samples -> 4 blocks (3 full + final partial)

    def test_partial_final_order_and_double_finish(self):
        audio = np.random.default_rng(5).normal(0, 0.25, 16000).astype(np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            backend, _ = load_backend(Path(tmp))
            session = backend.create_stream()
            backend.feed_chunk(session, audio[:8000])
            mid = backend.feed_chunk(session, audio[8000:])
            fin1 = backend.finish_stream(session)
            fin2 = backend.finish_stream(session)
            self.assertEqual(fin1['text'], fin2['text'])
            self.assertTrue(fin1['text'].startswith(mid['partial_text']))
            with self.assertRaises(RuntimeError):
                backend.feed_chunk(session, audio[:100])

    def test_state_reset_between_utterances(self):
        audio = np.random.default_rng(9).normal(0, 0.25, 16000).astype(np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            backend, _ = load_backend(Path(tmp))
            first, _ = backend.recognize(audio)
            second, _ = backend.recognize(audio)
            self.assertEqual(first, second)
            s1 = backend.create_stream()
            backend.feed_chunk(s1, audio)
            f1 = backend.finish_stream(s1)
            s2 = backend.create_stream()
            self.assertEqual(s2.emitted, [])
            backend.feed_chunk(s2, audio)
            f2 = backend.finish_stream(s2)
            self.assertEqual(f1['text'], f2['text'])

    def test_concurrent_requests_serialized(self):
        audio = np.random.default_rng(2).normal(0, 0.25, 16000).astype(np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            backend, _ = load_backend(Path(tmp))
            results: list[str] = []
            errors: list[BaseException] = []

            def work():
                try:
                    results.append(backend.recognize(audio)[0])
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=work) for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 3)
            self.assertEqual(len(set(results)), 1)

    def test_invalid_language_rejected(self):
        audio = np.random.default_rng(1).normal(0, 0.25, 8000).astype(np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            backend, _ = load_backend(Path(tmp))
            with self.assertRaises(ValueError):
                backend.recognize(audio, language='en')
            with self.assertRaises(ValueError):
                backend.create_stream(language='auto')


class TestCatalogAndFactory(unittest.TestCase):
    def test_catalog_entry(self):
        from model_catalog import CATALOG, validate

        validate('nemotron_ptbr_int4')
        entry = CATALOG['nemotron_ptbr_int4']
        self.assertEqual(entry['repo'], 'ottema/nemotron-3.5-asr-ptbr-onnx-int4')
        self.assertEqual(entry['runtime'], 'onnxruntime-nemotron')
        self.assertTrue(entry['language_fixed'])
        self.assertEqual(entry['chunk_ms'], 560)
        self.assertEqual(entry['license'], 'OpenMDW-1.1')
        import re

        self.assertRegex(entry['revision'], r'^[0-9a-f]{40}$')
        for name in ('encoder.onnx', 'encoder.onnx.data', 'decoder.onnx',
                     'decoder.onnx.data', 'joint.onnx', 'joint.onnx.data'):
            self.assertRegex(entry['sha256'][name], r'^[0-9a-f]{64}$')
            self.assertGreater(entry['file_sizes'][name], 0)
        self.assertEqual(entry['download_bytes'], 780490136)

    def test_runtime_probe_names_new_runtime(self):
        from model_catalog import probe_runtime_status

        info = probe_runtime_status('nemotron_ptbr_int4')
        self.assertEqual(info['runtime'], 'onnxruntime-nemotron')
        self.assertIn('available', info)

    def test_factory(self):
        from backends import create_backend

        with tempfile.TemporaryDirectory() as tmp:
            backend = create_backend('nemotron_ptbr_int4', make_model_dir(Path(tmp)), 2)
            self.assertIsInstance(backend, NemotronPtbrBackend)
            self.assertEqual(backend.chunk_ms, 560)
            with self.assertRaises(ValueError):
                create_backend('nemotron_ptbr_int4', make_model_dir(Path(tmp)), 2, chunk_ms=320)

    def test_engine_passes_chunk_ms(self):
        from server import Engine

        with tempfile.TemporaryDirectory() as tmp:
            engine = Engine(make_model_dir(Path(tmp)), 2, 'nemotron_ptbr_int4',
                            resident_policy='LAZY', chunk_ms=560)
            self.assertEqual(engine.chunk_ms, 560)


I5_6500T_FLAGS = (
    'fpu vme de pse tsc msr pae mce cx8 apic sep mtrr pge mca cmov pat pse36 '
    'clflush dts acpi mmx fxsr sse sse2 ss ht tm pbe syscall nx pdpe1gb rdtscp lm '
    'constant_tsc art arch_perfmon pebs bts rep_good nopl xtopology nonstop_tsc '
    'cpuid aperfmperf tsc_known_freq pni pclmulqdq dtes64 monitor ds_cpl vmx est '
    'tm2 ssse3 sdbg fma cx16 xtpr pdcm pcid sse4_1 sse4_2 x2apic movbe popcnt '
    'tsc_deadline_timer aes xsave avx f16c rdrand lahf_lm abm 3dnowprefetch '
    'cpuid_fault epb invpcid_single pti ssbd ibrs ibpb stibp tpr_shadow vnmi '
    'flexpriority ept vpid ept_ad fsgsbase tsc_adjust bmi1 avx2 smep bmi2 erms '
    'invpcid mpx rdseed adx smap clflushopt intel_pt xsaveopt xsavec xgetbv1 '
    'xsaves dtherm ida arat pln pts hwp hwp_notify hwp_act_window hwp_epp '
    'md_clear flush_l1d'
)

EPYC_FLAGS = (
    'fpu vme de pse tsc msr pae mce cx8 apic sep mtrr pge mca cmov pat pse36 '
    'clflush mmx fxsr sse sse2 ht syscall nx mmxext fxsr_opt pdpe1gb rdtscp lm '
    'constant_tsc rep_good nopl xtopology nonstop_tsc cpuid extd_apicid '
    'tsc_known_freq pni pclmulqdq ssse3 fma cx16 pcid sse4_1 sse4_2 x2apic movbe '
    'popcnt tsc_deadline_timer aes xsave avx f16c rdrand hypervisor lahf_lm '
    'cmp_legacy cr8_legacy abm sse4a misalignsse 3dnowprefetch osvw topoext '
    'perfctr_core cpuid_fault ssbd perfmon_v2 ibrs ibpb stibp ibrs_enhanced '
    'vmmcall fsgsbase tsc_adjust bmi1 avx2 smep bmi2 erms invpcid avx512f '
    'avx512dq adx smap avx512ifma clflushopt clwb avx512cd sha_ni avx512bw '
    'avx512vl xsaveopt xsavec xgetbv1 xsaves user_shstk avx_vnni avx512_bf16 '
    'clzero xsaveerptr wbnoinvd arat npt lbrv nrip_save tsc_scale vmcb_clean '
    'flushbyasid pausefilter pfthreshold v_vmsave_vmload vgif vnmi avx512vbmi '
    'umip pku ospke avx512_vbmi2 gfni vaes vpclmulqdq avx512_vnni avx512_bitalg '
    'avx512_vpopcntdq la57 rdpid movdiri movdir64b fsrm avx512_vp2intersect '
    'flush_l1d arch_capabilities'
)


def _cpuinfo(flags: str, model: str = 'Test CPU') -> str:
    return f'processor\t: 0\nmodel name\t: {model}\nflags\t\t: {flags}\n'


class TestCpuFeatures(unittest.TestCase):
    def test_detect_epyc_avx512_vnni(self):
        feats = detect_cpu_features(_cpuinfo(EPYC_FLAGS, 'AMD EPYC 9D25'))
        self.assertTrue(feats['avx2'])
        self.assertTrue(feats['avx_vnni'])
        self.assertTrue(has_avx512(feats))
        self.assertTrue(feats['avx512_vnni'])
        tier = mlas_dispatch_tier(feats)
        self.assertEqual(tier, {'sgemm': 'avx512f', 'qnbit': 'avx512vnni'})

    def test_detect_i5_6500t_avx2_only(self):
        feats = detect_cpu_features(_cpuinfo(I5_6500T_FLAGS, 'Intel Core i5-6500T'))
        self.assertTrue(feats['avx2'])
        self.assertTrue(feats['fma'])
        self.assertFalse(feats['avx_vnni'])
        self.assertFalse(feats['avx512f'])
        self.assertFalse(feats['avx512_vnni'])
        self.assertFalse(has_avx512(feats))
        tier = mlas_dispatch_tier(feats)
        self.assertEqual(tier, {'sgemm': 'fma3', 'qnbit': 'avx2'})

    def test_detect_avx512_without_vnni(self):
        feats = detect_cpu_features(_cpuinfo(
            'avx avx2 fma avx512f avx512bw avx512dq avx512vl'))
        self.assertTrue(has_avx512(feats))
        self.assertEqual(mlas_dispatch_tier(feats), {'sgemm': 'avx512f', 'qnbit': 'avx512'})

    def test_detect_avx2_vnni_only(self):
        feats = detect_cpu_features(_cpuinfo('avx avx2 fma avx_vnni'))
        self.assertFalse(has_avx512(feats))
        self.assertEqual(mlas_dispatch_tier(feats), {'sgemm': 'fma3', 'qnbit': 'avx2vnni'})

    def test_detect_unavailable_never_raises(self):
        feats = detect_cpu_features('')
        self.assertEqual(feats, {flag: False for flag in feats})
        self.assertEqual(mlas_dispatch_tier(feats), {'sgemm': 'sse', 'qnbit': 'sse2'})
        self.assertIn('AVX-512', describe_cpu_features(feats))

    def test_validate_only_auto(self):
        self.assertEqual(validate_cpu_features(None), 'auto')
        self.assertEqual(validate_cpu_features('auto'), 'auto')
        self.assertEqual(validate_cpu_features('AUTO'), 'auto')
        for bad in ('avx512', 'avx512f', 'avx2', 'vnni', 'force', ''):
            with self.assertRaisesRegex(ValueError, 'somente .auto.', msg=bad):
                validate_cpu_features(bad)

    def test_backend_rejects_forced_cpu_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'somente .auto.'):
                NemotronPtbrBackend(make_model_dir(Path(tmp)), cpu_features='avx512')
            ok = NemotronPtbrBackend(make_model_dir(Path(tmp)), cpu_features='auto')
            self.assertEqual(ok.cpu_features_mode, 'auto')
            # Health is self-consistent: dispatch is derived from detection.
            self.assertEqual(ok.mlas_dispatch, mlas_dispatch_tier(ok.cpu_features))

    def test_backend_env_override_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                os.environ, {'ARANDU_NEMOTRON_PTBR_CPU_FEATURES': 'avx512'}):
            with self.assertRaises(ValueError):
                NemotronPtbrBackend(make_model_dir(Path(tmp)))

    def test_health_reports_cpu_and_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend, _fake = load_backend(Path(tmp))
            health = backend.health()
            self.assertEqual(health['cpu_features_mode'], 'auto')
            self.assertIsInstance(health['cpu_features'], dict)
            self.assertEqual(health['mlas_dispatch'],
                             mlas_dispatch_tier(health['cpu_features']))
            self.assertEqual(health['avx512'], has_avx512(health['cpu_features']))
            self.assertIn('onnxruntime_version', health)
            backend.close()

    def test_factory_and_engine_pass_cpu_features(self):
        from backends import create_backend
        from server import Engine

        with tempfile.TemporaryDirectory() as tmp:
            backend = create_backend('nemotron_ptbr_int4', make_model_dir(Path(tmp)), 2,
                                     cpu_features='auto')
            self.assertEqual(backend.cpu_features_mode, 'auto')
            with self.assertRaises(ValueError):
                create_backend('nemotron_ptbr_int4', make_model_dir(Path(tmp)), 2,
                               cpu_features='avx512')
            engine = Engine(make_model_dir(Path(tmp)), 2, 'nemotron_ptbr_int4',
                            resident_policy='LAZY', chunk_ms=560)
            self.assertEqual(engine.cpu_features, 'auto')
            self.assertEqual(engine.metadata()['cpu_features'], 'auto')


if __name__ == '__main__':
    unittest.main()
