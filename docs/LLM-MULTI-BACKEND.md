# LLM multi-backend (12.0.0 / LLM 3.0.0)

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
Em contrato v2, uma engine alternativa pode ser configurada na secção Engine.
Ela só é tentada quando a carga principal falha; deve aceitar o mesmo modelo,
dispositivo e limites. O status e a inferência identificam a troca. O fallback
é descarregado ao expirar o keep-alive; uma nova carga tenta primeiro a engine
principal. Falhas de geração após uma carga bem-sucedida não são repetidas em
outra engine automaticamente.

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

O catálogo inclui [Bonsai 1.7B Q1_0](https://huggingface.co/prism-ml/Bonsai-1.7B-gguf)
na revisão `210a9e99f79cb184909d49595906526eb2b3dd9a`, com tamanho e SHA-256
verificados após download local; o instalador também validou o arquivo por
staging local. A execução com Prism e a qualidade
PT-BR ainda precisam de testes físicos. Um candidato BitNet `iq2_bn_r4`
[publicado por tdh111](https://huggingface.co/tdh111/bitnet-b1.58-2B-4T-GGUF)
informa que seu template de conversa embutido está incorreto; não é anunciado
para instalação até que o template e a execução sejam validados.

Artefactos nativos experimentais nunca são descarregados implicitamente:
`install_engine` apenas confirma presença. Modelos também só são instalados
explicitamente, com tamanho/licença/origem no catálogo.

O modelo `qwen3-0.6b-ir` usa [Qwen3 INT4 OpenVINO](https://huggingface.co/OpenVINO/Qwen3-0.6B-int4-ov),
revisão `f864c6106efb6c7f7b4ef274a78a98e37210dddd`. Todos os 14 arquivos são
verificados por tamanho e SHA-256 antes da instalação e da carga. OpenVINO
GenAI 2026.5 foi testado em CPU neste ambiente com histórico de chat e schema
JSON; a GPU Intel e o equipamento HAOS de destino ainda exigem teste físico.
Em CPU, o número de threads é aplicado ao OpenVINO; o autoajuste de threads
é recusado em GPU. Os parâmetros de batch, KV e camadas GPU do llama.cpp não
são aplicados pelo adaptador OpenVINO.

## Configuração

Painel → LLM → secção **Engine**: engine, dispositivo, preset, batch/micro
batch, GPU layers, KV cache, prompt caching, tensor repacking, speculative
decoding, limites RAM/VRAM e keep-alive. Threads LLM: 1–64 (Xeon). O
`/status` expõe engines instaladas, hardware detetado, preset recomendado e
configuração ativa. Ações novas: `engine_status`, `install_engine`,
`abort_generation`, `benchmark`, `autotune`.

Os limites de subprocesso são monitorados a cada 0,5 s: RAM soma RSS do
processo e filhos; VRAM cobre processos CUDA reportados por `nvidia-smi`.
São limites por amostragem, não tetos rígidos: pode haver ultrapassagem
entre medições. Falha de medição encerra o subprocesso. GPU Intel/AMD não
tem medição de VRAM neste caminho; OpenVINO em processo rejeita limites
configurados. Use limites do sistema operacional quando for necessário um
teto rígido. Keep-alive descarrega após o período ocioso configurado.

## Presets e hardware

`cpu_legacy_avx2`, `cpu_modern`, `cpu_low_latency`, `cpu_max_throughput`,
`low_vram_gpu`, `nvidia_pascal`, `hybrid_cpu_gpu`, `multi_gpu`, `custom`.
Um preset não customizado define threads, threads de batch, contexto,
batch, microbatch, dispositivo, camadas GPU e cache de prompt ao carregar.
Nos presets de ajuste GPU manual, o operador deve informar as camadas GPU.
No llama.cpp pinado, flash attention e KV seguem o preset; nos forks
experimentais o KV fica em F16 até validar as opções do binário. Outras opções
do descritor, como distribuição NUMA e tensor split, não são aplicadas.
No Skylake cliente do i5-6500T não são ativados AVX-512/VNNI/AMX; Skylake-X
com AVX-512 detectado mantém essa capacidade. Pascal (P100) usa
CUDA 12.x e desativa flash attention/KV-V quantizado quando incompatível.
A meta de 30 tok/s no i5-6500T é realista apenas para modelos ≤~1B; metas por
classe devem ser confirmadas no Benchmark Lab em hardware físico.

## Benchmark Lab e auto-tuning

Cenários de 32/128/512/2048/4096 tokens + comandos de voz pt-BR, cold/warm,
repetições, TTFT, pp/tg tok/s, p50/p95/p99, RAM/VRAM, CPU, carga e qualidade
(pt-BR/tool calling/JSON). A execução fria reinicia o processo de inferência;
o tempo de carga não está incluído no tempo da geração e o cache de disco não
é limpo. Exportação JSON/CSV e histórico. Auto-tuning mede até quatro valores
de threads para a engine e modelo selecionados, e recomenda por objetivo (latência, throughput, memória,
equilíbrio, voz, tarefas complexas) **sem aplicar** a configuração ativa.
RAM, CPU e VRAM são amostradas durante a geração aproximadamente a cada
0,5 s; picos breves podem não aparecer. A RAM soma o processo e seus filhos;
no OpenVINO em processo inclui o serviço inteiro. VRAM por processo depende
do `nvidia-smi` e permanece desconhecida quando indisponível.
Resultados de mocks/CI nunca são apresentados como benchmarks reais.

## Validação pendente (hardware físico)

- Mini-PC i5-6500T: tok/s/TTFT por engine/modelo/threads, presets, HD 530
  (OpenVINO), Pithos LFM2.5-1.2B, Prism AVX2, BitNet `iq2_bn_r4` + PPL.
- Xeon E5-2673 v4 + GTX 1650 (e futuro P100): CUDA/Pascal, híbrido, VRAM.
- Home Assistant real: aplicar engine/modelo, rollback, cancelamento,
  residência e conversa/comandos.
