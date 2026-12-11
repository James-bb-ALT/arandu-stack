# Nemotron 3.5 ASR PT-BR — Integração experimental no Arandu STT

**Data:** 2026-12-07
**Branch:** `feat/nemotron-35-asr-ptbr` (commit local, **não enviado** — aguardando aprovação para push/PR)
**Versão STT:** 4.2.0 (experimental, não publicada)
**Status:** implementação + testes + benchmark nesta VM concluídos. **Validação no mini PC i5-6500T pendente.** Provedor padrão inalterado (`orukeet_int8`).

## Resumo executivo

Foi implementado um backend STT experimental, opcional e com rollback imediato, baseado no checkpoint **Ottema `nemotron-3.5-asr-ptbr`** (fine-tune PT-BR do Nemotron 3.5 ASR 0.6B) no formato **ONNX INT4**, executado por **ONNX Runtime CPU** com streaming cache-aware genuíno, idioma travado em pt-BR e chunk fixo de **560 ms**. O modelo foi baixado e verificado por SHA-256 aqui, e o backend foi validado de ponta a ponta com áudio real FLEURS pt-BR: WER normalizado médio 0,058 em 6 amostras, streaming idêntico ao offline nas 6 amostras, RSS estável ~0,8 GiB, silêncio sem alucinação.

**Não atingido nesta VM:** RTF < 0,5 (medido 0,77–1,06) e primeira parcial ≤ 500 ms (medida 780–2023 ms) — o passo do encoder custa ~800 ms nesta VM de 4 vCPUs compartilhados. Isso **não** condena o backend no i5-6500T (núcleos dedicados, sem vizinhos), mas exige medição no hardware-alvo antes de qualquer decisão de produção. Nenhum número deste relatório é estimativa: tudo abaixo é medição real ou está marcado como pendente.

## 1. Prompt e escopo

- Tarefa 3 do painel Arandu ("Lê o prompt e faz a tarefa", módulo STT), autorizada por Jaime em 2026-12-07 16:30 -03.
- O prompt chegou inicialmente truncado (meio da seção 4); o texto **completo** (seções 1–13) foi colado por Jaime em 16:31 -03 e é o que foi seguido. Não há lacuna de prompt restante.
- **Não há acesso remoto autorizado ao mini PC neste ambiente.** Por isso, conforme a seção 10 do prompt, foram entregues implementação, testes e scripts de deploy, com a validação em hardware listada como pendente (§8).
- O módulo STT foi versionado 4.1.0 → **4.2.0** (Minor, experimental, não publicado) com CHANGELOG próprio. A versão global do add-on (`arandu_stack/config.yaml`, `11.4.7`) **não** foi alterada — é decisão de release de Jaime; a tarefa 2 (NLU) também partiu de 11.4.7 no seu branch.

## 2. Auditoria (seção 3 do prompt)

### Arquitetura atual (HEAD c462621)
- STT em `arandu_stack/rootfs/modules/arandu_stt/rootfs/src/arandu_stt/`: `server.py::Engine` (políticas RESIDENT/LAZY/OFF, Wyoming TCP 10350, diagnósticos 127.0.0.1:11560), `backends.py::create_backend`, `model_catalog.py` (catálogo com revisões/hashes/`install()`/`verify()`), `launcher.py` (lê `options.json`).
- Backends existentes: FastConformer (CTC sherpa-onnx), Whisper, WhisperCpp, Parakeet (onnx-asr TDT INT8/FP32), ParakeetUltra, Phonon, Orukeet (sherpa transducer, **padrão**), Granite, NemotronUnified (NeMo, `.nemo` FP32 2,5 GB, venv `/opt/venvs/nemotron`).
- O servidor Wyoming hoje acumula o áudio inteiro e chama `recognize()` uma vez (`supports_transcript_streaming=False`); a fiação de parciais no servidor foi deixada como follow-up — o novo backend já expõe `create_stream`/`feed_chunk`/`finish_stream`.
- Deploy: imagem Docker do módulo; `requirements.txt` já incluía `onnxruntime>=1.19,<2` e `sherpa-onnx==1.13.8`. O módulo interno `config.yaml` estava defasado (4.0.2 vs 4.1.0 do add-on) — sincronizado para 4.2.0.
- **Baseline do backend atual: não executada aqui.** Nenhum modelo está instalado nesta VM (sem sherpa_onnx, sem pesos); o harness registra os outros backends como pulados com motivo. A comparação precisa rodar no mini PC, onde os modelos existem.

