# Correções pro STT e feedback de cancelamento — 2026-12-08

> Relatório histórico do primeiro draft. Após atualizar a branch com a main,
> as versões desta alteração são app/integração 11.4.9 e STT 4.2.1;
> NLU 0.7.2 permanece a versão do motor já integrado.

Tarefa do painel Arandu Stack #4 ("Correções pro stt e feedback").
Branch: `feat/stt-cancel-feedback` (PR draft contra `main`).

## Resumo

Três sintomas relatados pelo Jaime, todos reproduzidos aqui antes da correção:

1. **Cancelar era mudo.** Ao dizer "cancela", a reprodução parava e nada era
   dito, e o satélite parava de receber áudio. Causa: `cancel_request`
   devolvia `response_text=''` — o pipeline terminava sem fala.
2. **"cancel" não era corrigido.** O ASR às vezes emite "cancel" em vez de
   "cancela"/"cancelar" e o corretor deixava passar. Causa: em produção o
   vocabulário é aberto (`config/lexical.json`, `closed_vocabulary: false`)
   e o desvio de OOV do decodificador descartava todos os candidatos,
   inclusive as confusões curadas de `asr_confusions.json`.
3. **"cancela" no meio da frase não cancelava.** `cancellation()` só aceitava
   a frase inteira ou o fim do texto. Dizer "cancela" no meio de outras
   palavras (ex.: com a TV tocando) não interrompia nada.

## O que mudou

### NLU — `voice_controls.py`

`cancellation()` passa a detectar "cancela"/"cancelar"/"cancel" em qualquer
posição da transcrição. Proteções (fail-closed, com testes):

- **Escopo preservado:** "cancela o timer/alarme/despertador/lembrete/
  limpeza/agendamento/aviso/rotina" continua indo para a gramática NLU
  (cancelamento daquele item), não aborta a execução em curso.
- **Portão:** "abre/fecha a cancela" não cancela — "cancela" ali é o
  substantivo (portão). (Antes, "abre a cancela" cancelava por engano,
  porque terminava em "cancela".)
- **Negação:** "não cancela" / "nunca cancela isso" não cancelam — a
  negação fica com a camada semântica do NLU, como "não desliga".
- **"para"/"pare" inalterados** (só frase inteira ou fim): "para" no meio
  costuma ser preposição ("liga a luz para mim") e "para o timer" é
  cancelamento com escopo.

### NLU — `contextual_runtime.py` (`cancel_request`)

A resposta do cancelamento passa a ser falada:

- parada bem-sucedida (ou nada tocando): `"Cancelado."`;
- parada tentada e falhada: `"Não consegui parar a reprodução."`.

A fala é a resposta do pipeline, depois da parada, e não reinicia a
reprodução. É o mesmo caminho já usado pelos outros resultados
`cancelled` do ficheiro (`speech="Cancelado."`). A confirmação falada é o
que encerra o turno normalmente e devolve o satélite à escuta da palavra
de ativação.

### STT — `decoder.py` + `asr_confusions.json`

- `"cancel": "cancela"` adicionado às confusões curadas (`words`), e
  `"temperatua": "temperatura"` (mesma classe de erro que "imperatura",
  já curada; é o exemplo usado pela própria suíte de testes).
- O decodificador isenta tokens com alias conhecido do desvio de OOV em
  vocabulário aberto: a correção curada passa a valer também em produção.
  Efeito colateral intencional: as correções curadas existentes
  ("ventulador", "temperatua") voltam a funcionar no modo aberto — antes
  nenhuma funcionava em produção. Palavras desconhecidas sem confusão
  curada continuam preservadas (`liga xyzqvv` inalterado).

## Verificação (nesta máquina Linux, 2026-12-08)

Reprodução antes da correção (config de produção, `closed_vocabulary: false`):

- `"cancel"` → `"cancel"` (não corrigido); `"a tv ta tocando e cancel"` → sem correção;
- `"liga o ventulador do escritorio"` → `"liga o ventulador do escritório"` (sem correção);
- `cancellation('a tv ta tocando e cancela a musica')` → `False`;
- `cancel_request` devolvia `response_text=''`.

Depois da correção:

- `"cancel"` → `"cancela"`; `"a tv ta tocando e cancel"` → `"a tv tá tocando e cancela"`;
- `"liga o ventulador do escritorio"` → `"liga o ventilador do escritório"`;
  `"qual a temperatua do quarto"` → `"qual a temperatura do quarto"`;
- `cancellation()` — 31 casos verificados (meio de frase, escopo, portão,
  negação, preposição "para");
- `runtime.process("cancela")` → `code='cancelled'`, `response_text='Cancelado.'`;
  `process("a tv ta tocando e cancela a musica")` → idem;
  `process("cancela o timer")` → segue para a gramática (não é cancelamento global).

Testes:

- STT: `tests.test_contextual_lexical` + `tests.test_lexical_public` — 30/30;
  suíte STT completa — 41 testes, 3 erros pré-existentes de importação
  (mesmos 3 na árvore limpa).
- NLU: `tests.mlp.test_contextual` — 36 testes, OK (9 skipped: e2e Rust,
  sem `ARANDU_NLU_BINARY`); suíte NLU completa — 221 testes, 3 falhas +
  25 erros, o mesmo conjunto pré-existente da árvore limpa (217 testes;
  +4 testes novos). Erros de distribuição são falta de `ruby` nesta VM.
- Motor Rust não alterado (só Python); `mlp-check`/cargo indisponíveis nesta VM.

## Versões

- NLU (motor): `0.7.1` → `0.7.2` (`config.yaml` nos dois locais + `addon/CHANGELOG.md`).
- STT: `4.1.0` → `4.1.1` (`server.py`, `config.yaml`, READMEs, `CHANGELOG.md`, User-Agent do VAD).
- Integração: manifesto `11.4.7` → `11.4.8` (nas duas cópias); `arandu_stack/CHANGELOG.md` com entrada `11.4.8`.
  A versão do app (`APP_VERSION`, `arandu_stack/config.yaml`) fica em `11.4.7`,
  como no PR #32.

## Atenção ao merge — sobreposição com o PR #32

- O PR #32 (auditoria NLU, não merged) reivindica as **mesmas versões**
  `0.7.2` / `11.4.8` e já alterou as **mesmas linhas** de `cancel_request`
  (fala `"Não consegui parar a reprodução."` quando a parada falha). Este PR
  incorpora essa fala e acrescenta `"Cancelado."` no sucesso — ao juntar os
  dois, manter as duas falas (a lógica já está unificada aqui).
- Quem fizer merge primeiro define as versões; o outro PR precisa de rebase.

## Por validar (falta Home Assistant real)

- Dizer "cancela" com música/TV tocando: confirmar que se ouve "Cancelado.",
  que a reprodução para e que o satélite volta a responder à palavra de
  ativação nas vezes seguintes (o "parar de receber áudio" relatado).
- "cancela" no meio de fala da TV: confirmar o cancelamento imediato.
- "abre/fecha a cancela" (portão, se existir) e "cancela o timer/alarme":
  confirmar que não há cancelamento global.
- Cancelamento durante TTS longa: confirmar que a fala "Cancelado." não
  compete com áudio residual.
- Não há cancelamento por parciais de streaming: o Wyoming só entrega a
  transcrição final ao agente de conversa, por isso "cancela" no meio da
  frase só age quando a transcrição final chega. Interromper no meio da
  elocução (antes do fim de fala) exigiria suporte no protocolo Wyoming —
  fora do escopo desta tarefa.
