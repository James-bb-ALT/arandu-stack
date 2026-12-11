"""Loopback-only service. No HA credentials, execution, or implicit downloads."""
from __future__ import annotations
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import time
from .contracts import candidates, digest
from .models import MODELS, installed, install, model_path, validate_generation
from .adapter import Llama, LlmOutputError
from .engine import EngineConfig, EngineRegistry, validate_model_engine
from .hardware import detect_hardware, preset_config, recommend_preset
from .inference_slot import inference_slot
from .semantic_context import resolve_device, decomposition, clearly_conversational

KEY = "tucano"
PORT = 11558
REVISION = "cbb5318b66a49e20967623e946365bcc8594c29a"
RESIDENCY_POLICIES = ("RESIDENT", "LAZY", "OFF")
MIN_HEADROOM_MB = 512.0


def _available_memory_mb() -> float | None:
    try:
        import psutil
        avail = psutil.virtual_memory().available / (1024 * 1024)
        for cgroup_file in (
            Path("/sys/fs/cgroup/memory.max"),
            Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
        ):
            if cgroup_file.is_file():
                raw = cgroup_file.read_text(encoding="utf-8").strip()
                if raw.isdigit():
                    limit_mb = int(raw) / (1024 * 1024)
                    cur_file = cgroup_file.with_name(
                        "memory.current" if "memory.max" in cgroup_file.name else "memory.usage_in_bytes"
                    )
                    if cur_file.is_file():
                        cur_raw = cur_file.read_text(encoding="utf-8").strip()
                        if cur_raw.isdigit():
                            avail = min(avail, max(0.0, limit_mb - int(cur_raw) / (1024 * 1024)))
        return round(avail, 1)
    except Exception:
        return None


def _process_rss_mb(pid: int | None) -> float | None:
    if not pid:
        return None
    try:
        import psutil
        return round(psutil.Process(pid).memory_info().rss / (1024 * 1024), 1)
    except Exception:
        return None


def _estimated_footprint_mb(root: Path, model_key: str) -> float:
    info = MODELS.get(model_key, {})
    gguf = root / model_key / info.get("file", "")
    weights_mb = (info['size'] / (1024 * 1024)) if info.get('files') else ((gguf.stat().st_size / (1024 * 1024)) if gguf.is_file() else 500.0)
    return weights_mb + 256.0


def validate_text(text):
    if type(text) is not str or not 1<=len(text)<=512 or any(ord(c)<32 for c in text):
        raise ValueError('Texto deve ter 1–512 caracteres em uma linha')
    return text

def validate_catalog(catalog):
    if not isinstance(catalog, dict) or not isinstance(catalog.get("entities"), list) or not isinstance(catalog.get("areas"), list):
        raise ValueError("Catálogo completo entities/areas obrigatório")
    if len(catalog["entities"]) > 8192 or len(catalog["areas"]) > 2048:
        raise ValueError("Catálogo excede limite; não será truncado")
    ids = []
    for row in catalog["entities"]:
        if not isinstance(row, dict) or any(k not in row for k in ("entity_id", "name", "domain", "actions")):
            raise ValueError("Entidade incompleta")
        if not isinstance(row["entity_id"], str) or not isinstance(row["actions"], list):
            raise ValueError("Entidade inválida")
        ids.append(row["entity_id"])
    if len(set(ids)) != len(ids):
        raise ValueError("IDs duplicados")
    for area in catalog["areas"]:
        if not isinstance(area, dict) or not isinstance(area.get("area_id"), str) or not isinstance(area.get("names"), list) or any(not isinstance(n, str) for n in area["names"]):
            raise ValueError("Área inválida")
    for row in catalog["entities"]:
        if not isinstance(row["name"], str) or not isinstance(row["domain"], str) or any(not isinstance(a, str) for a in row["actions"]):
            raise ValueError("Nome, domínio ou ações inválidos")
        if not isinstance(row.get("aliases", []), list) or any(not isinstance(a, str) for a in row.get("aliases", [])):
            raise ValueError("Aliases inválidos")
        if not isinstance(row.get("attributes", {}), dict):
            raise ValueError("Atributos inválidos")
        if len(row['name'])>256 or len(row.get('aliases',[]))>32 or any(len(n)>256 for n in row.get('aliases',[])):
            raise ValueError('Descritores excedem limite')
    candidates(catalog)
    return catalog

def retrieve(text, catalog, context=None):
    """Standalone lexical retrieval visits every eligible pair; never first-N catalog."""
    import re
    import unicodedata
    def words(value):
        value = unicodedata.normalize("NFKD", value.casefold())
        return set(re.findall(r"[a-z0-9]+", "".join(c for c in value if not unicodedata.combining(c)))) - {"a", "o", "da", "do", "de", "na", "no", "e"}
    query = words(text)
    resolved = resolve_device(text, catalog, context)
    ranking = [{**r, "raw_score": len(query & words(r["text"])) / max(1, len(query))} for r in candidates(catalog)]
    ranking = sorted(ranking, key=lambda r: (not bool(resolved and r["entity_id"] == resolved["entity_id"]), -r["raw_score"], r["entity_id"], r["intent"]))
    return {"ranking": [r for r in ranking if r["raw_score"] > 0][:8], "retrieval": "lexical-full-catalog", "eligible_pairs": len(ranking)}

