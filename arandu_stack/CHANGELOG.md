# 12.0.1 — Seleção completa do Nemotron 3.5 PT-BR INT4 no App e AI Lab (2026-12-13)

- **Registro no App Arandu Stack (`settings.py`, `stt_lab.py`, `lab_worker.py`):** Adicionado `nemotron_ptbr_int4` às opções de `stt_model` em `FIELDS['stt']` (desbloqueando seleção pela dashboard WebUI e aplicação em produção via `validate_options` / `stt/apply`), além de timeout e parâmetros explícitos no worker do STT Lab.
- **Painel AI Lab (`ai_lab_panel.js`):** Adicionado `nemotron_ptbr_int4` ao seletor de motor STT na aba principal do AI Lab.
- **Sincronização de versão (`12.0.1`):** Atualizados juntos o app (`arandu_stack/config.yaml`, `APP_VERSION`), a integração HACS (`custom_components/local_nlu/manifest.json` + mirror) e o painel (`PANEL_VERSION`).

# 12.0.0 — LLM multi-backend (2026-12-11)

- **Engines de inferência local (LLM 3.0.0):** interface comum e registo de engines com seleção explícita (sem AUTO nem fallback silencioso): llama.cpp (referência, padrão inalterado), ik_llama.cpp, BitNet apenas via ik_llama.cpp `iq2_bn_r4`, Pithos, Prism/Bonsai e OpenVINO GenAI experimentais; Strata documentado como inviável no hardware-alvo, sem adaptador fictício.
- **Hardware e presets:** deteção CPU/flags/RAM/NUMA/GPU/VRAM/CUDA e presets AVX2 legacy, modern, low latency, throughput, low VRAM, Pascal, híbrido, multi-GPU e custom; o Skylake cliente do i5-6500T não ativa AVX-512/VNNI/AMX.
- **Painel:** configuração de engine/dispositivo/preset/batch/KV/prompt cache/repacking/speculative/limites/keep-alive, indicadores de engines e hardware, perfis por (modelo, engine) e LLM Benchmark Lab com auto-tuning apenas recomendatório.
- **Resiliência e medições:** fallback explícito e identificado, cancelamento de geração, keep-alive e monitoramento periódico de RAM e VRAM NVIDIA para subprocessos. O monitor não é teto rígido; OpenVINO em processo recusa limites. O benchmark mede TTFT via streaming quando suportado e compara configurações efetivamente executadas.
- **Registos de modelos:** serviço como fonte canónica; catálogo do painel e registo unificado espelham `compatible_engines`. Inclui Bonsai 1.7B Q1_0 e Qwen3 0.6B OpenVINO INT4 com revisão e hashes pinados. O OpenVINO foi exercitado em CPU com saída JSON estruturada neste ambiente; GPU Intel, hardware alvo, execução Prism e qualidade PT-BR ainda não foram validados.
- **Validação:** testes unitários/integração com mocks nesta VM; benchmarks e validação em i5-6500T, Xeon+GTX 1650/P100 e Home Assistant real ficam pendentes — nenhum resultado simulado é apresentado como real.

# 11.4.9 — Correções pro STT e feedback de cancelamento (2026-12-08)

- **Cancelamento no meio da frase (`voice_controls.py`):** "cancela"/"cancelar" (e "cancel", forma do ASR) em qualquer posição da transcrição cancela a execução em curso; antes só funcionava sozinho ou no fim da frase. Cancelamentos com escopo ("cancela o timer/alarme") continuam na gramática NLU; "abre/fecha a cancela" (portão) e "não cancela" (negação) não disparam o cancelamento global.
- **Feedback falado ao cancelar (`contextual_runtime.py`):** o cancelamento agora responde "Cancelado." (antes era mudo — a reprodução parava e nada era dito). Quando a parada da reprodução é tentada e falha, responde "Não consegui parar a reprodução.".
- **Corretor STT (`decoder.py`, `asr_confusions.json`):** "cancel" → "cancela"; a isenção de aliases no vocabulário aberto restaura ainda as correções curadas ("ventulador", "temperatua") em produção.
- **Versões:** NLU `0.7.2`, STT `4.2.1`, integração `11.4.9`. Validação no Home Assistant real pendente. Detalhes em `STT-CANCEL-FEEDBACK-2026-12-08.md`.

# 11.4.8 — Consolidação STT, auditoria NLU e Nemotron 3.5 PT-BR (2026-12-08)

