/* Native Home Assistant panel. Uses the authenticated hass websocket, never stored tokens. */
class AranduAILab extends HTMLElement {
  static PANEL_VERSION = '12.0.1';
  loadedScriptTag() {
    try {
      const script = typeof document !== 'undefined' && typeof document.querySelector === 'function'
        ? document.querySelector('script[src*="/local_nlu_ai_lab/panel.js"]')
        : null;
      const src = script?.getAttribute?.('src') || script?.src || '';
      const match = src.match(/[?&]v=([^&#]+)/);
      if (match) return decodeURIComponent(match[1]);
    } catch {}
    return null;
  }
  updateVersionDiagnostics(meta = {}) {
    if (!this.shadowRoot) return;
    const diag = this.$('versionDiagnostics');
    const warn = this.$('versionWarning');
    const feVer = AranduAILab.PANEL_VERSION;
    const loadedTag = this.loadedScriptTag();
    const loadedHash = loadedTag && loadedTag.includes('-') ? loadedTag.split('-').slice(1).join('-') : null;
    const backendVer = meta?.backend_version || '—';
    const backendHash = meta?.asset_hash || loadedHash || '—';
    if (diag) {
      diag.textContent = `AI Lab frontend: ${feVer} · Backend: ${backendVer} · Asset hash: ${backendHash}`;
    }
    const versionMismatch = Boolean(meta?.backend_version && meta.backend_version !== feVer);
    const tagMismatch = Boolean(meta?.panel_tag && loadedTag && meta.panel_tag !== loadedTag);
    const hashMismatch = Boolean(meta?.asset_hash && loadedHash && meta.asset_hash !== loadedHash);
    const mismatch = versionMismatch || tagMismatch || hashMismatch;
    if (warn) {
      warn.hidden = !mismatch;
      if (warn.style) warn.style.display = mismatch ? 'block' : 'none';
      warn.textContent = mismatch ? 'O painel carregado está desatualizado. Atualize o frontend do Arandu.' : '';
    }
  }
  duration(ms, missing='Indisponível') {
    if (!Number.isFinite(ms)) return missing;
    return ms >= 1000 ? (ms / 1000).toFixed(2).replace('.', ',')+' s' : ms.toFixed(1).replace('.', ',')+' ms';
  }
  set hass(value) { this._hass = value; if (!this.ready) { this.ready = true; this.mount(); } }
  connectedCallback() { this.disconnected=false;if (this._hass && !this.ready) { this.ready = true; this.mount(); } else if(this.ready&&this.sttDisposed)this.mountStt(); }
  disconnectedCallback() { this.disconnected=true;this.sttGeneration=(this.sttGeneration||0)+1;this.ttsGeneration=(this.ttsGeneration||0)+1;this.sttDisposed=true;this.sttDispose?.();this.demoStopRequested=true;clearInterval(this.demoTimer);this.stopRecording(); this.clearAudio(); }
  $(id) { return this.shadowRoot.getElementById(id); }
  saved(key, fallback) { try { return JSON.parse(localStorage.getItem('arandu-lab-' + key)) ?? fallback; } catch { return fallback; } }
  store(key, value) { localStorage.setItem('arandu-lab-' + key, JSON.stringify(value)); }
  async call(command, extra = {}) {
    return this._hass.callWS({type: 'local_nlu/ai_lab', payload: {command, worker: this.$('worker').value,
      entry_id: this.$('entry').value || undefined,
      tts_endpoint: this.$('ttsEndpoint').value, tts_token: this.$('ttsToken').value,
      model: this.$('decision').value, mode: this.$('mode').value, llm_model:this.$('llm').value || 'tucano',
      backend:this.$('decisionBackend')?.value||'cpu',
      algorithm: this.$('decisionAlgorithm')?.value || 'structured-v3',
      llm_contract:Number(this.$('llmContract')?.value || '2'),
      test_area_id: this.$('testArea').value,
      session_id: (this.sessionId ||= 'lab-' + Math.random().toString(36).slice(2, 10)),
      keep_context: Boolean(this.$('keepContext')?.checked),
      threshold: Number(this.$('threshold').value), min_margin: Number(this.$('margin').value), ...extra}});
  }
  async task(fn) {
    if (this.busy) return;
    this.busy = true; this.$('status').textContent = 'Processando…'; this.$('status').setAttribute('role', 'status');
    this.shadowRoot.querySelectorAll('button').forEach(b => { b.disabled = true; });
    try { await fn(); this.$('status').textContent = 'Teste finalizado.'; }
    catch (e) { this.$('status').textContent = 'Falha: ' + (e.message || e); this.$('status').setAttribute('role', 'alert'); }
    finally { this.busy = false; this.shadowRoot.querySelectorAll('button').forEach(b => { b.disabled = false; }); this.executionState();this.sttControls?.();this.updateTtsUi?.(); }
  }
  mount() {
    this.dataset.panelVersion = AranduAILab.PANEL_VERSION;
    const root = this.shadowRoot || this.attachShadow({mode: 'open'});
    root.innerHTML = `
      <style>
      :host{display:block;background:var(--primary-background-color,#f4f6f3);color:var(--primary-text-color,#172a27);font:15px/1.5 system-ui;min-height:100vh}*{box-sizing:border-box}
      main{max-width:1200px;margin:auto;padding:32px 24px 70px}header{display:flex;justify-content:space-between;gap:20px;align-items:center;margin-bottom:28px}h1{font-size:30px;letter-spacing:-1px;margin:0}h2{font-size:18px;margin:0 0 16px}p{margin:6px 0}.muted{color:var(--secondary-text-color,#5a6d67)}.badge{border:1px solid #7b9f8c;border-radius:20px;padding:5px 12px;font-size:12px;color:var(--primary-text-color,#24503c)}
      .layout{display:grid;grid-template-columns:300px 1fr;gap:20px}.card{background:var(--card-background-color,white);border:1px solid var(--divider-color,#dae1da);border-radius:16px;padding:22px;margin-bottom:18px}.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.row>*{flex:1}.row button{flex:initial}
      label{display:block;font-size:13px;margin:12px 0 5px}input,select,textarea{font:inherit;width:100%;border:1px solid var(--divider-color,#cad6cd);background:var(--card-background-color,white);color:inherit;border-radius:8px;padding:10px}textarea{min-height:110px;resize:vertical}input[type=checkbox]{width:auto}button{font:inherit;border:1px solid var(--divider-color,#cad6cd);background:var(--card-background-color,white);color:inherit;border-radius:9px;padding:10px 14px;cursor:pointer}button.primary{background:#215641;color:white;border-color:#215641}button:disabled{opacity:.45;cursor:wait}button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible{outline:3px solid #88b5e6;outline-offset:2px}
      #stages{display:flex;gap:8px;flex-wrap:wrap;margin:15px 0}.stage{border:1px solid var(--divider-color,#dae1da);padding:8px 10px;border-radius:8px;flex:1 1 140px;font-size:12px;min-width:120px;max-width:100%}.stage[open]{flex-basis:100%}.executed{border-color:#508567;background:#50856718}.error{border-color:#bb6654}pre{white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;font:12px/1.5 ui-monospace,monospace;max-height:480px;overflow:auto;max-width:100%}table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:8px;border-bottom:1px solid var(--divider-color,#ddd)}.scroll{overflow:auto}summary{cursor:pointer}#status{min-height:28px;margin:12px 0}audio{width:100%;margin-top:12px}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}.metric{padding:12px;background:#5085670e;border-radius:8px}.metric strong{display:block;font-size:20px}#history button{display:block;width:100%;text-align:left;margin-top:8px}small{font-size:12px}a{color:inherit}
      @media(max-width:850px){.layout{grid-template-columns:1fr}main{padding:20px 12px}header{align-items:start}h1{font-size:25px}#stages{display:grid;grid-template-columns:1fr;gap:8px}.stage{width:100%;min-width:0;flex:none}.stage pre{max-width:100%;overflow-x:auto;white-space:pre-wrap;word-break:break-word}}
      </style>
      <main><header><div class="lab-brand"><img src="/local_nlu_ai_lab/brand/arandu-icon.svg" width="52" height="52" alt="Símbolo Arandu"><div><p class="muted eyebrow">ARANDU / CONHECIMENTO EM MOVIMENTO</p><h1>AI Decision Lab</h1><p class="muted">Interprete, compare e revise antes de agir.</p><p class="muted"><small id="versionDiagnostics" aria-live="polite"></small></p><p id="versionWarning" role="alert" style="display:none;color:#9d2d1d;background:#fbeceb;border:1px solid #d46b5c;border-radius:8px;padding:8px 10px;margin-top:8px;font-size:13px"></p></div></div><span class="badge" id="safety" role="status" aria-live="polite">Dry-run ativo</span></header>
      <nav class="lab-tabs" aria-label="Seções do laboratório"><button data-lab-tab="test" aria-current="page">Testar</button><button data-lab-tab="compare">Comparar</button><button data-lab-tab="stt">STT</button><button data-lab-tab="advanced">Avançado</button></nav>
      <section class="card" id="demoCard"><h2>Testes prontos · casa fictícia</h2>
        <p class="muted">Dataset sintético com dispositivos, aliases, áreas e gabaritos prontos. Os modelos rodam de verdade, somente após seu clique. Nenhuma ação real é permitida nesta suíte.</p>
        <label for="demoSize">Quantidade de casos por modelo</label><select id="demoSize"><option value="quick">Rápida · 8 comandos</option><option value="full">Completa · 16 comandos</option></select>
        <div class="row"><button class="primary" id="demoAll">Rodar tudo</button><button id="demoNlu">Só NLU Rust</button><button id="demoDecision">Todos os Decision Engines</button><button id="demoLlm">Todos os LLMs</button><button id="demoStop" disabled>Parar após este caso</button></div>
        <p id="demoStatus" role="status" aria-live="polite">Carregando apenas os dados da suíte. Nenhum teste executado.</p><progress id="demoProgress" max="1" value="0" style="width:100%"></progress>
        <p class="muted"><small>Execução sequencial. Política fixa da demonstração: confiança &gt;50%, margem 0,08. LLMs recebem recuperação real do BrazEmbed, medida separadamente. Top-1 avalia intenção e alvo nos casos positivos; decisão final também avalia recusas. Erros técnicos contam como erro. Acurácia nesta demonstração não é acurácia geral em PT-BR.</small></p>
        <div id="demoSummary" class="scroll"></div>
        <details><summary>Comandos, gabaritos e casa fictícia</summary><pre id="demoDataset"></pre></details>
        <details open><summary>Resultados por comando · esperado versus obtido</summary><div id="demoRows"></div></details>
        <div class="row"><button id="demoDatasetDownload">Baixar dataset</button><button id="demoJson">Exportar resultados JSON</button><button id="demoCsv">Exportar resultados CSV</button></div>
      </section>
      <div class="layout"><aside>
      <section class="card"><h2>Componentes</h2>
        <p id="layerReadiness" role="status">Verifique os modelos para consultar a pipeline real.</p>
        <label for="stt">Motor STT</label><select id="stt"><option value="fastconformer">FastConformer adaptado</option><option value="whisper_tiny">Whisper Tiny</option><option value="whisper_base">Whisper Base</option><option value="whisper_small">Whisper Small</option><option value="parakeet_ptbr_30s">Parakeet TDT V3 pt-BR 30s FP32</option><option value="parakeet_ptbr_30s_int8">Parakeet TDT V3 pt-BR 30s INT8</option><option value="parakeet_tagarela">Parakeet TAGARELA pt-BR</option><option value="orukeet_int8" selected>Orukeet INT8</option><option value="granite_turboctc_q4">Granite TurboCTC Q4_K_M</option><option value="nemotron_ptbr_int4">Nemotron 3.5 PT-BR INT4 (experimental)</option><option value="whisper_cpp_small">Whisper Small — whisper.cpp</option><option value="whisper_cpp_medium">Whisper Medium — whisper.cpp</option></select>
        <label for="mode">Modo de interpretação</label><select id="mode"><option value="pipeline">Pipeline com fallbacks</option><option value="nlu">NLU Rust isolado</option><option value="decision">Decision isolado</option><option value="llm">LLM isolado + recuperação</option></select>
        <label for="decisionAlgorithm">Algoritmo Decision do teste</label><select id="decisionAlgorithm"><option value="structured-v3">Decision 2.0 · campos separados</option><option value="baseline-v2">Decision 1.0 · compatibilidade</option></select>
        <label for="testArea">Área de origem do teste</label><select id="testArea"><option value="">Padrão da integração / sem contexto</option></select>
        <p id="testAreaStatus" class="muted" role="status">Carregando áreas do catálogo…</p>
        <p class="muted"><small>Texto digitado não traz um satélite. Escolha um cômodo para testar essa origem. Esta seleção não altera a pipeline real.</small></p>
        <label for="decision">Decision Engine</label><select id="decision"><option value="e5-small">Arandu Decision · E5 Small · verificar serviço</option></select>
        <label for="decisionBackend">Processador Decision</label><select id="decisionBackend"><option value="cpu">CPU</option><option value="gpu_intel">GPU Intel · requer validação</option></select>
        <button id="decisionApply">Aplicar modelo/processador ao Decision…</button><button id="decisionPrepare">Preparar IR para GPU</button><p id="decisionBackendStatus" role="status" class="muted"></p>
        <label for="llm">LLM local</label><select id="llm"><option value="tucano">Tucano 2 Qwen 0.5B Q4_K_M</option><option value="qwen3">Qwen3 0.6B Q8_0 · experimental</option><option value="lfm2.5-1.2b">LFM2.5-1.2B-Instruct · QAD-Q4_0 (recomendado)</option><option value="lfm3-1.7b">LFM3-1.7B · QAD-Q4_0</option><option value="qwen3-1.7b">Qwen3-1.7B · Q4_K_M experimental</option></select><button id="llmApply">Aplicar LLM no Assist…</button>
        <label for="llmContract">Contrato do teste LLM</label><select id="llmContract"><option value="2">LLM 2.0 · plano tipado</option><option value="1">Baseline 1.0 · somente Tucano</option></select>
        <label for="threshold">Confiança calibrada mínima (80% ou mais)</label><input id="threshold" type="number" min="0.8" max="1" step="0.01" value="0.8">
        <label for="margin">Margem mínima</label><input id="margin" type="number" min="0.001" max="1" step="0.001" value="0.08">
        <p class="muted"><small>Cosine similarity não é probabilidade. Sem calibração válida, o motor encaminha ao próximo nível.</small></p>
        <label for="tts">TTS existente</label><select id="tts"><option value="piper">Piper PT-BR</option><option value="pocket">Pocket TTS</option></select>
        <button id="refresh">Verificar modelos</button><button id="load">Pré-carregar encoder</button><button id="unload">Descarregar modelos</button>
        <label for="installModel">Instalação sob demanda (download no worker)</label><select id="installModel"><option value="brazembed">BrazEmbed · MIT</option><option value="e5-small">E5 Small · MIT</option><option value="minilm-multilingual">MiniLM Multilingual · Apache-2.0</option><option value="e5-base">E5 Base · MIT</option><option value="saracura">Saracura · Apache-2.0</option><option value="jatoba">JATOBÁ · pesos não comerciais</option><option value="tucano">Tucano 2 Q4 · Apache-2.0</option><option value="qwen3">Qwen3 0.6B Q8_0 · experimental</option><option value="lfm2.5-1.2b">LFM2.5-1.2B-Instruct QAD-Q4_0 · LFM Open License</option><option value="lfm3-1.7b">LFM3-1.7B QAD-Q4_0 · LFM Open License</option><option value="qwen3-1.7b">Qwen3-1.7B Q4_K_M · Apache-2.0</option></select><button id="install">Baixar pesos selecionados</button>
      </section>
      <details class="card"><summary>Conexões locais</summary>
        <label for="worker">Worker de inferência (opcional)</label><input id="worker" value="" placeholder="Automático pelo endpoint Arandu Stack">
        <label for="ttsEndpoint">Web app TTS</label><input id="ttsEndpoint" value="http://127.0.0.1:8099">
        <label for="ttsToken">Token TTS (opcional; não salvo)</label><input id="ttsToken" type="password" autocomplete="off">
        <label for="entry">Entry ID NLU (se houver várias integrações)</label><input id="entry">
        <p class="muted"><small>Endereços vistos pelo servidor HA. Em máquinas separadas, use o IP privado do serviço. Sem wake word.</small></p>
      </details>
      <section class="card"><h2>Histórico neste navegador</h2><button id="clear">Apagar histórico</button><div id="history"></div></section>
      </aside><div>
      <section class="card"><h2>Comando em português</h2><label for="text">Texto ou transcrição editável</label><textarea id="text" placeholder="Acende a luz perto da televisão."></textarea>
        <div class="row"><button id="record">Gravar microfone</button><button class="primary" id="run">Processar comando</button><button id="repeat">Repetir teste</button></div>
        <label><input type="checkbox" id="autoTts"> Sintetizar resposta ao final pelo TTS existente</label>
        <label><input type="checkbox" id="keepContext"> Manter contexto nesta sessão de teste</label>
        <p id="transcription" class="muted"></p><p id="status" aria-live="polite">Pronto. Nenhuma ação real será executada.</p>
        <label><input type="checkbox" id="real"> Habilitar execução real com revisão de cada proposta</label>
        <button id="execute" disabled>Executar ação revisada (30 s)</button>
      </section>
      <section class="card"><h2>Resultado da interpretação</h2><p id="productionPolicy" class="muted">Modo de teste independente. A política de produção é definida nas opções da integração HACS.</p>
        <h3>Ação final proposta</h3><p id="answer" aria-live="polite">Nenhum teste executado.</p><div id="finalAction"></div>
        <div id="interpretations"></div><div id="stages"></div><div id="metrics" class="metrics"></div>
        <details><summary>Modo avançado · ranking e diagnósticos completos</summary>
        <div class="scroll"><table><thead><tr><th>Posição</th><th>Dispositivo</th><th>Cômodo</th><th>Ação</th><th>Similaridade bruta</th><th>Elegibilidade</th></tr></thead><tbody id="ranking"></tbody></table></div>
        <pre id="output">Nenhum teste executado.</pre></details>
        <div class="row"><button id="speak">Testar resposta TTS</button><button id="playAudio" disabled>Tocar áudio</button><button id="json">Exportar JSON</button><button id="csv">Exportar CSV</button></div><p id="ttsStatus" class="muted" aria-live="polite"></p><audio id="player" controls></audio>
      </section>
      <section class="card"><h2>Suíte de comandos e benchmark</h2><p class="muted">Edite o JSON. Exemplos sem rótulo não entram na acurácia. Informe entidades reais; nunca use resultados do modelo como gabarito.</p>
        <label for="examples">Exemplos editáveis (máximo 20 por lote)</label><textarea id="examples" spellcheck="false" style="min-height:220px"></textarea>
        <label for="compareModels">Motores para comparar</label><select id="compareModels" multiple aria-label="Motores para comparação"></select>
        <fieldset><legend>Decision A/B — CPU e GPU Intel</legend>
          <label for="matrixModels">Modelos (até três)</label><select id="matrixModels" multiple><option value="e5-small" selected>E5 Small</option><option value="minilm-multilingual" selected>MiniLM Multilingual</option><option value="e5-base" selected>E5 Base</option></select>
          <label><input id="matrixCpu" type="checkbox" checked> CPU</label><label><input id="matrixGpu" type="checkbox"> GPU Intel (só quando detectada; inferência ainda precisa validar)</label>
          <label for="matrixRepeats">Repetições (1–5)</label><input id="matrixRepeats" type="number" min="1" max="5" value="3">
          <label for="matrixWarmup">Warm-up (0–2)</label><input id="matrixWarmup" type="number" min="0" max="2" value="1">
          <label for="matrixLabelSource">Fonte dos rótulos</label><select id="matrixLabelSource"><option value="administrator_supplied">Administrador · proveniência não verificada</option><option value="approved_technical_fixtures">Fixtures técnicas aprovadas · não representativas</option></select>
          <p class="muted">Mesmas frases/rótulos, sequencial e sem ações. Até 60 medições por combinação. Sem rótulo não há acurácia; fixtures não representam fala humana.</p>
          <p class="muted">Para medir o plano completo, rotule intent, target_entities, target_area e requires_clarification. Rótulos parciais medem apenas os campos fornecidos; uma recusa rotulada exige ausência de alvos no plano.</p>
          <button id="matrixRun">Comparar Decision · sem ações</button>
          <label for="matrixSort">Ordenar</label><select id="matrixSort"><option value="quality">Qualidade</option><option value="latency">Latência p95</option><option value="memory">RAM amostrada</option></select>
          <button id="matrixJson">Exportar métricas JSON</button><button id="matrixCsv">Exportar métricas CSV</button><div id="matrixOutput" class="scroll"></div>
        </fieldset>
        <label for="compareLlms">Modelos LLM para comparar</label><select id="compareLlms" multiple aria-label="Modelos LLM"><option value="tucano" selected>Tucano 2 Q4_K_M</option><option value="qwen3" selected>Qwen3 Q8_0 experimental</option></select>
        <p class="muted">Para LLM, use expected_plan com type e operations (action, entity_id, parameters). A comparação não gera token de execução. Exportações LLM omitem comandos, nomes e IDs residenciais.</p>
        <div class="row"><button id="llmCompare">Comparar LLMs · sem ações</button><button id="llmJson">Exportar métricas LLM JSON</button><button id="llmCsv">Exportar métricas LLM CSV</button></div>
        <p class="muted"><small>Comparação sequencial, mesmo catálogo, sempre dry-run. Selecione Decision isolado para medir os motores sem a resolução do NLU.</small></p>
        <div class="row"><button id="saveExamples">Salvar exemplos localmente</button><button id="batch">Executar lote</button><button id="decisionCompare">Comparar Decision 1.0 e 2.0 · sem ações</button><button id="decisionCompareJson">Exportar comparação Decision</button><button id="catalog">Ver catálogo real</button></div><div id="benchmark" class="scroll"></div><pre id="batchOutput"></pre>
      </section>
      <details class="card"><summary>Calibrar com rótulos revisados</summary><p>Forneça {"train": [...], "validation": [...]}, com pelo menos 50 e 30 textos distintos. Campos: text, expected_intent, expected_entities, requires_clarification. Inclua provenance com representative, kind, license e source. Fixtures técnicas não validam produção. Cada faixa aceita exige 30 exemplos independentes em treino e validação por estrato; a confiança usa limite inferior de Wilson. Somente calibração representativa validada no mesmo catálogo/modelo pode autorizar Decision.</p>
        <label for="calibration">Dados de calibração</label><textarea id="calibration" spellcheck="false"></textarea><button id="calibrate">Ajustar e validar calibração</button>
      </details></div></div></main>`;
    this.organize();
    this.mountStt();
    const defaults = ['Liga a luz da sala', 'Liga a sala', 'Liga todos os dispositivos da sala', 'Liga o ventilador do Jaime', 'Acende a luz perto da TV', 'Apaga a iluminação principal', 'Desliga tudo', 'Acende a lua', 'Qual a temperatura da sala?', 'Está muito quente aqui'];
    this.$('examples').value = JSON.stringify(this.saved('examples', defaults.map(text => ({text, expected: null, expected_area: null, correct_result: null, notes: 'Rotular com entidades reais antes de medir acurácia.'}))), null, 2);
    const config = this.saved('config', {});
    for (const id of ['worker','ttsEndpoint','entry','threshold','margin']) if (config[id] != null) this.$(id).value = config[id];
    this.$('threshold').value = Math.max(.8, Number(this.$('threshold').value) || .8);
    for (const id of ['worker','ttsEndpoint','entry','threshold','margin']) this.$(id).onchange = () => {
      this.invalidate();
      this.store('config', Object.fromEntries(['worker','ttsEndpoint','entry','threshold','margin'].map(k => [k, this.$(k).value])));
      const policies=this.saved('policies',{});policies[this.$('decision').value||'e5-small']={threshold:this.$('threshold').value,margin:this.$('margin').value};this.store('policies',policies);
    };
    this.$('decision').onchange=()=>{this.invalidate();const policy=this.saved('policies',{})[this.$('decision').value]||{threshold:.8,margin:.08};this.$('threshold').value=Math.max(.8,Number(policy.threshold)||.8);this.$('margin').value=policy.margin;};
    this.$('text').oninput=()=>this.invalidate();this.$('mode').onchange=()=>this.invalidate();this.$('llm').onchange=()=>this.invalidate();
    this.$('testArea').onchange=()=>this.invalidate();
    this.$('run').onclick = () => this.task(() => this.run());
    for(const [id,kind] of [['demoAll','all'],['demoNlu','nlu'],['demoDecision','decision'],['demoLlm','llm']])this.$(id).onclick=()=>this.task(()=>this.runDemo(kind));
    this.$('demoStop').onclick=()=>{this.demoStopRequested=true;this.$('demoStop').disabled=true;this.$('demoStatus').textContent='Parada solicitada. A inferência atual termina antes de interromper a fila.';};
    this.$('demoSize').onchange=()=>this.demoPreview();
    this.$('demoDatasetDownload').onclick=()=>{if(this.demoData)this.demoDownload('json',this.demoData,'arandu-dataset-ficticio');};
    this.$('demoJson').onclick=()=>this.demoDownload('json');this.$('demoCsv').onclick=()=>this.demoDownload('csv');
    this.$('repeat').onclick = () => this.task(async () => { if (!this.lastInput) throw Error('Nenhum teste anterior'); this.$('text').value = this.lastInput.text; await this.run(this.lastInput); });
    this.$('refresh').onclick = () => this.task(() => this.refresh());
    for (const command of ['load','unload','install']) this.$(command).onclick = () => this.task(async () => {
      const targetModel = this.$('installModel').value;
      if (command === 'install') {
        this.$('advancedOutput').textContent = `Baixando e verificando pesos de ${targetModel}…`;
        this.status(`Baixando e verificando pesos de ${targetModel}…`);
      }
      const r = await this.call(command, command === 'install' ? {model:targetModel} : {});
      this.$('advancedOutput').textContent = JSON.stringify(r, null, 2); if(command==='install') await this.refresh();
    });
    this.$('real').onchange = () => { this.$('safety').textContent = this.$('real').checked ? 'Revisão obrigatória' : 'Dry-run ativo'; this.executionState(); };
    this.$('execute').onclick = () => this.task(async () => {
      if (!this.$('real').checked || !this.last?.execution_token) throw Error('Revise e habilite a execução real');
      const token = this.last.execution_token; delete this.last.execution_token;
      const before = performance.now(); const result = await this.call('execute', {token, confirm: true});
      this.last.stages.ha = {status:['success','query_success'].includes(result.code)?'executed':'rejected', latency_ms:performance.now()-before, output:result};
      this.last.execution = result; this.last.dry_run = false; this.render(this.last); this.persist();
    });
    this.$('record').onclick = () => this.recorder ? this.stopRecording() : this.startRecording();
    this.$('speak').onclick = () => this.task(() => this.speak());
    this.$('playAudio').onclick = () => this.playAudio({autoplay: false});
    const player = this.$('player');
    if (player) {
      player.onplay = () => { if (!this.disconnected) { this.playbackState = 'playing'; this.updateTtsUi(); } };
      player.onpause = () => { if (!this.disconnected && this.playbackState === 'playing') { this.playbackState = 'paused'; this.updateTtsUi(); } };
      player.onended = () => { if (!this.disconnected) { this.playbackState = 'idle'; this.updateTtsUi(); } };
      player.onerror = () => { if (!this.disconnected && this.audioUrl) { this.playbackState = 'playback_error'; this.updateTtsUi(); } };
    }
    this.updateVersionDiagnostics();
    this.$('clear').onclick = () => { this.store('history', []); this.history(); };
    this.$('saveExamples').onclick = () => this.task(async () => { this.store('examples', JSON.parse(this.$('examples').value)); });
    this.$('batch').onclick = () => this.task(async () => {
      const models = [...this.$('compareModels').selectedOptions].map(o=>o.value);
      this.batch = await this.call('compare', {examples:JSON.parse(this.$('examples').value), models});
      this.renderBenchmark(this.batch);
      this.$('batchOutput').textContent = JSON.stringify(this.batch, null, 2);
    });
    this.$('catalog').onclick = () => this.task(async () => { this.$('batchOutput').textContent = JSON.stringify(await this.call('catalog'), null, 2); });
    this.$('decisionCompare').onclick = () => this.task(async () => {
      const result = await this.call('decision_compare', {examples:JSON.parse(this.$('examples').value)});
      this.$('batchOutput').textContent = JSON.stringify(result,null,2);
      this.decisionComparison = result;
    });
    this.$('decisionCompareJson').onclick = () => {if(this.decisionComparison)this.demoDownload('json',this.decisionComparison,'arandu-decision-ab');};
    this.$('llmApply').onclick=()=>this.task(async()=>{
      const model=this.$('llm').value;if(!confirm('Aplicar '+model+' ao fallback do Assist após verificar a carga?'))return;
      this.$('advancedOutput').textContent=JSON.stringify(await this.call('llm_apply',{llm_model:model,confirm:true}),null,2);
    });
    this.$('decisionApply').onclick=()=>this.task(async()=>{
      if(!confirm('Verificar e aplicar '+this.$('decision').value+' / '+this.$('decisionBackend').value+' ao Decision do Assist?'))return;
      this.$('advancedOutput').textContent=JSON.stringify(await this.call('decision_apply',{confirm:true}),null,2);
    });
    this.$('decisionPrepare').onclick=()=>this.task(async()=>{this.$('advancedOutput').textContent=JSON.stringify(await this.call('decision_prepare'),null,2);});
    this.$('matrixRun').onclick=()=>this.task(async()=>{
      const combinations=[];for(const model of [...this.$('matrixModels').selectedOptions].map(o=>o.value))for(const [id,backend] of [['matrixCpu','cpu'],['matrixGpu','gpu_intel']])if(this.$(id).checked)combinations.push({model,backend});
      this.decisionMatrix=await this.call('decision_matrix',{examples:JSON.parse(this.$('examples').value),combinations,
        repetitions:Number(this.$('matrixRepeats').value),warmup:Number(this.$('matrixWarmup').value),label_source:this.$('matrixLabelSource').value});this.renderDecisionMatrix();
    });
    this.$('matrixSort').onchange=()=>this.renderDecisionMatrix();this.$('matrixJson').onclick=()=>this.exportDecisionMatrix('json');this.$('matrixCsv').onclick=()=>this.exportDecisionMatrix('csv');
    this.$('llmCompare').onclick=()=>this.task(async()=>{
      this.llmComparison=await this.call('llm_compare',{examples:JSON.parse(this.$('examples').value),models:[...this.$('compareLlms').selectedOptions].map(o=>o.value)});
      this.$('batchOutput').textContent=JSON.stringify(this.llmComparison,null,2);
    });
    this.$('llmJson').onclick=()=>this.exportLlm('json');this.$('llmCsv').onclick=()=>this.exportLlm('csv');
    this.$('calibrate').onclick = () => this.task(async () => { const data = JSON.parse(this.$('calibration').value); this.$('advancedOutput').textContent = JSON.stringify(await this.call('calibrate', data), null, 2); });
    this.$('json').onclick = () => this.download('json'); this.$('csv').onclick = () => this.download('csv');
    this.history(); this.task(() => this.refresh());
  }
  mountStt() {
    const generation=(this.sttGeneration||0)+1;this.sttGeneration=generation;
    import('/local_nlu_ai_lab/stt.js').then(({mountSTT})=>{
      if(!this.disconnected&&generation===this.sttGeneration){this.sttDispose?.();mountSTT(this);this.sttDisposed=false;}
    }).catch(()=>{if(!this.disconnected&&generation===this.sttGeneration)this.$('sttLab').textContent='Não foi possível carregar o laboratório STT. Atualize a integração e recarregue o painel.';});
  }
  organize() {
    // Move existing controls; preserve IDs, handlers, authenticated calls and tokens.
    const main=this.shadowRoot.querySelector('main'), layout=main.querySelector('.layout');
    layout.dataset.labPane='test';
    this.$('demoCard').dataset.labPane='compare';
    const suite=this.$('examples').closest('section');suite.dataset.labPane='compare';main.append(suite);
    const advanced=document.createElement('section');advanced.className='advanced-layout';advanced.dataset.labPane='advanced';
    advanced.append(this.$('worker').closest('details'),this.$('calibration').closest('details'),this.$('history').closest('section'));
    const parameters=document.createElement('section');parameters.className='card';
    const heading=document.createElement('h2');heading.textContent='Parâmetros e modelos';parameters.append(heading);
    for(const id of ['threshold','margin','load','unload','installModel','install']){
      const field=this.$(id),label=this.shadowRoot.querySelector('label[for="'+id+'"]');
      const note=id==='margin'&&field.nextElementSibling?.tagName==='P'?field.nextElementSibling:null;
      if(label)parameters.append(label);parameters.append(field);if(note)parameters.append(note);
    }
    const output=document.createElement('pre');output.id='advancedOutput';output.setAttribute('aria-live','polite');parameters.append(output);
    advanced.prepend(parameters);
    advanced.append(this.$('ranking').closest('details'));
    main.append(advanced);
    const styles=document.createElement('style');styles.textContent=`
      :host{--arandu-teal:#07575a;--arandu-gold:#d5aa73;--arandu-sand:#f0ddbd;background:var(--primary-background-color,#082c32);color:var(--primary-text-color,#f5f1e8);font-family:Inter,system-ui,sans-serif}
      main{max-width:1440px;padding:32px 32px 64px}.lab-brand{display:flex;align-items:center;gap:16px}.lab-brand img{border-radius:13px;flex:none}.eyebrow{font-size:9px;letter-spacing:1.6px}h1{font-size:30px;font-weight:500;letter-spacing:-1px}h2{font-weight:550;letter-spacing:-.4px}.muted{color:var(--secondary-text-color,#b1c7c6)}
      .card{background:var(--card-background-color,#122d31);border-color:var(--divider-color,#345459);box-shadow:none;border-radius:14px}.layout{grid-template-columns:310px minmax(0,1fr);gap:24px}.layout>*,.advanced-layout>*{min-width:0}
      .lab-tabs{display:flex;gap:8px;position:sticky;top:0;z-index:2;padding:12px 0 20px;background:var(--primary-background-color,#082c32)}.lab-tabs button{border-radius:24px;padding:10px 24px}.lab-tabs [aria-current=page]{background:var(--arandu-teal);color:#f7f4ed;border-color:var(--arandu-teal)}
      button{min-height:44px;transition:border-color .15s,background .15s}button.primary{background:var(--arandu-teal);color:#fff;border-color:var(--arandu-teal)}input,select,textarea,button{background:var(--card-background-color,#122d31);border-color:var(--divider-color,#345459)}.badge{border-color:var(--divider-color,#345459);background:var(--card-background-color,#122d31);color:var(--primary-text-color,#f5f1e8);font-weight:600;white-space:nowrap}
      #safety{position:fixed;right:24px;bottom:20px;z-index:4;box-shadow:0 2px 12px #0002;padding:10px 18px}#execute{border-width:2px}#finalAction{padding:16px 20px;border-left:3px solid var(--arandu-gold);background:var(--secondary-background-color,#17383d);border-radius:0 12px 12px 0;margin:16px 0}#finalAction:empty{display:none}#interpretations{font-size:13px}#interpretations p{padding:6px 0}.stage{border-radius:12px;padding:12px}.stage.executed{background:#50856718}.metric{background:var(--secondary-background-color,#17383d)}pre{padding:16px;background:var(--secondary-background-color,#17383d);border-radius:10px}details summary{min-height:44px;padding:8px 0;font-weight:550}details[open]>summary{margin-bottom:12px}
      .advanced-layout{display:grid;grid-template-columns:1fr 1fr;gap:20px;align-items:start}[hidden]{display:none!important}button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible,summary:focus-visible{outline:3px solid var(--primary-color,#d5aa73);outline-offset:3px}input::placeholder,textarea::placeholder{color:var(--secondary-text-color,#b1c7c6);opacity:1}audio{min-height:44px}
      @media(max-width:1100px){.layout{grid-template-columns:270px minmax(0,1fr)}}@media(max-width:850px){main{padding:20px 16px 84px}.layout,.advanced-layout{grid-template-columns:1fr}.layout>aside{order:2}.layout>div{order:1}.lab-brand{gap:12px}.lab-brand img{width:40px;height:40px}.lab-brand .eyebrow{font-size:8px}h1{font-size:25px}header{align-items:start}.lab-tabs button{flex:1;padding:10px 12px}#safety{right:12px;bottom:12px;font-size:11px}.card{padding:18px}.row{gap:8px}.row button{flex:1;min-width:120px}.scroll{max-width:100%}header>.badge{max-width:40%;white-space:normal}}
      @media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
    `;this.shadowRoot.append(styles);
    for(const button of this.shadowRoot.querySelectorAll('[data-lab-tab]'))button.onclick=()=>this.selectPane(button.dataset.labTab);
    const stt=document.createElement('section');stt.id='sttLab';stt.className='card';stt.dataset.labPane='stt';main.append(stt);
    this.selectPane(location.hash==='#stt'?'stt':'test');
  }
  selectPane(name) {
    if(name!=='stt')this.sttStop?.();
    for(const pane of this.shadowRoot.querySelectorAll('[data-lab-pane]'))pane.hidden=pane.dataset.labPane!==name;
    for(const button of this.shadowRoot.querySelectorAll('[data-lab-tab]')){
      if(button.dataset.labTab===name)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
    }
  }
  clearAudio() {
    const player = this.shadowRoot ? this.$('player') : null;
    if (player) {
      try { player.pause?.(); } catch {}
      player.removeAttribute?.('src');
      player.src = '';
    }
    if (this.audioUrl) {
      URL.revokeObjectURL(this.audioUrl);
      this.audioUrl = null;
    }
    this.playbackState = 'idle';
  }
  updateTtsUi() {
    if (!this.shadowRoot) return;
    const playBtn = this.$('playAudio');
    if (playBtn) playBtn.disabled = !this.audioUrl || this.ttsState === 'synthesizing';
    const statusEl = this.$('ttsStatus');
    if (!statusEl) return;
    const synthMessages = {
      idle: '',
      synthesizing: 'Sintetizando áudio TTS…',
      synthesis_error: 'Falha ao sintetizar áudio TTS.',
      ready: {
        idle: 'Áudio sintetizado e pronto para reprodução.',
        playing: 'Reproduzindo áudio sintetizado.',
        paused: 'Reprodução pausada. Clique em Tocar áudio para continuar.',
        blocked_by_browser: 'Áudio sintetizado pronto. Reprodução automática bloqueada pelo navegador; clique em Tocar áudio.',
        playback_error: 'Áudio sintetizado pronto, mas houve erro ao reproduzir no navegador.',
      }[this.playbackState || 'idle'] || 'Áudio sintetizado pronto.',
    };
    statusEl.textContent = synthMessages[this.ttsState || 'idle'] || '';
  }
  async playAudio({autoplay = false, generation = null} = {}) {
    const player = this.shadowRoot ? this.$('player') : null;
    if (!player || !this.audioUrl) return false;
    try {
      await player.play();
      if (this.disconnected || (generation != null && generation !== this.ttsGeneration)) {
        try { player.pause?.(); } catch {}
        return false;
      }
      this.playbackState = 'playing';
      if (this.last?.stages?.tts && this.last.stages.tts.status === 'executed') {
        this.last.stages.tts.playback_state = 'playing';
      }
      this.updateTtsUi();
      return true;
    } catch (err) {
      if (this.disconnected || (generation != null && generation !== this.ttsGeneration)) return false;
      const msg = String(err?.message || err || '');
      const isNotAllowed = err?.name === 'NotAllowedError' || /NotAllowedError|user didn't interact/i.test(msg);
      this.playbackState = isNotAllowed ? 'blocked_by_browser' : 'playback_error';
      if (this.last?.stages?.tts && this.last.stages.tts.status === 'executed') {
        this.last.stages.tts.playback_state = this.playbackState;
        this.render(this.last);
        this.persist();
      }
      this.updateTtsUi();
      return false;
    }
  }
  async speak() {
    this.ttsGeneration = (this.ttsGeneration || 0) + 1;
    const generation = this.ttsGeneration;
    try {
      const isConv = this.last?.kind === 'conversation' || this.last?.final_kind === 'conversation_response';
      const convText = this.last?.execution?.response_text || this.last?.response_text;
      if (isConv && (!convText || !String(convText).trim())) {
        throw new Error('Resposta conversacional do LLM vazia (llm_conversation_empty).');
      }
      const text = isConv
        ? convText
        : (this.last?.execution?.response_text || this.last?.response_text || this.last?.clarification_question || '');
      if (!text || !String(text).trim()) {
        this.ttsState = 'idle';
        this.playbackState = 'idle';
        if (this.last) {
          this.last.stages.tts = {status:'skipped', synthesis_state:'idle', playback_state:'idle', reason:'Ação simples conclui sem fala TTS (som padrão do Assist).'};
          this.render(this.last);
          this.persist();
        }
        this.updateTtsUi();
        return;
      }
      this.ttsState = 'synthesizing';
      this.playbackState = 'idle';
      this.updateTtsUi();
      const r = await this.call('tts', {text, tts_model:this.$('tts').value});
      if (this.disconnected || generation !== this.ttsGeneration) return;
      if (!r || typeof r.audio !== 'string' || !r.audio.trim()) {
        throw new Error('Resposta TTS sem áudio válido (empty_audio).');
      }
      let bytes;
      try {
        const raw = atob(r.audio);
        bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
      } catch {
        throw new Error('Áudio TTS base64 inválido (invalid_audio_base64).');
      }
      if (!bytes.length) {
        throw new Error('Áudio TTS vazio (invalid_audio_blob).');
      }
      const blob = new Blob([bytes], {type: 'audio/wav'});
      if (!blob || !blob.size) {
        throw new Error('Falha ao criar Blob de áudio WAV.');
      }
      this.clearAudio();
      this.audioUrl = URL.createObjectURL(blob);
      const player = this.$('player');
      player.src = this.audioUrl;
      player.load?.();
      this.ttsState = 'ready';
      this.playbackState = 'idle';
      if (this.last) {
        this.last.stages.tts = {status:'executed', synthesis_state:'ready', playback_state:'idle', model:r.model, latency_ms:r.latency_ms, first_chunk_ms:r.first_chunk_ms};
        this.render(this.last);
        this.persist();
      }
      this.updateTtsUi();
      await this.playAudio({autoplay: true, generation});
    } catch(e) {
      if (this.disconnected || generation !== this.ttsGeneration) return;
      this.ttsState = 'synthesis_error';
      if(this.last){this.last.stages.tts={status:'error',synthesis_state:'synthesis_error',playback_state:this.playbackState||'idle',error:e.message||String(e)};this.render(this.last);this.persist();}
      this.updateTtsUi();
      throw new Error('TTS: '+(e.message||String(e))+'. O resultado da interpretação foi preservado.');
    }
  }
  executionState() { this.$('execute').disabled = this.busy || !this.$('real').checked || !this.last?.execution_token;this.$('demoStop').disabled=!this.demoRunning||this.demoStopRequested; }
  invalidate(){if(this.last)delete this.last.execution_token;this.executionState();}
  renderBenchmark(batch) {
    const table = document.createElement('table'); const head = document.createElement('tr');
    for (const label of ['Motor','Acurácia','Erros de alvo','Falsos acionamentos','Rejeição','LLM','p50 / p95 / p99','RSS máximo']) { const th=document.createElement('th');th.textContent=label;head.append(th); }
    table.append(head); const pct=v=>v==null?'Indisponível':(v*100).toFixed(1)+'%';
    for(const [model,data] of Object.entries(batch.models)) {
      const m=data.metrics,row=document.createElement('tr');
      const values=[model,pct(m.accuracy),m.device_errors??'Indisponível',m.false_activations??'Indisponível',pct(m.rejection_rate),pct(m.llm_rate),[50,95,99].map(p=>this.duration(m.latency_ms?.['p'+p],'—')).join(' / '),m.memory_bytes==null?'Indisponível':(m.memory_bytes/1048576).toFixed(0)+' MiB'];
      for(const value of values){const cell=document.createElement('td');cell.textContent=value;row.append(cell);}table.append(row);
    }
    this.$('benchmark').replaceChildren(table);
    const note=document.createElement('p');note.className='muted';note.textContent='Tempos do processamento de texto no servidor; RSS do processo, sem atribuição exclusiva ao modelo. Calibração versus acerto está no JSON reliability. Latência audível ponta a ponta ainda não medida.';this.$('benchmark').append(note);
  }
  async refresh() {
    let result;
    try{result=await this.call('status');}catch(error){result={models:[],error:error.message||String(error)};}
    this.modelStatus=result.models;
    this.updateVersionDiagnostics(result);
    try {
      const catalog=await this.call('catalog'),previous=this.$('testArea').value;
      this.$('testArea').replaceChildren();
      const empty=document.createElement('option');empty.value='';empty.textContent='Padrão da integração / sem contexto';this.$('testArea').append(empty);
      for(const area of catalog.areas || []){const option=document.createElement('option');option.value=area.area_id;option.textContent=area.names?.[0] || area.area_id;this.$('testArea').append(option);}
      if([...this.$('testArea').options].some(o=>o.value===previous))this.$('testArea').value=previous;
      this.$('testAreaStatus').textContent=(catalog.areas || []).length+' áreas disponíveis para simulação.';
    } catch(error) { this.$('testAreaStatus').textContent='Não foi possível carregar as áreas de teste: '+(error.message || error); }
    try {
      const state=await this.call('readiness'),p=state.production_policy,d=state.decision;
      this.updateVersionDiagnostics(state);
      this.$('layerReadiness').textContent='Pipeline real: NLU ativo; Decision '+(p.decision?'habilitado':'desabilitado')+'; LLM '+(p.llm?'habilitado':'desabilitado')+'. Decision: '+(d.calibration_valid===true?'calibração válida; aceitação depende da confiança e margem de cada hipótese':d.calibration_valid===false?(d.deterministic_available?'ação/alvo explícitos disponíveis; sem calibração semântica':'não calibrado; somente diagnóstico'):'indisponível; calibração não verificada')+'. Os testes abaixo são independentes.';
    } catch { this.$('layerReadiness').textContent='Não foi possível consultar a política da integração. Testes independentes.'; }
    const fill = (id, kind) => {
      const previous=this.$(id).value;
      this.$(id).replaceChildren();
      for (const model of result.models.filter(m=>m.kind===kind)) {
        const option = document.createElement('option'); option.value = model.id;
        option.textContent = model.name + (model.installed?' · instalado':' · instalação não confirmada') + (model.available ? ' · serviço respondendo' : ' · indisponível: ' + model.reason);
        option.disabled = !model.available;if(id==='compareLlms')option.selected=!!model.available; this.$(id).append(option);
      }
      if([...this.$(id).options].some(o=>o.value===previous&&!o.disabled))this.$(id).value=previous;
    };
    fill('decision','decision'); fill('compareModels','decision'); fill('llm','llm');fill('compareLlms','llm');
    const gpu=(result.decision_backends||[]).find(b=>b.id==='gpu_intel');
    this.$('matrixGpu').disabled=!gpu?.available;
    if(!gpu?.available)this.$('matrixGpu').checked=false;
    const gpuOption=[...this.$('decisionBackend').options].find(o=>o.value==='gpu_intel');if(gpuOption)gpuOption.disabled=!gpu?.available;
    if(!gpu?.available&&this.$('decisionBackend').value==='gpu_intel')this.$('decisionBackend').value='cpu';
    this.$('decisionBackendStatus').textContent='GPU Intel: '+(gpu?.status||'não verificada')+' · '+(gpu?.reason||'Consulte o estado do runtime');
    if (result.error) this.$('batchOutput').textContent = result.error;
    try{this.demoData=await this.call('demo_suite');this.$('demoDataset').textContent=JSON.stringify(this.demoData,null,2);this.demoPreview();this.renderDemo();}
    catch(error){this.$('demoStatus').textContent='Suíte indisponível: '+(error.message||error);}
  }
  demoCases(){return this.demoData?.cases.filter(c=>this.$('demoSize').value==='full'||this.demoData.quick_ids.includes(c.id))||[];}
  demoPreview(){if(!this.demoData||this.demoRunning)return;this.$('demoStatus').textContent=`Pronto: ${this.demoData.devices.length} dispositivos fictícios, ${this.demoCases().length} comandos por modelo. Clique para executar; nenhuma inferência começou automaticamente.`;}
  async runDemo(kind){
    if(!this.demoData)throw Error('Carregue a suíte pelo botão Verificar modelos.');
    const cases=this.demoCases();
    this.demoRunners=this.demoData.runners.filter(r=>kind==='all'||r.kind===kind);
    this.demoResults=[];this.demoRowsShown=0;this.$('demoRows').replaceChildren();
    this.demoRunning=true;this.demoStopRequested=false;this.demoPlanned=cases.length;this.demoScope=kind;
    this.$('demoStop').disabled=false;this.$('demoSize').disabled=true;
    const planned=cases.length*this.demoRunners.length;let done=0;
    this.$('demoProgress').max=planned;this.$('demoProgress').value=0;this.renderDemo();
    try{
      for(const runner of this.demoRunners){
        for(const sample of cases){
          if(this.demoStopRequested)break;
          this.$('demoStatus').textContent=`${done+1}/${planned} · ${runner.name} · ${sample.text} · aguardando inferência real…`;
          const model=this.modelStatus?.find(m=>m.id===runner.model);
          let result;
          if(runner.kind!=='nlu'&&!model?.available){
            result={runner,case_id:sample.id,text:sample.text,expected:sample.expected,actual:null,skipped:true,error:false,reason:model?.reason||'Modelo não instalado ou worker inacessível',stages:[],model_invocations:0};
          }else{
            const before=performance.now();
            this.demoTimer=setInterval(()=>{this.$('demoStatus').textContent=`${done+1}/${planned} · ${runner.name} · ${sample.text} · ${this.duration(performance.now()-before)}`+(this.demoStopRequested?' · encerrando após este caso':' · rodando…');},250);
            try{result=await this.call('demo_case',{runner_id:runner.id,case_id:sample.id,dataset_hash:this.demoData.dataset_hash});}
            catch(error){result={runner,case_id:sample.id,text:sample.text,expected:sample.expected,actual:null,correct:false,top1_correct:sample.expected.requires_clarification?null:false,error:true,reason:error.message||String(error),stages:[],model_invocations:0,model_ms:null,total_ms:performance.now()-before};}
            finally{clearInterval(this.demoTimer);}
          }
          this.demoResults.push(result);done++;this.$('demoProgress').value=done;this.renderDemo();
        }
        if(this.demoStopRequested)break;
      }
      this.$('demoStatus').textContent=(this.demoStopRequested?'Interrompido':'Finalizado')+` · ${done}/${planned} casos processados. Resultados reais abaixo; erros e indisponibilidades foram preservados.`;
    }finally{this.demoRunning=false;this.$('demoSize').disabled=false;this.$('demoStop').disabled=true;}
  }
  renderDemo(){
    const table=document.createElement('table'),head=document.createElement('tr');
    for(const label of ['Modelo','Casos feitos','Top-1 · positivos','Decisão final','Chamadas / apoio','Etapa média','Carga total','Inferência média','p95 da etapa','Erros']){const th=document.createElement('th');th.textContent=label;head.append(th);}table.append(head);
    const percentage=(count,total)=>total?`${(100*count/total).toFixed(1)}% (${count}/${total})`:'Não medido';
    const number=v=>typeof v==='number'&&Number.isFinite(v);
    const avg=values=>this.duration(values.length?values.reduce((a,b)=>a+b,0)/values.length:null);
    for(const runner of this.demoRunners||this.demoData?.runners||[]){
      const all=(this.demoResults||[]).filter(r=>r.runner.id===runner.id),rows=all.filter(r=>!r.skipped),positive=rows.filter(r=>r.top1_correct!==null&&r.top1_correct!==undefined);
      const times=rows.map(r=>r.model_ms).filter(number).sort((a,b)=>a-b),loads=rows.map(r=>r.load_ms).filter(number),infer=rows.map(r=>r.inference_ms).filter(number);
      const values=[runner.name,`${rows.length}/${this.demoPlanned||this.demoCases().length}`+(all.some(r=>r.skipped)?' · indisponível':''),percentage(positive.filter(r=>r.top1_correct).length,positive.length),percentage(rows.filter(r=>r.correct).length,rows.length),`${rows.reduce((a,r)=>a+(r.model_invocations||0),0)} / ${rows.reduce((a,r)=>a+(r.support_invocations||0),0)}`,avg(times),this.duration(loads.length?loads.reduce((a,b)=>a+b,0):null),avg(infer),this.duration(times.length?times[Math.ceil(times.length*.95)-1]:null),String(rows.filter(r=>r.error).length)];
      const tr=document.createElement('tr');for(const value of values){const td=document.createElement('td');td.textContent=value;tr.append(td);}table.append(tr);
    }
    this.$('demoSummary').replaceChildren(table);
    while(this.demoRowsShown<(this.demoResults||[]).length){
      const row=this.demoResults[this.demoRowsShown++],detail=document.createElement('details'),summary=document.createElement('summary');
      const status=row.skipped?'INDISPONÍVEL':row.error?'ERRO TÉCNICO':row.correct?'ACERTO':'DIVERGÊNCIA';
      summary.textContent=`${row.runner.name} · ${row.text} · ${status}`+(number(row.model_ms)?` · ${this.duration(row.model_ms)}`:'');detail.append(summary);
      const comparison=document.createElement('pre');comparison.textContent=JSON.stringify({esperado:row.expected,obtido:row.actual,primeiro_candidato:row.raw_prediction,motivo:row.reason},null,2);detail.append(comparison);
      const trace=document.createElement('details'),title=document.createElement('summary'),json=document.createElement('pre');title.textContent='Tempos, scores, saída completa e erros';json.textContent=JSON.stringify(row,null,2);trace.append(title,json);detail.append(trace);this.$('demoRows').append(detail);
    }
  }
  demoDownload(format,value=null,name='arandu-demo-resultados'){
    if(!value&&!(this.demoResults||[]).length){this.$('demoStatus').textContent='Nenhum resultado ainda. Clique em um dos botões para rodar os testes.';return;}
    const report=value||{synthetic:true,dry_run:true,dataset_id:this.demoData.id,dataset_hash:this.demoData.dataset_hash,scope:this.demoScope,rows:this.demoResults};
    let text=JSON.stringify(report,null,2);
    if(format==='csv'){
      const columns=['modelo','comando','esperado','obtido','acerto_final','acerto_top1','erro','etapa_ms','carga_ms','inferencia_ms'];
      const cell=v=>'"'+String(typeof v==='object'?JSON.stringify(v):v??'').replaceAll('"','""').replace(/^[=+@-]/,"'$&")+'"';
      text=[columns.map(cell).join(','),...this.demoResults.map(r=>[r.runner.name,r.text,r.expected,r.actual,r.correct,r.top1_correct,r.error,r.model_ms,r.load_ms,r.inference_ms].map(cell).join(','))].join('\r\n');
    }
    const url=URL.createObjectURL(new Blob([text],{type:format==='csv'?'text/csv;charset=utf-8':'application/json'}));const link=document.createElement('a');link.href=url;link.download=name+'.'+format;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  decisionMatrixData(){
    if(!this.decisionMatrix)return null;
    const allowed=['samples','labelled','plan_labelled','correct_plan','intent_correct','intent_labelled','entity_correct','entity_labelled','area_correct','area_labelled','abstention_correct','abstention_labelled','false_activations','confirmations','errors','peak_rss_bytes','cold_start_ms','throughput_per_second','embedding_requests','deterministic_requests'];
    return {dry_run:true,home_assistant_actions:0,repetitions:this.decisionMatrix.repetitions,warmup:this.decisionMatrix.warmup,
      label_source:['administrator_supplied','approved_technical_fixtures'].includes(this.decisionMatrix.label_source)?this.decisionMatrix.label_source:'administrator_supplied',representative:false,
      rows:Object.entries(this.decisionMatrix.metrics).map(([combination,m])=>{
        const row={combination,status:m.status,p50_ms:m.latency_ms?.p50,p95_ms:m.latency_ms?.p95,p99_ms:m.latency_ms?.p99,
          repetitions:this.decisionMatrix.repetitions,warmup:this.decisionMatrix.warmup,
          label_source:['administrator_supplied','approved_technical_fixtures'].includes(this.decisionMatrix.label_source)?this.decisionMatrix.label_source:'administrator_supplied',representative:false};
        for(const key of allowed)row[key]=m[key];
        for(const stage of ['tokenization_ms','embedding_ms','ranking_ms','cpu_ms','retrieval_ms'])for(const p of ['p50','p95','p99'])row[stage+'_'+p]=m.stage_latency?.[stage]?.[p];return row;
      })};
  }
  renderDecisionMatrix(){
    const data=this.decisionMatrixData();if(!data)return;
    const mode=this.$('matrixSort').value,rows=[...data.rows];
    rows.sort((a,b)=>mode==='memory'?(a.peak_rss_bytes??Infinity)-(b.peak_rss_bytes??Infinity):mode==='latency'?(a.p95_ms??Infinity)-(b.p95_ms??Infinity):
      (b.plan_labelled?b.correct_plan/b.plan_labelled:-1)-(a.plan_labelled?a.correct_plan/a.plan_labelled:-1));
    const table=document.createElement('table'),head=document.createElement('tr');
    for(const name of ['Combinação','Estado','Plano correto','p50 / p95 / p99 ms','Carga ms','RSS amostrado MiB','Falsas ativações','Pedidos com embeddings']){const c=document.createElement('th');c.textContent=name;head.append(c);}table.append(head);
    for(const row of rows){const line=document.createElement('tr');for(const value of [row.combination,row.status,row.plan_labelled?row.correct_plan+'/'+row.plan_labelled:'sem rótulo completo',
      [row.p50_ms,row.p95_ms,row.p99_ms].map(v=>Number.isFinite(v)?Math.round(v):'—').join(' / '),Number.isFinite(row.cold_start_ms)?Math.round(row.cold_start_ms):'não medido',row.peak_rss_bytes?Math.round(row.peak_rss_bytes/1048576):'não medido',row.false_activations,row.embedding_requests??'não medido']){
      const c=document.createElement('td');c.textContent=String(value);line.append(c);
    }table.append(line);}this.$('matrixOutput').replaceChildren(table);
  }
  exportDecisionMatrix(format){
    const data=this.decisionMatrixData();if(!data)return;
    let text=JSON.stringify(data,null,2);
    if(format==='csv'&&data.rows.length){const keys=Object.keys(data.rows[0]),cell=v=>'"'+String(v??'').replaceAll('"','""').replace(/^[=+@-]/,"'$&")+'"';text=[keys.join(','),...data.rows.map(r=>keys.map(k=>cell(r[k])).join(','))].join('\r\n');}
    const url=URL.createObjectURL(new Blob([text],{type:format==='csv'?'text/csv;charset=utf-8':'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='arandu-decision-matriz.'+format;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  llmExportData(){
    if(!this.llmComparison)return null;
    return {dry_run:true,metrics:this.llmComparison.metrics,rows:this.llmComparison.rows.map(row=>{
      const r=row.result||{};return {case:row.case,model:row.model,type:r.kind,correct:row.correct,
        load_ms:r.load_ms,inference_ms:r.inference_ms,first_token_ms:r.first_token_ms,
        generated_tokens:r.generated_tokens,tokens_per_second:r.tokens_per_second,memory_bytes:r.memory_bytes};
    })};
  }
  exportLlm(format,data=this.llmExportData()){
    if(!data)return;
    let text=JSON.stringify(data,null,2);
    if(format==='csv'){
      const keys=['case','model','type','correct','load_ms','inference_ms','first_token_ms','generated_tokens','tokens_per_second','memory_bytes'];
      const cell=v=>'"'+String(v??'').replaceAll('"','""').replace(/^[=+@-]/,"'$&")+'"';
      text=[keys.join(','),...data.rows.map(r=>keys.map(k=>cell(r[k])).join(','))].join('\r\n');
    }
    const url=URL.createObjectURL(new Blob([text],{type:format==='csv'?'text/csv;charset=utf-8':'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='arandu-llm-metricas.'+format;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  async run(previous) {
    this.batch=null;
    const input = previous || {text:this.$('text').value, model:this.$('decision').value || 'e5-small', llm_model:this.$('llm').value || 'tucano', mode:this.$('mode').value,
      test_area_id:this.$('testArea').value,
      threshold:Number(this.$('threshold').value), min_margin:Number(this.$('margin').value)};
    this.lastInput = structuredClone(input); this.last = await this.call('run', input);
    this.last.input_origin = this.transcription?.text === input.text ? 'transcrito' : 'digitado';
    if (this.transcription && this.transcription.text === input.text) this.last.stages.stt = {status:'executed', ...this.transcription};
    this.render(this.last); this.persist();
    if(this.$('autoTts').checked)await this.speak();
  }
  render(result) {
    if (this.shadowRoot) this.updateVersionDiagnostics(result);
    const labels = {turn_on:'ligar',turn_off:'desligar',query:'consultar',conversation:'conversar'};
    const statuses = {executed:'executado',accepted:'aceito',resolved:'resolvido por ação/alvo explícitos',confirmation_required:'aguarda confirmação',rejected:'rejeitado',ambiguous:'aguardando esclarecimento',uncalibrated:'não calibrado',skipped:'não necessário',error:'erro'};
    const stageNames={vad:'VAD',stt:'STT',nlu:'NLU',decision:'Decision',llm:'LLM',validation:'Validação HA',ha:'Home Assistant',response:'Resposta',tts:'TTS'};
    const reasons = {joint_calibration_missing:'Sem calibração válida para este catálogo e modelo. A hipótese não autoriza uma ação.',insufficient_margin:'Hipóteses de ação/dispositivo ficaram próximas. Isso não identifica, sozinho, qual parte está ambígua.',below_threshold:'Confiança calibrada abaixo do mínimo.',joint_calibrated:'Confiança calibrada e margem suficientes.',no_eligible_candidate:'Nenhum candidato elegível.'};
    Object.assign(reasons,{semantic_proposal_rejected:'A proposta contém área, alvo ou ação que não pude validar. Nenhuma ação autorizada.',action_or_target_unresolved:'Dispositivo ou ação precisam de esclarecimento. Nenhuma ação autorizada.',target_context_unresolved:'Não consegui confirmar qual dispositivo corresponde ao pedido. Verifique os candidatos e a área do teste.'});
    const entities = new Map((result.catalog?.entities || []).map(r=>[r.entity_id,r]));
    const areas = new Map((result.catalog?.areas || []).map(a=>[a.area_id,a.names?.[0] || a.area_id]));
    const policy = result.production_policy;
    this.$('productionPolicy').textContent = 'Teste independente; não altera a pipeline real. ' + (policy ? 'Produção: NLU' + (policy.decision?' → Decision':'') + (policy.llm?' → LLM':'') + '. Toggles nas opções HACS; iniciar/parar modelos é um controle separado.' : 'Política de produção não consultada neste resultado.');
    const interpretation = this.$('interpretations'); interpretation.replaceChildren();
    const paragraph = (parent,title,value) => { const p=document.createElement('p'),strong=document.createElement('strong');strong.textContent=title+': ';p.append(strong,document.createTextNode(value));parent.append(p); };
    paragraph(interpretation,'Comando recebido',`${result.text} (${result.input_origin || 'digitado'})`);
    if(result.test_context)paragraph(interpretation,'Origem do teste',result.test_context.origin_area?`${areas.get(result.test_context.origin_area) || result.test_context.origin_area} · ${result.test_context.source==='lab_selection'?'selecionada no Lab':'padrão da integração'}`:'Sem área e sem satélite. Escolha a área de origem para testar esse contexto.');
    for (const name of ['nlu','decision','llm']) {
      const stage=result.stages[name] || {}, output=stage.output || {}, p=output.proposal || output;
      const top=name==='decision'?output.ranking?.[0]:null;
      const targets=top?[top.entity_id]:(p.target_entities || output.operations?.flatMap(op=>op.targets) || []);
      const action=top?.intent || p.intent || output.operations?.[0]?.action || output.command?.action;
      const names=targets.map(id=>entities.get(id)?.name || result.catalog?.entities?.find(r=>r.id===id)?.name || id);
      const state=name==='decision'?(statuses[output.decision_status] || 'sem decisão'):name==='llm'&&p.requires_clarification?'aguardando esclarecimento':statuses[stage.status] || 'não necessário';
      paragraph(interpretation,'O que '+name.toUpperCase()+' entendeu',`${top?'Hipótese: ':''}${labels[action] || action || 'intenção não identificada'}${names.length?' · '+names.join(', '):''} · ${state}. ${reasons[output.reason] || output.reason || stage.reason || p.reason || ''}`);
      if(name==='llm'&&output.contract_version===2){
        paragraph(interpretation,'LLM e contrato',`${output.model} · v2 · ${output.kind || 'erro'} · ${output.validation_reason || output.reason || 'validado'} · confirmação: ${result.sensitive||result.confirmation_required?'necessária':'não solicitada'}`);
        paragraph(interpretation,'Plano tipado',JSON.stringify(output.plan?.operations||[]));
        paragraph(interpretation,'Candidatos e evidências',JSON.stringify(output.retrieval||{}));
        const rssMiB = Number.isFinite(output.process_rss_mb) ? output.process_rss_mb.toFixed(0) : (Number.isFinite(output.memory_bytes) ? (output.memory_bytes/1048576).toFixed(0) : '—');
        const decodeTps = Number.isFinite(output.decode_tokens_per_second) ? output.decode_tokens_per_second.toFixed(1)+' tok/s' : 'Indisponível';
        const e2eTps = Number.isFinite(output.end_to_end_tokens_per_second ?? output.tokens_per_second) ? (output.end_to_end_tokens_per_second ?? output.tokens_per_second).toFixed(1)+' tok/s' : '—';
        const cacheStatus = output.cache_hit ? `hit (${output.cached_prompt_tokens ?? 0} tokens)` : (output.prefix_cache_requested ? 'miss' : 'desligado');
        paragraph(interpretation,'Filas e carga',`Gateway ${this.duration(output.gateway_queue_ms)} · Serviço ${this.duration(output.service_queue_ms)} · Slot ${this.duration(output.inference_slot_wait_ms)} · Carga ${this.duration(output.model_load_ms ?? output.load_ms)} · Integridade ${this.duration(output.integrity_check_ms ?? output.integrity_ms)} · ${output.cold_start ? 'cold start' : 'warm'}.`);
        paragraph(interpretation,'Prefill e cache',`Prefill ${this.duration(output.prompt_eval_ms)} · ${output.prompt_tokens ?? '—'} tokens de entrada · Cache de prompt: ${cacheStatus}.`);
        paragraph(interpretation,'Geração',`TTFT ${this.duration(output.first_token_ms)} · Decode ${this.duration(output.decode_ms)} · ${output.generated_tokens??'—'} tokens · Taxa decode pura: ${decodeTps} · Taxa fim-a-fim: ${e2eTps} · ${rssMiB} MiB. Inferência total ${this.duration(output.inference_ms)}.`);
        paragraph(interpretation,'JSON recebido',`${output.raw_json_validated?'validado':'não autorizado'} · ${JSON.stringify(output.raw_json||output.validated_json||null)}`);
      }
      if(name==='decision'&&output.analysis){
        const a=output.analysis,actionTop=a.action?.ranking?.[0];
        if(output.backend)paragraph(interpretation,'Modelo e processador',`${output.model} · solicitado: ${output.backend}; usado: ${output.backend_used||'nenhum (resolução determinística)'} · ${output.dimension??'—'} dimensões. Embeddings: ${output.embedding_used?'sim':'não utilizados; isto não valida GPU'}.`);
        if(output.embedding_used)paragraph(interpretation,'Etapas de embedding',`Tokenização ${this.duration(output.tokenization_ms)}, embeddings ${this.duration(output.embedding_ms)}, CPU ${this.duration(output.cpu_ms)}. RSS amostrado: ${Number.isFinite(output.memory_bytes)?Math.round(output.memory_bytes/1048576)+' MiB':'não medido'}.`);
        paragraph(interpretation,'Ação analisada',`${a.action?.text || 'não identificada'} · hipótese: ${labels[a.action?.exact || actionTop?.intent] || a.action?.exact || actionTop?.intent || 'nenhuma'}${Number.isFinite(actionTop?.semantic_similarity)?' · similaridade '+actionTop.semantic_similarity.toFixed(4):''} · evidência: ${a.action?.evidence || 'ranking diagnóstico'}`);
        const candidates=a.device?.candidates || [];
        paragraph(interpretation,'Dispositivo analisado',a.device?.name || (candidates.length?'Ambíguo: '+candidates.map(c=>(c.name || c.entity_id)+' · '+(areas.get(c.area_id) || 'sem cômodo')).join('; '):'nenhum candidato inequívoco'));
        paragraph(interpretation,'Área analisada',`${areas.get(a.area?.area_id) || 'não identificada'} · ${{explicit:'dita no comando',origin:'origem da conversa',previous:'área anterior autorizada',unknown:'sem contexto'}[a.area?.source] || 'sem contexto'}`);
        if(output.algorithm)paragraph(interpretation,'Contrato Decision',`${output.algorithm} · ${a.device?.eligible_count ?? '—'} entidades elegíveis · ${a.device?.excluded_count ?? 0} excluídas por área/capacidade. Evidência do alvo: ${a.device?.evidence || 'insuficiente'}.`);
        if(output.cache)paragraph(interpretation,'Cache em RAM',`Descritores: ${output.cache.descriptor_hits} acertos / ${output.cache.descriptor_misses} ausências. Consultas: ${output.cache.query_hits} acertos / ${output.cache.query_misses} ausências.`);
        if(output.algorithm){const fieldTop=output.ranking?.[0];paragraph(interpretation,'Similaridades por campo',`Intenção: ${Number.isFinite(fieldTop?.intent_score)?fieldTop.intent_score.toFixed(4):'não necessária'}. Entidade: ${Number.isFinite(fieldTop?.target_score)?fieldTop.target_score.toFixed(4):'não necessária'}. Scores brutos, sem interpretação como probabilidade.`);}
        if(output.algorithm)paragraph(interpretation,'Tempos Decision',`Fila ${this.duration(output.queue_ms)}, preparação ${this.duration(output.preparation_ms)}, carga ${this.duration(output.load_ms)}, recuperação ${this.duration(output.retrieval_ms)}, inferência ${this.duration(output.inference_ms)}, validação ${this.duration(output.validation_ms)}.`);
      }
    }
    this.$('stages').replaceChildren();
    for (const [name, stage] of Object.entries(result.stages)) {
      const node = document.createElement('details'); node.className = 'stage ' + stage.status;
      const summary=document.createElement('summary');
      let status=statuses[stage.status] || stage.status;
      if(stage.status==='skipped')status=({vad:result.input_origin==='transcrito'?'não medido':'não necessário — entrada de texto',stt:'não necessário — texto digitado',ha:'simulação, ação não enviada',tts:'não solicitado'})[name] || 'não necessário neste modo';
      if(name==='decision'&&stage.output)status=statuses[stage.output.decision_status] || 'respondeu, sem aceitação';
      if(name==='llm'&&stage.output?.proposal?.requires_clarification)status='aguardando esclarecimento';
      if(result.confirmation_required&&name===result.source)status='aguardando confirmação';
      summary.textContent=(stageNames[name] || name)+' · '+status+(stage.latency_ms!=null?` · ${this.duration(stage.latency_ms)}`:'');
      const detail=document.createElement('pre');detail.textContent=JSON.stringify(stage,null,2);node.append(summary,detail);this.$('stages').append(node);
    }
    this.$('answer').textContent = result.execution?.response_text || result.response_text || (result.kind === 'conversation' ? 'Erro: o LLM retornou resposta conversacional vazia (llm_conversation_empty).' : result.confirmation_required ? result.clarification_question+' Hipótese aguardando confirmação; nenhuma ação enviada.' : result.operations_validated ? 'A proposta passou pela validação inicial do Home Assistant. '+(result.sensitive?'Exige confirmação de segurança; execução bloqueada no laboratório.':'Não será executada enquanto a simulação estiver ativa.') : result.clarification_question || 'Nenhuma ação autorizada. Tente reformular o comando.');
    const final=this.$('finalAction');final.replaceChildren();
    const proposal=result.plan || result.proposal || {};
    const ids=result.target_entities || proposal.target_entities || [];
    const action=proposal.intent || proposal.operations?.[0]?.action;
    paragraph(final,'Ação',labels[action] || action || 'nenhuma');
    for(const id of ids){const row=entities.get(id);paragraph(final,'Dispositivo',`${row?.name || id} · ${id} · ${areas.get(row?.area_id) || 'cômodo não informado'}`);}
    paragraph(final,'Camada responsável',result.source?.toUpperCase() || 'nenhuma');
    paragraph(final,'Validação',result.confirmation_required?'hipótese válida, aguardando confirmação na conversa':result.operations_validated?'validada inicialmente; será verificada novamente antes de executar':result.validation_error || 'sem proposta validada');
    const executionAccepted=!result.execution || ['success','query_success'].includes(result.execution.code);
    paragraph(final,'Executaria a ação?',result.operations_validated&&!result.sensitive&&!result.confirmation_required&&executionAccepted?(result.execution?'A execução foi concluída pelo Home Assistant.':'Sim, após revisão explícita; em simulação nenhuma ação é enviada.'):'Não. '+(result.confirmation_required?'Aguarda confirmação.':result.execution?.response_text || ''));
    for(const [name,stage] of Object.entries(result.stages).filter(([,s])=>s.status==='error'))paragraph(final,'Falha em '+name.toUpperCase(),`${stage.error_code || stage.error || 'erro'} · ${stage.phase || 'fase não informada'} · ${stage.reason || ''}. ${name==='tts'?'Falha de áudio; o resultado da interpretação permanece acima.':'Verifique disponibilidade do módulo e os diagnósticos avançados.'}`);
    this.$('output').textContent = JSON.stringify(result, (key, value) => key === 'execution_token' ? undefined : value, 2);
    const de = result.stages.decision.output || {};
    this.$('ranking').replaceChildren();
    for (const [index,item] of (de.ranking || []).entries()) { const entity=entities.get(item.entity_id),row = document.createElement('tr'); for (const text of [index+1,entity?.name || item.entity_id,areas.get(entity?.area_id) || '—',labels[item.intent] || item.intent,Number.isFinite(item.raw_score)?item.raw_score.toFixed(4):'Não se aplica',(index===0?statuses[de.decision_status]:'hipótese ranqueada')+' · '+(reasons[de.reason] || de.reason || 'não autoriza execução')]) { const cell = document.createElement('td'); cell.textContent = text; row.append(cell); } this.$('ranking').append(row); }
    this.$('metrics').replaceChildren();
    const values = [['Total do servidor', this.duration(result.total_ms)],['Confiança calibrada', de.confidence == null ? 'Não calibrado' : (de.confidence*100).toFixed(1)+'%'],['Margem', de.margin == null ? 'Indisponível' : de.margin.toFixed(4)],['Decisão',statuses[de.decision_status] || 'Não chamada']];
    for (const [label,value] of values) { const node = document.createElement('div'); node.className='metric'; const strong=document.createElement('strong'); strong.textContent=value; node.textContent=label; node.append(strong); this.$('metrics').append(node); }
    this.executionState();
  }
  persist() {
    if(this.last?.stages?.llm?.output?.contract_version===2)return;
    const safe = JSON.parse(JSON.stringify(this.last, (key,value) => key==='execution_token' ? undefined : value));
    const items = this.saved('history', []); items.unshift(safe); this.store('history', items.slice(0,30)); this.history();
  }
  history() { this.$('history').replaceChildren(); for (const item of this.saved('history', [])) { const button=document.createElement('button'); button.textContent=item.text; button.onclick=()=>{this.$('text').value=item.text;this.last=item;this.render(item);this.selectPane('test');};this.$('history').append(button); } }
  async startRecording() {
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw Error('Microfone exige HTTPS ou localhost');
      this.stream = await navigator.mediaDevices.getUserMedia({audio:true});
      this.parts=[]; this.recorder=new MediaRecorder(this.stream);
      this.recorder.ondataavailable=e=>{if(e.data.size)this.parts.push(e.data);};
      this.recorder.onstop=()=>this.task(async()=>{
        if(this.disconnected)return;
        const blob=new Blob(this.parts,{type:this.recordMime}); if(blob.size>2000000)throw Error('Áudio excedeu 2 MB');
        const bytes=new Uint8Array(await blob.arrayBuffer()); let encoded=''; for(let i=0;i<bytes.length;i+=8192) encoded+=String.fromCharCode(...bytes.subarray(i,i+8192));
        const r=await this.call('transcribe',{audio:btoa(encoded), stt_model:this.$('stt').value});
        this.transcription=r;this.$('text').value=r.text;this.$('transcription').textContent=`Transcrição ${r.model} · ${this.duration(r.latency_ms)}. Edite antes de processar.`;
      });
      this.recordMime=this.recorder.mimeType;this.recorder.start();this.$('record').textContent='Parar e transcrever';this.recordTimer=setTimeout(()=>this.stopRecording(),11800);
    } catch(e){this.stream?.getTracks().forEach(t=>t.stop());this.$('status').textContent=e.message;}
  }
  stopRecording(){clearTimeout(this.recordTimer);if(this.recorder?.state==='recording')this.recorder.stop();this.stream?.getTracks().forEach(t=>t.stop());this.recorder=null;if(this.shadowRoot)this.$('record').textContent='Gravar microfone';}
  download(format) {
    const value=this.batch || this.last;if(!value)return;
    const entries=value.models?Object.values(value.models).flatMap(m=>m.rows.map(r=>r.result)):[value];
    if(entries.some(r=>r.stages?.llm?.output?.contract_version===2)){
      const rows=entries.map((r,index)=>{const o=r.stages?.llm?.output||{};return {case:index,model:o.model||'unknown',type:o.kind,
        load_ms:o.load_ms,inference_ms:o.inference_ms,first_token_ms:o.first_token_ms,generated_tokens:o.generated_tokens,
        tokens_per_second:o.tokens_per_second,memory_bytes:o.memory_bytes};});
      this.exportLlm(format,{dry_run:true,rows});return;
    }
    let text=JSON.stringify(value,(key,v)=>key==='execution_token'?undefined:v,2);
    if(format==='csv') {
      const rows=this.batch ? Object.entries(this.batch.models).flatMap(([model,data])=>data.rows.map(r=>({model,text:r.result.text,source:r.result.source,total_ms:r.result.total_ms,expected:r.expected,actual:r.actual}))) : [{text:value.text,source:value.source,total_ms:value.total_ms}];
      const keys=Object.keys(rows[0]||{}); const cell=v=>'"'+String(typeof v==='object'?JSON.stringify(v):v??'').replaceAll('"','""').replace(/^[=+@-]/,"'$&")+'"';
      text=[keys.map(cell).join(','),...rows.map(r=>keys.map(k=>cell(r[k])).join(','))].join('\r\n');
    }
    const url=URL.createObjectURL(new Blob([text],{type:format==='json'?'application/json':'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='arandu-ai-lab.'+format;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
}
const existingPanelClass = typeof customElements !== 'undefined' ? customElements.get('arandu-ai-lab') : null;
if (!existingPanelClass) {
  customElements.define('arandu-ai-lab', AranduAILab);
} else if (existingPanelClass !== AranduAILab) {
  try {
    for (const key of Object.getOwnPropertyNames(AranduAILab.prototype)) {
      if (key === 'constructor') continue;
      const desc = Object.getOwnPropertyDescriptor(AranduAILab.prototype, key);
      if (desc) Object.defineProperty(existingPanelClass.prototype, key, desc);
    }
    existingPanelClass.PANEL_VERSION = AranduAILab.PANEL_VERSION;
    if (typeof document !== 'undefined' && typeof document.querySelectorAll === 'function') {
      for (const el of document.querySelectorAll('arandu-ai-lab')) {
        if (el.shadowRoot && el.dataset?.panelVersion !== AranduAILab.PANEL_VERSION) {
          el.dataset.panelVersion = AranduAILab.PANEL_VERSION;
          const hasControls = typeof el.$ === 'function' && el.$('versionDiagnostics') && el.$('playAudio');
          if (!hasControls) {
            try { el.ready = true; el.mount(); } catch {}
          }
          el.updateVersionDiagnostics?.({ backend_version: el.last?.backend_version, asset_hash: el.last?.asset_hash, panel_tag: el.last?.panel_tag });
          if (el.last) try { el.render(el.last); } catch {}
        }
      }
    }
  } catch {}
}