### Modelo Ottema — verificação de proveniência
| Artefato | Repo / revisão | Tamanho | SHA-256 (verificado) |
|---|---|---|---|
| Checkpoint `.nemo` | `ottema/nemotron-3.5-asr-ptbr` / `28f18acf7a1d26d088955d4de5fdb6c7ebff2e52` | 2.553.098.240 B | — (não baixado; metadados via API HF) |
| ONNX INT4 `encoder.onnx` | `ottema/nemotron-3.5-asr-ptbr-onnx-int4` / `ba78e807768c2e134594f83e505dbf6d089384aa` | 1.248.467 B | `19abbfff3d09ef00a5d88fcd2d3eb98918b351d1ab395baec2c90ce421304507` |
| `encoder.onnx.data` | idem | 681.652.224 B | `120fd622d4a987c3186767c9b177a66b4af9171a5aca799495ae1b992788059b` |
| `decoder.onnx` / `.data` | idem | 4.417 B / 59.760.640 B | `2b5bcee4a7c4396028ecd192515a91b94d8f3388a1415a1d051914f13d54ef95` / `ddb8f17ebd9053b93ca1aee831c539454bcf834a976ab8be7a4e877f95797b1b` |
| `joint.onnx` / `.data` | idem | 1.796 B / 37.822.592 B | `956f787346cd9068e0d0407b37c27517864cb95579da66b9af47a1ea61b5fb5a` / `a483a8583e470c17d0827aba0a118de0495fe5e533ddcdee7176996e769d4193` |

- Total INT4: **780.490.136 B**. Licença: **OpenMDW-1.1**. Base: `nvidia/nemotron-3.5-asr-streaming-0.6b`.
- WER divulgado pela Ottema (FLEURS pt-BR, normalizado, **não verificado aqui**): 10,37% (FP32 NeMo 11,18%; INT4 b32 sym 11,85%; NVIDIA base multilíngue zero-shot 13,86%).
- **O export INT4 NÃO é formato Sherpa-ONNX.** Segue o contrato `nemotron-asr-webgpu` (encoder INT4 MatMulNBits bloco 32 simétrico + decoder/joint FP32, `lang_id` pt-BR = 12, chunk fixo 560 ms). O pacote Sherpa usa outro contrato (`prompt_index` + `tokens.txt`). Alimentar os arquivos INT4 ao Sherpa não funciona — validado por inspeção do grafo ONNX (entradas/saídas conferem exatamente com o contrato documentado).

### Decisão de arquitetura
- **INT4 via ONNX Runtime direto** (`NemotronPtbrBackend`): único caminho que o artefato existente suporta, sem NeMo/Torch/GPU no ambiente STT.
- **INT8 via Sherpa-ONNX**: pipeline reprodutível preparado (`nemotron_ptbr_export.py`, exporter Sherpa pinado `eca2bc57fc7dce9e8044b3a62d0a3c88da70da78`, adaptação mínima: `from_pretrained` NVIDIA → `restore_from` do `.nemo` Ottema). **Não executado aqui** (exige NeMo do git main + torch; job de workstation/GPU). Quando executado, gera pacote transducer Sherpa (chunks 320/560) — consumido via Sherpa-ONNX, não por este backend; variante Sherpa do backend Arandu é trabalho futuro.
- **FP32 referência**: checkpoint `.nemo` não baixado/executado aqui (2,5 GB, exige NeMo). Validação numérica FP32 pendente.
- Chunk **560 ms** (não 320 ms): o artefato INT4 só suporta 560 ms. Chunk 320 ms exigiria a re-exportação Sherpa — nunca simulado. A opção `nemotron_chunk_ms` aceita 80–1120 no config, mas o backend rejeita qualquer valor ≠ 560 com `ValueError` explicativo.

