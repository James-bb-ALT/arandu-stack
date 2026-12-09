# 4.2.1 — 2026-12-07 (experimental, não publicado)

- AVX-512 no Nemotron PT-BR INT4: já suportado pelo wheel oficial do ONNX Runtime (1.23.2) — os kernels MLAS são escolhidos por CPUID em tempo de execução (SGEMM AVX-512F; MatMulNBits/QNBit AVX-512-VNNI quando presente), sem build separado e sem opção de forçar. Novo: detecção explícita de instruções da CPU no startup/health (`nemotron_ptbr_cpu.py`: AVX/AVX2/FMA/VNNI/AVX-512F/BW/DQ/VL/VNNI/BF16 + tier MLAS esperado), opção `nemotron_cpu_features: auto` (somente `auto`; qualquer outro valor é rejeitado), pre-flight do deploy registra todas as flags AVX-512 (nunca exige), e 10 testes novos de detecção/fallback AVX2 (i5-6500T). Nenhuma mudança no caminho de inferência; provedor padrão inalterado. Verificado nesta VM (EPYC 9D25): probe CPUID replica a decisão MLAS (`avx512vnni`) e executa `zmm`/`vpdpbusd`; re-benchmark FLEURS 6 amostras threads=2 após a mudança — ver `NEMOTRON-3.5-PTBR-2026-12-07.md` §8.

# 4.2.0 — 2026-12-07 (experimental, não publicado)

- Adiciona Nemotron 3.5 ASR PT-BR INT4 (Ottema) como backend STT opcional e experimental: ONNX Runtime CPU, streaming cache-aware genuíno (chunk 560 ms), idioma travado em pt-BR (lang_id 12), modelo residente com warm-up. Pesos pinados (revisão `ba78e80`), SHA-256 verificado, sem NeMo/GPU e sem rede durante a inferência.
- Validação real nesta VM (não é o mini PC): 6 amostras FLEURS pt-BR, WER normalizado 0,00–0,20, RTF 0,77–0,83, RSS estável ~0,8 GiB; streaming idêntico ao offline nas 6 amostras. Latência alvo (RTF < 0,5, primeira parcial ≤ 500 ms) NÃO atingida aqui — exige medição no i5-6500T. Detalhes em `NEMOTRON-3.5-PTBR-2026-12-07.md`.
- Provedor padrão inalterado (`orukeet_int8`); rollback imediato pela seleção de modelo. Variante INT8 Sherpa-ONNX (chunk 320 ms) documentada como pipeline de exportação separado, ainda não executada.

# 4.1.0 — 2026-11-27

- Adiciona Parakeet TDT V3 pt-BR INT8 com pesos pinados, instalação verificada, carga residente e seleção no AI Lab e configurações.
- Mantém a variante FP32 e Orukeet como padrão. Não anuncia Fluid Speech Pro (sem PT-BR declarado) nem quantizações Granite sem arquivos verificados.

# 4.0.2 — 2026-11-12

- Limites de conexões/captura na porta Wyoming direta e rejeição explícita de saturação, sem alterar o modelo selecionado.
- Métricas separadas de buffering/captura/resample, estado ocupado e rotação limitada dos logs. Wake, VAD externo e entrega Assist não são inferidos dessas durações.

# 4.0.1 — 2026-11-11

- Orukeet INT8 como padrão de instalações novas. Preserva seleção explícita e FastConformer legado sem campo stt_model.
- Documenta ausência de controle de idioma no decoder transducer; não anuncia bloqueio PT-BR inexistente.

# 4.0.0 — 2026-11-10

- Oito modelos: adiciona Parakeet pt-BR 30s/TAGARELA, Orukeet transducer INT8 e Granite TurboCTC Q4 aos quatro existentes.
- Instalação individual pinada, hashes, espaço pré-verificado, extração segura, carga de validação e promoção atômica.
- onnx-asr compartilhado; transcribe.cpp CPU compilado e persistente. Sem pesos ou Torch no ambiente STT.
- AI Lab integrado compara até oito sequencialmente; preserva correção opcional, Wyoming e rollback. Orukeet validado com voz sintética; outros três novos motores sem inferência real nesta entrega. Detalhes em docs/STT-MULTIMODEL.md.

# 3.0.0 — 2026-11-10

- STT multimodelo: FastConformer legado e faster-whisper Tiny/Base/Small CPU INT8, duas threads por padrão.
- Catálogo e instalação verificada, revisão Hugging Face fixada, inicialização offline, isolamento de comparações e diagnóstico do motor real.
- Preserva Wyoming 10350/ID legado e o corretor contextual, com proteção de ação/negação. Laboratório nativo no app integrado; detalhes em docs/STT-MULTIMODEL.md na raiz do repositório.

# Changelog

## 2.2.0 — 2026-10-14

- Novo modelo FP32 como padrão, promovido após avaliação prática e autorização explícita do proprietário.
- Continuação do checkpoint 2.1 com 272 clipes sintéticos e gravações humanas anteriores, dando mais peso a “ventilador” e “Jaime”; 25 épocas e apenas decoder CTC atualizado.
- No teste fixo de 17 gravações, WER passou de 20,00% para 18,52%. O proprietário observou melhoria significativa em suas falas reais; o teste pequeno é mantido como registro técnico, sem substituir essa avaliação.
- Download da release 2.2.0 com novo identificador de cache e SHA256 fixado; modelos antigos e rollback ao original preservados.
- Ferramentas de dataset, treino, geração e comparador organizadas e versionadas; documentação de desenvolvimento e treinamento centralizada.
- CI corrigido para conferir a versão atual e executar testes do aplicativo, pipeline offline e comparador.

## 2.1.0 — 2026-10-14

- Modelo FastConformer adaptado FP32 como padrão, com pesos publicados separadamente na release e SHA256 verificado no download.
- Adaptação apenas do decoder CTC, encoder e tokenizer preservados; 36 épocas, checkpoint escolhido na época 24 pela validação.
- WER no teste Windows permaneceu 20,00%; CER passou de 6,58% para 6,04%. Promoção solicitada pelo proprietário; sem ganho de WER comprovado.
- Opção `model_variant: original` restaura o modelo INT8 anterior. Pesos anteriores e identificador Wyoming preservados.
- Instalação HAOS e consumo no hardware do usuário ainda requerem validação. Consulte `arandu_stt/MODEL_2.1.md`.

## 2.0.0 — 2026-10-06

- Novo corretor contextual modular, independente do FastConformer, ativo por padrão no perfil `full`.
- Vocabulário fechado configurável, proteção de palavras válidas, gramática funcional, números, horários, unidades e compostos.
- Datasets canônicos organizados, deduplicação por origem, manifesto SHA-256 e dataset de nomes fornecido com 569 registros.
- Preservação de grafias válidas de nomes com/sem acento, sem inflar frequências de variantes equivalentes.
- Candidatos indexados, RapidFuzz/Levenshtein, fonética PT-BR, priors limitados, n-gramas e beam search.
- Metadados por palavra/frase, confiança heurística, baixa confiança e erros Wyoming estruturados.
- Contexto HA periódico com andares, aliases, automações e publicação atômica de snapshots.
- Perfis anteriores e rollback preservados; dependências, inferência INT8 e descoberta Wyoming mantidas.
- Testes de integração TCP, regressão, disponibilidade, privacidade; avaliações WER/CER e utilitário opcional de calibração.

Status: implementação local e build Docker verificados; validação de fala real e instalação HAOS pendentes.

## 0.1.1

- Descoberta Wyoming e testes de protocolo do MVP FastConformer INT8.
