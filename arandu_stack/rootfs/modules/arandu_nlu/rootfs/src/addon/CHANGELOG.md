# Changelog

## 0.7.2

- Rejunta verbos partidos pelo STT ("desde liga" → "desliga", "des liga" → "desliga") no normalizador, com cobertura em v1–v4; porcentagem por extenso ("cinquenta por cento") no v1; templates de `device.status` sem área ("como está o {device}").
- Endurece o motor: teto de 32 alvos em `resolve_primary_areas`, sem pânico em caracteres multibyte, servidor continua em erros transitórios de `accept`/`spawn`, `number()` finito, `clock_time` rejeita frações, repair de `area` e tetos em `review_proposal`.
- Corrige a integração: planos v5 passam o `intent` (antes `TypeError` engolido como `unavailable`); música v3 com autenticação, preflight e `media_id` resolvido pela busca; `get_state` misturado a efeitos é rejeitado em v2/v3; anti-duplicata só bloqueia tentativas de resultado incerto; avisos e jobs agendados com falhas registadas; cancelamento avisa quando a parada falha.
- Auditoria completa em `NLU-AUDIT-2026-12-07.md`. Validação em Home Assistant real e ARM64 pendente.

## 0.6.5

- Preserva nomes em timers naturais (`timer para pizza de 15 minutos`, incluindo nomes compostos).
- Sincroniza a versão do pacote nos lockfiles para builds offline/locked reproduzíveis; mantém o contrato temporal e as exclusões tipadas.

## 0.4.5

- Execute collective room/category actions on all available authorized devices, skipping offline members from the initial snapshot.
- Reject empty target sets and plans whose availability, permissions or membership change before execution.
- Report a missing named device using the understood target, preserving request-local Unicode without logging the utterance.
- Update the add-on and Python integration together; v1–v3 remain compatible.

## 0.4.0

- Add contextual name/room set resolution, safe collective area shutdown and bounded dialogue choices.
- Add metric queries with unit validation, informative global/local lists and configurable low battery threshold.
- Associate personal devices and sensors using Home Assistant metadata and explicit bindings.
- Consume dynamic HA location observations with mandatory provider timestamps; never infer physical location from registered area.
- Add private-data-free version/protocol diagnostics and specific spoken failure reasons.
- Keep v1–v3 and `/health` compatible. Update the Python integration separately from the add-on.

## 0.3.2

- Publish only `addon/`; remove the stale duplicate store app.
- Preserve the public `ptbr_nlu` slug and repository identity.
- Synchronize Rust, add-on and integration versions; validate store structure
  and distribution changes in the standard gate.
- Include runtime license resources and provide separate reproducible ZIPs.
- Document store refresh, source image rebuild, manual integration update and rollback.

## 0.3.1

- Set the contextual implementation's release version to 0.3.1.
  The obsolete duplicate still advertised 0.2.0 until 0.3.2.
