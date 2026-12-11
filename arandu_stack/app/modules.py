"""One app, isolated module processes. Never passes HA credentials to children."""
from __future__ import annotations
import asyncio
import copy
import json
import os
from pathlib import Path
import signal
import sys
import math
import time
from urllib.parse import urlsplit
from settings import FIELDS, VOICE_ID, schema
from logs import LogStore

DEFAULTS = {
    'nlu': {'enabled': True, 'custom_phrases_enabled': True, 'max_input_chars': 512, 'session_ttl': 60, 'low_battery_threshold': 20},
    'wake': {'enabled': False, 'wake_word': 'alexa', 'threshold': .5, 'trigger_level': 1, 'refractory_seconds': 2.0},
    'stt': {'enabled': False, 'auto_download': False, 'stt_model': 'orukeet_int8', 'whisper_profile': 'normalize_only', 'model_variant': 'adapted', 'threads': 2,
            'resident_policy': 'RESIDENT',
            'padding_ms': 0, 'profile': 'full', 'debug_text': False, 'refresh_inventory': False,
            'lexical_enabled': True, 'closed_vocabulary': True, 'generic_weight': 7,
            'home_assistant_weight': 10, 'inventory_refresh_seconds': 0,
            'vad_enabled': False, 'vad_threshold': 0.50, 'vad_min_speech_ms': 180,
            'vad_min_silence_ms': 450, 'vad_pre_roll_ms': 300, 'vad_post_roll_ms': 200,
            'high_pass_filter': False, 'noise_suppression': False, 'ns_level': 1,
            'auto_gain_control': False, 'agc_gain_db': 0.0, 'echo_cancellation': False,
            'nemotron_streaming_profile': 'balanced'},
    'decision': {'enabled': False, 'auto_download': False, 'threads': 2, 'threshold': .8, 'min_margin': .08, 'algorithm': 'structured-v3', 'model':'e5-small', 'backend':'cpu', 'resident_policy': 'RESIDENT', 'auto_resolve_level': 'conservative'},
    'llm': {'enabled': False, 'auto_download': False, 'threads': 2, 'context_size': 4096, 'max_tokens': 384, 'temperature': 0.0, 'llm_model':'tucano', 'contract_version':2, 'resident_policy': 'LAZY', 'llm_engine':'llama.cpp','llm_fallback_engine':'off','llm_device':'cpu','llm_preset':'custom','llm_batch_size':2048,'llm_micro_batch_size':512,'llm_gpu_layers':0,'llm_kv_cache_type':'f16','llm_prompt_cache':False,'llm_tensor_repacking':False,'llm_speculative_mode':'off','llm_ram_limit_mb':0,'llm_vram_limit_mb':0,'llm_keep_alive_seconds':0},
    'tts': {'enabled': False, 'voice': 'pt_BR-arandu-medium', 'auto_download': False, 'max_chars': 3000,
            'resident_policy': 'RESIDENT',
            'cpu_threads': 2, 'pocket_enabled': False, 'pocket_preload': False,
            'pocket_threads': 2, 'pocket_fallback': False, 'fallback_voice': 'pt_BR-faber-medium',
            'remote_fallback': False, 'remote_url': '', 'remote_token': '', 'hf_token': '', 'log_level': 'INFO'},
}
for _key in ('decision', 'llm', 'tts'):
    DEFAULTS[_key]['queue_limit'] = 4
DEFAULTS['stt']['max_clients'] = 16
DEFAULTS['tts']['piper_thread_budget'] = False
PORTS = {'nlu': 11555, 'wake': 10400, 'stt': 10350, 'tts': 10212, 'decision': 11557, 'llm': 11558}