## 3. Implementação

### Arquivos novos
| Arquivo | Conteúdo |
|---|---|
| `arandu_stt/nemotron_ptbr_features.py` | Log-mel compatível NeMo em NumPy puro (`MelExtractor`, `StreamingMel` incremental — frames bit-idênticos ao offline, diff máx. 0.0) |
| `arandu_stt/nemotron_ptbr_backend.py` | `NemotronPtbrBackend`: 3 sessões ORT CPU, warm-up, `recognize()` + streaming (`create_stream`/`feed_chunk`/`finish_stream`), pt-BR travado, chunk 560, `health()`, `close()` |
| `arandu_stt/nemotron_ptbr_export.py` | Pipeline Sherpa-ONNX INT8 a partir do `.nemo` Ottema (download + SHA-256, exporter pinado, verificação do pacote, `manifest.json`) |
| `arandu_stt/benchmarks/nemotron_bench.py` | Harness §8: WER/CER/exact-match, RTF, primeira parcial/finalização, P50/P95/P99, RSS, silêncio, JSON + CSV |
| `arandu_stt/tests/test_nemotron_ptbr.py` | 22 testes leves, sem download de modelo (sessões ORT falsas) |
| `scripts/deploy-nemotron-minipc.sh` | Deploy no mini PC (§10): pre-flight (AVX2 obrigatório; ausência de AVX-512/VNNI esperada), build da imagem, install+verify do modelo, `options.json` experimental com backup, systemd com auto-restart, health check, `status`/`rollback`, `--check-only`/`--dry-run` |
| `NEMOTRON-3.5-PTBR-2026-12-07.md` | Este relatório |

### Arquivos alterados
- `arandu_stt/model_catalog.py`: entrada `nemotron_ptbr_int4` (revisão, 11 arquivos + tamanhos, SHA-256 dos 6 pesos, 780.490.136 B, `runtime: 'onnxruntime-nemotron'`, `memory_limit_mb` 2048, `estimated_ram_mb` 900, `experimental: true`, OpenMDW-1.1) + verificação de runtime para o novo runtime.
- `arandu_stt/backends.py`: `create_backend(..., chunk_ms=None)` — ramo `nemotron_ptbr_int4` (limite de memória do catálogo, chunk repassado).
- `arandu_stt/server.py`: `Engine(..., chunk_ms=560)`, flag CLI `--chunk-ms`, `chunk_ms` no diagnóstico, `VERSION = '4.2.0'`.
- `arandu_stt/launcher.py`: opção `nemotron_chunk_ms` (padrão 560) → `--chunk-ms`.
- `config.yaml` (add-on e interno): versão 4.2.0, `nemotron_ptbr_int4` na lista de `stt_model`, opção `nemotron_chunk_ms: int(80,1120)` + schema.
- `arandu_stack/model_registry/models.json`: entrada do registro (16 STT, 32 total, `verified: false`, `experimental: true`).
- `arandu_stt/CHANGELOG.md`: entrada 4.2.0 (experimental, não publicada).
- `arandu_stt/README.md` + `docs/STT-MULTIMODEL.md`: documentação do novo runtime.
- `arandu_stt/tests/test_contextual_integration.py`: correção de teste **pré-existente** quebrado no HEAD (FakeEngine sem `clients`/`client_limit`; assert de versão `4.0.1` defasado → `4.2.0`). Confirmado idêntico em worktree limpo de c462621.
- `.github/workflows/tests.yml`: adicionado `psutil` às dependências de teste (o `Engine` importa psutil em `_process_tree_rss_bytes`; `requirements.txt` já o declara).

### Contrato de streaming implementado
Mel 16 kHz, preemphasis 0.97, n_fft 512, hop 160, Hann 400 centrada em 512, 128 mels Slaney, fmin 0, fmax 8000, `log(mel + 1e-10)`, padding reflect. Streaming: 56 quadros novos (560 ms) + 9 de cache = 65 de entrada; cache `cache_last_channel [1,24,56,1024]` e `cache_last_time [1,24,1024,8]`; decoder LSTM 2×640; joint RNNT; blank 13087; máx. 10 símbolos/quadro; detokenização ▁→espaço + remoção da tag `<xx-XX>`. Estado de encoder/decoder persiste por utterance e zera entre utterances; sem reload entre requests; sem rede durante inferência.

