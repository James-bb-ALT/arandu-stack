# LLM multi-backend (11.5.0 / LLM 2.1.0)

## Arquitetura

```
painel (settings/modules/server) → POST /infer (apply/install/benchmark)
serviço LLM (residência, contratos v1/v2, serialização — inalterados)
  └─ arandu_llm.engine.EngineConfig + EngineRegistry (seleção explícita)
       ├─ llama.cpp / ik_llama.cpp / BitNet(iq2_bn_r4) / Prism: subprocesso OpenAI-compatível
       ├─ Pithos: subprocesso OpenAI-compatível com comando explícito validado
       ├─ OpenVINO GenAI: biblioteca em processo, modelos IR
       └─ Strata: descritor indisponível, sem adaptador (inviável no hardware-alvo)
  └─ arandu_llm.hardware: deteção CPU/RAM/NUMA/GPU + presets
  └─ arandu_llm.benchmark / autotune: Benchmark Lab e recomendações medidas
```

Regras: sem `AUTO`, sem fallback silencioso (fallback só se configurado
explicitamente e assinalado no resultado), provider padrão continua
`llama.cpp` + Tucano, contrato v1 só com llama.cpp. Perfis de geração são
guardados por `(modelo, engine)` com compatibilidade para perfis antigos por
modelo. O registo canónico de modelos é `arandu_llm.models.MODELS`; o catálogo
do painel e `model_registry/models.json` espelham `compatible_engines`.

## Engines

| Engine | Estado | Formato | Notas |
|---|---|---|---|
| llama.cpp | referência | GGUF | caminho de produção atual, binário pinado |
| ik_llama.cpp | experimental | GGUF/IQK | `-rtr` só CPU-only; artefacto pinado pelo operador (`ARANDU_IK_LLAMA_SERVER`) |
| BitNet | experimental | GGUF `iq2_bn_r4` | só via ik_llama.cpp; `main` upstream recusado (regressão de correção) |
| Pithos | experimental | GGUF LFM | exige `ARANDU_PITHOS_COMMAND` (JSON) validado; agente/shell desativado; LFM2.5-1.2B por validar |
| Prism | experimental | GGUF Bonsai Q1_0/PQ2_0 | confirmar kernels AVX2 (PR #233) no build pinado |
| OpenVINO | experimental | IR | Intel CPU/iGPU; HD 530 por validar no mini-PC; não lê GGUF |
| Strata | indisponível | — | sem CPU-only útil/Pascal/modelos pequenos; só referência |

Artefactos nativos experimentais nunca são descarregados implicitamente:
`install_engine` apenas confirma presença. Modelos também só são instalados
explicitamente, com tamanho/licença/origem no catálogo.

## Configuração

Painel → LLM → secção **Engine**: engine, dispositivo, preset, batch/micro
batch, GPU layers, KV cache, prompt caching, tensor repacking, speculative
decoding, limites RAM/VRAM e keep-alive. Threads LLM: 1–64 (Xeon). O
`/status` expõe engines instaladas, hardware detetado, preset recomendado e
configuração ativa. Ações novas: `engine_status`, `install_engine`,
`abort_generation`, `benchmark`, `autotune`.

## Presets e hardware

`cpu_legacy_avx2`, `cpu_modern`, `cpu_low_latency`, `cpu_max_throughput`,
`low_vram_gpu`, `nvidia_pascal`, `hybrid_cpu_gpu`, `multi_gpu`, `custom`.
Em Skylake nunca são ativados AVX-512/VNNI/AMX. Pascal (GTX 1650/P100) usa
CUDA 12.x e desativa flash attention/KV-V quantizado quando incompatível.
A meta de 30 tok/s no i5-6500T é realista apenas para modelos ≤~1B; metas por
classe devem ser confirmadas no Benchmark Lab em hardware físico.

## Benchmark Lab e auto-tuning

Cenários de 32/128/512/2048/4096 tokens + comandos de voz pt-BR, cold/warm,
repetições, TTFT, pp/tg tok/s, p50/p95/p99, RAM/VRAM, CPU, carga e qualidade
(pt-BR/tool calling/JSON). Exportação JSON/CSV e histórico. Auto-tuning gera
combinações válidas e recomenda por objetivo (latência, throughput, memória,
equilíbrio, voz, tarefas complexas) **sem aplicar** a configuração ativa.
Resultados de mocks/CI nunca são apresentados como benchmarks reais.

## Validação pendente (hardware físico)

- Mini-PC i5-6500T: tok/s/TTFT por engine/modelo/threads, presets, HD 530
  (OpenVINO), Pithos LFM2.5-1.2B, Prism AVX2, BitNet `iq2_bn_r4` + PPL.
- Xeon E5-2673 v4 + GTX 1650 (e futuro P100): CUDA/Pascal, híbrido, VRAM.
- Home Assistant real: aplicar engine/modelo, rollback, cancelamento,
  residência e conversa/comandos.
