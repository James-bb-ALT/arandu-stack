# STT 4.2.1 — dez modelos locais

FastConformer original/adaptado e Whisper Tiny/Base/Small são preservados. Modelos TDT pt-BR incluem `parakeet_ptbr_30s` FP32 e `parakeet_ptbr_30s_int8` INT8; ambos usam `onnx-asr` e TDT nativo. Orukeet permanece o padrão. Novo e experimental: `nemotron_ptbr_int4` — Nemotron 3.5 ASR PT-BR INT4 (Ottema), ONNX Runtime CPU com streaming cache-aware genuíno (chunk 560 ms) e idioma travado em pt-BR; requer validação no mini PC i5-6500T antes de qualquer uso em produção. AVX-512 é usado automaticamente pelo ONNX Runtime quando presente (detecção + tier MLAS em `health()`; opção `nemotron_cpu_features: auto`, sem forçar); CPUs sem AVX-512 usam os kernels AVX2 do mesmo binário. CPU, duas threads por padrão, carga offline após instalação individual verificada. Sem pesos ou Torch no ambiente STT. Fluid Speech Pro não é oferecido porque sua documentação lista 25 línguas europeias, sem PT-BR. Granite só oferece a variante Q4_K_M verificada no catálogo atual.

Dashboard e AI Lab usam o mesmo catálogo: gravação/upload/player, comparação sequencial, RAW/FINAL, carga/inferência/total, WER/CER, exportação e aplicação confirmada com rollback. Portas e identificador Wyoming preservados. Consulte `docs/STT-MULTIMODEL.md` na raiz para licenças, tamanhos, revisões, validação e limitações. Os três novos motores sem pesos reais não são anunciados como acusticamente validados.

## Documentação histórica do FastConformer

# Arandu STT

STT local em português do Brasil para Home Assistant Assist, usando FastConformer CTC adaptado FP32 + motor contextual Arandu e protocolo Wyoming. A versão 2.2 usa o novo treinamento como padrão; veja [avaliação e reversão do modelo](MODEL_2.2.md).

Consulte [atualização e rollback](UPGRADE_2.0.md), [arquitetura](ARCHITECTURE_2.0.md) e [validação e limitações](REPORT_2.0.md).

## Instalação

1. Adicione este repositório em **Settings > Apps > Install app > ⋮ > Repositories**.
2. Instale **Arandu STT**.
3. Na primeira inicialização, aguarde o download do modelo adaptado FP32 (aprox. 456 MB) e a criação do inventário lexical a partir do Home Assistant.
4. O serviço anuncia `wyoming` e deve aparecer como descoberto em **Settings > Devices & services**. Aceite a descoberta.
5. Em **Settings > Voice assistants**, selecione `Arandu STT` como mecanismo de speech-to-text no pipeline desejado.

Se a descoberta automática não aparecer, publique a porta `10350/tcp` nas opções de rede do App e adicione manualmente a integração **Wyoming Protocol** usando o IP do Home Assistant e a porta `10350`.

Nota técnica: o URI de descoberta automática usa o hostname informado pelo Supervisor em `/addons/self/info`. Não use `arandu-stt` fixo; Apps instalados por repositório GitHub recebem prefixo interno do repositório.

## Opções

- `model_variant`: `adapted` (padrão, FP32 treinado) ou `original` (INT8 anterior). Reinicie após alterar.
- `threads`: threads de CPU do sherpa-onnx. Padrão: `2`.
- `padding_ms`: silêncio sintético ao fim do áudio (`0`, `100`, `200`, `300`). Padrão: `0`.
- `profile`: perfil do resolver. Produção: `full`.
- `debug_text`: grava RAW/FINAL nos logs e métricas; desligado por padrão.
- `refresh_inventory`: recria o léxico a partir dos registries do HA ao iniciar. Padrão: ligado.

Nomes, áreas e aliases HA são atualizados em background a cada 60 segundos por padrão.
`lexical_enabled: false` restaura o corretor anterior. `closed_vocabulary: false` preserva palavras desconhecidas.
`generic_weight` e `home_assistant_weight` configuram priors normalizados, inicialmente 7 e 10.
`inventory_refresh_seconds: 0` desativa atualização periódica. Veja opções completas em [UPGRADE_2.0.md](UPGRADE_2.0.md).

## Privacidade

O App consulta localmente os registries de entidades, dispositivos e áreas do seu próprio Home Assistant para montar o léxico. O inventário fica em `/data` dentro do App e não é enviado ao projeto Arandu.

## Modelo e licença

Os pesos não são incluídos no Git. Na primeira inicialização, o App baixa o modelo adaptado da release 2.2.0. É um derivado do checkpoint `nvidia/stt_pt_fastconformer_hybrid_large_pc`, distribuído sob CC BY-NC 4.0 com atribuição NVIDIA e Arandu. A opção `original` baixa a conversão INT8 anterior.

O checkpoint upstream é **CC BY-NC 4.0**. Portanto, o uso dos pesos possui restrições de uso comercial independentes da licença do código do Arandu.

Orukeet INT8 é o padrão em instalações novas; seleções existentes são preservadas. O checkpoint continua multilíngue: o decoder sherpa transducer não possui parâmetro suportado para forçar PT-BR. Não há filtro que prometa essa restrição.
