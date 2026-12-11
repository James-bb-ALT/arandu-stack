# Arandu Assistant

**v12.0.0 — LLM multi-backend:** seleção explícita de engines, perfis por
modelo e engine, limites monitorados, benchmark e comparação de threads.
Os backends alternativos são experimentais e exigem artefatos e modelos
compatíveis; medições em hardware de destino e Home Assistant permanecem
pendentes. Consulte [arquitetura, instalação e limitações](docs/LLM-MULTI-BACKEND.md).

**v11.4.9 — Cancelamento por voz:** corrige o reconhecimento de “cancel”,
trata “cancela” em frases e fornece confirmação falada. A validação em
Home Assistant e satélite reais permanece pendente.

Os destaques de versões abaixo são históricos.

**v11.3.0 — STT Multimodelo + Silero VAD v6.2 + WebRTC Audio Processing:** Novos backends `parakeet_ultra_q8`/`q4` (`transcribe.cpp`), `phonon_2_5` (`fermion-research`) e `nemotron_unified_0_6b` (NVIDIA NeMo isolado), detecção de atividade vocal via Silero VAD ONNX v6.2 CPU, pré-processamento acústico WebRTC (HPF, NS, AGC2, AEC3 com referência far-end explícita) e presets/player pós-processamento no AI Lab — veja [Resultados STT v11.3.0](docs/STT_MULTIMODEL_VAD_WEBRTC_RESULTS.md).

**v11.2.0 — Pipeline Universal & Model Hub Unificado:** Orquestração progressiva NLU v5 -> Decision -> LLM + Home Graph sem bloqueios precoces, `UnderstandingFrameV2` multi-turno, `QuerySet` derivado de `generated_semantics_ptbr` e registro unificado de 25 modelos (STT, TTS, Decision e LLM) — veja [Resultados e Matriz v11.2.0](docs/PIPELINE_UNIVERSAL_MODEL_HUB_RESULTS.md).

**Fases 5 e 6 Integradas:** NLU avançado com ações contextuais, automações estritas (`skip_condition: false`), gerenciamento de listas de afazeres (`todo.*`), consultas e histórico agregados sem sobreposição ([Documentação da Fase 5](docs/PHASE-5-IMPLEMENTATION.md)); e sistema de Intercom e anúncios domésticos determinísticos unidirecionais por área e satélite via `assist_satellite.announce` e fallback `tts.speak`, com confirmação de transmissão geral e zero chamadas neurais ([Documentação da Fase 6](docs/PHASE-6-ANNOUNCEMENTS.md)).

Preserva a [Fase 4 de concorrência e observabilidade](docs/PHASE-4-PERFORMANCE.md) e a Fase 3 integrada ([Decision multimodelo CPU/GPU Intel](docs/PHASE-3.1-DECISION-MULTIMODEL.md), LLM 2.0 e [NLU temporal](docs/FASE-3.2-NLU-TEMPORAL.md), com alarmes, lembretes, timers e exclusões coletivas).

Um único app para Home Assistant com **Wake, STT, NLU, Decision, LLM e TTS**.
Todos os motores estão incluídos na mesma instalação. Você ativa, desativa e
configura cada módulo pela WebUI, sem instalar seis apps separados.

Orukeet INT8 é o STT padrão em instalações novas; seleções existentes são preservadas. O [LLM responde a conversa geral](docs/INTELLIGENCE-v6.0.0.md) e o Decision tem resolução rápida para ação/alvo explícitos.

[Fase 1 de segurança semântica](docs/NLU-HARDENING-PHASE1.md): restrições operacionais recusam o plano inteiro, consultas/conversa não autorizam efeitos e o NLU reconhece mais formas naturais sem alterar os modelos.

O STT oferece dez opções, incluindo FastConformer, Whisper, Parakeet, Orukeet, Granite e o Nemotron PT-BR experimental, instaláveis individualmente pela dashboard. O [laboratório de voz nativo](docs/STT-MULTIMODEL.md) grava, compara o mesmo áudio e mede carregamento/inferência sem executar ações.

Decision 2.0: [algoritmo, validação A/B e limites](docs/DECISION-v2.0.0.md).

