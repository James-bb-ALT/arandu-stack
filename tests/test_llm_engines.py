"""Unit tests for multi-backend LLM engines (mocks only; no real benchmarks)."""
import asyncio
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "arandu_stack/rootfs/modules/arandu_llm/rootfs/src/src"))

from arandu_llm.engine import (  # noqa: E402
    EngineConfig, EngineError, EngineRegistry, OpenAIProcessEngine,
    OpenVinoEngine, ResourceManager, build_command, validate_model_engine,
)
from arandu_llm.models import MODELS  # noqa: E402


class ConfigTests(unittest.TestCase):
    def test_hardware_preset_changes_effective_engine_arguments(self):
        from arandu_llm.engine import apply_hardware_preset
        from arandu_llm.hardware import CpuInfo, GpuInfo, HardwareInfo

        hardware = HardwareInfo(cpu=CpuInfo(physical_cores=4, logical_cores=8))
        config = apply_hardware_preset(EngineConfig(preset='cpu_legacy_avx2'), hardware)
        self.assertEqual((config.threads, config.threads_batch, config.batch_size,
                          config.micro_batch_size, config.device), (4, 8, 512, 128, 'cpu'))
        command = build_command(config, 'llama-server', 'model.gguf', 1234)
        self.assertEqual(command[command.index('-t') + 1], '4')
        self.assertEqual(command[command.index('-tb') + 1], '8')
        modern = apply_hardware_preset(EngineConfig(preset='cpu_modern'), hardware)
        modern_command = build_command(modern, 'llama-server', 'model.gguf', 1234)
        self.assertEqual(modern_command[modern_command.index('--flash-attn') + 1], 'on')
        self.assertEqual(modern.kv_cache_type, 'q8_0')
        with self.assertRaises(EngineError):
            apply_hardware_preset(EngineConfig(preset='low_vram_gpu'), hardware)
        gpu = GpuInfo(index=0, name='P100', vendor='nvidia', cuda_capability=(6,0))
        gpu_hardware = HardwareInfo(cpu=hardware.cpu, gpus=(gpu,))
        pascal = apply_hardware_preset(EngineConfig(preset='nvidia_pascal'), gpu_hardware)
        self.assertEqual((pascal.device, pascal.gpu_layers, pascal.kv_cache_type), ('gpu', 999, 'f16'))
        with self.assertRaises(EngineError) as raised:
            apply_hardware_preset(EngineConfig(preset='low_vram_gpu'), gpu_hardware)
        self.assertEqual(raised.exception.code, 'preset_gpu_layers_required')

    def test_generic_llama_server_is_not_mistaken_for_a_fork(self):
        import tempfile
        from unittest.mock import patch
        from arandu_llm.engine import resolve_executable

        with tempfile.TemporaryDirectory() as tmp:
            generic = Path(tmp) / 'llama-server'
            generic.touch()
            with patch('arandu_llm.engine.shutil.which', side_effect=lambda name: str(generic) if name == 'llama-server' else None), \
                 patch.dict('os.environ', {'ARANDU_IK_LLAMA_SERVER':'', 'ARANDU_PRISM_SERVER':''}):
                self.assertEqual(resolve_executable(EngineConfig(), str(generic)), str(generic))
                for engine_id in ('ik_llama.cpp', 'bitnet', 'prism'):
                    self.assertIsNone(resolve_executable(EngineConfig(engine_id=engine_id), str(generic)))

    def test_default_is_llama_cpp_cpu(self):
        cfg = EngineConfig()
        self.assertEqual((cfg.engine_id, cfg.device, cfg.gpu_layers), ("llama.cpp", "cpu", 0))

    def test_unknown_and_strata_refused_explicitly(self):
        with self.assertRaises(EngineError):
            EngineConfig(engine_id="auto").validate()
        with self.assertRaises(EngineError) as ctx:
            EngineConfig(engine_id="strata").validate()
        self.assertEqual(ctx.exception.code, "engine_unavailable")

    def test_repacking_only_ik_cpu(self):
        build = build_command(
            EngineConfig(engine_id="ik_llama.cpp", tensor_repacking=True),
            "ik-server", "m.gguf", 1234)
        self.assertIn("-rtr", build)
        with self.assertRaises(EngineError):
            EngineConfig(engine_id="llama.cpp", tensor_repacking=True).validate()
        with self.assertRaises(EngineError):
            EngineConfig(engine_id="ik_llama.cpp", device="hybrid",
                         gpu_layers=10, tensor_repacking=True).validate()

    def test_batch_and_gpu_validation(self):
        with self.assertRaises(EngineError):
            EngineConfig(batch_size=128, micro_batch_size=512).validate()
        with self.assertRaises(EngineError):
            EngineConfig(gpu_layers=1).validate()

    def test_registry_lists_all_seven(self):
        rows = EngineRegistry.list_engines()
        self.assertEqual([r["engine_id"] for r in rows],
                         ["llama.cpp", "ik_llama.cpp", "bitnet", "pithos",
                          "prism", "strata", "openvino"])
        self.assertFalse(next(r for r in rows if r["engine_id"] == "strata")["selectable"])