def validate_options(key, options, data=Path('/data')):
    if key == 'tts' and isinstance(options, dict) and 'preload' in options:
        options = dict(options)
        legacy_preload = options.pop('preload')
        if type(legacy_preload) is not bool:
            raise ValueError('Valor inválido: preload')
        if 'resident_policy' not in options:
            v = str(options.get('voice', DEFAULTS['tts']['voice']))
            if v.startswith('pocket-'):
                options['resident_policy'] = 'RESIDENT' if options.get('pocket_preload', False) else 'LAZY'
            else:
                options['resident_policy'] = 'RESIDENT' if legacy_preload else 'LAZY'
    if key not in DEFAULTS or not isinstance(options, dict) or set(options) - set(DEFAULTS[key]):
        raise ValueError('Módulo ou opção desconhecida')
    for name, value in options.items():
        expected = DEFAULTS[key][name]
        if isinstance(expected, bool):
            valid = type(value) is bool
        elif isinstance(expected, int):
            valid = type(value) is int and 0 <= value <= 86400
        elif isinstance(expected, float):
            valid = type(value) in (float, int) and math.isfinite(value)
        else:
            valid = isinstance(value, str) and len(value) <= 1024 and not any(ord(c) < 32 for c in value)
        if not valid:
            raise ValueError('Valor inválido: ' + name)
        if name in {'threads', 'cpu_threads', 'pocket_threads'}:
            limit = 64 if key == 'llm' and name == 'threads' else 4
            if not 1 <= value <= limit:
                raise ValueError(f'Threads deve ficar entre 1 e {limit}')
        if name == 'trigger_level' and not 1 <= value <= 20:
            raise ValueError('Trigger level deve ficar entre 1 e 20')
    merged = {**DEFAULTS[key], **options}
    if key=='llm' and merged['contract_version']==1 and merged['llm_model']!='tucano':
        raise ValueError('Contrato legado exige Tucano')
    if key == 'llm' and merged.get('resident_policy') not in {'RESIDENT', 'LAZY', 'OFF'}:
        raise ValueError('Política de RAM do LLM inválida')
    if key == 'llm':
        if merged.get('llm_engine') not in {'llama.cpp','ik_llama.cpp','bitnet','pithos','prism','openvino'}:
            raise ValueError('Engine LLM inválida ou indisponível (Strata não é selecionável)')
        if merged.get('llm_micro_batch_size', 512) > merged.get('llm_batch_size', 2048):
            raise ValueError('Micro batch não pode exceder batch size')
        if merged.get('llm_device') == 'cpu' and merged.get('llm_gpu_layers'):
            raise ValueError('GPU layers exige dispositivo GPU/híbrido')
        if merged.get('llm_tensor_repacking') and (merged.get('llm_engine') not in {'ik_llama.cpp','bitnet'} or merged.get('llm_device') != 'cpu'):
            raise ValueError('Tensor repacking só existe no ik_llama.cpp/BitNet em CPU-only')
        if merged.get('contract_version') == 1 and merged.get('llm_engine') != 'llama.cpp':
            raise ValueError('Contrato legado só suporta llama.cpp')
        if merged.get('llm_fallback_engine') == merged.get('llm_engine'):
            raise ValueError('A engine alternativa deve ser diferente da principal')
        if merged.get('contract_version') == 1 and merged.get('llm_fallback_engine') != 'off':
            raise ValueError('Engine alternativa exige contrato LLM v2')
    if key == 'stt' and merged.get('resident_policy') not in {'RESIDENT', 'LAZY', 'OFF'}:
        raise ValueError('Política de RAM do STT inválida')
    if key == 'tts' and merged.get('resident_policy') not in {'RESIDENT', 'LAZY', 'OFF'}:
        raise ValueError('Política de RAM do TTS inválida')
    for row in schema(key, merged, data):
        value = merged[row['id']]
        if row['type'] == 'number' and (value < row['min'] or value > row['max']):
            raise ValueError(row['label'] + ': valor fora do intervalo')
        if row['type'] == 'select' and row['id'] not in {'voice', 'fallback_voice'} and value not in {choice[0] for choice in row['choices']}:
            raise ValueError(row['label'] + ': opção inválida')
    if key == 'tts':
        if any(not VOICE_ID.fullmatch(merged[name]) for name in ('voice', 'fallback_voice')):
            raise ValueError('Identificador de voz inválido')
        if merged['fallback_voice'].startswith('pocket-'):
            raise ValueError('A voz de reserva deve usar Piper')
        if merged['voice'].startswith('pocket-') and not merged['pocket_enabled']:
            raise ValueError('Habilite Pocket TTS para selecionar uma voz Pocket')
        if merged['remote_url']:
            address = urlsplit(merged['remote_url'])
            if address.scheme not in {'http', 'https'} or not address.hostname or address.username or address.password:
                raise ValueError('Use um endereço HTTP/HTTPS; informe credenciais no campo de token')
        if merged['remote_fallback'] and not merged['remote_url']:
            raise ValueError('Informe o endereço do servidor remoto para habilitar esse fallback')
    # stt_model choices come from the shared settings schema; old configs retain FastConformer.
    if key == 'stt' and (merged['model_variant'] not in {'adapted', 'original'} or merged['padding_ms'] not in {0,100,200,300} or merged['profile'] not in {'raw','normalize_only','acoustic_only','fuzzy_only','inventory_only','full','legacy_full'}):
        raise ValueError('Perfil STT inválido')
    if key == 'tts' and merged['log_level'] not in {'INFO', 'DEBUG', 'WARNING', 'ERROR'}:
        raise ValueError('Log level inválido')
    return merged