LLM 3.0: [engines, benchmark e limites](docs/LLM-MULTI-BACKEND.md); [contratos tipados v2](docs/LLM-v2.0.0.md).

**Versões: app 12.0.0 / HACS 12.0.0 / NLU 0.7.2 / Decision 3.0.0 / LLM 3.0.0 / STT 4.2.1 / TTS 0.2.2.** [Histórico de alterações](arandu_stack/CHANGELOG.md).

HACS 3.0.1: pedidos não compreendidos em origens ReSpeaker recebem apenas
“Não entendi.” e encerram o diálogo. Identificação pelo dispositivo registrado
(modelo/nome/hostname); não aplica esse perfil a todo ESPHome ou Raspberry Pi.
Atualize a integração HACS e reinicie o Home Assistant para carregar a correção.

TTS 0.2.2 mantém a fala completa antes de reproduzir no Home Assistant e limita filas e buffers. Recarregue
a integração Wyoming após atualizar; pode aumentar a espera inicial. A validação
de frases longas pelo usuário ainda apresentou falhas; não é uma solução definitiva.

ReSpeaker com base antiga 2026.6.0: [migração do driver I2S externo para o oficial](arandu_stack/ESPHOME-AUDIO.md).
O perfil 3.0.1 preserva o microfone 48→16 kHz; atualizar o app não instala firmware no satélite.

**Fluxo de inteligência agora mostra requisições reais.** Na WebUI do app, consulte
as últimas 50 requisições, estados e tempos de preparação, fila, NLU, Decision,
LLM, validação e execução no HA. Atualização a cada 2 segundos só com a seção aberta,
exportação JSON e texto reconhecido opcional. O histórico fica apenas em memória.
Wake/STT/TTS aparecem como não observados: não é uma medição de áudio do satélite.
Atualize app e HACS e reinicie o HA. [Como usar e limites](docs/REQUEST-TRACES.md).

Cabeçalhos usam SVG sem moldura branca; o ícone PNG do app tem transparência ao
redor do bloco verde-petróleo. O PNG original com margem branca fica como referência.

**Conhecimento em movimento.** Nova identidade verde-petróleo e dourada, símbolo
Arandu original e variantes SVG. WebUI com visão geral, módulos, fluxo explicativo,
frases, logs e ajuda; temas claro/escuro/sistema. AI Lab reorganizado em Testar,
Comparar e Avançado, respeitando o tema HA e a simulação por padrão. Processo,
política do Assist e prontidão dos modelos continuam separados.
Veja [design e capturas](docs/design/README.md) e o [mapa do workspace](docs/WORKSPACE.md).
Abra `Arandu.code-workspace` para uma única raiz de desenvolvimento.

No último fallback, o LLM recebe a fala original e pistas compactas do NLU e do Decision. Pode discordar dessas pistas; elas não autorizam execução. NLU ou Decision aceitos continuam encerrando o fluxo antes do LLM.
Decision executa a ação inferida sem confirmação verbal quando a confiança
conjunta calibrada de intenção e alvo é **pelo menos 80%**, há margem suficiente
e o alvo está inequivocamente identificado e autorizado. Isso vale mesmo quando
o verbo transcrito não é reconhecido literalmente. Sem calibração válida,
similaridade bruta não é tratada como porcentagem de certeza. O LLM mantém sua
política de confirmação para hipóteses incertas. A transcrição original é preservada.
Tipos de aparelho e suas entidades de controle são independentes: TV/televisão/
televisor e ar/ar-condicionado/split podem ser controlados por switches IR quando
o catálogo identifica esse tipo e oferece a ação pedida. Inclui nomes equivalentes
de iluminação, ventiladores, cortinas/persianas e demais categorias conhecidas.
Sem cômodo explícito, os tipos genéricos usam o cômodo de origem; sem alvo capaz
nesse cômodo, a integração não desliga um aparelho de outro cômodo por aproximação.

Para o ReSpeaker com falha `md_reader`/12 e cortes de áudio, há um
[perfil ESPHome 2026.10.1](arandu_stack/ESPHOME-AUDIO.md) sem Bluetooth, com buffers
HTTP persistentes e tarefas compatíveis em PSRAM. `active: false` não desliga BLE.
O perfil teve configuração validada e C++ gerado; reprodução física ainda não foi
validada. Aplicar ao firmware do satélite; atualizar o app não instala esse ajuste.

