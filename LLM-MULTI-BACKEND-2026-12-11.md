# Tarefa 5 — Multi-Backend LLM Inference Engine: implementação

Data: 2026-12-11 · Branch: `feat/llm-multi-backend` · Base: main `e43d0c4`
Versões: app/HACS 12.0.0, LLM 3.0.0 (nova etapa de release; resolve a discrepância
`/status` 2.1.0 vs código 2.0.0).

## Marcos entregues

1. **Interface comum + registo** (`arandu_llm/engine.py`): `Engine` ABC com
   `install/update/detect_capabilities/validate_model/load_model/unload_model/
   generate/stream_generate/abort_generation/health_check/get_metrics/benchmark`,
   `EngineConfig` validado, `EngineRegistry`, capacidades reais por engine,
   validação do par (modelo, engine), seleção explícita sem AUTO/fallback
   silencioso, `ResourceManager` (uma engine residente, limites RAM/VRAM,
   fallback apenas configurado e assinalado, recuperação last-good, keep-alive).
2. **LlamaCppEngine** embrulha o caminho atual; serviço/residência/contratos
   v1/v2 intactos; padrão continua llama.cpp + Tucano.
3. **Hardware + presets** (`hardware.py`): CPU/flags/microarquitetura, RAM,
   NUMA, GPUs/VRAM/CUDA, 9 presets, regras duras Skylake/Pascal.
4. **Restantes engines**: ik_llama.cpp (`-rtr` CPU-only), BitNet só
   `iq2_bn_r4` via ik, Pithos (comando explícito validado, sem CLI inventada),
   Prism/Bonsai, OpenVINO GenAI (IR, lazy import); Strata descritor
   indisponível documentado, sem adaptador fictício.
5. **UI/configuração**: secção Engine no painel (engine/dispositivo/preset/
   batch/micro batch/GPU layers/KV/prompt cache/repacking/speculative/
   limites/keep-alive), indicadores de engines/hardware, perfis por
   (modelo, engine), threads LLM 1–64.
6. **Benchmark Lab** (`benchmark.py`): cenários 32–4096 + voz pt-BR,
   cold/warm, repetições, TTFT/pp/tg/p50/p95/p99/RAM/VRAM/CPU/qualidade,
   histórico e exportação JSON/CSV; ação `benchmark` no serviço e no painel.
7. **Auto-tuning** (`autotune.py`): candidatos válidos, objetivos,
   recomendação por medições sem aplicar, presets por máquina/engine/modelo;
   ação `autotune` devolve recomendação + candidatos.
8. **Recursos/fallbacks**: erro explícito + rollback para configuração boa
   anterior (serviço e painel), abort cooperativo, limites e keep-alive.

## Decisões tomadas (para revisão do Jaime)

- Versões da nova etapa: LLM 3.0.0, app/HACS 12.0.0.
- Registo canónico = `arandu_llm.models.MODELS`; painel e registo unificado
  espelham `compatible_engines`; Qwen3 0.6B acrescentado ao catálogo do painel.
- `llm_lab.py`: mantido como biblioteca legada fora de produção (não ligado
  nem removido), porta corrigida para 11558 e documentado.
- Fallback: erro explícito + rollback; fallback entre engines só se
  configurado explicitamente e assinalado no resultado.
- Artefactos nativos experimentais são pinados pelo operador e nunca
  descarregados implicitamente; Pithos exige `ARANDU_PITHOS_COMMAND` validado
  para o build pinado (CLI não documentada não foi inventada).
- Meta 30 tok/s: apenas modelos ≤~1B no i5-6500T; metas por classe a
  confirmar no Benchmark Lab físico.

## Testes (mocks/CI nesta VM — sem benchmarks reais)

- Novos: `tests/test_llm_engines.py`, `tests/test_llm_hardware.py`,
  `arandu_llm/tests/test_llm_benchmark_autotune.py`.
- Bateria LLM: 98 passed, 2 skipped (engines/hardware/catálogo/residência/
  v2/model manager/contratos/benchmark-autotune), mais integração
  OpenAI-compatível local (generate/stream/tool calling/abort/health) e
  testes AI Lab/versão/routing selecionados: 7 passed.

## Limitações e validação pendente

- Sem Home Assistant, mini-PC i5-6500T, Xeon+GTX 1650/P100 nesta VM:
  desempenho real, HD 530/OpenVINO, Pithos LFM2.5-1.2B, Prism AVX2,
  BitNet+PPL, CUDA/Pascal e aplicação/rollback no HA ficam por validar.
- O catálogo inclui Bonsai Q1_0 pinado, ainda sem validação física. BitNet e
  OpenVINO exigem modelos `iq2_bn_r4`/IR pinados antes de seleção em produção (a validação
  recusa pares incompatíveis explicitamente).
- Gráficos do Benchmark Lab: dados/histórico/exportação prontos; visualização
  rica no AI Lab HA fica como trabalho seguinte.

## Publicação

Commit local apenas. Push e abertura de PR ficam para o fim, com as
aprovações acumuladas de uma vez (instrução do Jaime).