## 4. Medições reais (esta VM — NÃO o mini PC)

Ambiente: VM Linux, 4 vCPUs, 8 GB RAM, ONNX Runtime 1.23.2, CPUExecutionProvider. **Atenção:** o host físico da VM variou entre as execuções (Intel Xeon Platinum 8321HC @ 1,40 GHz nas primeiras; AMD EPYC 9D25 nas execuções do harness — ambos com AVX-512/VNNI, **diferentes** do i5-6500T, que não tem AVX-512/VNNI). vCPUs compartilhados. Nada aqui representa o mini PC.

### FLEURS pt-BR, 6 amostras, threads=2 (`benchmarks/nemotron_ptbr_fleurs6_threads2_2026-12-07.json/.csv`)
| Áudio | WER norm. | CER | Inferência | RTF | 1ª parcial | Finalização | Streaming = offline |
|---|---|---|---|---|---|---|---|
| 4,44 s | 0,200 | 0,102 | 4,69 s | 1,06 | 798 ms | 473 ms | sim |
| 4,80 s | 0,000 | 0,000 | 4,12 s | 0,86 | 1541 ms | 433 ms | sim |
| 11,88 s | 0,000 | 0,000 | 10,92 s | 0,92 | 810 ms | 383 ms | sim |
| 11,88 s | 0,000 | 0,000 | 9,77 s | 0,82 | 802 ms | 352 ms | sim |
| 31,50 s | 0,033 | 0,032 | 27,03 s | 0,86 | 1570 ms | 389 ms | sim |
| 37,14 s | 0,117 | 0,050 | 30,06 s | 0,81 | 2023 ms | 387 ms | sim |

Agregado: **WER médio 0,0583; CER médio 0,0307; exact-match 0,5; RTF médio 0,887 (máx. 1,056); P50 10,92 s; P95 30,06 s; load 5,87 s parede (2,12 s sessões + 3,59 s warm-up, execução com contenção); RSS após load 639 MB; RSS estável 764 MB.** Silêncio de 1 s → `''`, sem alucinação. Erros típicos: "diz que" inserido; "tornaram se" sem hífen; "oitocentos mil" por extenso; "planeta Terra" → "planeta".

### Varredura de threads, 2 amostras curtas (`benchmarks/nemotron_ptbr_fleurs2_threads124_2026-12-07.json`)
| Threads | RTF médio | 1ª parcial | RSS estável | WER |
|---|---|---|---|---|
| 1 | 0,779 | 834–1285 ms | 811 MB | 0,10 |
| 2 | 0,790 | 780–1195 ms | 815 MB | 0,10 |
| 4 | 1,868 | 1974–2693 ms | 815 MB | 0,10 |

Transcrição idêntica nas três configurações (determinística). **4 threads é muito pior** nesta VM — oversubscription em vCPUs compartilhados. No mini PC (4 núcleos físicos dedicados) o comportamento pode diferir; medir lá antes de fixar `threads`.

### Latência vs metas (§7)
| Meta | Medido aqui | Status aqui |
|---|---|---|
| Final ≤ 500 ms após fim da fala | finalize 352–473 ms (após endpoint; latência de endpoint VAD não medida) | **parcialmente** — finalize OK, fim-a-fim depende do VAD |
| Primeira parcial ≤ 500 ms | 780–2023 ms | **não atingido** (passo do encoder ~800 ms) |
| Finalização após endpoint < 200 ms | 352–473 ms | **não atingido** (contém o último passo do encoder) |
| RTF < 0,5 (prefer. < 0,25) | 0,77–1,06 | **não atingido** |
| RAM < 3 GiB | ~0,8 GiB estável | **atingido** |
| Sem throttling sustentado | temperatura não mensurável nesta VM (thermal = null) | **não medido** |
| Sem degradação em requests consecutivos | streaming/offline estáveis nas repetições; teste de longa duração não executado | **não medido** |