AI Lab mostra durações
em segundos a partir de 1.000 ms e em milissegundos abaixo disso. Otimização para CPU:
duas threads por modelo por padrão, sem reserva de núcleos; Decision e LLM
permanecem carregados após o primeiro uso e não calculam simultaneamente.
NLU resolve primeiro, Decision só entra se necessário e LLM fica como último
fallback habilitado. O prompt do LLM foi compactado, mantendo validação e
confirmação de hipóteses. Desempenho no i5-6500T ainda não medido.

**Volume e cancelamento por voz:** “volume 3” ajusta a saída do satélite de origem
para 30%; “volume 5 por cento” ajusta para 5%. “Cancela”, “para”, “deixa pra lá”
e “nada” encerram a interação, inclusive ao final de uma fala abandonada, e
descartam comandos daquele usuário/origem em andamento ou na fila. O áudio é
interrompido pela saída compatível do próprio satélite, sem nova resposta falada.
Em Configurar → **Saídas de áudio — ver e editar associações**, veja todas as
ligações origem → saída e seu estado. Adicione vários aparelhos na mesma tela;
“Salvar e concluir” começa desmarcado. Envie sem preencher nada para salvar todas
as alterações e fechar. Identidade de voz tem uma seção separada, com o mesmo
cadastro em sequência. As alterações da sessão só entram em vigor ao concluir.
Associe o media player quando ele pertencer a outra integração/dispositivo.
A saída precisa estar exposta
ao Assist, autorizada e oferecer volume/parada ou pausa. Serve para ESPHome,
Fully Kiosk, Wyoming e outras integrações com esse contrato. Ouvir a interrupção
durante a fala depende do microfone/firmware; sem escuta simultânea, reative a
escuta pelo método suportado pelo aparelho. Ações já enviadas ao HA não são desfeitas.

Com **app 0.4.0 + HACS 0.7.0**, escolha quais camadas participam dos comandos reais
em **Configurações → Dispositivos e serviços → Arandu Assistant → Configurar →
Camadas de inteligência**. Decision e LLM são independentes e começam desligados.
Salvar aplica a política às novas requisições, sem reiniciar nem trocar o agente.
Iniciar um processo na WebUI não habilita seu uso na pipeline.
Desde **app 0.5.0 + HACS 0.8.0**, Decision analisa ação, dispositivo e área.
Quando houver uma hipótese de ação incerta, o agente pergunta “É isso?” e só
executa após confirmação, com nova validação do Home Assistant.
Veja [uso, segurança, diagnóstico e testes das camadas](arandu_stack/INTELLIGENCE.md).