class ModuleManager:
    def __init__(self, data, local=False, journal=None):
        self.data = data
        self.local = local
        self.file = data / 'modules.json'
        self.processes = {}
        self.logs = {}
        self.watchers = {}
        self.config = copy.deepcopy(DEFAULTS)
        self.journal = journal or LogStore(data, lambda: self.config)
        self.stopping = set()
        self.failures = {}
        self.lock = asyncio.Lock()
        self.health = {}
        self.recovery = {}
        self.monitor_task = None
        self.closing = False
        self.cpu_samples = {}
        self.llm_policy_file=data/'llm-policy.json'
        self.llm_profiles={}
        self.decision_model_file=data/"decision-model-policy.json"
        needs_save=False
        self.decision_policy_file = data/'decision-policy.json'
        decision_algorithm = None
        if self.decision_policy_file.exists():
            try:
                policy = json.loads(self.decision_policy_file.read_text(encoding='utf-8'))
                if type(policy) is not dict or policy.get('version') != 1 or policy.get('algorithm') not in {'baseline-v2','structured-v3'}:
                    raise ValueError('Política Decision inválida')
                decision_algorithm = policy['algorithm']
            except (ValueError, TypeError, OSError):
                decision_algorithm = 'baseline-v2'
                self.failures['decision'] = 'Política Decision inválida; compatibilidade ativa. Salve o algoritmo para recuperar.'
        if self.file.exists():
            document = json.loads(self.file.read_text(encoding='utf-8'))
            if not isinstance(document, dict):
                raise ValueError('Configuração de módulos inválida')
            migrated = document.get('version') != 2
            stored = document if migrated else document.get('modules')
            if not isinstance(stored, dict) or set(stored) - set(DEFAULTS):
                raise ValueError('Configuração de módulos inválida')
            for key, options in stored.items():
                # Preserve pre-multimodel installations; only new installations change default.
                if key == 'stt' and 'stt_model' not in options:
                    options = {**options, 'stt_model': 'fastconformer'}
                if key == 'tts' and 'resident_policy' not in options:
                    v = str(options.get('voice', 'pt_BR-arandu-medium'))
                    if v.startswith('pocket-'):
                        inferred = 'RESIDENT' if options.get('pocket_preload', False) else 'LAZY'
                    else:
                        inferred = 'RESIDENT' if options.get('preload', True) else 'LAZY'
                    options = {**options, 'resident_policy': inferred}
                if migrated and key == 'tts' and options.get('voice') == 'pt_BR-faber-medium':
                    options = {**options, 'voice': 'pt_BR-arandu-medium'}
                self.config[key] = validate_options(key, options, self.data)
            if migrated:
                backup = self.file.with_name('modules-v1-backup.json')
                if not backup.exists():
                    backup.write_bytes(self.file.read_bytes())
                if decision_algorithm:
                    self.config['decision']['algorithm'] = decision_algorithm
                needs_save=True
        if decision_algorithm:
            self.config['decision']['algorithm'] = decision_algorithm
        if self.decision_model_file.exists():
            try:
                policy=json.loads(self.decision_model_file.read_text(encoding='utf-8'))
                if type(policy) is not dict or policy.get('version')!=1 or set(policy)!={'version','model','backend'}:raise ValueError('Política Decision inválida')
                self.config['decision']=validate_options('decision',{**self.config['decision'],**{k:policy[k] for k in ('model','backend')}},data)
            except (ValueError,TypeError,OSError):
                self.config['decision'].update(model='e5-small',backend='cpu')
                self.failures['decision']='Seleção Decision inválida; E5 Small/CPU recuperado. Salve para recuperar.'
        if self.llm_policy_file.exists():
            try:
                try:
                    from .model_registry import model_ids, resolve_legacy_id
                except ImportError:
                    from model_registry import model_ids, resolve_legacy_id
                allowed_llm = model_ids('llm', downloadable_only=True)
                policy=json.loads(self.llm_policy_file.read_text(encoding='utf-8'))
                if (type(policy) is not dict or policy.get('version')!=1 or resolve_legacy_id(policy.get('llm_model')) not in allowed_llm
                        or type(policy.get('contract_version')) is not int or policy['contract_version'] not in (1,2)
                        or type(policy.get('profiles')) is not dict or {resolve_legacy_id(k.split('@')[0]) for k in policy['profiles']}-allowed_llm):
                    raise ValueError('Política LLM inválida')
                for model,profile in policy['profiles'].items():
                    if type(profile) is not dict or set(profile)-{'threads','context_size','max_tokens','temperature'}:
                        raise ValueError('Perfil LLM inválido')
                    checked=validate_options('llm',{**self.config['llm'],**profile},data)
                    self.llm_profiles[resolve_legacy_id(model.split('@')[0]) + ('@'+model.split('@',1)[1] if '@' in model else '')]={k:checked[k] for k in ('threads','context_size','max_tokens','temperature')}
                resolved_model = resolve_legacy_id(policy['llm_model'])
                if policy['contract_version']==1 and resolved_model!='tucano':raise ValueError('Contrato legado exige Tucano')
                self.config['llm'].update(llm_model=resolved_model,contract_version=policy['contract_version'])
                self.config['llm'].update(self.llm_profiles.get(resolved_model,{}))
            except (ValueError,TypeError,OSError):
                self.llm_profiles={}
                self.config['llm'].update(llm_model='tucano',contract_version=1)
                self.failures['llm']='Política LLM inválida; Tucano/contrato legado ativo. Salve para recuperar.'
        if needs_save:self.save()

    def installed(self, key):
        return Path('/usr/bin/local-nlu').is_file() if key == 'nlu' else Path(f'/opt/venvs/{key}/bin/python').is_file()

    def save(self):
        self.data.mkdir(parents=True, exist_ok=True)
        compatible = copy.deepcopy(self.config)
        model=compatible['llm'].pop('llm_model');version=compatible['llm'].pop('contract_version')
        profile={k:compatible['llm'][k] for k in ('threads','context_size','max_tokens','temperature')};self.llm_profiles[model]=profile;self.llm_profiles[f"{model}@{compatible['llm'].get('llm_engine','llama.cpp')}"]=profile
        llm_temp=self.llm_policy_file.with_suffix('.tmp')
        llm_temp.write_text(json.dumps({'version':1,'llm_model':model,'contract_version':version,'profiles':self.llm_profiles})+'\n',encoding='utf-8')
        llm_temp.replace(self.llm_policy_file)
        decision_model=compatible['decision'].pop('model');decision_backend=compatible['decision'].pop('backend')
        decision_temp=self.decision_model_file.with_suffix('.tmp')
        decision_temp.write_text(json.dumps({'version':1,'model':decision_model,'backend':decision_backend})+'\n',encoding='utf-8')
        decision_temp.replace(self.decision_model_file)
        algorithm = compatible['decision'].pop('algorithm')
        policy_temp = self.decision_policy_file.with_suffix('.tmp')
        policy_temp.write_text(json.dumps({'version':1,'algorithm':algorithm})+'\n',encoding='utf-8')
        policy_temp.replace(self.decision_policy_file)
        temp = self.file.with_suffix('.tmp')
        temp.write_text(json.dumps({'version': 2, 'modules': compatible}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temp.replace(self.file)

    async def status(self, key):
        if key not in DEFAULTS:
            raise ValueError('Módulo desconhecido')
        process = self.processes.get(key)
        running = bool(process and process.returncode is None)
        return {'id': key, 'installed': self.installed(key), 'state': 'started' if running else ('error' if key in self.failures or process and self.config[key]['enabled'] else 'stopped'),
                'runtime': self.health.get(key, {'state':'loading' if running else 'off','rss_mb':None,'cpu_percent':None}),
                'recovery_attempts':self.recovery.get(key,{}).get('attempts',0),
                'enabled': self.config[key]['enabled'], 'options': dict(self.config[key]),
                'last_error': self.journal.redact(self.failures.get(key, '')),
                'port': PORTS[key], 'exit_code': process.returncode if process else None,
                'slug': ('Wyoming conjunto · porta 10212 · recarregue a integração ao ativar um novo módulo' if key in {'stt', 'tts', 'wake'} else 'Módulo interno · porta ' + str(PORTS[key])), 'schema': schema(key, self.config[key], self.data)}

    async def configure(self, key, options):
        if key not in DEFAULTS:
            raise ValueError('Módulo desconhecido')
        # enabled is controlled only by start/stop so persisted state matches lifecycle.
        base={**self.config[key]}
        if key=='llm' and options.get('llm_model',base['llm_model'])!=base['llm_model']:
            base.update(self.llm_profiles.get(f"{options['llm_model']}@{options.get('llm_engine',base.get('llm_engine','llama.cpp'))}",self.llm_profiles.get(options['llm_model'],{})))
        merged = validate_options(key, {**base, **options}, self.data)
        if merged['enabled'] != self.config[key]['enabled']:
            raise ValueError('Use Ativar/Desativar para mudar enabled')
        if key == 'stt':
            backup = self.data / 'stt-last-good.json'
            if not backup.exists():
                self.data.mkdir(parents=True, exist_ok=True)
                staged = backup.with_suffix('.tmp')
                staged.write_text(json.dumps(self.config[key]), encoding='utf-8')
                staged.replace(backup)
        self.config[key] = merged
        self.save()
        self.journal.event(key, 'Configurações salvas; reinicie o módulo para aplicar.')

    async def start(self, key, persist=True):
        if key not in DEFAULTS:
            raise ValueError('Módulo desconhecido')
        if not self.installed(key):
            self.failures[key] = 'Runtime não instalado.'
            self.journal.event(key, 'Runtime não instalado; não foi possível iniciar.', error=True)
            raise ValueError('Runtime não instalado neste ambiente; instale o app Arandu Assistant')
        current = self.processes.get(key)
        if current and current.returncode is None:
            return
        directory = self.data / 'modules' / key
        directory.mkdir(parents=True, exist_ok=True)
        worker_options={**self.config[key]}
        if key=='llm':
            profiles=copy.deepcopy(self.llm_profiles)
            prof={k:self.config[key][k] for k in ('threads','context_size','max_tokens','temperature')};profiles[self.config[key]['llm_model']]=prof;profiles[f"{self.config[key]['llm_model']}@{self.config[key].get('llm_engine','llama.cpp')}"]=prof
            worker_options['profiles']=profiles
        (directory / 'options.json').write_text(json.dumps(worker_options), encoding='utf-8')
        environment = {k: v for k, v in os.environ.items() if k not in {'SUPERVISOR_TOKEN','HASSIO_TOKEN','HA_TOKEN','HASS_TOKEN','HF_TOKEN'}}
        environment.update(ARANDU_MODULE_DATA=str(directory), OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2',
            MKL_NUM_THREADS='2', NUMEXPR_NUM_THREADS='1', TOKENIZERS_PARALLELISM='false')
        if key in {'decision', 'llm'}:
            environment.update(ARANDU_INFERENCE_LOCK=str(self.data / 'intelligence.lock'),
                               OMP_NUM_THREADS=str(self.config[key]['threads']),
                               OPENBLAS_NUM_THREADS=str(self.config[key]['threads']),
                               MKL_NUM_THREADS=str(self.config[key]['threads']),
                               OMP_WAIT_POLICY='PASSIVE', KMP_BLOCKTIME='0')
        if key == 'decision':
            environment['ARANDU_DECISION_RESIDENCY'] = str(self.config['decision'].get('resident_policy', 'RESIDENT'))
        if key == 'llm':
            environment['ARANDU_LLM_RESIDENCY'] = str(self.config['llm'].get('resident_policy', 'LAZY'))
        if key == 'stt':
            environment.update(
                ARANDU_STT_RESIDENCY=str(self.config['stt'].get('resident_policy', 'RESIDENT')),
                OMP_NUM_THREADS=str(self.config[key]['threads']),
                MKL_NUM_THREADS=str(self.config[key]['threads']),
                OMP_WAIT_POLICY='PASSIVE',
            )
        if key == 'tts':
            environment['ARANDU_TTS_RESIDENCY'] = str(self.config['tts'].get('resident_policy', 'RESIDENT'))
        if key == 'stt' and self.config[key].get('refresh_inventory') and os.environ.get('SUPERVISOR_TOKEN'):
            environment['SUPERVISOR_TOKEN'] = os.environ['SUPERVISOR_TOKEN']
        command = ['/usr/bin/local-nlu', 'serve', '--listen', '0.0.0.0:11555'] if key == 'nlu' else [f'/opt/venvs/{key}/bin/python', '/opt/assistant/module_worker.py', key]
        self.journal.event(key, 'Iniciando módulo.')
        log = self.journal.path(key).open('ab')
        previous_log = self.logs.pop(key, None)
        if previous_log:
            previous_log.close()
        self.logs[key] = log
        try:
            self.processes[key] = await asyncio.create_subprocess_exec(*command, env=environment, stdout=log, stderr=log, start_new_session=True)
        except OSError as exc:
            self.failures[key] = str(exc)
            self.journal.event(key, 'Falha ao iniciar processo: ' + str(exc), error=True)
            raise
        process = self.processes[key]
        self.failures.pop(key, None)
        self.journal.event(key, 'Processo iniciado; PID ' + str(process.pid) + '.')
        async def reap_children():
            code = await process.wait()
            intentional = process.pid in self.stopping
            self.stopping.discard(process.pid)
            if not intentional and self.processes.get(key) is process:
                self.failures[key] = 'Processo encerrado; código ' + str(code) + '.'
            self.journal.event(key, 'Processo encerrado; código ' + str(code) + ('. Parada solicitada.' if intentional else '.'), error=code != 0 and not intentional)
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        self.watchers[key] = asyncio.create_task(reap_children())
        if persist:
            self.config[key]['enabled'] = True
            self.save()

    async def stop(self, key, persist=True):
        if key not in DEFAULTS:
            raise ValueError('Módulo desconhecido')
        process = self.processes.get(key)
        if process and process.returncode is None:
            self.stopping.add(process.pid)
            self.journal.event(key, 'Parada solicitada.')
            # Kill the process group as well: LLM workers may own a llama-server child.
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 15)
            except TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.wait()
        if persist:
            self.config[key]['enabled'] = False
            self.failures.pop(key, None)
            self.save()

    async def startup(self):
        if not self.local:
            for key, options in self.config.items():
                if options['enabled']:
                    try:
                        await self.start(key, persist=False)
                    except Exception as exc:
                        self.failures[key] = str(exc)
                        self.journal.event(key, 'Inicialização falhou: ' + str(exc), error=True)
            self.monitor_task = asyncio.create_task(self._monitor())

    async def _monitor(self):
        """Bounded crash recovery; observation never authorizes an HA action."""
        while not self.closing:
            for key in DEFAULTS:
                process = self.processes.get(key)
                if process and process.returncode is None:
                    def sample():
                        try:
                            import psutil
                            proc = psutil.Process(process.pid)
                            family = [proc,*proc.children(recursive=True)]
                            rss = sum(child.memory_info().rss for child in family)/1048576
                            cpu = sum(sum(child.cpu_times()[:2]) for child in family)
                            tick = time.monotonic()
                            previous = self.cpu_samples.get(process.pid)
                            self.cpu_samples[process.pid]=(tick,cpu)
                            return {'state':'running','rss_mb':rss,'cpu_percent':max(0,(cpu-previous[1])/(tick-previous[0])*100) if previous else None,
                                'available_memory_mb':psutil.virtual_memory().available/1048576,
                                'cpu_count':os.cpu_count(),'requested_threads':self.config[key].get('threads',self.config[key].get('cpu_threads',None))}
                        except Exception:
                            return {'state':'running','rss_mb':None,'cpu_percent':None}
                    self.health[key] = await asyncio.to_thread(sample)
                    try:
                        from aiohttp import ClientSession,ClientTimeout
                        ports={'nlu':(11555,'/health'),'stt':(11560,'/status'),'decision':(11557,'/status'),'llm':(11558,'/status'),'tts':(11559,'/api/status')}
                        if key in ports:
                            port,path=ports[key]
                            async with ClientSession(timeout=ClientTimeout(total=1),trust_env=False) as client:
                                async with client.get(f'http://127.0.0.1:{port}{path}',headers={'X-Arandu-Lab':'1','X-Arandu-UI':'1'},allow_redirects=False) as response:
                                    if response.status != 200:
                                        raise ValueError('health_failed')
                                    raw=bytearray()
                                    async for chunk in response.content.iter_chunked(8192):
                                        raw.extend(chunk)
                                        if len(raw)>65536:
                                            raise ValueError('health_size')
                                    status=json.loads(raw)
                            self.health[key]['state']='busy' if status.get('busy') or status.get('state')=='busy' else 'ready' if key in ('nlu','stt') or status.get('loaded') or status.get('active_model') or status.get('loaded_voice') else 'installed'
                        else:
                            from wyoming_gateway import describe_backend
                            status=await describe_backend(10400)
                            self.health[key]['state']='ready' if status.get('wake') else 'loading'
                    except Exception:
                        self.health[key]['state']='degraded'
                        self.health[key]['reason']='health_unavailable'
                    available = self.health[key].get('available_memory_mb')
                    if available is not None and available<256:
                        self.health[key]['state']='degraded'
                        self.health[key]['reason']='memory_pressure'
                elif self.config[key]['enabled'] and key in self.failures:
                    await self._recover(key)
                else:
                    self.health[key]={'state':'off','rss_mb':None,'cpu_percent':None}
            await asyncio.sleep(2)

    async def _recover(self,key):
        row=self.recovery.setdefault(key,{'attempts':0,'next':0})
        if self.closing or row['attempts']>=3 or time.monotonic()<row['next']:
            return
        row['attempts']+=1
        row['next']=time.monotonic()+(2,5,15)[row['attempts']-1]
        async with self.lock:
            if not self.config[key]['enabled'] or self.closing:
                return
            try:
                await self.start(key,persist=False)
            except Exception:
                self.journal.event(key,'Recuperação falhou; tentativas limitadas a três.',error=True)

    async def close(self):
        self.closing = True
        if self.monitor_task:
            self.monitor_task.cancel()
            await asyncio.gather(self.monitor_task,return_exceptions=True)
        for key in DEFAULTS:
            await self.stop(key, persist=False)
        for log in self.logs.values():
            log.close()
        await asyncio.gather(*self.watchers.values(), return_exceptions=True)