def create_app(root, executable=None, threads=2, runtime_settings=None):
    from aiohttp import web, ClientError
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    os.environ.update(OMP_NUM_THREADS=str(threads), OPENBLAS_NUM_THREADS=str(threads),
                      MKL_NUM_THREADS=str(threads), OMP_WAIT_POLICY='PASSIVE', KMP_BLOCKTIME='0')
    adapter = Llama(root, executable, threads, settings=runtime_settings)
    raw_policy = str((runtime_settings or {}).get("resident_policy") or os.environ.get("ARANDU_LLM_RESIDENCY", "LAZY"))
    residency = {
        "resident_policy": raw_policy if raw_policy in RESIDENCY_POLICIES else "LAZY",
        "load_state": "off" if raw_policy == "OFF" else "unloaded",
        "load_error_code": None,
        "loaded_since": None,
        "last_load_ms": None,
        "preload_attempted": False,
        "preload_success": False,
        "recoveries_count": 0,
        "cold_start_last_request": False,
        "warmup_task": None,
        "idle_task": None,
        "last_used": time.monotonic(),
    }
    lock, tasks = asyncio.Lock(), set()
    _hardware_cache = {}
    def hardware_info():
        if 'info' not in _hardware_cache:
            try:
                hw = detect_hardware()
                _hardware_cache['info'] = hw
                _hardware_cache['dict'] = {**hw.to_dict(),
                    'recommended_preset': recommend_preset(hw),
                    'presets': {name: preset_config(name, hw).to_dict() for name in
                                ('cpu_legacy_avx2','cpu_modern','cpu_low_latency','cpu_max_throughput',
                                 'low_vram_gpu','nvidia_pascal','hybrid_cpu_gpu','multi_gpu','custom')}}
            except Exception:
                _hardware_cache['dict'] = {'warnings': ['hardware_detection_failed']}
        return _hardware_cache['dict']

    @web.middleware
    async def boundary(request, handler):
        import ipaddress
        peer = ipaddress.ip_address(request.remote or "0.0.0.0")
        internal = peer in ipaddress.ip_network("172.30.32.0/23")
        if request.headers.get("Origin") or (not internal and not peer.is_loopback) or (not internal and request.headers.get("Host") not in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}) or request.headers.get("X-Arandu-Lab") != "1":
            raise web.HTTPForbidden()
        try:
            return await handler(request)
        except LlmOutputError as exc:
            import logging
            logging.getLogger('arandu.llm').warning('Saída recusada: code=%s phase=validation', exc.code)
            return web.json_response({"error": str(exc), "code": exc.code, "phase": "validation"}, status=422)
        except (ValueError, KeyError, TypeError, OSError, ClientError) as exc:
            import logging
            logging.getLogger('arandu.llm').exception('Falha na solicitação de inferência/configuração')
            return web.json_response({"error": "Falha no módulo; consulte os logs.", "error_type": type(exc).__name__,
                "phase": getattr(adapter, "phase", "validation")}, status=422)

    app = web.Application(client_max_size=2_097_152, middlewares=[boundary])

    async def _preload_model(selected: str, *, is_recovery: bool = False) -> None:
        from .structured import ensure
        residency["preload_attempted"] = True
        if not installed(root, selected):
            residency["load_state"] = "error"
            residency["load_error_code"] = "weights_or_binary_missing"
            residency["preload_success"] = False
            return
        avail = _available_memory_mb()
        if avail is not None and (avail - _estimated_footprint_mb(root, selected)) < MIN_HEADROOM_MB:
            residency["load_state"] = "degraded"
            residency["load_error_code"] = "memory_pressure"
            residency["preload_success"] = False
            return
        residency["load_state"] = "loading"
        residency["load_error_code"] = None
        try:
            async with lock, inference_slot():
                load_ms = await ensure(adapter, selected)
            residency["load_state"] = "ready"
            residency["last_load_ms"] = round(load_ms, 1)
            residency["loaded_since"] = time.time()
            residency["preload_success"] = True
            residency["last_used"] = time.monotonic()
            if is_recovery:
                residency["recoveries_count"] += 1
        except asyncio.CancelledError:
            residency["load_state"] = "unloaded"
            raise
        except Exception:
            import logging
            logging.getLogger("arandu.llm").exception("Falha no pré-carregamento do LLM")
            residency["load_state"] = "error"
            residency["load_error_code"] = "preload_failed"
            residency["preload_success"] = False

    async def warm(app):
        residency["idle_task"] = asyncio.create_task(unload_idle_models())
        if residency["resident_policy"] == "OFF":
            residency["load_state"] = "off"
            return
        if residency["resident_policy"] != "RESIDENT":
            residency["load_state"] = "unloaded"
            return
        selected = adapter.settings.get("llm_model", KEY)
        residency["warmup_task"] = asyncio.create_task(_preload_model(selected))

    app.on_startup.append(warm)

    async def unload_idle_models():
        while True:
            await asyncio.sleep(1)
            if not hasattr(adapter, 'engine_config'):
                continue
            keep = adapter.engine_config().keep_alive_seconds
            if not keep or lock.locked() or tasks:
                continue
            async with lock:
                if tasks or time.monotonic() - residency['last_used'] < keep:
                    continue
                loaded = adapter.is_loaded() if hasattr(adapter, 'is_loaded') else bool(adapter.process and adapter.process.returncode is None and adapter.active_model)
                if loaded:
                    await adapter.unload()
                    residency['load_state'] = 'unloaded'
                    residency['loaded_since'] = None

    def _verify_weights_on_disk(model_key: str) -> tuple[bool, float]:
        t0 = time.perf_counter()
        cache = getattr(adapter, "_verified_disk_weights", None)
        if cache is None:
            cache = {}
            adapter._verified_disk_weights = cache
        info = MODELS[model_key]
        files = info.get('files') or [{'path': info['file']}]
        paths = [Path(root) / model_key / item['path'] for item in files]
        if not all(path.is_file() for path in paths):
            raise FileNotFoundError(f"Pesos do modelo '{model_key}' não encontrados")
        sig = tuple((path.name, path.stat().st_size, path.stat().st_mtime_ns) for path in paths)
        if cache.get(model_key) == sig:
            return True, round((time.perf_counter() - t0) * 1000, 3)
        model_path(root, model_key)
        cache[model_key] = sig
        return True, round((time.perf_counter() - t0) * 1000, 3)

    async def status(request):
        proc_alive = adapter.is_loaded() if hasattr(adapter,'is_loaded') else bool(adapter.process and adapter.process.returncode is None and adapter.active_model)
        resource_error = (getattr(getattr(adapter, 'resource_guard', None), 'error', None)
                          or getattr(adapter, 'resource_error', None))
        if hasattr(adapter, 'engine_config'):
            from .engine import resolve_executable
            cfg = adapter.engine_config()
            if cfg.engine_id == 'openvino':
                import importlib.util
                runtime_ok = importlib.util.find_spec('openvino_genai') is not None
            else:
                runtime_ok = bool(resolve_executable(cfg, executable))
        else:
            runtime_ok = bool(executable and Path(executable).is_file())
        if residency["resident_policy"] == "OFF":
            effective_state = "off"
        elif proc_alive and adapter.active_model:
            effective_state = "ready"
        elif resource_error:
            effective_state = "error"
        elif residency["load_state"] in {"loading", "degraded", "error"}:
            effective_state = residency["load_state"]
        else:
            effective_state = "unloaded"
        rows=[]
        configured = adapter.settings.get('llm_model', KEY)
        for key,info in MODELS.items():
            present=installed(root,key)
            loaded=adapter.active_model==key and proc_alive
            verified = loaded and (getattr(adapter,'_model_identity',()) or ())[:3] in getattr(adapter,'verified_models',set())
            if not verified and present:
                verified = key in getattr(adapter, '_verified_disk_weights', {})
            rows.append({'id':key,**info,'installed':present,'weights_installed':present,
                'weights_verified':verified,'runtime_available':runtime_ok,
                'available':present and runtime_ok,'compatible_engines':info.get('compatible_engines',[]),
                'loaded':loaded,'model_loaded':loaded,'model_ready':loaded and effective_state=='ready',
                'integrity_verified':verified,'selected':key==configured,
                'reason':None if present else 'Pesos ausentes; instalação explícita necessária'})
        pid = adapter.process.pid if adapter.process and adapter.process.returncode is None else None
        selected_row = next((r for r in rows if r['id'] == configured), {})
        return web.json_response({"package": "arandu-llm", "version": "3.0.0", "protocol": "arandu-inference-v1",
            'models':rows,'configured_model':configured,
            'active_model':adapter.active_model if proc_alive else None,'profiles':adapter.settings.get('profiles',{}),
            'resident_policy':residency['resident_policy'],'is_model_loaded':bool(proc_alive and adapter.active_model),
            'model_loaded':bool(proc_alive and adapter.active_model),
            'model_ready':bool(proc_alive and adapter.active_model and effective_state=='ready'),
            'weights_installed':bool(selected_row.get('weights_installed')),
            'weights_verified':bool(selected_row.get('weights_verified')),
            'runtime_available':runtime_ok,
            'load_state':effective_state,'load_error_code':getattr(resource_error, 'code', None) or residency['load_error_code'],
            'loaded_since':residency['loaded_since'],'last_load_ms':residency['last_load_ms'],
            'process_rss_mb':_process_rss_mb(pid),'available_memory_mb':_available_memory_mb(),
            'preload_attempted':residency['preload_attempted'],'preload_success':residency['preload_success'],
            'recoveries_count':residency['recoveries_count'],'cold_start_last_request':residency['cold_start_last_request'],
            'contract_version':adapter.settings.get('contract_version',1),"busy": lock.locked(), "threads": cfg.threads if hasattr(adapter, 'engine_config') else adapter.threads,
            'configured_engine':adapter.settings.get('llm_engine','llama.cpp'),
            'active_engine':getattr(adapter,'active_engine',None),
            'fallback_used':bool(getattr(adapter,'fallback_from',None)),
            'fallback_from':getattr(adapter,'fallback_from',None),
            'engine_config':adapter.engine_config().as_dict() if hasattr(adapter,'engine_config') else {'engine_id':adapter.settings.get('llm_engine','llama.cpp')},
            'engines':EngineRegistry.list_engines(executables={'llama.cpp':executable}),'hardware':hardware_info()})

    async def infer(request):
        received=time.perf_counter()
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("Objeto JSON obrigatório")
        action = body.get("action", "llm")
        selected=body.get('llm_model',adapter.settings.get('llm_model',KEY))
        if selected not in MODELS:raise ValueError('Modelo LLM desconhecido')
        if action=='abort_generation':
            return web.json_response(await adapter.abort_generation())
        if action=='engine_status':
            return web.json_response({'configured_engine':adapter.settings.get('llm_engine','llama.cpp'),
                'active_engine':getattr(adapter,'active_engine',None),'fallback_used':bool(getattr(adapter,'fallback_from',None)),
                'fallback_from':getattr(adapter,'fallback_from',None),'engine_config':adapter.engine_config().as_dict() if hasattr(adapter,'engine_config') else {'engine_id':adapter.settings.get('llm_engine','llama.cpp')},
                'engines':EngineRegistry.list_engines(executables={'llama.cpp':executable}),'hardware':hardware_info()})
        if lock.locked() or tasks:
            return web.json_response({"error": "Serviço ocupado"}, status=429)
        enqueued=time.perf_counter()
        async def work():
            if action=='install':
                async with lock:return await asyncio.to_thread(install,root,selected)
            if action=='install_engine':
                # Native engine artifacts are operator-pinned; never download
                # or replace them implicitly from an inference request.
                engine_id=body.get('llm_engine',adapter.settings.get('llm_engine','llama.cpp'))
                rows=EngineRegistry.list_engines(executables={'llama.cpp':executable})
                row=next((r for r in rows if r['engine_id']==engine_id),None)
                if row is None:raise ValueError('Engine LLM desconhecida')
                if not row['installed']:
                    raise ValueError(f"{row['name']} não instalado; instale o artefacto pinado explicitamente")
                return {'engine':engine_id,'installed':True,'version':row['pinned_version']}
            slot_timings = {}
            async with lock:
                service_acquired = time.perf_counter()
                async with inference_slot(slot_timings):
                    acquired=time.perf_counter()
                    if action == "unload":
                        await adapter.unload()
                        if hasattr(adapter, 'resource_error'):
                            adapter.resource_error = None
                        residency["load_state"] = "off" if residency["resident_policy"] == "OFF" else "unloaded"
                        residency["loaded_since"] = None
                        return {"unloaded": True}
                    if action in {'load','apply'}:
                        from .structured import ensure, validate_fallback
                        old_settings=dict(adapter.settings);old_threads=adapter.threads;previous=adapter.active_model
                        old_config = adapter.engine_config().as_dict() if hasattr(adapter, 'engine_config') else None
                        old_policy=residency["resident_policy"]
                        requested_policy=body.get("resident_policy", old_policy)
                        if requested_policy not in RESIDENCY_POLICIES:
                            raise ValueError("Política de RAM do LLM inválida")
                        from .engine import resolve_executable as _resolve_engine_executable
                        _cfg_probe=Llama(root,executable,adapter.threads,settings={**adapter.settings,**{k:v for k,v in body.items() if k.startswith('llm_') and k!='llm_model'}})
                        runtime_ok = bool(_resolve_engine_executable(_cfg_probe.engine_config(),executable)) or _cfg_probe.engine_config().engine_id=='openvino'
                        try:
                            if action=='apply':
                                generation=validate_generation(body.get('generation',{}))
                                engine_fields={k:v for k,v in body.items() if k.startswith('llm_') and k!='llm_model'}
                                engine_fields.update(body.get('engine_config') or {})
                                candidate_settings={**adapter.settings,**generation,**engine_fields,
                                    'llm_model':selected,'contract_version':body.get('contract_version',2)}
                                probe=Llama(root,executable,adapter.threads,settings=candidate_settings)
                                cfg=probe.engine_config();validate_model_engine(selected,cfg.engine_id,MODELS[selected])
                                validate_fallback(probe)
                                adapter.settings.update(generation,**engine_fields,llm_model=selected,contract_version=body.get('contract_version',2))
                                if type(adapter.settings['contract_version']) is not int or adapter.settings['contract_version'] not in (1,2):raise ValueError('Contrato LLM inválido')
                                adapter.threads=generation.get('threads',adapter.threads)
                                profile={k:(adapter.threads if k=='threads' else adapter.settings[k]) for k in ('threads','context_size','max_tokens','temperature')}
                                profiles=dict(adapter.settings.get('profiles',{}));profiles[f"{selected}@{adapter.settings.get('llm_engine','llama.cpp')}"]=profile;profiles[selected]=profile
                                adapter.settings['profiles']=profiles
                                residency["resident_policy"] = requested_policy
                            if requested_policy == "OFF" and action == "apply":
                                await adapter.unload()
                                residency["load_state"] = "off"
                                residency["loaded_since"] = None
                                return {'loaded':False,'model_loaded':False,'model_ready':False,'model':selected,'load_ms':0.0,
                                        'integrity_verified':False,'weights_installed':installed(root,selected),'weights_verified':False,
                                        'runtime_available':runtime_ok,'resident_policy':'OFF','load_state':'off','engine':adapter.settings.get('llm_engine','llama.cpp')}
                            if requested_policy == "LAZY" and action == "apply" and body.get("preload") is not True:
                                verified, integrity_check_ms = await asyncio.to_thread(_verify_weights_on_disk, selected)
                                proc_alive = adapter.is_loaded() if hasattr(adapter, 'is_loaded') else bool(adapter.process and adapter.process.returncode is None and adapter.active_model)
                                if (proc_alive and adapter.active_model == selected
                                        and old_config is not None and old_config == adapter.engine_config().as_dict()):
                                    residency["load_state"] = "ready"
                                    return {'loaded':True,'model_loaded':True,'model_ready':True,'model':selected,'load_ms':0.0,
                                            'integrity_check_ms':integrity_check_ms,'integrity_verified':verified,
                                            'weights_installed':True,'weights_verified':verified,'runtime_available':runtime_ok,
                                            'resident_policy':'LAZY','load_state':'ready','engine':adapter.active_engine or adapter.settings.get('llm_engine','llama.cpp'),
                                            'fallback_used':bool(getattr(adapter,'fallback_from',None)), 'fallback_from':getattr(adapter,'fallback_from',None)}
                                await adapter.unload()
                                residency["load_state"] = "unloaded"
                                residency["loaded_since"] = None
                                return {'loaded':False,'model_loaded':False,'model_ready':False,'model':selected,'load_ms':0.0,
                                        'integrity_check_ms':integrity_check_ms,'integrity_verified':verified,
                                        'weights_installed':True,'weights_verified':verified,'runtime_available':runtime_ok,
                                        'resident_policy':'LAZY','load_state':'unloaded','engine':adapter.settings.get('llm_engine','llama.cpp')}
                            avail = _available_memory_mb()
                            if avail is not None and (avail - _estimated_footprint_mb(root, selected)) < MIN_HEADROOM_MB:
                                residency["load_state"] = "degraded"
                                residency["load_error_code"] = "memory_pressure"
                                raise ValueError("Memória disponível insuficiente (memory_pressure)")
                            residency["load_state"] = "loading"
                            load_ms=await ensure(adapter,selected)
                            residency["load_state"] = "ready"
                            residency["load_error_code"] = None
                            residency["last_load_ms"] = round(load_ms, 1)
                            residency["loaded_since"] = time.time()
                            return {'loaded':True,'model_loaded':True,'model_ready':True,'model':selected,'load_ms':load_ms,
                                    'integrity_check_ms':adapter.last_integrity_ms,'integrity_verified':True,
                                    'weights_installed':True,'weights_verified':True,'runtime_available':runtime_ok,
                                    'resident_policy':residency['resident_policy'],'load_state':'ready','engine':adapter.active_engine or adapter.settings.get('llm_engine','llama.cpp'),
                                    'fallback_used':bool(getattr(adapter,'fallback_from',None)), 'fallback_from':getattr(adapter,'fallback_from',None)}
                        except BaseException:
                            adapter.settings=old_settings;adapter.threads=old_threads;residency["resident_policy"]=old_policy
                            loaded = adapter.is_loaded() if hasattr(adapter, 'is_loaded') else bool(adapter.process and adapter.process.returncode is None and adapter.active_model)
                            residency["load_state"] = "off" if old_policy == "OFF" else ("ready" if loaded else "unloaded")
                            if previous and old_policy != "OFF":
                                try:await ensure(adapter,previous)
                                except Exception:pass
                            raise
                    if action in {'benchmark','autotune'}:
                        from .structured import ensure
                        from .benchmark import (BenchmarkHistory, BenchmarkMetadata,
                            BenchmarkRunner, EngineOutcome, ResourceSample, default_scenarios,
                            json_validity_evaluator, prompt_size_scenarios,
                            ptbr_lexical_evaluator, tool_call_evaluator,
                            voice_command_scenarios)
                        from .engine import EngineRegistry
                        cfg=adapter.engine_config()
                        validate_model_engine(selected,cfg.engine_id,MODELS[selected])
                        if action=='autotune' and cfg.engine_id not in {'llama.cpp','ik_llama.cpp','bitnet','prism'}:
                            raise ValueError('Autoajuste de threads indisponível para esta engine')
                        await ensure(adapter,selected)
                        if adapter.active_engine and adapter.active_engine != cfg.engine_id:
                            cfg = EngineConfig.from_mapping({**cfg.as_dict(), 'engine_id': adapter.active_engine})
                        if action=='autotune' and cfg.engine_id not in {'llama.cpp','ik_llama.cpp','bitnet','prism'}:
                            raise ValueError('Autoajuste de threads indisponível para a engine ativa')
                        engine=EngineRegistry.create(root,cfg,default_executable=executable)
                        if cfg.engine_id=='openvino':
                            engine=adapter.openvino_engine
                        else:
                            engine.endpoint=f'http://127.0.0.1:{adapter.port}'
                            engine.active_model=selected
                        async def sample_resources(previous):
                            from .resource_limits import process_tree_rss, process_tree_cpu_seconds, nvidia_process_vram
                            pid = adapter.process.pid if adapter.process and adapter.process.returncode is None else (os.getpid() if adapter.active_engine == 'openvino' else None)
                            if pid is None:
                                return None
                            try:
                                rss,pids=await asyncio.to_thread(process_tree_rss,pid)
                            except Exception:
                                return None
                            cpu_percent=None
                            try:
                                cpu=await asyncio.to_thread(process_tree_cpu_seconds,pid)
                                now=time.monotonic()
                                if previous.get('pid') == pid and now > previous['time'] and cpu >= previous['cpu']:
                                    cpu_percent=100*(cpu-previous['cpu'])/(now-previous['time'])
                                previous.update(pid=pid,time=now,cpu=cpu)
                            except Exception:
                                previous.clear()
                            vram=None
                            if cfg.device != 'cpu' and adapter.active_engine != 'openvino':
                                try:vram=await nvidia_process_vram(pids)
                                except Exception:pass
                            return ResourceSample(ram_mb=rss,vram_mb=vram,cpu_percent=cpu_percent)
                        async def call(request):
                            options = {}
                            if MODELS[selected].get('thinking'):
                                options['chat_template_kwargs'] = {'enable_thinking': False}
                            if request.scenario.category == 'tool':
                                options['tools'] = [{'type':'function','function':{
                                    'name':'turn_on','description':'Acender luz em uma divisão',
                                    'parameters':{'type':'object','properties':{
                                        'room':{'type':'string'}},'required':['room']}}}]
                                options['tool_choice'] = 'auto'
                            generate=(engine.generate_measured if request.scenario.category != 'tool'
                                      and hasattr(engine, 'generate_measured') else engine.generate)
                            samples=[]
                            stop_sampling=asyncio.Event()
                            async def observe():
                                previous={}
                                while not stop_sampling.is_set():
                                    sample=await sample_resources(previous)
                                    if sample is not None:samples.append(sample)
                                    try:await asyncio.wait_for(stop_sampling.wait(),timeout=.5)
                                    except TimeoutError:pass
                                sample=await sample_resources(previous)
                                if sample is not None:samples.append(sample)
                            observer=asyncio.create_task(observe())
                            try:
                                result=await generate(
                                    [{'role':'user','content':request.prompt}],
                                    max_tokens=request.max_tokens,
                                    temperature=request.scenario.temperature, **options)
                            finally:
                                stop_sampling.set()
                                await asyncio.gather(observer,return_exceptions=True)
                            return EngineOutcome(text=result.text,
                                prompt_tokens=result.prompt_tokens,
                                generated_tokens=result.generated_tokens,
                                ttft_s=result.first_token_ms/1000 if result.first_token_ms is not None else None,
                                total_s=result.total_ms/1000,
                                resource_samples=tuple(samples),
                                tool_calls=tuple(result.tool_calls),
                                finish_reason=result.finish_reason)
                        async def prepare_cold():
                            nonlocal engine
                            await adapter.unload()
                            await ensure(adapter,selected)
                            if adapter.active_engine != cfg.engine_id:
                                raise ValueError('Engine mudou durante benchmark frio; resultados não são comparáveis')
                            if adapter.active_engine == 'openvino':
                                engine=adapter.openvino_engine
                            else:
                                engine.endpoint=f'http://127.0.0.1:{adapter.port}'
                                engine.active_model=selected
                        sizes=body.get('prompt_sizes')
                        if sizes is not None and (type(sizes) is not list or not 1 <= len(sizes) <= 5
                                or any(type(size) is not int or not 1 <= size <= 4096 for size in sizes)
                                or len(set(sizes)) != len(sizes)):
                            raise ValueError('prompt_sizes deve conter até cinco tamanhos distintos de 1 a 4096')
                        scenarios=(prompt_size_scenarios(sizes)+voice_command_scenarios()
                                   if isinstance(sizes,list) and sizes else default_scenarios())
                        if engine.capabilities.tool_calling is False or cfg.engine_id == 'openvino':
                            scenarios=[scenario for scenario in scenarios if scenario.category != 'tool']
                        repetitions=body.get('repetitions',1)
                        if type(repetitions) is not int or not 1<=repetitions<=5:
                            raise ValueError('repetitions deve ficar entre 1 e 5')
                        warmups=body.get('warmup_repetitions',0)
                        if type(warmups) is not int or not 0 <= warmups <= 3:
                            raise ValueError('warmup_repetitions deve ficar entre 0 e 3')
                        cold_start=body.get('cold_start',False)
                        if type(cold_start) is not bool:
                            raise ValueError('cold_start deve ser booleano')
                        hw=hardware_info()
                        metadata=BenchmarkMetadata(engine=cfg.engine_id,model=selected,
                            quantization=MODELS[selected].get('quantization'),
                            hardware=str((hw.get('cpu') or {}).get('model') or 'unknown'),
                            engine_version=engine.capabilities.pinned_version,
                            origin='physical_engine_callable',
                            extra={'config':cfg.as_dict(),'hardware':hw})
                        runner=BenchmarkRunner(call,metadata,evaluators={
                            'json':json_validity_evaluator,'tool_call':tool_call_evaluator,
                            'ptbr':ptbr_lexical_evaluator}, prepare_cold=prepare_cold)
                        report=await runner.run(scenarios,repetitions=repetitions,
                            warmup_repetitions=warmups,
                            cold_start=cold_start)
                        history=BenchmarkHistory(Path(root)/'llm-benchmark-history.json')
                        await asyncio.to_thread(history.append,report)
                        result=report.to_dict()
                        if action=='autotune':
                            if cfg.engine_id == 'openvino' and cfg.device != 'cpu':
                                raise ValueError('Autoajuste de threads OpenVINO disponível apenas para CPU')
                            from dataclasses import replace
                            from .autotune import (CandidateConfig, measurement_from_benchmark,
                                normalize_objective, recommend)
                            candidate=CandidateConfig(engine=cfg.engine_id,model=selected,
                                threads=cfg.threads,batch_size=cfg.batch_size,
                                ubatch_size=cfg.micro_batch_size,
                                quantization=MODELS[selected].get('quantization'),
                                repacking=cfg.tensor_repacking,kv_cache_type=cfg.kv_cache_type,
                                prompt_cache=cfg.prompt_cache,
                                speculative=cfg.speculative_mode!='off',device=cfg.device,
                                context_size=cfg.context_size)
                            objective=normalize_objective(body.get('objective','balance'))
                            # Compare real runs with different thread counts.  Each
                            # candidate uses the same model, scenarios and engine
                            # options; never treat an unmeasured candidate as a result.
                            core_limit=max(1, min(64, os.cpu_count() or 1))
                            thread_counts=sorted({n for n in (1,2,4,cfg.threads)
                                                  if n <= core_limit} | {cfg.threads})
                            measurements=[measurement_from_benchmark(report,candidate)]
                            candidate_reports=[{'candidate':candidate.to_dict(),
                                                'report':report.to_dict()}]
                            original_settings=dict(adapter.settings)
                            original_threads=adapter.threads
                            try:
                                # Freeze all effective preset values so only the
                                # tested thread count changes between candidates.
                                adapter.settings.update(llm_preset='custom',threads_batch=cfg.threads_batch,flash_attention=cfg.flash_attention,
                                    context_size=cfg.context_size,llm_device=cfg.device,
                                    llm_batch_size=cfg.batch_size,llm_micro_batch_size=cfg.micro_batch_size,
                                    llm_gpu_layers=cfg.gpu_layers,llm_kv_cache_type=cfg.kv_cache_type,
                                    llm_prompt_cache=cfg.prompt_cache,llm_tensor_repacking=cfg.tensor_repacking,
                                    llm_speculative_mode=cfg.speculative_mode)
                                for threads in thread_counts:
                                    if threads == cfg.threads:
                                        continue
                                    adapter.settings['threads']=threads
                                    adapter.threads=threads
                                    await ensure(adapter,selected)
                                    if adapter.active_engine != cfg.engine_id:
                                        raise ValueError('Engine mudou durante autoajuste; resultados não são comparáveis')
                                    tuned_cfg=adapter.engine_config()
                                    if adapter.active_engine and adapter.active_engine != tuned_cfg.engine_id:
                                        tuned_cfg=EngineConfig.from_mapping({**tuned_cfg.as_dict(), 'engine_id':adapter.active_engine})
                                    engine=EngineRegistry.create(root,tuned_cfg,default_executable=executable)
                                    if tuned_cfg.engine_id=='openvino':
                                        engine=adapter.openvino_engine
                                    else:
                                        engine.endpoint=f'http://127.0.0.1:{adapter.port}'
                                        engine.active_model=selected
                                    tuned_metadata=replace(metadata,extra={**metadata.extra,
                                        'config':tuned_cfg.as_dict()})
                                    tuned_runner=BenchmarkRunner(call,tuned_metadata,evaluators={
                                        'json':json_validity_evaluator,'tool_call':tool_call_evaluator,
                                        'ptbr':ptbr_lexical_evaluator}, prepare_cold=prepare_cold)
                                    tuned_report=await tuned_runner.run(scenarios,repetitions=repetitions,
                                        warmup_repetitions=warmups,
                                        cold_start=cold_start)
                                    tuned_candidate=replace(candidate,threads=threads)
                                    measurements.append(measurement_from_benchmark(tuned_report,tuned_candidate))
                                    candidate_reports.append({'candidate':tuned_candidate.to_dict(),
                                                              'report':tuned_report.to_dict()})
                                    await asyncio.to_thread(history.append,tuned_report)
                            finally:
                                adapter.settings=original_settings
                                adapter.threads=original_threads
                                await ensure(adapter,selected)
                            required={'throughput':('tg_tokens_per_s',), 'memory':('ram_peak_mb',),
                                      'complex':('quality',)}.get(objective,('total_s',))
                            rec=recommend(measurements,objective,require_metrics=required,
                                          min_success_rate=1.0)
                            result['autotune']={'objective':objective,'applied':False,
                                'recommendation':rec.to_dict(), 'candidates':candidate_reports}
                        return result
                    if action=='llm_compare':
                        models=body.get('models')
                        if type(models) is not list or not 1<=len(models)<=2 or len(set(models))!=len(models) or any(k not in MODELS for k in models):
                            raise ValueError('Selecione 1–2 modelos LLM conhecidos')
                        catalog=validate_catalog(body.get('catalog'));text=validate_text(body.get('text'))
                        results=[];previous=adapter.active_model;previous_settings=dict(adapter.settings);previous_threads=adapter.threads
                        try:
                            for key in models:
                                try:results.append(await adapter.infer({**body,'text':text,'llm_model':key,'contract_version':2},catalog))
                                except Exception as exc:
                                    results.append({'model':key,'kind':'error','error_type':type(exc).__name__,'reason':'model_or_generation_unavailable'})
                        finally:
                            adapter.settings=previous_settings;adapter.threads=previous_threads
                            if previous:
                                from .structured import ensure
                                await ensure(adapter,previous)
                            else:await adapter.unload()
                        return {'comparisons':results,'dry_run':True,'proposal':None,'home_assistant_actions':0,
                                'queue_ms':(acquired-enqueued)*1000,'service_queue_ms':(service_acquired-enqueued)*1000,
                                'inference_slot_wait_ms':slot_timings.get('inference_slot_wait_ms',0.0)}
                    if action not in {"llm"}:
                        raise ValueError("Ação indisponível neste pacote")
                    if residency["resident_policy"] == "OFF":
                        raise LlmOutputError("llm_disabled_by_residency", "LLM desativado pela política de RAM (OFF).")
                    if residency["resident_policy"] == "RESIDENT" and adapter.process is not None and adapter.process.returncode is not None:
                        if residency["recoveries_count"] >= 1:
                            residency["load_state"] = "error"
                            residency["load_error_code"] = "resident_process_died"
                            raise LlmOutputError("resident_process_died", "Processo residente do LLM encerrou após recuperação.")
                        residency["recoveries_count"] += 1
                    was_loaded = (adapter.is_loaded() if hasattr(adapter, 'is_loaded') else bool(adapter.process and adapter.process.returncode is None and adapter.active_model)) and adapter.active_model == selected
                    residency["cold_start_last_request"] = not was_loaded
                    catalog = validate_catalog(body.get("catalog"))
                    text = validate_text(body.get('text'))
                    before = time.perf_counter()
                    if 'contract_version' not in body:
                        accepted=body.get('accept_contracts',[1])
                        if type(accepted) is not list or not 1<=len(accepted)<=2 or any(type(v) is not int or v not in (1,2) for v in accepted):
                            raise ValueError('Negociação de contrato inválida')
                        version=adapter.settings.get('contract_version',1)
                        if version not in accepted:
                            if 1 in accepted and selected=='tucano':version=1
                            else:raise ValueError('Cliente precisa suportar contrato LLM 2')
                        body['contract_version']=version
                    if body.get('contract_version',adapter.settings.get('contract_version',1))==2:
                        result=await adapter.infer({**body,'text':text,'llm_model':selected},catalog)
                        if adapter.is_loaded() if hasattr(adapter, 'is_loaded') else bool(adapter.process and adapter.process.returncode is None and adapter.active_model):
                            residency["load_state"] = "ready"
                            residency["loaded_since"] = residency["loaded_since"] or time.time()
                        pid = adapter.process.pid if adapter.process and adapter.process.returncode is None else None
                        result.update(service='arandu-llm',catalog_entities=len(catalog['entities']),
                            queue_ms=(acquired-enqueued)*1000,
                            service_queue_ms=(service_acquired-enqueued)*1000,
                            inference_slot_wait_ms=slot_timings.get('inference_slot_wait_ms',0.0),
                            gateway_queue_ms=body.get('gateway_queue_ms'),
                            request_total_ms=(time.perf_counter()-received)*1000,
                            resident_policy=residency['resident_policy'],cold_start=residency['cold_start_last_request'],
                            available_memory_mb=_available_memory_mb(),
                            process_rss_mb=result.get('process_rss_mb') if result.get('process_rss_mb') is not None else _process_rss_mb(pid),
                            pid=pid)
                        return result
                    if selected!='tucano':raise ValueError('Contrato legado suporta somente Tucano')
                    if clearly_conversational(text, catalog):
                        result = await adapter.infer({**body, 'llm_model': KEY, 'decision': {}}, catalog)
                        result.update(retrieval={'ranking': [], 'retrieval': 'general_conversation'}, retrieval_ms=0,
                                      catalog_fingerprint=digest(catalog), catalog_entities=len(catalog['entities']), service='arandu-llm',
                                      service_queue_ms=(service_acquired-enqueued)*1000,
                                      inference_slot_wait_ms=slot_timings.get('inference_slot_wait_ms',0.0),
                                      request_total_ms=(time.perf_counter()-received)*1000,
                                      cold_start=residency['cold_start_last_request'])
                        return result
                    external = body.get("decision") or {}
                    resolved = resolve_device(text, catalog, body.get("context"))
                    external_ids = {r["entity_id"] for r in external.get("ranking", [])}
                    retrieval = external if external_ids and (resolved is None or resolved["entity_id"] in external_ids) else retrieve(text, catalog, body.get("context"))
                    retrieval = {**retrieval, "analysis": external.get("analysis") or decomposition(text, catalog, body.get("context")),
                                 "decision_status": external.get("decision_status"), "reason": external.get("reason"),
                                 "confidence": external.get("confidence")}
                    retrieval_ms = (time.perf_counter() - before) * 1000
                    result = await adapter.infer({**body, "llm_model": KEY, "decision": retrieval}, catalog)
                    result["retrieval"] = retrieval
                    result["retrieval_ms"] = retrieval_ms
                    result.update(catalog_fingerprint=digest(catalog), catalog_entities=len(catalog["entities"]), service="arandu-llm",
                                  service_queue_ms=(service_acquired-enqueued)*1000,
                                  inference_slot_wait_ms=slot_timings.get('inference_slot_wait_ms',0.0),
                                  request_total_ms=(time.perf_counter()-received)*1000,
                                  cold_start=residency['cold_start_last_request'])
                    return result
        task = asyncio.create_task(work())
        tasks.add(task)
        def completed(finished):
            residency['last_used'] = time.monotonic()
            tasks.discard(finished)
        task.add_done_callback(completed)
        try:
            async with asyncio.timeout(1800 if action in {'benchmark','autotune'} else 360 if action=='install' else 180):
                return web.json_response(await asyncio.shield(task))
        except TimeoutError:
            return web.json_response({"error": "Timeout; aguarde liberação do serviço"}, status=504)
    async def cleanup(app):
        idle = residency.get('idle_task')
        if idle:
            idle.cancel()
            await asyncio.gather(idle, return_exceptions=True)
        wt = residency.get("warmup_task")
        if wt and not wt.done():
            wt.cancel()
            try:
                await wt
            except BaseException:
                pass
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await adapter.unload()
        residency["load_state"] = "off" if residency["resident_policy"] == "OFF" else "unloaded"
    app.on_cleanup.append(cleanup)
    app.router.add_get("/status", status)
    app.router.add_post("/infer", infer)
    return app

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["serve", "install"])
    parser.add_argument("--models", type=Path, default=Path.home() / ".cache" / "arandu-ai-lab")
    parser.add_argument("--threads", type=int, choices=range(1, 65), default=2)
    parser.add_argument('--model',choices=MODELS,default='tucano')
    parser.add_argument('--contract-version',type=int,choices=(1,2),default=2)
    parser.add_argument('--engine',default='llama.cpp')
    parser.add_argument("--llama-server", default=os.environ.get("ARANDU_LLAMA_SERVER") or shutil.which("llama-server"))
    args = parser.parse_args()
    if args.command == "install":
        install(args.models,args.model)
    else:
        from aiohttp import web
        web.run_app(create_app(args.models, args.llama_server, args.threads,runtime_settings={'llm_model':args.model,'contract_version':args.contract_version,'llm_engine':args.engine}), host="127.0.0.1", port=PORT, access_log=None)

if __name__ == "__main__":
    main()