### Testes
- **Suíte nova `test_nemotron_ptbr`: 22/22 passam** (idioma travado aceita/rejeita, detokenização, chunk 560 apenas, mel streaming==offline incl. bordas, áudio vazio, determinismo, arquivos ausentes/truncados, load com sessões falsas, silêncio sem inferência, parciais monótonos, double-finish idempotente, reset de estado, 3 threads concorrentes serializadas, entrada do catálogo, factory, passthrough de `chunk_ms`).
- **Suíte completa STT: 71/71 passam em 5,1 s** (9 módulos). Antes deste trabalho ela travava/falhava por problemas pré-existentes (FakeEngine sem `clients` + assert de versão defasado, presentes no HEAD c462621); corrigidos com 5 linhas.
- `python -m compileall` e `py_compile` OK nos fontes tocados; `bash -n` OK no script de deploy.

## 5. O que NÃO foi feito / pendente (não inventar resultados)

1. **Validação no mini PC i5-6500T** (principal): RTF, primeira parcial, comportamento INT4 sem AVX-512/VNNI (saturação/corrupção), throttling térmico, carga concorrente (TTS + wake word + serviços leves), RAM sob carga real. Script de deploy pronto, não executado em hardware.
2. **Export INT8 Sherpa-ONNX não executado** — pipeline pronto (`nemotron_ptbr_export.py`), requer NeMo do git main + torch em workstation/GPU. Sem ele, não há comparação INT4 vs INT8 nem chunk 320 ms.
3. **FP32 referência não executada** — `.nemo` Ottema não baixado (2,5 GB, exige NeMo).
4. **Baseline comparativa não executada aqui** — `orukeet_int8` e `whisper_small` pulados (modelos não instalados nesta VM). Comparação vs backend atual, Whisper Small e Nemotron original deve rodar no mini PC com o harness (`nemotron_bench.py`).
5. **Fiação de parciais no servidor Wyoming** — backend expõe streaming; `server.py` ainda usa `recognize()` por utterance (comportamento atual preservado).
6. **Integração VAD/wake-word e validação real-HA** — não testadas (sem HA real aqui). Testes de VAD, restart de serviço, fallback do STT existente e estabilidade de longa duração são testes automatizados ainda não escritos (a suíte atual cobre o backend; integração é pendente).
7. **Cobertura do benchmark §8 incompleta** — apenas FLEURS pt-BR (6 amostras). Faltam: CORAA, sotaques nordestinos/pernambucanos, comandos de automação, nomes/números/datas, PT com termos técnicos em inglês, ruído de TV/música/ventilador, falsos positivos, clips de 1/3/5/10/30 s sistemáticos, streaming estendido, requests consecutivos.

## 6. Deploy, rollback e configuração recomendada

Deploy experimental (mini PC, após aprovação):
```bash
bash scripts/deploy-nemotron-minipc.sh        # pre-flight + build + install + systemd
bash scripts/deploy-nemotron-minipc.sh status # health + métricas
bash scripts/deploy-nemotron-minipc.sh rollback # restaura options.json anterior
```

Configuração experimental (não é o padrão de produção):
```yaml
stt_model: nemotron_ptbr_int4
nemotron_chunk_ms: 560
threads: 2        # medir 1 vs 2 no mini PC antes de fixar; 4 foi pior nesta VM
```
Rollback: selecionar `orukeet_int8` (ou restaurar o `options.json` com backup automático do script) e reiniciar o STT. O provedor padrão **não** foi alterado.

## 7. Próximos passos / aprovações necessárias

1. **Aprovação de Jaime para push + abertura do PR draft** (título sugerido: `feat(stt): integrate low-latency Nemotron 3.5 PT-BR streaming backend`) contra o branch de desenvolvimento adequado.
2. **Acesso ao mini PC** (ou execução local dos scripts por Jaime) para: instalar o modelo, rodar `nemotron_bench.py` com os modelos instalados (comparação real), medir RTF/parciais/temperatura no i5-6500T e executar o export INT8 em workstation/GPU.
3. Decisão sobre chunk 320 ms (depende do export Sherpa) e sobre fiação de parciais no servidor Wyoming.
