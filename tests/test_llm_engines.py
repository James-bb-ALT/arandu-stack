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


class AdapterTests(unittest.IsolatedAsyncioTestCase):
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

            class Pipeline:
                def generate(self, prompt, **kwargs):
                    streamer = kwargs.get("streamer")
                    if streamer:
                        streamer("Olá")
                        streamer(" mundo")
                    return "Olá mundo"

            engine = OpenVinoEngine(tmp, pipeline_factory=lambda path, device: Pipeline())
            loaded = await engine.load_model("model-ir", {"format": "openvino-ir",
                                                          "path": str(model)})
            self.assertTrue(loaded["loaded"])
            result = await engine.generate([{"role": "user", "content": "oi"}])
            self.assertEqual(result.text, "Olá mundo")
            pieces = [p async for p in engine.stream_generate(
                [{"role": "user", "content": "oi"}])]
            self.assertEqual("".join(pieces), "Olá mundo")
            await engine.unload_model()

    async def test_openai_endpoint_generate_stream_tool(self):
        from aiohttp import web
        async def completions(request):
            body = await request.json()
            if body.get('stream'):
                response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
                await response.prepare(request)
                await response.write(b'data: {"choices":[{"delta":{"content":"Ol\\u00e1"}}]}\n\n')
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