[![Abrir Arandu Assistant no HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=jaimevictor&repository=arandu-stack&category=integration)
[![Adicionar os apps Arandu ao Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fjaimevictor%2Farandu-stack)

## Instalação

1. Adicione este repositório à loja de apps do Home Assistant OS/Supervised.
2. Instale somente **Arandu Assistant** e abra sua WebUI.
3. Ative os módulos que deseja usar. O NLU inicia por padrão; os demais começam
   desativados. Desativar encerra o processo e seus subprocessos, liberando memória.
4. Para usar o agente de conversa e as frases personalizadas, instale a integração
   **Arandu Assistant** pelo HACS e reinicie o HA. Essa integração é a ponte
   necessária dentro do HA Core; o código dela está neste mesmo repositório.
5. Em **Dispositivos e serviços**, configure o **Arandu Assistant descoberto**.
   Os endereços são preenchidos automaticamente pelo app. Se não houver Supervisor,
   use Adicionar integração e informe o hostname e porta **11555** para NLU,
   com painel opcional no mesmo hostname e porta **8099**.
6. Para áudio, configure o **Arandu Wyoming descoberto automaticamente**. STT,
   TTS e Wake ativos compartilham a porta **10212**. Depois escolha os motores
   na pipeline Assist. Se já configurou o TTS, recarregue essa integração após
   ativar o STT para que o HA crie a entidade de reconhecimento.

Exemplo de hostname: `<prefixo-da-loja>-arandu-stack`. O slug `arandu_stack`
foi preservado para atualizar o app anterior sem perder as frases salvas.
NLU e painel usam o mesmo hostname; mudam apenas as portas.
A integração mantém o domínio técnico `local_nlu` para compatibilidade.

## O que está dentro do app

| Módulo interno | Motor | Porta | Inicialização padrão |
| --- | --- | --- | --- |
| NLU | Interpretador contextual Rust | 11555 | Ativado |
| Wake | Wyoming openWakeWord | 10212 conjunta; 10400 direta | Desativado |
| STT | FastConformer, Whisper, Parakeet, Orukeet, Granite | 10212 conjunta; 10350 direta | Desativado |
| Decision | E5 Small (padrão), MiniLM Multilingual, E5 Base; CPU / GPU Intel explícita | 11557, somente loopback | Desativado |
| LLM | Tucano 2 Qwen 0.5B Instruct, GGUF comunitário Q4_K_M | 11558, somente loopback | Desativado |
| TTS | Piper / Pocket | 10212 | Desativado |

Uma imagem, um app, um painel e uma configuração persistente. Os módulos mantêm
processos e ambientes Python isolados; dependências instaladas não significam
modelos carregados. O painel inicia apenas os módulos habilitados.
O pacote fica maior no disco porque já contém os runtimes de todos os motores;
pesos e vozes são baixados separadamente.

## Configuração e frases

Na WebUI você pode ativar, desativar, reiniciar e configurar cada módulo usando
campos, switches e dropdowns. Não há editor JSON. Salve as opções e reinicie o
módulo, ou use **Salvar e reiniciar** quando ele estiver ativo.

| Módulo | Ajustes expostos na UI |
| --- | --- |
| Wake | Alexa, Hey Jarvis, Hey Mycroft, Hey Rhasspy ou Okay Nabu; threshold; trigger level; intervalo entre detecções |
| STT | Oito modelos, instalação individual, variante FastConformer, perfil, threads, padding, léxico e contexto |
| NLU | Frases personalizadas, limite do comando, duração do contexto e aviso de bateria |
| Decision | Modelo, processador, instalação/preparação, threads, confiança calibrada e margem mínima |
| LLM | Download, threads, contexto, limite de tokens e temperatura |
| TTS | Voz, pré-carga, threads, limite da fala, reserva, Pocket e servidor remoto |

A palavra selecionada no Wake é aplicada a todas as conexões do serviço, inclusive
quando um cliente solicita outro nome. Recarregue o motor Wake no Assist após mudar.
Use **app 0.3.5 + integração HACS 0.6.6 ou posteriores** para a descoberta automática
do agente Arandu Assistant, independente da descoberta Wyoming de áudio. Instalar
pelo HACS baixa os arquivos; reinicie o HA para carregar o fluxo de descoberta.
Se já existe uma entrada configurada, ela é mantida e não aparece outro cartão.
HACS 0.6.6 corrige o erro 500 ao abrir Configurar no HA com `probatio`; os
endereços continuam sendo validados ao salvar, sem validadores privados no formulário.
Endpoints vazios são preenchidos
automaticamente pelo app instalado no Supervisor, após verificar a saúde do NLU.
Entradas com nomes padrão antigos passam a se chamar Arandu Assistant; IDs,
políticas e nomes personalizados são preservados.
Tokens ficam ocultos; deixar um campo de senha vazio mantém o valor salvo.

Cadastre até 200 atalhos, por exemplo:

`hora do cinema` → `apague a luz da sala`

A correspondência é exata após normalização Unicode, caixa e espaços. A expansão
ocorre uma única vez, sem regex ou execução de código. A integração preserva
usuário, dispositivo e contexto e continua validando exposição, disponibilidade,
capacidades e permissões antes de executar ações.

As políticas e preferências de dispositivos do NLU continuam nas opções da
integração HA. Decision e LLM permanecem experimentais: estão disponíveis no
AI Lab, sem assumir automaticamente a execução do agente de produção.
O gateway do painel encaminha o catálogo autorizado aos motores internos.

## Logs e diagnóstico

Abra **Logs** no menu do Arandu Assistant. Escolha todos ou filtre por aplicativo,
Wake, STT, NLU, Decision, LLM ou TTS. A página atualiza a cada cinco segundos
enquanto estiver aberta; você pode pausar, atualizar manualmente e baixar os
registros exibidos. O botão **Ver erro** de um módulo abre sua fonte diretamente.

Erros antigos dos módulos continuam disponíveis após atualizar, pois os arquivos
persistentes não são removidos. A página mostra até 100, 300 ou 1.000 linhas finais,
limitadas a 128 KiB por fonte. Tracebacks e códigos de saída são preservados.
Credenciais conhecidas são ocultadas. Se debug_text estiver ligado no STT,
os logs podem conter textos reconhecidos; confira antes de compartilhar.

O app também envia seus próprios eventos e falhas ao registro principal do HA.
Se o aplicativo inteiro não conseguir iniciar, consulte esse registro no HA.
O log do controlador tem rotação de 2 MiB e três cópias anteriores; os arquivos
dos módulos mantêm seu histórico existente.

## Modelos e dados

As vozes Piper **Arandu** e **Faber Medium** acompanham o app, com arquivos ONNX,
configurações e hashes versionados. Arandu, exportada do checkpoint local salvo
na época 145, é o padrão. Use o dropdown do TTS para selecionar Faber Medium.
Não há download para alternar entre essas duas vozes. A voz fixada explicitamente
em um pipeline Assist deve ser alterada também nesse pipeline.

Outros pesos não acompanham o Git. STT, Decision, LLM e TTS começam com
`auto_download: false`; habilite essa opção quando precisar baixar outros modelos.
Wake segue o carregamento de modelos do upstream.
Os pesos ficam no armazenamento persistente do app e não são apagados ao desativar.

Cada módulo tem suas opções e cache próprios. NLU, Decision, LLM e Wake não recebem
credenciais do HA. O STT pode receber a credencial somente para o sincronismo
contextual já existente, quando `refresh_inventory` é habilitado explicitamente.
O app não precisa mais da permissão manager do Supervisor para controlar módulos.

## Atualização da primeira versão

O app antes chamado **Arandu Stack** passa a se chamar **Arandu Assistant**, com o
mesmo slug e porta de painel. As frases são preservadas. A configuração de módulos
passa a ser interna.

Os seis apps antigos, se você chegou a instalá-los, não são desinstalados
automaticamente. Pare-os para evitar processamento duplicado, transfira as opções
desejadas pela WebUI e só depois remova os antigos quando confirmar o novo fluxo.
Na integração, atualize o endpoint NLU nas opções para o hostname do app único;
essa alteração recarrega o cliente automaticamente. STT/TTS/Wake também passam
a usar esse mesmo hostname nas entradas Wyoming.

## Desenvolvimento e validação

Versão experimental **7.0.0**, integração HACS **8.0.0**, para HA OS/Supervised amd64.
O código dos motores fica em `arandu_stack/rootfs/modules/`; essa pasta é interna
ao app e não cria apps adicionais na loja. A integração HA fica em
`custom_components/local_nlu/`.

`Testar painel.cmd` executa os testes manuais do controlador. Os testes próprios
dos motores e os benchmarks clicáveis do AI Lab foram preservados. O workflow
de build é exclusivamente manual. Nenhum teste, benchmark ou inferência é iniciado
ao publicar o código. Consulte [o registro de build](BUILD-STATUS.json).

A execução completa em um Home Assistant real ainda precisa de validação.
No Windows com Docker Desktop, `Iniciar painel.cmd` inicia o mesmo app completo
em http://127.0.0.1:8770. Dados ficam em `.local-data`, fora do Git. Pesos E5/Tucano
já presentes no cache do AI Lab são reutilizados por montagem somente leitura,
sem download adicional. Mantenha auto_download desativado para esses pesos locais.
O AI Lab anterior permanece separado em http://127.0.0.1:8766, para comparação.

## Licenças

Código novo do controlador e integração: Apache-2.0. Cada motor e dependência
mantém a licença original; TTS é GPL-3.0-or-later. Pesos E5: MIT. Pesos Tucano:
Apache-2.0; a quantização GGUF é comunitária. As licenças e avisos dos componentes
foram preservados junto ao código-fonte.