- **Corretor ortográfico STT (`arandu_stt` — PR #31 + revisão):** Rejunção de verbos partidos (`desde liga` -> `desliga`, `des liga`, `a paga`, etc.) e `te ve` -> `TV` (inclusive em fim de frase como `liga a te ve`) com gating de posição de comando/verbo anterior; desacoplamento das constantes em `contextual_lexical/split_constants.py` (removendo dependência transitiva de `rapidfuzz.process` no carregamento do servidor); deduplicação de ações adjacentes restrita a duplicações reais (`liga liga`, `desliga liga`) com alvo para não colapsar `liga desliga`.
- **Auditoria e hardening NLU (`arandu_nlu` / `local_nlu` — PR #32 + revisão):** Motor Rust `0.7.2` com correções de UTF-8/normalização/resolução; preservação de `intent` no pipeline V5, validação de permissões/busca Music Assistant, proteção anti-duplicação mantida após efeitos parciais em `contextual_runtime.py`, contabilização completa de alvos não alcançados em timeout de `announcement_delivery.py` e sincronização integral entre `custom_components/local_nlu` e o mirror Docker.
- **Backend experimental Nemotron 3.5 PT-BR INT4 (`arandu_stt` — PR #33 + revisão):** Adicionado `nemotron_ptbr_int4` como opção experimental opt-in (mantendo `orukeet_int8` como padrão), com `chunk_ms` isolado apenas para o backend Nemotron e restrito a `560` ms na configuração/CLI, registro atualizado no AI Lab (`ai_lab.py`, `stt_lab_panel.js`), contagens de catálogo atualizadas e rollback seguro em primeira instalação (`scripts/deploy-nemotron-minipc.sh`).

# 11.4.7 — AEC WebRTC sem far-end no Wyoming STT (`audio_processor.py`) (2026-11-16)

- **Correção de `ValueError: far is required when echo_cancellation is enabled` (`audio_processor.py`):** Quando `echo_cancellation=True` está habilitado nas configurações mas o fluxo Wyoming não fornece referência acústica `far_end_pcm`, o `AudioProcessor` nativo passa a operar com `echo_cancellation=False` (mantendo HPF/NS/AGC ativos e `aec_active=False` no diagnóstico) e só ativa AEC nativo quando `far_end_pcm` está presente, inclusive preenchendo `far` zerado no `flush()`.
- **Smoke test Docker (`scripts/docker_smoke_test.py`):** Teste do `pywebrtc_audio` nativo atualizado para exercitar `echo_cancellation=True` sem `far_end_pcm`.

# 11.4.6 — Correção do pipeline WebRTC AudioProcessor (`pywebrtc_audio.process`) (2026-11-16)

- **Correção de `AttributeError: 'AudioProcessor' object has no attribute 'process_stream'` (`audio_processor.py`):** Atualizado `AudioProcessor._process_native_frame()` para invocar a API real do `pywebrtc_audio` (`self._native.process(frame)` / `self._native.process(frame, far_frame)`), corrigindo a falha em `[stage=preprocess]` durante a captura Wyoming no Home Assistant.
- **Validação real em container (`scripts/docker_smoke_test.py`):** Adicionada verificação executável de `AudioProcessor.process_pcm16()` + `flush()` com `pywebrtc_audio` nativo no smoke test Docker.

# 11.4.5 — Diagnóstico explícito de falhas Wyoming STT (`stt_failure` vs `stt_busy`) (2026-11-16)

- **Diagnóstico de `stt_failure` no STT de produção (`arandu_stt/rootfs/src/arandu_stt/server.py`):** Exceções na etapa `AudioStop` agora registram o estágio exato (`preprocess`, `vad`, `recognize`, `lexical`), o tipo e o resumo sanitizado da exceção diretamente no evento `Error` retornado ao Home Assistant e em `last_infer_error` no `/status` (`11560`).
- **Separação de concorrência (`SttBusyError` / `stt_busy`):** `Engine.recognize()` passa a emitir `SttBusyError` (`code='stt_busy'`) quando o lock de inferência está ocupado, evitando mascarar concorrência como `stt_failure`.

# 11.4.4 — AI Lab STT: Persistência residente, governança de memória e otimização whisper.cpp (2026-11-16)

- **Sessão persistente no AI Lab STT (`lab_worker.py`, `stt_lab.py`, `server.py`, `ai_lab.py`, `stt_lab_panel.js`):** Adicionado modo servidor persistente (`--serve`) gerenciado pelo `STTLab` com no máximo 1 modelo residente em RAM (`unloaded`, `loading`, `resident`, `warming`, `ready`, `inferring`, `error`), retenção configurável (`0`, `300s`, `900s`, `1800s`, permanente), botões **Carregar modelo**, **Aquecer modelo** e **Descarregar modelo**, modos `warm` / `cold` / `warmup_benchmark` e rotas `GET /api/stt/session` e `POST /api/stt/{load,warmup,unload}`, mantendo o STT de produção (`11560`/`10350`) totalmente isolado.
- **Governança de memória e diagnóstico real de OOM (`memory_budget.py`, `nemotron_unified_backend.py`):** Substituído o bloqueio fixo em 4608 MiB por políticas `auto` (80% da RAM efetivamente disponível = `min(host_available, cgroup_headroom)`), `custom` (MiB manual) e `none` (desativa o teto interno mantendo segurança pré-carga/SO), com distinção estruturada entre `internal_limit_exceeded`, `cgroup_limit_exceeded`, `kernel_oom`, `runtime_alloc_error` e `model_load_failed`.
- **Otimização e quantização whisper.cpp (`Dockerfile`, `whisper_cpp_backend.py`, `model_catalog.py`, `backends.py`):** Build duplo `whisper-server` (AVX2/FMA/F16C padrão + fallback SSE4.2 `/usr/local/bin/whisper-server-portable` via `/proc/cpuinfo`), suporte aos modelos quantizados oficiais (`whisper_cpp_small_q8_0`, `whisper_cpp_small_q5_1`, `whisper_cpp_medium_q8_0`, `whisper_cpp_medium_q5_0`) com SHA-256 pinado, e instrumentação separada (`wav_encode_ms`, `http_roundtrip_ms`, `server_processing_ms`, `decode_ms`, `end_to_end_ms`).
- **Métricas completas no AI Lab (`lab_worker.py`, `stt_lab_panel.js`):** Separação estrita de `cold_load_ms` (`0.0` em reuso residente), `warmup_ms`, `inference_ms` (P50/P95/min/méd/máx/DP), `ram_initial_mb`/`ram_peak_mb`/`ram_final_mb`, `cpu_time_ms`/`cpu_percent` e exportação CSV/JSON atualizada.

# 11.4.3 — Progresso visível de download STT e desbloqueio de reinstalação após erro (2026-11-16)

- **Progresso de download ao vivo (`model_catalog.py`, `stt_lab.py`, `app.js`, `stt_lab_panel.js`):** Emitido progresso inicial imediato (`0%`, fase `"Conectando à origem..."`), velocidade (`speed_mbps`) e limpeza de `incomplete`/`error` transitórios enquanto o download está ativo (incluindo FastConformer adaptado). A dashboard principal (`app.js`) e o painel do AI Lab (`stt_lab_panel.js`) exibem barra `<progress>`, percentual, MB baixados/totais, velocidade e fase atual (download ou verificação SHA-256).
- **Botão de reinstalação desbloqueado em erro (`stt_lab.py`, `app.js`, `stt_lab_panel.js`):** Modelos não instalados, incompletos ou com erro não são mais sobrescritos para `state="loading"` quando o serviço STT está inicializando, exibindo **`Verificar / reinstalar`** habilitado sempre que houver erro ou instalação incompleta.

# 11.4.2 — Correção da sondagem de runtimes STT e runtime isolado NVIDIA Nemotron Unified ASR 0.6B (2026-11-16)

- **Detecção de runtimes via subprocesso (`model_catalog.py`, `phonon_backend.py`, `whisper_cpp_backend.py`, `stt_lab.py`):** Removidos imports ansiosos de `numpy` em nível de módulo que faziam o Python global (control plane sem `numpy`) reportar `MODEL_RUNTIME_UNAVAILABLE: No module named 'numpy'`. Implementada camada `probe_runtime_status()` com subprocesso explícito no interpretador alvo (`/opt/venvs/stt/bin/python`, `/opt/venvs/phonon/bin/python`, `/opt/venvs/nemotron/bin/python` + executável `whisper-server` / `libtranscribe.so`), timeout, cache curto com invalidação automática em `install`/`remove`/`apply` e separação estruturada entre `runtime_status` (`runtime_ready`, `runtime_missing`, `dependency_missing`, `dependency_conflict`, `timeout`), `weights_status` (`model_not_installed`, `model_corrupted`, `model_ready`) e `load_status` (`unloaded`, `loading`, `model_ready`, `model_load_failed`, `oom`, `timeout`), sem confundir pesos não baixados com runtime indisponível.
- **Runtime isolado NVIDIA NeMo (`requirements-nemotron.txt`, `arandu_stack/Dockerfile`, `arandu_stt/Dockerfile`, `scripts/check_dependencies.py`):** Adicionado `/opt/venvs/nemotron` (habilitado por padrão via `ENABLE_NEMOTRON_RUNTIME=1` com `--system-site-packages` reaproveitando `torch==2.9.1` CPU) com dependências reproduzíveis, `pip check` e verificação real de imports (`numpy`, `torch`, `soundfile`, `nemo.collections.asr.models.ASRModel`).
- **Worker persistente Nemotron e streaming honesto (`nemotron_unified_backend.py`, `backends.py`, `lab_worker.py`):** Worker JSON-RPC isolado em `--worker` com suporte a `health`, `load` (usando `TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1` após verificação SHA-256), `transcribe` (português fixo `target_lang="pt"`, curto-circuito sem alucinação para silêncio digital), `unload` e `shutdown`; suporte a modo `offline` e streaming em janelas com rótulo explícito `buffered_offline`, governança de RAM (`memory_limit_mb=4608` MiB), timeouts independentes de carga/inferência, detecção de OOM/SIGKILL, limpeza de árvore de processos/WAVs temporários e validação obrigatória com rollback em `apply()`.
- **AI Lab, testes e CI (`stt_lab_panel.js`, `app/static/app.js`, `docker_smoke_test.py`, `tests/test_nemotron_and_stt_runtimes.py`):** Dashboard separa badges de runtime, pesos e carga e exibe modo de inferência/carga fria/RAM; cobertura automatizada ampliada para 18 cenários de regressão e validação do payload `/api/stt/models` no smoke test Docker.

# 11.4.1 — Escopo espacial contextual, recuperação composicional NLU/Decision, esclarecimentos tipados e diálogo em múltiplos turnos (2026-11-16)

- **Escopo local de iluminação e cômodo confiável (`resolver.rs`, `grammar.rs`):** Comandos genéricos singulares e plurais sem área explícita (`desliga luz`, `desliga a luz`, `apaga as lâmpadas`) passam a operar estritamente na `origin_area` confiável de satélite/dispositivo sem expandir para toda a casa nem sofrer sombreamento por entidade literal `"Luz"` em outro cômodo, falhando com `missing_origin_area` quando a origem é `default`/`unknown`/`None`. Suporte ampliado para `todas as coisas da <área>` e `com exceção de ...`.
- **Recuperação composicional e contrato V5 / Decision (`grammar.rs`, `resolver.rs`, `progressive.rs`, `contract.rs`, `partial_reasoner.py`, `service.py`, `progressive_orchestrator.py`):** Recuperação composicional de fragmentos compostos (`liga o condicionado` → `Ar-condicionado`, sem equivalência indevida com `Termostato`), resolução de `command.area` tanto por nome quanto por `area_id`, aceitação de `action="decision_partial"` em `/infer` sem confirmação redundante para grounding determinístico de alvo/área, e correção do contrato JSON de `/v5/review` (`#[serde(default)]` em `Response` e `raw_score` opcional/higienizado).
- **Esclarecimentos específicos e preservação de segurança (`contextual_errors.py`, `contextual_runtime.py`, `safety.rs`, `semantic_context.py`, `typed_constraints.py`, `ai_lab.py`):** Introdução de `render_contextual_message` e `preserve_clarification=True` para preservar diagnósticos reais no ReSpeaker (`no_compatible_capability`, `target_limit`, `target_not_found`, citação da menção desconhecida e distinção de abstenção LLM vs. `semantic_safety_refusal`), mascaramento seguro de entidades com verbo (`Luz Não Desliga`) e paridade do AI Lab com `origin_area_source="satellite"`.
- **Diálogo contínuo e isolamento de sessões (`dialogue_coordinator.py`, `contextual_runtime.py`, `mod.rs`):** Preenchimento de slots com `PendingDialogue`/`PendingRequest` preservando alvo/ação/área em follow-ups curtos (`"ar condicionado"` → `"liga"`, `"a luz da mesa"` → `"apaga"`, correções `"não, a da varanda"`), continuidade segura entre wakes com novo `conversation_id` vinculada a usuário/satélite/geração/permissões/TTL e encerramento com `max_clarification_attempts` após 3 tentativas insuficientes.

# 11.4.0 — Runtime whisper.cpp (whisper_cpp_small e whisper_cpp_medium), benchmarks warm P50/P95 e métricas S/I/D (2026-11-14)

- **Runtime `whisper.cpp` em produção e AI Lab (`Dockerfile`, `whisper_cpp_backend.py`, `backends.py`, `model_catalog.py`, `models.json`):** Compilado `whisper.cpp` `v1.9.5` (commit `d1be6fde11ac6e0407606b4e42fe72d34add8037`) com `-DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_AVX512=OFF` (alinhado ao `llama.cpp`, habilitando `SSE4.2`, `AVX`, `AVX2`, `BMI2`, `FMA` e `F16C` sem `AVX-512`) instalando `/usr/local/bin/whisper-server` e `/usr/local/bin/whisper-cli`. Adicionados `whisper_cpp_small` (`ggml-small.bin`, SHA-256 e tamanho verificados) e `whisper_cpp_medium` (`ggml-medium.bin`, SHA-256 e tamanho verificados) mantendo integralmente os 12 modelos existentes (incluindo `whisper_small` no `faster-whisper`).
- **Idioma estritamente fixo em português (`pt`):** `whisper-server` executa vinculado a `127.0.0.1` com `--language pt`, `--max-context 0`, `--no-gpu`, `translate=false`, `detect_language=false`; validações explícitas rejeitam qualquer tentativa de tradução ou detecção automática no backend, worker, control plane e integração HA.
- **Benchmarks aquecidos, RSS da árvore de processos e cancelamento (`lab_worker.py`, `stt_lab.py`, `app/server.py`, `ai_lab.py`):** Adicionado suporte a `1/3/5/10` repetições com passe de aquecimento excluído das estatísticas (`cold_load_ms`, `min_ms`, `mean_ms`, `p50_ms`, `p95_ms`, `max_ms`, `stdev_ms`), contagem agregada de RAM da árvore de processos (`whisper-server` filho + worker), classificação estruturada de erros (`timeout`, `oom`, `not_installed`, `runtime_unavailable`, `cancelled`), progresso real de download em bytes/percentual e endpoint `POST /api/stt/cancel`.
- **Métricas de precisão e AI Lab (`stt_processing.py`, `stt_lab_panel.js`, `ai_lab_panel.js`, `app/static/app.js`):** Cálculo de substituições, inserções, deleções (S/I/D) em palavras e caracteres, Exact Match e aviso explícito `"Precisão não mensurável"` sem texto de referência; tabela comparativa ordenável (`WER`, `CER`, `P50`, `P95`, `RAM`), barra de progresso de download, selo `Idioma: Português — fixo`, botão cancelar e exportação JSON/CSV enriquecida.

# 11.3.9 — Correção de CI, registro idempotente do AI Lab, diagnóstico de versão e proteção estrutural do fast path (2026-11-13)

- **CI & Gate de Release (`.github/workflows/build.yml`, `tests/requirements-test.txt`):** Centralizadas as dependências de teste (incluindo `psutil==7.2.2` compatível com o runtime STT), incluídas as suítes `test_ai_lab_hotfix_regressions.py`, `test_llm_residency_integration.py` e `test_llm_conversation_delivery.py` no job `unit-tests`, adicionado o job obrigatório `ai-lab-browser-e2e` com Playwright/Chromium real (sem skip silencioso) e exigida aprovação de todos os jobs no `release-gate`.
- **Registro idempotente do painel (`ai_lab.py`):** Extraído `_register_or_update_panel()` e `_remove_panel_if_present()` para atualizar `arandu-ai-lab` quando o hash `?v=<versão>-<sha256>` muda sem lançar `ValueError: Overwriting panel arandu-ai-lab`, sem duplicar o WebSocket `local_nlu/ai_lab` ou caminhos estáticos e com rollback de tag em caso de falha inesperada.
- **Diagnóstico e alerta de frontend desatualizado (`ai_lab.py`, `ai_lab_panel.js`):** Exposto `backend_version`, `asset_hash` e `panel_tag` em `readiness`, `status` e `run`; painel exibe `AI Lab frontend`, `Backend` e `Asset hash`, atualiza custom element já registrado no mesmo documento e mostra o alerta `O painel carregado está desatualizado. Atualize o frontend do Arandu.` em caso de divergência.
- **Proteção do fast path somente leitura (`ai_lab.py`, `queries_set.py`):** Adicionado classificador estrutural `is_exclusively_read_query(text, catalog)` reutilizando `semantic_context`, `semantic_policy.json`, mascaramento de entidades e separação de cláusulas; consultas compostas, condicionais, negativas, de exclusão ou de escrita ignoram o fast path e seguem pela pipeline normal, mantendo modos isolados preservados. Corrigido suporte singular `qual` em `_QUERY_PREFIX_RE` (`queries_set.py`).
- **Documentação e métricas (`docs/TROUBLESHOOTING.md`, `tests/`):** Documentada a diferença entre `decode_tokens_per_second` e `end_to_end_tokens_per_second`, preservado `None`/`Indisponível` quando timings não estão presentes e expandidos os testes de regressão e E2E.

# 11.3.8 — Cache-busting do painel AI Lab, fast path de leitura antes do LLM, métricas separadas e layout mobile (2026-11-13)

- **Frontend / Cache-busting (`ai_lab.py`, `ai_lab_panel.js`):** Registro do painel `arandu-ai-lab` agora usa `module_url="/local_nlu_ai_lab/panel.js?v=<versão>-<hash>"` calculado por `_panel_asset_tag()`, re-registrando automaticamente quando o bundle muda e marcando `dataset.panelVersion="11.3.8"` para evitar cache obsoleto no HA Web e app Android.
- **Fast path de leitura autorizada (`ai_lab.py`):** No modo `pipeline`, consultas determinísticas de leitura (`evaluate_aggregated_light_query()` e `evaluate_queryset()`) executam antes de Decision/LLM sobre o `snapshot` autorizado, mantendo `stages.llm.status="skipped"` e nunca permitindo ações de escrita. Modos isolados (`nlu`, `decision`, `llm`) preservados.
- **Métricas LLM (`structured.py`, `ai_lab_panel.js`):** Separação explícita de filas (`gateway_queue_ms`, `service_queue_ms`, `inference_slot_wait_ms`), carga/integridade (`model_load_ms`, `integrity_check_ms`, `cold_start`), prefill/cache (`prompt_eval_ms`, `prompt_tokens`, `cached_prompt_tokens`, `cache_hit`), TTFT (`first_token_ms`) e decode (`decode_ms`, `decode_tokens_per_second` separado de `end_to_end_tokens_per_second`).
- **Layout mobile (`ai_lab_panel.js`):** Em `@media(max-width:850px)`, `#stages` passa para grid de 1 coluna (`grid-template-columns:1fr`) com `.stage` e `<pre>` legíveis e sem compressão lateral.
- **Testes reais de navegador (`test_ai_lab_browser_e2e.py`, `test_ai_lab_hotfix_regressions.py`):** Adicionada suíte Playwright com Chrome real (desktop autoplay bloqueado + botão manual `Tocar áudio` + cache-busting e viewport mobile Android `360x800` validando `#stages` em 1 coluna) e regressões do fast path e métricas.

# 11.3.7 — Hotfix AI Lab TTS, aplicação LLM LAZY, latência, isolamento de sessão e consultas HA reais (2026-11-13)

- **TTS do AI Lab (`ai_lab_panel.js`):** Separação entre estado de síntese (`idle`, `synthesizing`, `ready`, `synthesis_error`) e reprodução (`idle`, `playing`, `paused`, `blocked_by_browser`, `playback_error`). `NotAllowedError` no `play()` automático preserva o WAV sintetizado e habilita o botão manual `Tocar áudio` sem marcar erro de síntese ou re-sintetizar; adicionada validação de base64/Blob, revogação segura de object URLs e cancelamento de respostas obsoletas/desmontagem.
- **LLM LAZY & Residência (`arandu_llm/service.py`, `arandu_stack/app/server.py`):** Validação real de integridade dos pesos em disco (`model_path` / SHA-256) no modo `LAZY` sem forçar carga em RAM, expondo `weights_installed`, `weights_verified`, `runtime_available`, `model_loaded`, `model_ready` e `integrity_check_ms` com rollback em caso de pesos corrompidos ou ausentes.
- **Instrumentação, Cache de Prompt & Isolamento de Sessão (`structured.py`, `inference_slot.py`, `service.py`, `ai_lab_panel.js`):** Medição separada de `service_queue_ms`, `inference_slot_wait_ms`, `prompt_build_ms`, `prompt_eval_ms`, `decode_ms`, `first_token_ms`, `process_rss_mb`, `available_memory_mb` e `cache_hit`; suporte configurável a `cache_prompt` e isolamento de histórico conversacional por `(user_id, session_id)` com TTL, limpeza (`reset_session`) e toggle `Manter contexto nesta sessão de teste` no AI Lab (desativado por padrão em benchmarks).
- **Consultas de Estado Real no HA (`ai_lab.py`, `light_aggregation.py`):** Suporte a `"Qual luz está ligada?"` (listando nomes autorizados) e avaliação somente leitura de consultas (`query`, `history_query`, `light_aggregation`, `queryset`) no AI Lab sobre estados vivos autorizados do Home Assistant.
- **Testes & Sincronização:** Novos testes de TTS, integridade `LAZY`, isolamento de sessão, `cache_prompt`, consultas HA e verificação automática de sincronismo entre `custom_components/local_nlu/` e o espelho do add-on.

# 11.3.6 — Hotfix de dependências STT, isolamento Phonon/Nemotron e CI automática (2026-11-13)

- **Dependências & Dockerfile (`requirements.txt`, `requirements-phonon.txt`, `Dockerfile`):** Removido `fermion-research` de `/opt/venvs/stt` (que puxava `transformers>=5.0` e conflitava com `huggingface_hub==0.36.0`, causando `ResolutionImpossible`), movendo-o para `/opt/venvs/phonon` isolado (`fermion-research==0.2.15` com `torch==2.9.1` CPU herdado). Adicionado `pip check` e smoke check de imports em todos os 6 venvs (`decision`, `llm`, `stt`, `phonon`, `tts`, `wake`).
- **Backends & Observabilidade (`phonon_backend.py`, `nemotron_unified_backend.py`, `stt_errors.py`, `model_catalog.py`):** Corrigido `PhononBackend` para usar a API real `fermion.load_speech` + `transcribe_array` (com desempacotamento offline `.fsq` e worker persistente isolado via `/opt/venvs/phonon/bin/python` com timeout e limpeza de processo), diagnóstico `MODEL_RUNTIME_UNAVAILABLE` para Nemotron/Phonon e códigos estruturados `ARANDU_EVENT`.
- **Prevenção de regressões (`scripts/check_dependencies.py`, `scripts/docker_smoke_test.py`, `.github/workflows/build.yml`, `tests/`):** Criado gate pré-build de dependências, smoke test de container isolado, suíte expandida de resiliência/segurança (`test_dependency_and_resilience.py`), correção de expectativas obsoletas em `stt_docker_check.py`, `docs/TROUBLESHOOTING.md` e CI automática em `push`/`pull_request`.

# 11.3.5 — Correção de build Rust em `resolver.rs` (2026-11-13)

- **NLU (`resolver.rs`):** Corrigido empréstimo de `chosen` (`if let Some(ref id) = chosen`) e comparação explícita `id.as_str() == origin` em `area_with_origin`, corrigindo o erro de compilação (`exit code: 101`) no `cargo build --release` dentro do container do add-on.

# 11.3.4 — Desambiguação de área por origem do satélite e esclarecimento sem recusa falsa (2026-11-13)

- **NLU (`resolver.rs`):** Quando um nome de cômodo é ambíguo (ex.: `"escritório"` correspondendo a múltiplos cômodos como `"Escritório de Jaime"`), verifica `request.origin_area` para desambiguar automaticamente se o satélite estiver em uma das áreas candidatas; caso contrário, retorna `clarification` (`ambiguous_area`).
- **Decision & Orquestração (`partial_reasoner.py`, `progressive_orchestrator.py`):** Impede que `ambiguous_area`, `unknown_area` e `ambiguous_target` sejam convertidos em recusa de segurança (`"o pedido contém uma restrição..."`), devolvendo esclarecimento com continuidade de conversa (`"Há mais de um cômodo com esse nome. Em qual cômodo?"`) e permitindo que o Decision VNext resolva a área usando `origin.area_id`.

# 11.3.3 — Ações simples sem fala TTS (som padrão de conclusão no Assist) (2026-11-13)

- **Assist & AI Lab (`contextual_runtime.py`, `conversation.py`, `ai_lab_panel.js`):** Ações simples executadas com sucesso não enviam mais `"Pronto."` para o TTS, permitindo que o Home Assistant toque apenas o som padrão de conclusão. O TTS continua sendo acionado normalmente para confirmações complexas (alarmes nomeados, lembretes, timers, confirmações de segurança), esclarecimentos com continuidade de conversa, consultas e respostas conversacionais do LLM.

# 11.3.2 — Remoção de código interno `proposal.reason` do TTS no AI Lab (2026-11-13)

- **AI Lab (`ai_lab_panel.js`):** Removido o fallback `this.last?.proposal?.reason` na síntese TTS (`speak()`), evitando que códigos internos do Decision como `explicit_fields_and_unique_target` sejam falados em voz alta quando a ação é resolvida sem resposta personalizada; usa `'Pronto.'` quando a operação é validada.

# 11.3.1 — Correção de HTTP 503 no LLM/Model Registry e lista de download no AI Lab (2026-11-13)

- **`arandu_stack/Dockerfile`:** Adicionado `COPY model_registry /opt/model_registry` (com verificação de build para `/opt/model_registry/models.json`), corrigindo `FileNotFoundError` (que retornava HTTP 503 em `/api/llm/models`, `/api/tts/models` e `/api/infer` LLM dentro do container).
- **AI Lab (`ai_lab_panel.js` + `ai_lab.py`):** Adicionados `lfm2.5-1.2b`, `lfm3-1.7b` e `qwen3-1.7b` aos seletores de LLM e instalação sob demanda.

# 11.3.0 — STT Multimodelo + Silero VAD v6.2 + WebRTC Audio Processing (2026-11-13)

- **Novos Modelos STT (catálogo unificado com 29 modelos / 13 STT):**
  - `parakeet_ultra_q8` e `parakeet_ultra_q4` via `transcribe.cpp` persistente em CPU (`parakeet_ultra_backend.py`).
  - `phonon_2_5` via `fermion-research` persistente em memória (`phonon_backend.py`).
  - `nemotron_unified_0_6b` via NVIDIA NeMo opcional/isolado com modo offline e perfis streaming (`precision`, `balanced`, `fast`, `experimental`) (`nemotron_unified_backend.py`), preservando termos OpenMDW-1.1.
- **Silero VAD ONNX v6.2 (`vad_processor.py`):**
  - Runtime ONNX CPU sem PyTorch, SHA-256 fixado (`1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3`), estado recorrente isolado por sessão, pre-roll de 300 ms em ring buffer, post-roll de 200 ms, min speech 180 ms e min silence 450 ms.
- **WebRTC Audio Processing (`audio_processor.py`):**
  - Framing 10 ms @ 16 kHz mono com resampling de 8/16/32/44.1/48 kHz, High-pass filter, Noise Suppression (0–3), AGC2 e AEC3 com validação estrita de referência `far_end_pcm` real.
- **Dashboard & AI Lab:**
  - Tudo desativado por padrão em produção (`orukeet_int8` preservado); seção `Processamento de áudio` nas configurações STT, remoção de modelos (`POST /api/stt/remove`), presets `original`, `vad`, `balanced` e `custom` no AI Lab com audição do WAV pós-processado (`processed_wav_b64`).
  - Documentação e matriz de validação em [`docs/STT_MULTIMODEL_VAD_WEBRTC_RESULTS.md`](docs/STT_MULTIMODEL_VAD_WEBRTC_RESULTS.md).

# 11.2.0 — Pipeline Universal v11.2 & Model Hub Unificado (2026-11-13)

- **Model Hub Unificado (`arandu_stack/model_registry/models.json` + `arandu_stack/app/model_registry.py`):**
  - Registro único de 25 modelos (9 STT, 6 TTS, 3 Decision, 7 LLM) com estados de ciclo de vida explícitos (`catalogued`, `source_verified`, `downloadable`, `installed`, `integrity_verified`, `runtime_compatible`, `load_tested`, `selectable`, `active`, `resident`, `error`).
  - Desbloqueio completo dos 5 LLMs públicos pinados (`tucano`, `qwen3`/`qwen3-0.6b`, `lfm2.5-1.2b`, `lfm3-1.7b`, `qwen3-1.7b`) em `arandu_llm/models.py`, `modules.py`, `settings.py`, `request_traces.py`, `server.py` e `app.js`; modelos sem pinagem (`qwen3.5-2b`, `qwen3-4b-instruct-2507`) e vozes protegidas (`pocket-rafael`) ficam explicitamente bloqueados para download automático (`downloadable=false` / `needs_auth=true`).
  - Endpoints TTS `GET /api/tts/models` e `POST /api/tts/{action}` integrados à WebUI (`renderTtsManager`) e correção da URL de release STT adaptada para `James-bb-ALT/arandu-stack`.
- **Pipeline Progressivo End-to-End (R01–R11, R16):**
  - Remoção do gate `eligible()` antes do orquestrador V5 em `contextual_runtime.py`, instância persistente de `ProgressiveOrchestrator` compartilhando `HomeGraphCache`, logging explícito de falhas V5 (`last_v5_error`), preservação de esclarecimentos `missing_slot` (`preserve_clarification=True`) e roteamento `RECOVERABLE` genérico em `fallback_policy.py` (mantendo `SAFETY_BLOCK`, `PENDING_DIALOGUE` e `invalid_request` fechados).
  - `arandu_llm/structured.py` e `automation_contract.py` liberam fallback para `clarification` recuperável e propostas de entidades autorizadas pelo catálogo/capacidades, além de histórico conversacional anti-repetição (`frequency_penalty`, `presence_penalty`).
  - `progressive_orchestrator.py` lê `question`/`plan.question`; `UnderstandingFrameV2` (`frame_version=2`) e `PendingRequest.merge_into_frame()` implementam preenchimento tipado de slots; `queries_set.py` consome tokens de `generated_semantics_ptbr`; `ai_lab_core.py` expõe `diagnostics` unificado.
- **Matriz de Aceitação e Documentação:**
  - Adicionados `tests/test_pipeline_universal_v11_2.py`, `tests/fixtures/pipeline_universal/` e [`docs/PIPELINE_UNIVERSAL_MODEL_HUB_RESULTS.md`](docs/PIPELINE_UNIVERSAL_MODEL_HUB_RESULTS.md).

# 11.1.5 — Correção do fallback de ambiguidade no AI Lab (`ai_lab_core.py`) (2026-11-12)

- Corrige `NameError: name '_timed' is not defined` em `custom_components/local_nlu/ai_lab_core.py` quando o Decision retorna `structured-v3` `ambiguous` com múltiplos candidatos, roteando diretamente para `run("llm", llm, llm_payload)` com `ambiguity_evidence = True`.

# 11.1.4 — Semântica universal PT-BR, roteamento unificado e fallback progressivo V3 (2026-11-12)

- **Ontologia semântica PT-BR compartilhada (`arandu_stack/shared/semantics/pt_BR/concepts.json` + `scripts/generate_semantics.py`):**
  - 260 conceitos canônicos, 1.620 formas de superfície, 42 ambiguidades rastreadas, 31 não-equivalências validadas por gerador e 17 famílias ASR compilados de forma idêntica para Rust (`generated_semantics_ptbr.rs`) e Python (`generated_semantics_ptbr.py` em HACS, NLU, Decision, LLM e STT).
- **Roteamento unificado e remoção de bloqueios precoces antes do LLM:**
  - `fallback_policy.py` trata `unavailable + target_not_found` e `clarification + target_not_found` (inclusive com candidatos) como `RECOVERABLE` mantendo `SAFETY_BLOCK` e `PENDING_DIALOGUE` intocados.
  - `progressive_orchestrator.py`, `intelligence.py`, `ai_lab_core.py`, `arandu_decision/partial_reasoner.py`, `progressive_contract.py` e `progressive.rs` escalam ambiguidades e `needs_clarification` ao LLM com evidências do Decision e permitem alvos autorizados fora dos candidatos iniciais do NLU.
  - `contextual_runtime.py` integra `ProgressiveOrchestrator` (`async_interpret_v5` / `async_review_v5`), `PendingRequestStore` multi-turno e `QuerySet` genérico por domínio (`queries_set.py`).
- **LLM Handoff, `HomeGraph` expansível, perfil conversacional e STT aberto:**
  - `build_llm_handoff(...)`, `expand_graph_context(...)`, separação `conversation_profile` (`temperature` 0.70–0.85) vs `automation_profile` (`temperature <= 0.25`) em `arandu_llm/structured.py`, e `closed_vocabulary: false` em `arandu_stt/config/lexical.json`.
- **Auditorias, docs e matriz de testes:**
  - `docs/nlu/{LEXICAL_SOURCE_AUDIT,SEMANTIC_EQUIVALENCE_COVERAGE,PROGRESSIVE_FLOW}.md` + 664 casos da matriz + 300 negativos/contrafactuais + 100 aliases dinâmicos inventados.

# 11.0.1 — Correção de consistência do NLU pós-merge 5+6 (2026-11-12)

- **Anúncios e Intercom (P0):**
  - Caminho único `_prepare_announcement` garante confirmação explícita obrigatória para broadcast inclusive após esclarecimento de dois turnos (`ClarifyMessageSession`); mudanças de política/opções/horário silencioso invalidam confirmações pendentes sem atualizar fingerprint.
  - Verificações *fail-closed* em `is_entity_exposed` e `check_user_permission` com revalidação antes de cada alvo; parada imediata e resultado parcial honesto (`accepted_by_ha` vs `partial`, nunca afirmando reprodução audível confirmada).
  - Remoção de truncamento silencioso por `max_targets` (recusa com `too_many_targets`), remoção de matching por substring, bloqueio de `assist_satellite.*` como `media_player_entity_id` em `tts.speak` e separador `que` com limite de palavra no parser.
  - Horário silencioso no fuso do Home Assistant (`homeassistant.util.dt`), lojas de sessão isoladas por `entry_id` e invalidação cruzada entre sessões da Fase 5 e Fase 6 via `DialogueCoordinator`.
- **Ciclo de vida temporal (P1):**
  - Máquina de estados unificada em `scheduled_jobs.py`: timers e lembretes concluem (`completed`) após entrega e liberam cota; apenas alarmes permanecem `ringing`; saturação marca `failed`/`saturated`; migração segura no reinício sem replay; recorrência idempotente gerada no disparo.
  - Desambiguação obrigatória em `async_cancel_jobs`, `async_change_timer`, `async_snooze_job`, `async_dismiss_job` e `timer_query` via `AmbiguousJobError` + esclarecimento determinístico sem fallback neural; `scheduled_action_cancel` filtra por `target_action` e `targets`.
  - Separação explícita entre `notification_accepted`, `tts_service_accepted` e `delivery_error` em `scheduled_delivery.py`.
- **Fidelidade de listas e histórico parcial (P1):**
  - Preservação de acentos e maiúsculas em `todo_update` validada no Rust (`0.7.1`) e no vinculador `todo_actions.py`.
  - Suporte a períodos parciais de energia em `advanced_queries.py` (`today`, `this_week`) reportando cobertura exata (`dados de HH:MM até HH:MM`) sem extrapolar horas incompletas.
- **Versões:** App `11.0.1` / HACS `11.0.1` / NLU `0.7.1`. Decision (`3.0.0`), LLM (`2.0.0`), STT (`4.0.2`) e TTS (`0.2.2`) preservados. Detalhes em `docs/NLU-POSTMERGE-v11.0.1.md`.

# 11.0.0 — Fases 5 e 6 Integradas: NLU Avançado & Intercom / Anúncios Determinísticos (2026-11-12)

- **Fase 5 (NLU Avançado: Ações Contextuais, Automações e Listas):**
  - Gramática e engine Rust (v0.7.0): suporte a ações contextuais com troca de antecedente ("agora a da cozinha"), elipses e desfazimento (*undo*) com comparação de estado atual.
  - Automações seguras: "ativa/desativa automação" altera o estado sem disparar execução; "executa automação" aplica estritamente `skip_condition: false` para avaliar todas as condições do Home Assistant.
  - Gerenciamento de listas de afazeres (`todo.*`): adicionar, remover, concluir e atualizar itens com vinculação por UID, preservação de contexto e confirmação de uso único para limpeza de concluídos.
  - Consultas avançadas e histórico: medições binárias agregadas por intervalo, consumo e energia sem sobreposição, e consultas limitadas e autorizadas com revalidação pós-I/O.
  - Proteção de segurança: conteúdo literal citado em listas ou automações nunca gera comandos para dispositivos físicos; zero fallback neural indevido.
- **Fase 6 (Intercom e Anúncios Domésticos Determinísticos):**
  - Fast-path determinístico 100% Python no agente de conversação (`conversation.py`), antes de qualquer invocação ao runtime ou modelos neurais.
  - Entrega prioritária via `assist_satellite.announce` com chime nativo nos satélites Assist, e fallback via `tts.speak` com `cache=False` para media players associados.
  - Prevenção contra injeção e execução: frases citando comandos ("fala na sala que desliga a luz") entregam apenas áudio falado, com zero efeitos colaterais em dispositivos físicos.
  - Transmissão geral (*broadcast*): exige opt-in explícito nas configurações e confirmação de uso único via fingerprint imutável.
  - Diálogo multi-turno (solicitação de mensagem pendente), janela de resposta (*reply window*) de 30s de volta ao satélite remetente, controle de flood/cooldown por origem e limite global de 2 anúncios concorrentes.
  - Configuração nativa no Home Assistant (`config_flow.py` step `announcements`) com seletores de Área, Satélite Assist, Media Player e TTS.
- **Versões dos Componentes Integrados:** App 11.0.0 / HACS 11.0.0 / NLU 0.7.0 / Decision 3.0.0 / LLM 2.0.0 / STT 4.0.2 / TTS 0.2.2. Decision, LLM, STT e TTS preservados. Documentação completa em `docs/PHASE-5-IMPLEMENTATION.md`, `docs/PHASE-6-ANNOUNCEMENTS.md` e `docs/RELEASE-v11.0.0.md`.

# 10.0.0 — Fase 4: concorrência, filas e observabilidade (2026-11-12)

- App/HACS 10.0.0, NLU 0.6.5, STT 4.0.2 e TTS 0.2.2. Decision, LLM, Wake, modelos, thresholds e voz selecionada preservados.
- Pedidos independentes concorrentes, locks por sessão e recurso físico, nova leitura de estado relativo e autorização no commit. Cancelamento isolado e filas limitadas; nenhum retry de efeitos HA.
- Entrega agendada independente da fila neural, claim persistente antes do efeito, revalidação de autoridade e recuperação sem replay de disparos interrompidos. Limites ajustáveis na integração.
- Saturação HTTP 429 não encaminha carga para outro modelo. Ações agendadas com timeout encerram a vaga sem repetir efeitos incertos.
- Dashboard com estado de saúde, RSS/CPU, filas, janela de percentis e exportação JSON/CSV. Etapas de áudio sem observação confiável são declaradas, sem correlação inventada.
- STT limita capturas inclusive na porta direta; TTS aplica backpressure em oito chunks PCM e fila ajustável. O limite ORT manual é experimental e desligado por padrão após o comparativo. Assist mantém síntese integral antes do playback.
- Corrige binding temporal/exclusões e nomes de timers encontrados na integração do baseline. Relatório, comparação reproduzível e gates em `docs/PHASE-4-PERFORMANCE.md`.

# 9.0.0 — Fase 3 Integrada: Decision 3.0.0 (3.1) & NLU 0.6.4 Temporal (3.2) (2026-11-12)

- **Fase 3.1 (Decision Multimodelo CPU/GPU & AI Lab):**
  - Três modelos pinados/verificados: E5 Small (padrão preservado), MiniLM Multilingual e E5 Base; prefixos, tokenizers e dimensões dinâmicas próprias.
  - Backends CPU (SentenceTransformers) e GPU Intel (OpenVINO 2024.6) explícitos; compilação de grafo, smoke numérico obrigatório e recusa explícita sem fallback silencioso para CPU.
  - Painel de comparação no AI Lab com matriz de até 6 combinações A/B, medições reais de latência/RAM e isolamento total sem envio de IDs residenciais.
- **Fase 3.2 (NLU Temporal Determinístico, Alarmes, Lembretes, Timers & Exclusões):**
  - NLU contextual em Rust (v0.6.4) com Wire Protocol v4 aditivo: agendamentos pontuais seguros ("desliga o ar daqui a 30 minutos", "liga o ventilador às 18:00"), despertadores ("acorda às 7 da manhã", soneca), lembretes ("me lembra de tomar o remédio às 15h"), timers nomeados ("timer para pizza de 15 minutos", acréscimo de tempo e consultas) e léxico doméstico coloquial de aspirador de pó.
  - Exclusões coletivas seguras ("desliga tudo, menos a TV") com mapeamento físico cruzado por `device_id` e resolução de cômodo.
  - Gerenciador monotônico local com Store persistente (`local_nlu_scheduled_jobs`), quota de 50 jobs, recuperação segura de downtime/reinicialização (marcação de `missed` sem disparos atrasados indesejados) e entrega confiável via notificação persistente e TTS falado.
  - Independência total: agendamentos e exclusões são 100% determinísticos em Rust e não utilizam Decision nem LLM neural. Condições contínuas de sensores e rotinas por voz permanecem bloqueadas com recusa fail-closed.
- **Versões dos Componentes Integrados:** App 7.0.0 / HACS 8.0.0 / NLU 0.6.4 / Decision 3.0.0 / LLM 2.0.0 / STT 4.0.1 / TTS 0.2.1. Relatórios detalhados em `docs/PHASE-3.1-DECISION-MULTIMODEL.md` e `docs/FASE-3.2-NLU-TEMPORAL.md`.

# 8.0.0 — LLM 2.0 (2026-11-11)

- App 7.0.0, HACS 8.0.0, LLM 2.0.0. NLU, Decision 2.0, STT, TTS e Wake preservados.
- Contrato v2 de automação/conversa/esclarecimento, operações ordenadas, parâmetros absolutos/relativos, evidências e reconstrução independente no executor HA existente.
- Recuperação completa por nomes, aliases, área, categoria, capacidades e contexto curto; não depende exclusivamente do Decision. Restrições e modificadores não comprovados abstêm o plano inteiro.
- GGUF individuais por revisão/tamanho/SHA-256, instalação explícita com staging, modelos residentes, seleção/troca verificada com rollback e perfis de geração independentes. Tucano padrão, Qwen3 experimental.
- Negociação v1/v2 e política em arquivo separado preservam configurações e leitura pelo app anterior. Estado, unidade, limites e incrementos continuam verificados no HA; nenhum clamp silencioso novo.
- AI Lab nativo testa/compara modelos sem ações, mostra plano/candidatos/evidências/JSON/tempos/tokens/RAM e exporta métricas sem falas ou IDs residenciais. Novos resultados LLM não são persistidos automaticamente no histórico local.
- Benchmarks reais, limites e validação em `docs/LLM-v2.0.0.md`.

# 7.0.0 — Decision 2.0 (2026-11-11)

- App 6.0.0, HACS 7.0.0, Decision 2.0.0. NLU, LLM, STT, TTS e Wake preservados.
- Intenção, dispositivo/categoria e área separados; resolução explícita sem embeddings; comparação baseline-v2/structured-v3 com o mesmo catálogo autorizado.
- E5 residente, descritores e consultas em cache, dois vetores em lote, média dos cosines preservada e métricas por etapa.
- Calibração própria, splits independentes, estratos e limite inferior de Wilson, ECE/Brier e proveniência. Fixtures técnicas não autorizam produção.
- Defesa independente HA, ambiguidade sem ação, confirmação para grafia; política em arquivo separado para rollback compatível.
- AI Lab nativo mostra campos, evidências, candidatos/exclusões, cache e tempos; comparação autenticada e exportável não produz token de execução.
- Relatório, medições reais e limites em `docs/DECISION-v2.0.0.md`.

# 6.0.1 — Fase 1 e NLU Hardening (2026-11-11)

- App 5.0.1, HACS 6.0.1, NLU 0.6.3 e Decision/LLM 1.0.1; STT/TTS e modelos preservados.
- Política semântica compartilhada para negação, exclusão, condicionais e pedidos temporais; abstenção do plano inteiro e motivos estáveis que não admitem fallback.
- Defesa independente no executor HA contra propostas que percam restrições, transformem perguntas em efeitos ou usem conversa como autorização.
- NLU: “queria … acesa”, “dá pra desligar …”, separação de “e depois” e domínio do único alvo pronominal recente. Histórico invalidado por mudança de catálogo/origem nas duas cópias distribuídas.
- Integração Rust real → HA simulado, serviços isolados, nomes registrados, compostos e contraexemplos das revisões. Relatório em `docs/NLU-HARDENING-PHASE1.md`; gate histórico/corpus ausentes não são declarados aprovados.

# App 5.0.0 / HACS 6.0.0 / Decision 1.0.0 / LLM 1.0.0 / STT 4.0.1

- LLM responde pedidos gerais em PT-BR com geração de fala separada de propostas domésticas. Conversa não recebe catálogo/ferramentas nem produz operações; Assist e AI Lab exibem a resposta.
- Decision resolve ação explícita/alvo único sem embeddings e pede confirmação para grafia inequívoca. Mantém validação independente no HA. Score semântico sem platô de mínimo, consultas em lote e cache limitado; nova versão de calibração não reutiliza confiança do algoritmo anterior.
- Orukeet INT8 passa a padrão de instalações novas, preservando configurações salvas. Não há parâmetro suportado para limitar seu decoder atual a PT-BR; isso foi investigado e documentado, sem configuração fictícia.
- Testes, medições reais e limitações em [INTELLIGENCE-v6.0.0](../docs/INTELLIGENCE-v6.0.0.md).

# App 4.0.0 / STT 4.0.0 / HACS 5.0.0 — oito modelos STT

- Adiciona Parakeet pt-BR 30s, Parakeet TAGARELA, Orukeet INT8 e Granite TurboCTC Q4 às interfaces/APIs existentes; preserva FastConformer e Whisper.
- Instalação individual com revisão pinada, hashes, tamanho previsto, espaço em disco, staging, extração segura e validação de carga antes da promoção. Pesos fora do Git/imagem.
- Compartilha onnx-asr/ONNX Runtime nos Parakeet e sherpa-onnx transducer no Orukeet. Granite mantém modelo/sessão CPU persistentes em transcribe.cpp compilado por revisão imutável.
- AI Lab aceita até oito modelos sequenciais no mesmo PCM. Mantém autenticação, isolamento, gravação/upload/player, RAW/FINAL, métricas e exportação; aplicação confirmada preserva rollback e Wyoming 10350/10212.
- Orukeet validado com pesos reais e áudio sintético; os outros três novos modelos não foram baixados. Sem benchmark humano ou no i5-6500T. Ver [notas da release](../docs/RELEASE-v5.0.0.md) e [guia STT](../docs/STT-MULTIMODEL.md).

# App 3.0.0 / STT 3.0.0 / HACS 4.0.0 — voz multimodelo

- FastConformer original/adaptado e Whisper Tiny/Base/Small reais, CPU INT8 para Whisper, instalação explícita com staging, revisão imutável, hashes, cache persistente e funcionamento offline.
- Dashboard seleciona e instala motores; aplicação confirmada verifica carregamento e Wyoming, reinicia somente STT e restaura configuração/processo anteriores em falha. Mantém seleção legada FastConformer.
- Aba STT nativa no AI Lab: gravação até 12 s, upload/player, conversão FFmpeg, comparação sequencial do mesmo PCM, RAW/FINAL, tempos separados, WER/CER e exportação. Remove o endpoint legado da porta 8765. Não chama NLU nem serviços domésticos em testes de áudio.
- Preserva ID Wyoming e portas 10350/10212. Mantém ContextualResolver e rejeita reescritas lexicais que troquem negação ou ação explícita. Whisper começa com normalização conservadora e vocabulário aberto.
- Limites de upload, concorrência, timeout e RSS, autenticação HA administrativa, validação local e CSRF preservados. Áudio/texto dos testes ficam em memória, sem persistência automática.
- Validação e limitações: [STT-MULTIMODEL](../docs/STT-MULTIMODEL.md). Testes com pesos reais e voz sintética comprovam o fluxo técnico; não comprovam precisão humana ou metas no i5-6500T. Instalação física no HA exige validação separada.

# App 2.0.1 / HACS 3.0.1 — resposta curta no ReSpeaker

- Pedidos não compreendidos, ambíguos ou sem alvo/ação em origens ReSpeaker recebem somente “Não entendi.”, sem continuar a conversa. Descarta o contexto desse pedido para impedir reaproveitamento de seleção/confirmação pendente.
- Identifica a origem pelo cadastro do satélite/dispositivo no HA: modelo, nome ou hostname ReSpeaker. Preserva outros dispositivos, respostas de sucesso/consulta, controles de volume/parada e confirmações de ações. Não deduz memória pela integração ESPHome.
- Atualize HACS e reinicie o Home Assistant. App, firmware e TTS preservados. A mitigação reduz a resposta de incompreensão; não afirma corrigir reprodução de qualquer áudio longo. O usuário relatou persistência dos cortes após o buffering anterior.
- Validação: 151 testes aprovados, um ignorado; inclui limpeza isolada do diálogo, origem por satélite/dispositivo/hostname e preservação de outras respostas.

# 2.0.1 / HACS 3.0.0

- TTS 0.2.1: Home Assistant passa a aguardar a síntese completa antes de entregar o áudio, evitando dependência da velocidade de geração durante a reprodução. Mantém compatibilidade com o protocolo incremental. Recarregar a integração Wyoming após atualizar renova a capacidade anunciada. Pode aumentar a espera inicial.
- O teste físico posterior à migração ainda apresentou cortes no final de uma fala longa. O firmware sozinho não resolveu o problema; a alteração no TTS exige instalação e nova validação no aparelho.
- Perfil ReSpeaker 3.0.1 para a base legada 2026.6.0: seleciona o driver I2S oficial do ESPHome 2026.10.1 no lugar do fork que também substituía o speaker. Preserva a conversão do microfone de 48 para 16 kHz usando decimator explícito fixado por commit; mantém canais, ganho, pinos, volume e XMOS 1.1.0.
- Investigação com o aparelho real, separando memória, arquivo de áudio, HTTP e firmware. Após OTA confirmada, três ciclos de FLAC em volume 10% (incluindo HTTP chunked) terminaram em IDLE em cerca de 9 s para um arquivo de 9,09 s. Heap interno em repouso observado em cerca de 127 KB. Estados e tempos não comprovam escuta sem cortes.
- Validação com ESPHome 2026.10.1: configuração aceita, compilação/link completos, imagem cabe na partição, código I2S gerado idêntico ao oficial e OTA concluída. App: 148 testes Python aprovados, um ignorado. TTS: 29 testes aprovados. Timeout durante desconexão manual não é tratado como prova de deadlock. Nenhuma mudança de roteamento dos motores NLU/Decision/LLM.

# 2.0.0 / HACS 3.0.0

- Nova feature: Fluxo de inteligência passa a mostrar requisições reais do agente Arandu no HA, com ID, resultado/motivo, preparação, identidade inicial, espera em fila, NLU, Decision, LLM, validação e execução/consulta. Durações medidas e escala automática ms/s. O diagrama explicativo continua recolhido na mesma seção.
- Atualização a cada 2 s apenas com a seção aberta e página visível, seleção/seguimento da requisição mais recente, pausa, exportação JSON e limpeza. Após 2 minutos sem atualizar uma requisição em andamento, o estado final é indicado como desconhecido.
- Coleta de texto desligada por padrão; habilitação explícita para próximas requisições. Desligar remove os textos em memória. Histórico de 50 itens em RAM, sem áudio, credenciais ou URLs TTS; reiniciar limpa dados e desliga a coleta de texto.
- Integração usa ContextVar por requisição, valida o contrato NLU antes de indicar aceitação, mantém confirmação/esclarecimento distintos e registra fallback sem alterar sua política. Envio em segundo plano com fila de até 32 snapshots e timeout, sem bloquear ou autorizar comandos. Falhas de telemetria não viram falhas de execução.
- Sink estrito e limitado, sequências antigas descartadas, ingestão interna sem Origin e endpoints da UI preservando ingress/CSRF. Wake/STT/TTS são explicitamente não observados; este recurso não substitui o trace de áudio do HA nem comprova reprodução no ESPHome.
- Validação: 148 testes Python aprovados, 1 ignorado; 6 JavaScript aprovados; browser check com fixture, tempos, estados, coleta opcional, larguras responsivas e controles existentes. Sem instalação em HAOS real. NLU 0.6.0, Decision 0.3.0, LLM 0.2.3 e perfil ESPHome preservados.

# 1.0.1 / HACS 2.0.1

- Remove a moldura branca da marca exibida: cabeçalhos WebUI/AI Lab usam SVG; ícone PNG do app é renderizado do vetor em canvas transparente, com canal alfa. Mantém o bloco verde-petróleo, preservando o PNG original apenas como referência.
- Ferramenta de ativos reproduz o PNG com `--render-png`; não copia mais o PNG original opaco sobre o ícone do app. Sem mudanças nos motores ou no perfil ESPHome.
- Validação: PNG RGBA 512×512, cantos com alfa zero e centro opaco; browser check nos dois temas; 137 testes Python e 6 JavaScript aprovados, 1 Python ignorado.

# 1.0.0 / HACS 2.0.0

- Nova etapa de release por redesign, conforme a classificação do usuário. Identidade Arandu com PNG original, vetor simplificado, aplicações horizontal/compacta/monocromática e seis SVGs próprios. Sem CDN ou framework novo.
- WebUI com visão geral, navegação, temas claro/escuro/sistema, módulos, fluxo condicional explicitamente explicativo, frases, logs e ajuda. Estado vem da API; processo ligado não é confundido com política Assist ou prontidão.
- AI Lab com Testar, Comparar e Avançado, variáveis nativas HA, controles preservados e badge persistente de simulação/revisão. Sem inferência/download automático ao trocar abas. Texto novo invalida token; token não é persistido no histórico.
- ReSpeaker: perfil ESPHome 2026.10.1 remove componentes BLE de fato (`active: false` era varredura/proxy passivos), mantém tarefas em PSRAM, adiciona fonte Sendspin em PSRAM, buffers HTTP persistentes de 32 KiB e sensores de RAM interna. Script de stop word reinicia em vez de rejeitar nova execução. Não usa a opção de timeout da futura versão 2026.11 nem esconde falha de áudio desligando LEDs.
- Configuração e C++ do perfil validados em ESPHome 2026.10.1 com base pública fixada no relatório. Sem firmware binário, upload, reset XMOS ou teste de áudio físico. A captura disponível ainda mostra a falha antiga de reader; cortes posteriores exigem validação no aparelho.
- Brief e arte consolidados em docs/ativos, aplicações HACS geradas por ferramenta única e workspace com uma raiz. Projetos independentes, venvs e dados de treinamento preservados.
- Validação: 137 testes Python aprovados, 1 ignorado; 6 testes JavaScript aprovados. Playwright: ambas as interfaces, três larguras, temas, controles/segredos, simulação, token inválido após edição e ausência de inferência implícita. Capturas marcadas FIXTURE_TECNICA; sem HAOS real. NLU 0.6.0, Decision 0.3.0 e LLM 0.2.3 preservados.

# 0.7.1 / HACS 1.3.1

- LLM 0.2.3 recebe resumo limitado do NLU no último fallback: status, motivo, ação, menção e área disponíveis. Preserva fala original e permite discordar das hipóteses anteriores.
- Contexto do Decision inclui status, motivo e confiança disponível; rankings auxiliares limitados a duas hipóteses. Diagnósticos e operações do NLU não entram no prompt. Ordem NLU → Decision → LLM preservada.
- Validação: 137 testes Python passaram, 1 ignorado. Ganho de acurácia/latência não medido no modelo real. Decision 0.3.0 e NLU 0.6.0 preservados.

# 0.7.0 / HACS 1.3.0

- Decision 0.3.0 passa a executar automaticamente a ação inferida quando a confiança conjunta calibrada de intenção e alvo é pelo menos 80%, a margem é suficiente e o alvo é inequívoco. Verbo transcrito desconhecido deixa de obrigar confirmação após a aceitação do Decision. A intenção vira operação tipada; o texto original não é adulterado.
- Limite de 80% é inclusivo e validado também na integração. Similaridade bruta alta sem calibração continua sem aceitação. Configurações antigas abaixo de 0,80 usam esse mínimo efetivo; padrão novo 0,80. Políticas mais restritivas continuam respeitadas.
- Negação, condição, alvo ambíguo, falta de permissão e intenção literal conflitante continuam sem execução automática. LLM não herda a autorização do Decision; hipóteses incertas do LLM mantêm confirmação.
- AI Lab reflete a mesma política de aceitação e corrige o rótulo de threshold. Interface, descrições, opções padrão e versões atualizadas. NLU 0.6.0 e LLM 0.2.2 preservados.
- Validação: 135 testes Python passaram, 1 ignorado; 6 testes JavaScript passaram. Inclui limite exato de 80%, rejeição abaixo do limite, margem insuficiente, negação, conflito de ação e distinção entre confiança calibrada e similaridade. Sem inferência/calibração com os dados reais do usuário nesta atualização.

# 0.6.0 / HACS 1.2.0

- NLU 0.6.0 separa tipo físico de aparelho do domínio que o controla. TV/televisão/televisor e ar/ar-condicionado/split podem usar switches IR ou outros backends de energia quando o catálogo oferece turn_on/turn_off e identifica o tipo por nome, alias, classe ou prefixo de ID registrado.
- Famílias compartilhadas também abrangem iluminação, ventiladores/ventoinhas, cortinas/cortinados, persianas/estores, caixas de som/alto-falantes e outras categorias suportadas. A gramática e o índice usam as mesmas famílias. Referências incidentais, como “Câmera da TV” ou “Luz da TV”, não transformam esses aparelhos em uma TV.
- Capacidade continua obrigatória. Um media_player somente de leitura não esconde o switch de energia; um botão Power não vira ligar/desligar idempotente. Para tipos genéricos de ligar/desligar/abrir/fechar, o cômodo de origem é mantido; falta de capacidade local não seleciona outro cômodo. Área explícita continua prevalecendo e ambiguidades permanecem sem ação.
- Diagnóstico do ReSpeaker: URL TTS entregue seguida de falha md_reader/error 12 identifica alocação de memória no firmware, não falha de geração do TTS. Inclui guia e fragmento ESPHome para colocar stacks compatíveis em PSRAM, preservando FLAC, pinos e pipelines. O fragmento precisa ser mesclado ao YAML completo, validado, compilado e instalado no aparelho; não foi aplicado remotamente.
- Atualize app 0.6.0 e HACS 1.2.0. NLU interno 0.6.0; Decision/LLM 0.2.2 e servidor TTS mantêm versões anteriores. Metadados de runtime e locks do NLU sincronizados.
- Validação: 84 testes Rust selecionados de unidade, interpretação contextual e HTTP; 133 testes Python passaram e 1 ignorado; 6 testes JavaScript passaram. Clippy e formatação verificados. Gate completo legado indisponível: o pacote importado não contém os corpus/snapshots congelados exigidos pelos testes antigos. Fragmento ESPHome analisado como YAML e opções conferidas nas fontes oficiais; firmware completo não compilado nem validado no hardware.

# HACS 1.1.0 / app 0.5.2 (sem alteração)

- Configurar agora abre um menu direto: Saídas de áudio, Identidade de voz, Camadas de inteligência e Outras configurações. Remove as checkboxes de navegação.
- Áudio e identidade mostram as associações existentes por nome e ID. O formulário permanece aberto após cada inclusão, substituição ou remoção; “Salvar e concluir” começa desmarcado. Enviar vazio salva todas as alterações da sessão e fecha. Nenhuma associação antiga é apagada ou salva parcialmente.
- A lista de áudio informa saída indisponível, não exposta ao Assist ou sem controle de volume. O cadastro recusa novas associações sem esses requisitos e orienta a correção, em vez de salvar uma saída inutilizável. Permissões do usuário da voz continuam sendo verificadas na execução.
- Corrige a correspondência entre associação por dispositivo e requisição que informa apenas o satélite registrado, e vice-versa. Associação exata do satélite prevalece; vínculos conflitantes no mesmo dispositivo não são adivinhados.
- Erros de execução distinguem origem ausente, associação conflitante, saída não exposta, indisponível, sem volume e usuário sem permissão. Mantém autorização HA e não recorre a outra saída quando a associada falha.
- HACS 1.1.0 pela mudança relevante no fluxo de configuração; app 0.5.2 e serviços Decision/LLM 0.2.2 preservados. Validação: 133 testes Python passaram, 1 ignorado; sem validação visual no HA do usuário.

# HACS 1.0.1 / app 0.5.2 (sem alteração)

- Rótulo da opção de áudio passa a “Saída de áudio do satélite”, com descrição que diferencia saída de som de identidade/permissões. Acrescenta tradução `pt` além de `pt-BR`, mantendo os mesmos campos e configurações.
- Se o frontend ainda exibir a chave `configure_voice_output`, reinicie o Home Assistant após atualizar e reabra a página para renovar as traduções em cache.

# HACS 1.0.0 / app 0.5.2 (sem alteração)

- Novo controle da saída do satélite por voz: volume sem unidade usa escala 0–10 (3 = 30%); porcentagens explícitas preservam 0–100%, inclusive 5%. Aceita números falados. Valores fora da escala pedem reformulação, sem alteração de volume.
- Associação automática exige uma única saída compatível no dispositivo de origem. Nova configuração nativa permite associar satélite/dispositivo a um media player de outra integração, sem depender de ESPHome, Fully Kiosk ou Wyoming. Sem origem, capacidade, exposição ou permissão, não escolhe uma TV ou caixa do cômodo por aproximação.
- “Cancela”, “para”, “pare”, “deixa pra lá”, “esquece” e “nada”, isolados ou ao final da fala abandonada, cancelam a interação. Cancelamento autenticado não espera a inferência: descarta processamento ativo e comandos na fila do mesmo usuário/origem, remove diálogos pendentes e evita execução tardia. Não desfaz ações já enviadas ao HA.
- Interrompe áudio com media_stop da saída de origem, ou media_pause se só houver pausa. Não gera nova resposta falada. Se a saída não oferece controle compatível, o diálogo ainda é cancelado e o resultado informa a indisponibilidade da parada do áudio. Captar a voz durante reprodução depende do microfone/firmware do satélite; esta integração não habilita escuta simultânea em aparelhos que não a oferecem.
- Cancelamento não consulta o NLU/Stack nem expande frases personalizadas. Volume e cancelamento locais não usam Decision/LLM. Associações de saída não substituem identidade, exposição ou permissões do HA.
- Novas features recebem 1.0.0 conforme regra de versionamento do projeto. App 0.5.2 e Decision/LLM 0.2.2 preservados. Validação: 126 testes Python passaram, 1 ignorado; 6 testes JavaScript passaram. Sem validação física nos satélites do usuário.

# HACS 0.8.3 / app 0.5.2 (sem alteração)

- AI Lab converte automaticamente durações a partir de 1.000 ms para segundos, com duas casas decimais; abaixo desse limite mantém milissegundos. Formatação em português: 450,0 ms, 1,50 s.
- Aplica a mesma regra a etapas, total, percentis, comparativos, médias, carga, testes prontos, contador de execução e transcrição. Dados brutos e exportações continuam em ms para preservar compatibilidade.
- Mudança apenas no painel HACS; app e serviços Decision/LLM mantêm suas versões. Verificação inclui o limite de 1 segundo e a preservação dos dados originais.

# 0.5.2 / HACS 0.8.2

- Decision/LLM 0.2.2: modelos reutilizados em memória após o primeiro uso, com duas threads por modelo por padrão e sem reserva de núcleos. O LLM limita também threads de processamento do prompt e desativa polling; Decision limita paralelismo auxiliar e usa espera passiva.
- Lock compartilhado entre processos impede inferências simultâneas de Decision e LLM, inclusive entre pedidos independentes e se o cliente expirar antes de o cálculo terminar.
- Prompt de sistema do LLM passa de 983 para 671 caracteres (32% menor; não é contagem de tokens). Remove dumps NLU, diagnósticos redundantes e descrições repetidas do contexto; mantém candidatos, ações, evidência semântica, validação e confirmação humana.
- Preserva a saída antecipada da produção: NLU resolveu, encerra; Decision aceito e validado, encerra; LLM recebe apenas o fallback elegível restante, quando habilitado.
- Sincroniza versões, descrições e regra permanente de versionamento. Atualize o app para 0.5.2 e HACS para 0.8.2; serviços internos Decision/LLM 0.2.2.
- Validação: 108 testes Python passaram, 1 ignorado; 4 testes JavaScript passaram. Bloqueio entre processos verificado no Windows; verificação Linux pendente por falha do WSL. Sem benchmark no i5-6500T, build de imagem ou instalação no HA nesta atualização.

# 0.5.1 / HACS 0.8.1

- Corrige empates entre a referência ao aparelho e uma menção incidental em sensores relacionados, como “Ventilador” e “Velocidade do ventilador”. A resolução também verifica compatibilidade com a ação proposta; dois aparelhos realmente equivalentes continuam ambíguos.
- A separação do fragmento de ação não depende mais de resolver primeiro um dispositivo único. Os candidatos empatados aparecem no diagnóstico e na pergunta, em vez de somente “não entendi”.
- AI Lab permite escolher Área de origem do teste. A mesma área é enviada a NLU, Decision e LLM; não cria um satélite nem altera opções de produção. A seleção invalida tokens de execução antigos e o backend confere o vínculo à área do teste.
- Margem do ranking conjunto deixa de ser apresentada como prova de ambiguidade exclusiva do alvo. Códigos de resolução de contexto recebem explicação em português.
- Serviços Decision/LLM 0.2.1. Atualize app 0.5.1 e HACS 0.8.1 juntos.

# 0.5.0 / HACS 0.8.0

- Decision apresenta análise em três partes: ação, dispositivo e área. A ação usa similaridade semântica do fragmento e proximidade lexical genérica; o dispositivo tem ranking próprio; a área mantém a precedência de origem/menção explícita. Sem mapas de substituição de palavras.
- Essa análise e o motivo da recusa chegam ao LLM quando Decision não aceita. Os diagnósticos separados não modificam o score conjunto nem dispensam calibração para aceitação do Decision.
- Hipóteses de ação plausíveis com dispositivo inequívoco geram “Acho que você gostaria de ligar Ventilador (...). É isso?”. Só o “sim” executa, após nova validação HA. “Não” cancela; um comando corrigido substitui a hipótese.
- Confirmações são de uso único, expiram em até 30 segundos e ficam vinculadas ao usuário, origem, catálogo e política. O catálogo é reconstruído no sim; mudanças de permissões ou contexto impedem execução.
- AI Lab mostra as três partes e a hipótese aguardando confirmação. Não emite token de execução para hipóteses incertas. Propostas incertas continuam marcadas como esclarecimento no contrato do serviço para impedir execução por clientes antigos.
- Atualize app e HACS juntos: 0.5.0 / 0.8.0. Serviços Decision e LLM 0.2.0. Compreensão incompleta sem hipótese suficiente continua pedindo repetição; alvos ambíguos não são escolhidos por score.

# 0.4.3 / HACS 0.7.3

- Dispositivo reconhecido sem ação clara gera pergunta com nome e cômodo reais, em vez de converter `leva` em `ligar` por palpite. Aplica-se à recusa final do NLU e às propostas Decision/LLM.
- A resolução semântica usa área explícita antes da área registrada do satélite/dispositivo. Empates, áreas explícitas desconhecidas e dispositivos indisponíveis continuam sem execução.
- LLM recebe schema com IDs reais de áreas e dos candidatos recuperados. Propostas semanticamente inválidas, como nome de cômodo no lugar de area_id, viram esclarecimento sem ação; JSON truncado/malformado continua sendo erro técnico.
- Contrato de esclarecimento permite manter o dispositivo candidato sem intenção executável. A pergunta usa dados do catálogo autorizado, sem repetir nomes inventados pelo modelo. Contexto é revalidado antes de falar e preservado para o próximo comando.
- AI Lab mostra a pergunta e mantém simulação/diagnóstico. Atualize app e HACS juntos: 0.4.3 / 0.7.3. Serviço LLM 0.1.3.

# 0.4.2 / HACS 0.7.2

- Corrige o campo Limite da resposta vazio ao reabrir Configurar no LLM: o filtro de credenciais removia `max_tokens` por conter a palavra token.
- A API do painel preserva `max_tokens` somente quando inteiro; credenciais e valores inesperados continuam ocultos. Não modifica valores salvos nem requer migração.
- Regressões verificam salvar 256, recarregar a configuração e consultar o formulário repetidamente, mantendo as credenciais ocultas. A correção está no app; a integração HACS recebe apenas atualização de versão.

# 0.4.1 / HACS 0.7.1

- LLM verifica `finish_reason` antes de interpretar o JSON. Geração encerrada por limite de tokens é recusada mesmo se o fragmento formar JSON válido; nenhuma ação parcial é autorizada.
- Diagnósticos distinguem `llm_output_truncated`, `llm_invalid_json`, `llm_response_invalid` e `llm_response_incomplete`, preservando os códigos até o AI Lab sem expor a saída bruta.
- Opção max_tokens explica o risco de limites baixos e recomenda 192 ou 256. O valor salvo continua respeitado, sem aumento silencioso nem nova tentativa automática.
- Erros de saída não descarregam o servidor saudável, evitando uma nova carga de pesos no próximo teste. Falhas de processo/transporte continuam encerrando o servidor.
- Prompt solicita JSON compacto. Serviço interno LLM 0.1.2; correção do adaptador exige atualizar o app, além da integração para as mensagens do Lab.

# 0.4.0 / HACS 0.7.0

- Toggles independentes de Decision e LLM nas opções HACS, desligados por padrão e aplicados sem recriar o agente.
- Fallback semântico no runtime contextual, com catálogo autorizado, revalidação de identidade/política/catálogo e executor HA existente.
- Decision mantém calibração obrigatória, confiança exclusiva acima de 0,50 e margem mínima de 0,08. Estado de calibração consultável sem carregar pesos.
- LLM-only dispensa Decision e valida os candidatos da recuperação própria; produção exige evidência de alvo único e recusa empates.
- AI Lab separa hipótese, proposta, validação e execução; mostra dispositivos, áreas, motivos, estágios expansíveis e falhas de áudio separadas.
- Gateway preserva códigos HTTP de falhas internas sem expor corpos brutos. TTS do laboratório usa uma ponte interna para o servidor de síntese em loopback.
- LLM reutiliza um servidor por processo do módulo até unload/stop; Decision mede recuperação separadamente de inferência e carga.
- Serviços internos Decision/LLM 0.1.1. Compatibilidade HACS/Rust diagnosticada por protocolo; versões dos componentes continuam independentes.

# 0.3.5

- App anuncia a integração Arandu Assistant (`local_nlu`) ao Supervisor quando o NLU responde à saúde, inclusive com áudio desativado.
- Integração HACS 0.6.5 recebe a descoberta e oferece confirmação com endpoints preenchidos.
- Entradas existentes não são duplicadas, recriadas ou reconfiguradas pelo anúncio.
- Descoberta Wyoming permanece independente da descoberta do agente NLU.

# 0.3.4

- STT, TTS e Wake compartilham descoberta automática por uma integração Wyoming na porta 10212.
- Gateway reúne Describe/Info dos módulos ativos e encaminha áudio ao motor correspondente.
- Endereço TTS existente preservado; recarregue a integração para criar também a entidade STT.
- TTS ignora a mensagem completa de compatibilidade recebida durante streaming, evitando falar a mesma frase duas vezes.
- Testes de regressão com transportes fake adicionados, sem executar modelos ou testes.

# 0.3.3

- Inclui os seis datasets obrigatórios do corretor lexical STT e o manifesto original.
- Construção da imagem falha se algum dataset obrigatório estiver ausente ou vazio.
- Controlador anuncia TTS ao Supervisor após resposta Wyoming Describe válida.
- STT e Wake mostram conexão manual nos logs, sem sobrescrever o único anúncio Wyoming permitido por app.
- Descoberta tem nova tentativa automática e diagnóstico nos logs do módulo, sem passar credenciais aos motores.
- Configure os serviços descobertos em Dispositivos e serviços antes de selecioná-los no Assist.

# 0.3.2

- TTS: remove o argumento interno do dispatcher antes do parser do servidor Wyoming.
- STT: baixa pesos adaptados da release pública do Stack, sem exigir acesso ao repositório privado.
- Preserva os hashes SHA256 do modelo e informa a URL em falhas HTTP.
- Regressões manuais adicionadas; testes e inferências não executados.

# 0.3.1

- Página Logs reúne aplicativo e todos os módulos, com filtro e atualização automática.
- Atalho Ver erro/Logs nos cartões e download dos trechos exibidos.
- Tracebacks, saída do llama-server, falhas de inicialização e códigos de saída visíveis.
- Credenciais conhecidas ocultadas; leitura limitada a arquivos de log fixos.
- Falha de um módulo na inicialização não impede a abertura da interface.
- Arquivos de logs existentes preservados durante a atualização.

# 0.3.0

- Formulários tipados para todos os módulos, com switches, campos e seletores.
- Palavra de ativação global: Alexa, Hey Jarvis, Hey Mycroft, Hey Rhasspy e Okay Nabu.
- Voz Piper Arandu treinada, exportada e incluída como padrão; Faber Medium também incluída.
- Controles efetivos de Decision, LLM e políticas NLU; proteção dos tokens ao salvar.
- Migração do padrão TTS preserva escolhas posteriores do usuário e guarda backup das opções antigas.

# 0.2.0

- Um único app Arandu Assistant inclui os seis motores.
- Controle de processos internos, ambientes Python isolados e configuração persistente.
- Sem permissão manager do Supervisor; nenhum app de motor precisa ser instalado separadamente.
- Slug do painel e frases existentes preservados.

# 0.1.0

- Painel Ingress central com controles independentes de módulos.
- Configuração de opções e atalhos de frases persistentes.
- Integração com o NLU mantém validação e identidade do chamador.