class CompatibilityTests(unittest.TestCase):
    def test_existing_models(self):
        validate_model_engine("tucano", "llama.cpp", MODELS["tucano"])
        validate_model_engine("lfm3-1.7b", "pithos", MODELS["lfm3-1.7b"])
        with self.assertRaises(EngineError):
            validate_model_engine("tucano", "pithos", MODELS["tucano"])
        with self.assertRaises(EngineError):
            validate_model_engine("tucano", "openvino", MODELS["tucano"])

    def test_bitnet_only_iq2_bn_r4(self):
        validate_model_engine("bitnet-2b", "bitnet",
                              {"format": "gguf", "architecture": "bitnet",
                               "quantization": "iq2_bn_r4"})
        with self.assertRaises(EngineError):
            validate_model_engine("bitnet-2b", "bitnet",
                                  {"format": "gguf", "architecture": "bitnet",
                                   "quantization": "i2_s"})

    def test_prism_bonsai_and_openvino_ir(self):
        validate_model_engine("bonsai-1.7b", "prism",
                              {"format": "gguf", "architecture": "bonsai",
                               "quantization": "Q1_0"})
        validate_model_engine("qwen-ir", "openvino", {"format": "openvino-ir"})
        with self.assertRaises(EngineError):
            validate_model_engine("qwen-ir", "llama.cpp", {"format": "openvino-ir"})

    def test_pinned_bonsai_metadata_matches_panel_and_registry(self):
        from arandu_stack.app import llm_catalog, model_registry
        info = MODELS['bonsai-1.7b']
        registry = model_registry.get_model('bonsai-1.7b')
        panel = llm_catalog.MODELS['bonsai-1.7b']
        self.assertEqual(info['revision'], registry['revision_immutable'])
        self.assertEqual(info['sha256'], registry['files'][0]['sha256'])
        self.assertEqual(info['size'], registry['files'][0]['size'])
        self.assertEqual(info['sha256'], panel['sha256'])
        self.assertEqual(info['compatible_engines'], ['prism'])
        validate_model_engine('bonsai-1.7b', 'prism', info)
        with self.assertRaises(EngineError):
            validate_model_engine('bonsai-1.7b', 'llama.cpp', info)


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_resource_manager_serializes_switch_and_restores_previous_on_failure(self):
        from unittest.mock import patch

        resident = set()
        class FakeEngine:
            def __init__(self, cfg):
                self.config = cfg
            async def load_model(self, model, info):
                self.assert_no_other_resident()
                if model == 'bad':
                    raise EngineError('load_failed', 'test')
                resident.add(id(self))
                return {'loaded': True, 'model': model}
            def assert_no_other_resident(self):
                if resident:
                    raise AssertionError('more than one engine resident')
            async def unload_model(self):
                resident.discard(id(self))

        manager = ResourceManager('.')
        cfg = EngineConfig()
        with patch.object(EngineRegistry, 'create', side_effect=lambda root, config: FakeEngine(config)):
            await manager.switch(cfg, 'first', {'file': 'a'})
            await manager.switch(cfg, 'second', {'file': 'b'})
            with self.assertRaises(EngineError):
                await manager.switch(cfg, 'bad', {'file': 'c'})
            self.assertEqual(manager.last_good[1], 'second')
            self.assertEqual(len(resident), 1)
            self.assertIn(id(manager.current), resident)

    async def test_explicit_fallback_is_reported_reused_and_not_persisted_as_primary(self):
        from unittest.mock import patch
        from arandu_llm.adapter import Llama
        from arandu_llm import structured

        adapter = Llama(Path('.'), None, settings={'llm_engine': 'llama.cpp',
                                                    'llm_fallback_engine': 'ik_llama.cpp'})
        adapter.is_loaded = lambda: adapter.active_model is not None
        attempts = []

        async def load_once(instance, key, *, rollback=True):
            engine = instance.engine_config().engine_id
            attempts.append(engine)
            if engine == 'llama.cpp':
                raise EngineError('engine_not_installed', 'test')
            instance.active_model = key
            instance.active_engine = engine
            return 12.0

        with patch.object(structured, '_ensure_once', side_effect=load_once):
            self.assertEqual(await structured.ensure(adapter, 'tucano'), 12.0)
            self.assertEqual(adapter.settings['llm_engine'], 'llama.cpp')
            self.assertEqual(adapter.active_engine, 'ik_llama.cpp')
            self.assertEqual(adapter.fallback_from, 'llama.cpp')
            self.assertEqual(await structured.ensure(adapter, 'tucano'), 0.0)
            self.assertEqual(attempts, ['llama.cpp', 'ik_llama.cpp'])

        adapter.settings['llm_fallback_engine'] = 'off'
        with patch.object(structured, '_ensure_once', side_effect=load_once):
            with self.assertRaises(EngineError):
                await structured.ensure(adapter, 'tucano')
            self.assertIsNone(adapter.fallback_from)

    async def test_fallback_does_not_swallow_cancellation_or_change_primary_on_failure(self):
        from unittest.mock import patch
        from arandu_llm.adapter import Llama
        from arandu_llm import structured

        adapter = Llama(Path('.'), None, settings={'llm_engine': 'llama.cpp',
                                                    'llm_fallback_engine': 'ik_llama.cpp'})
        with patch.object(structured, '_ensure_once', side_effect=asyncio.CancelledError()) as load:
            with self.assertRaises(asyncio.CancelledError):
                await structured.ensure(adapter, 'tucano')
            self.assertEqual(load.await_count, 1)

        with patch.object(structured, '_ensure_once', side_effect=EngineError('failed', 'test')):
            with self.assertRaises(EngineError) as raised:
                await structured.ensure(adapter, 'tucano')
            self.assertEqual(raised.exception.code, 'fallback_failed')
            self.assertEqual(adapter.settings['llm_engine'], 'llama.cpp')
            self.assertIsNone(adapter.fallback_from)

    async def test_service_reports_fallback_on_load_and_status(self):
        import tempfile
        from unittest.mock import patch
        from aiohttp.test_utils import TestClient, TestServer
        from arandu_llm.adapter import Llama
        from arandu_llm import service, structured

        with tempfile.TemporaryDirectory() as tmp:
            adapter = Llama(Path(tmp), None, settings={'llm_engine': 'llama.cpp',
                                                        'llm_fallback_engine': 'ik_llama.cpp'})
            adapter.is_loaded = lambda: adapter.active_model is not None

            async def load_once(instance, key, *, rollback=True):
                if instance.engine_config().engine_id == 'llama.cpp':
                    raise EngineError('engine_not_installed', 'test')
                instance.active_model = key
                instance.active_engine = 'ik_llama.cpp'
                instance.last_integrity_ms = 0
                return 1.0

            with patch.object(service, 'Llama', return_value=adapter), \
                 patch.object(structured, '_ensure_once', side_effect=load_once), \
                 patch.object(service, '_available_memory_mb', return_value=4096):
                client = TestClient(TestServer(service.create_app(Path(tmp), None)))
                await client.start_server()
                headers = {'Host': f'127.0.0.1:{service.PORT}', 'X-Arandu-Lab': '1'}
                try:
                    response = await client.post('/infer', headers=headers,
                                                 json={'action': 'load', 'llm_model': 'tucano'})
                    body = await response.json()
                    self.assertEqual(response.status, 200, body)
                    self.assertEqual(body['engine'], 'ik_llama.cpp')
                    self.assertTrue(body['fallback_used'])
                    status = await (await client.get('/status', headers=headers)).json()
                    self.assertEqual(status['configured_engine'], 'llama.cpp')
                    self.assertEqual(status['active_engine'], 'ik_llama.cpp')
                    self.assertTrue(status['fallback_used'])
                finally:
                    await client.close()

    async def test_resource_guard_measures_a_real_process(self):
        from arandu_llm.resource_limits import ResourceGuard
        process = await asyncio.create_subprocess_exec(
            sys.executable, '-c', 'import time; x=bytearray(8*1024*1024); time.sleep(10)')
        try:
            await asyncio.sleep(0.2)
            guard = ResourceGuard(process, EngineConfig(ram_limit_mb=1))
            with self.assertRaises(EngineError) as raised:
                await guard.start()
            self.assertEqual(raised.exception.code, 'ram_limit')
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def test_resource_guard_enforces_sampled_limits_and_monitor_failures(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from arandu_llm.resource_limits import ResourceGuard

        class FakeProcess:
            pid = 4321
            returncode = None
            def kill(self):
                self.returncode = -9
            async def wait(self):
                return self.returncode

        process = FakeProcess()
        cfg = EngineConfig(ram_limit_mb=100, device='gpu', vram_limit_mb=50)
        with patch('arandu_llm.resource_limits.process_tree_rss', return_value=(80, {4321})), \
             patch('arandu_llm.resource_limits.nvidia_process_vram', new=AsyncMock(return_value=70)):
            guard = ResourceGuard(process, cfg)
            with self.assertRaises(EngineError) as raised:
                await guard.start()
            self.assertEqual(raised.exception.code, 'vram_limit')

        process = FakeProcess()
        cfg = EngineConfig(ram_limit_mb=100)
        with patch('arandu_llm.resource_limits.process_tree_rss', side_effect=[(80, {4321}), (101, {4321})]):
            guard = ResourceGuard(process, cfg, interval=0.01)
            await guard.start()
            await asyncio.wait_for(guard.task, 1)
            self.assertEqual(guard.error.code, 'ram_limit')
            self.assertEqual(process.returncode, -9)
            await guard.close()

        process = FakeProcess()
        with patch('arandu_llm.resource_limits.process_tree_rss', side_effect=PermissionError()):
            guard = ResourceGuard(process, cfg)
            with self.assertRaises(EngineError) as raised:
                await guard.start()
            self.assertEqual(raised.exception.code, 'ram_monitor_unavailable')

    async def test_service_unloads_idle_model_after_keep_alive(self):
        import tempfile
        from unittest.mock import patch
        from aiohttp.test_utils import TestClient, TestServer
        from arandu_llm import service
        from arandu_llm.adapter import Llama

        with tempfile.TemporaryDirectory() as tmp:
            adapter = Llama(Path(tmp), None, settings={'llm_keep_alive_seconds': 1})
            adapter.active_model = 'tucano'
            adapter.is_loaded = lambda: adapter.active_model is not None
            with patch.object(service, 'Llama', return_value=adapter):
                client = TestClient(TestServer(service.create_app(Path(tmp), None)))
                await client.start_server()
                try:
                    await asyncio.sleep(1.2)
                    self.assertIsNone(adapter.active_model)
                    response = await client.get('/status',
                        headers={'Host': f'127.0.0.1:{service.PORT}', 'X-Arandu-Lab': '1'})
                    self.assertEqual((await response.json())['load_state'], 'unloaded')
                finally:
                    await client.close()

    async def test_autotune_measures_distinct_threads_and_restores_settings(self):
        import tempfile
        from unittest.mock import patch
        from aiohttp.test_utils import TestClient, TestServer
        from arandu_llm import service, structured
        from arandu_llm.adapter import Llama
        from arandu_llm.engine import GenerationResult, CAPABILITIES

        measured = []
        loads = []
        tool_requests = []

        class FakeProcess:
            pid = 4321
            returncode = None
            def kill(self):
                self.returncode = -9
            async def wait(self):
                return self.returncode

        class FakeEngine:
            def __init__(self, cfg):
                self.config = cfg
                self.capabilities = CAPABILITIES[cfg.engine_id]
                self.endpoint = None
                self.active_model = None

            async def generate(self, messages, **kwargs):
                measured.append(self.config.threads)
                if 'tools' in kwargs:
                    tool_requests.append(kwargs['tools'])
                return GenerationResult(text='{}', finish_reason='stop',
                                        prompt_tokens=10, generated_tokens=5,
                                        first_token_ms=20,
                                        total_ms=1000 / self.config.threads,
                                        tool_calls=[{'function': {'name':'turn_on',
                                                                 'arguments':'{"room":"sala"}'}}] if 'tools' in kwargs else [])

        async def fake_ensure(adapter, selected, **kwargs):
            loads.append(adapter.threads)
            adapter.active_model = selected
            adapter.active_engine = 'llama.cpp'
            adapter.port = 12345
            adapter.process = FakeProcess()
            return 0.0

        with tempfile.TemporaryDirectory() as tmp:
            adapter = Llama(Path(tmp), None, 2, settings={'llm_model': 'tucano'})
            with patch.object(service, 'Llama', return_value=adapter), \
                 patch.object(structured, 'ensure', side_effect=fake_ensure), \
                 patch.object(service.EngineRegistry, 'create', side_effect=lambda root, cfg, **kw: FakeEngine(cfg)), \
                 patch('arandu_llm.resource_limits.process_tree_rss', return_value=(128, {4321})), \
                 patch('arandu_llm.resource_limits.process_tree_cpu_seconds', return_value=1), \
                 patch('os.cpu_count', return_value=4):
                client = TestClient(TestServer(service.create_app(Path(tmp), None, 2)))
                await client.start_server()
                try:
                    response = await client.post('/infer',
                        headers={'Host': f'127.0.0.1:{service.PORT}', 'X-Arandu-Lab': '1'},
                        json={'action': 'autotune', 'llm_model': 'tucano',
                              'prompt_sizes': [32], 'repetitions': 1})
                    body = await response.json()
                    self.assertEqual(response.status, 200, body)
                    candidates = body['autotune']['candidates']
                    self.assertEqual({row['candidate']['threads'] for row in candidates}, {1, 2, 4})
                    self.assertEqual(set(measured), {1, 2, 4})
                    self.assertEqual(adapter.threads, 2)
                    self.assertEqual(loads[-1], 2)
                    self.assertFalse(body['autotune']['applied'])
                    self.assertEqual(body['records'][0]['ram_peak_mb'], 128)
                    response = await client.post('/infer',
                        headers={'Host': f'127.0.0.1:{service.PORT}', 'X-Arandu-Lab': '1'},
                        json={'action':'benchmark', 'llm_model':'tucano', 'repetitions':1})
                    body = await response.json()
                    self.assertEqual(response.status, 200, body)
                    self.assertEqual(tool_requests[0][0]['function']['name'], 'turn_on')
                    tool_record = next(row for row in body['records'] if row['scenario_id']=='quality-tool')
                    self.assertEqual(tool_record['quality']['tool_call'], 1.0)
                finally:
                    await client.close()

    async def test_openvino_status_reports_in_process_model_without_pid(self):
        import tempfile
        from unittest.mock import patch
        from aiohttp.test_utils import TestClient, TestServer
        from arandu_llm import service
        from arandu_llm.adapter import Llama

        with tempfile.TemporaryDirectory() as tmp:
            adapter = Llama(Path(tmp), None, settings={'llm_engine': 'openvino'})
            adapter.active_engine = 'openvino'
            adapter.active_model = 'tucano'
            adapter.openvino_engine = type('PipelineHolder', (), {'pipeline': object()})()
            with patch.object(service, 'Llama', return_value=adapter), \
                 patch('importlib.util.find_spec', return_value=None):
                client = TestClient(TestServer(service.create_app(Path(tmp), None)))
                await client.start_server()
                try:
                    response = await client.get('/status',
                        headers={'Host': f'127.0.0.1:{service.PORT}', 'X-Arandu-Lab': '1'})
                    body = await response.json()
                    self.assertEqual(response.status, 200, body)
                    self.assertTrue(body['model_loaded'])
                    self.assertEqual(body['active_engine'], 'openvino')
                    self.assertIsNone(body['process_rss_mb'])
                finally:
                    adapter.openvino_engine = None
                    await client.close()

    async def test_openvino_abort_waits_for_worker_and_discards_partial_text(self):
        import threading
        from arandu_llm.adapter import Llama, LlmOutputError
        from arandu_llm.structured import completion

        started = threading.Event()
        stopped = threading.Event()

        class Pipeline:
            def generate(self, prompt, *, streamer, **kwargs):
                started.set()
                while not streamer('partial'):
                    stopped.wait(0.01)
                stopped.set()

        engine = OpenVinoEngine('.', history_factory=lambda messages, context: messages)
        engine.pipeline = Pipeline()
        adapter = Llama(Path('.'), None)
        adapter.active_engine = 'openvino'
        adapter.openvino_engine = engine
        generation = asyncio.create_task(completion(adapter, {'messages': []}))
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        self.assertTrue((await asyncio.wait_for(adapter.abort_generation(), 2))['aborted'])
        self.assertTrue(stopped.is_set())
        with self.assertRaises(LlmOutputError) as raised:
            await generation
        self.assertEqual(raised.exception.code, 'llm_generation_aborted')

    async def test_service_generation_abort_closes_pending_stream(self):
        from aiohttp import web
        from arandu_llm.adapter import Llama, LlmOutputError
        from arandu_llm.structured import completion

        started = asyncio.Event()
        release = asyncio.Event()

        async def completions(request):
            response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
            await response.prepare(request)
            started.set()
            await release.wait()
            return response

        app = web.Application()
        app.router.add_post('/v1/chat/completions', completions)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        adapter = Llama(Path('.'), None)
        adapter.port = site._server.sockets[0].getsockname()[1]
        adapter.active_engine = 'llama.cpp'
        try:
            self.assertFalse((await adapter.abort_generation())['aborted'])
            generation = asyncio.create_task(completion(adapter, {'messages': []}))
            await asyncio.wait_for(started.wait(), 2)
            self.assertTrue((await asyncio.wait_for(adapter.abort_generation(), 2))['aborted'])
            with self.assertRaises(LlmOutputError) as raised:
                await generation
            self.assertEqual(raised.exception.code, 'llm_generation_aborted')
            self.assertFalse((await adapter.abort_generation())['aborted'])
        finally:
            release.set()
            await runner.cleanup()

    async def test_pithos_requires_explicit_command(self):
        engine = OpenAIProcessEngine("/tmp", EngineConfig(engine_id="pithos"))
        with self.assertRaises(EngineError) as ctx:
            build_command(engine.config, "pithos", "m.gguf", 8080)
        self.assertEqual(ctx.exception.code, "pithos_command_unconfigured")

    async def test_openvino_mock_pipeline(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "model-ir"
            model.mkdir()
            (model / "openvino_model.xml").write_text("<net/>")
            (model / "openvino_model.bin").write_bytes(b"x")

            observed = []
            class Pipeline:
                def generate(self, prompt, **kwargs):
                    observed.append((prompt, kwargs))
                    streamer = kwargs.get("streamer")
                    if streamer:
                        streamer("Olá")
                        streamer(" mundo")
                    return "Olá mundo"

            engine = OpenVinoEngine(tmp, pipeline_factory=lambda path, device: Pipeline(),
                                    history_factory=lambda messages, context: (messages, context))
            loaded = await engine.load_model("model-ir", {"format": "openvino-ir",
                                                          "path": str(model)})
            self.assertTrue(loaded["loaded"])
            result = await engine.generate([{"role": "user", "content": "oi"}])
            self.assertEqual(result.text, "Olá mundo")
            self.assertEqual(observed[0][0][0], [{'role': 'user', 'content': 'oi'}])
            self.assertFalse(observed[0][1]['do_sample'])
            pieces = [p async for p in engine.stream_generate(
                [{"role": "user", "content": "oi"}])]
            self.assertEqual("".join(pieces), "Olá mundo")
            await engine.unload_model()

    async def test_openvino_cpu_threads_are_applied(self):
        import tempfile
        import types
        from unittest.mock import patch
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / 'ir'
            model.mkdir()
            (model / 'model.xml').write_text('<net/>')
            fake = types.SimpleNamespace(LLMPipeline=lambda *args, **kwargs: calls.append((args, kwargs)))
            with patch.dict('sys.modules', {'openvino_genai': fake}):
                engine = OpenVinoEngine(tmp, EngineConfig(engine_id='openvino', threads=4))
                await engine.load_model('ir', {'format': 'openvino-ir', 'path': str(model)})
            self.assertEqual(calls[0][1]['INFERENCE_NUM_THREADS'], 4)

    async def test_openai_endpoint_generate_stream_tool(self):
        from aiohttp import web
        async def completions(request):
            body = await request.json()
            if body.get('stream'):
                response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
                await response.prepare(request)
                await response.write(b'data: {"choices":[{"delta":{"content":"Ol\\u00e1"}}]}\n\n')
                await response.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\n')
                await response.write(b'data: [DONE]\n\n')
                return response
            return web.json_response({'choices': [{'finish_reason': 'tool_calls',
                'message': {'content': '', 'tool_calls': [{'id': '1'}]}}],
                'usage': {'prompt_tokens': 3, 'completion_tokens': 2}})
        app = web.Application()
        app.router.add_post('/v1/chat/completions', completions)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            cfg = EngineConfig(engine_id='ik_llama.cpp',
                               endpoint=f'http://127.0.0.1:{port}')
            engine = OpenAIProcessEngine('/tmp', cfg)
            await engine.load_model('tucano', MODELS['tucano'])
            result = await engine.generate(
                [{'role': 'user', 'content': 'liga a luz'}],
                tools=[{'type': 'function'}])
            self.assertEqual(result.tool_calls, [{'id': '1'}])
            pieces = [p async for p in engine.stream_generate(
                [{'role': 'user', 'content': 'oi'}])]
            self.assertEqual(''.join(pieces), 'Olá')
            measured = await engine.generate_measured([{'role':'user', 'content':'oi'}])
            self.assertEqual((measured.text, measured.prompt_tokens, measured.generated_tokens), ('Olá', 3, 2))
            self.assertIsNotNone(measured.first_token_ms)
            self.assertEqual(measured.finish_reason, 'stop')
            self.assertTrue((await engine.abort_generation())['aborted'])
            self.assertTrue((await engine.health_check())['healthy'])
        finally:
            await runner.cleanup()

    async def test_resource_manager_explicit_fallback_only(self):
        manager = ResourceManager("/tmp", fallback_engine=None)
        with self.assertRaises(EngineError):
            await manager.switch(EngineConfig(engine_id="prism"), "bonsai",
                                 {"format": "gguf", "architecture": "bonsai",
                                  "quantization": "Q1_0", "file": "missing.gguf"})


if __name__ == "__main__":
    unittest.main()
