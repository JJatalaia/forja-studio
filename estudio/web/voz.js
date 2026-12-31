/* Estúdio Local — Narração (voz local, de graça).

   Arquivo SEPARADO do app.js de propósito: se isto aqui quebrar, o resto do estúdio continua
   inteiro. O app.js só sabe duas coisas a respeito: a rota '#/voz' existe e, ao entrar nela,
   chama VOZ.abrir(). Nada mais.

   Conversa só com o nosso servidor (/api/voz/*), que por sua vez fala com o motor de voz.
   Nenhuma chamada à internet, nenhuma chave, nenhum texto saindo da máquina. */
(function () {
  'use strict';
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // Pontos de partida e emoções: nomes simples, que o motor entende.
  const ESTILOS = ['narrador', 'conversa', 'âncora', 'sussurro', 'animado', 'sério', 'triste', 'surpreso'];
  const EMOCOES = ['neutro', 'caloroso', 'animado', 'sério', 'triste', 'suave', 'firme'];
  // Letras por segundo MEDIDO na voz do senhor (13,2). É estimativa: o áudio é que confirma,
  // e por isso a tela mostra os dois números lado a lado depois de gerar.
  const LETRAS_SEG = 13.2;
  const SELOS = {
    ok: ['ok', 'pode publicar'], limite: ['alerta', 'tem limite'],
    duvida: ['alerta', 'licença não conferida'], proibido: ['alerta', 'só rascunho'],
  };

  const E = { iniciado: false, estado: null, vozes: [], pagina: 'falar', estilo: null,
    emocao: null, arquivoRef: null, ocupado: false };

  // ------------------------------------------------------------------ rede
  async function pedir(caminho, corpo, formulario) {
    const op = corpo === undefined ? { method: 'GET' }
      : formulario ? { method: 'POST', body: corpo }
        : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corpo) };
    const r = await fetch(caminho, op);
    if (!r.ok) throw new Error((await r.text()) || ('Erro ' + r.status));
    return r.json();
  }

  function avisar(msg, tipo) {   // reusa o aviso do estúdio quando existe
    if (window.aviso) { window.aviso(msg, tipo || 'aviso'); return; }
    console.log(msg);
  }

  // ------------------------------------------------------------------ abrir a tela
  async function abrir() {
    montarUmaVez();
    await checar();
    // a lista das narracoes salvas nao depende do motor estar ligado: sao arquivos no disco.
    // Por isso vem DEPOIS do checar(), sem await no meio dele, e sem derrubar a aba se falhar.
    carregarGuardadas();
  }

  async function checar() {
    let est;
    try {
      est = await pedir('/api/voz/estado');
    } catch (e) {
      est = { no_ar: false, detalhe: String(e.message || e) };
    }
    E.estado = est;
    E.vozes = est.vozes || [];
    const ligado = !!est.no_ar;
    $('#vozOff').hidden = ligado;
    $('#vozTela').hidden = false;
    $('#vVoz').classList.toggle('voz-desligada', !ligado);
    if (!ligado) {
      $('#vozOffDetalhe').textContent = est.detalhe
        ? 'Detalhe técnico: ' + String(est.detalhe).slice(0, 180)
        : 'Procurei em ' + (est.url || 'http://127.0.0.1:3901') + ' e não houve resposta.';
      return;
    }
    const p = $('#vozMaq');
    p.classList.add('ligado');
    $('span', p).textContent = est.gpu ? 'no ar · ' + est.gpu : 'no ar';
    // qual motor esta ligado e se ELE pode ser publicado: e daqui que as vozes herdam o selo
    const m = est.motor, el = $('#vozMotor');
    el.hidden = !m;
    if (m) {
      el.className = 'voz-motor ' + (m.licenca === 'ok' ? 'ok' : 'alerta');
      el.innerHTML = '<b>' + esc(String(m.nome).split('(')[0].trim()) + '</b><br>'
        + esc(m.licenca_txt || '');
    }
    encherVozes();
    encherIdiomas();
  }

  function encherVozes() {
    if (E.motorVoz === 'nuvem') { encher11(); return; }
    const sel = $('#vozVoz'), antes = sel.value;
    if (!E.vozes.length) {
      sel.innerHTML = '<option value="">Nenhuma voz ainda — crie ou clone uma</option>';
      marcarVoz(null);
      return;
    }
    sel.innerHTML = E.vozes.map((v) =>
      `<option value="${esc(v.id)}">${esc(v.nome)}${v.motor ? ' · ' + esc(v.motor) : ''}</option>`).join('');
    // guarda a escolha anterior; senão, a primeira da lista (que vem ordenada pela licença:
    // as liberadas para publicar aparecem antes das proibidas, de propósito)
    sel.value = E.vozes.some((v) => v.id === antes) ? antes : E.vozes[0].id;
    marcarVoz(sel.value);
  }

  function marcarVoz(id) {
    if (E.motorVoz === 'nuvem') { chip11(); return; }
    const v = E.vozes.find((x) => x.id === id);
    const chip = $('#vozChipVoz'), selo = $('#vozChipLic'), lic = $('#vozLicenca');
    chip.textContent = v ? v.nome : 'Nenhuma voz escolhida';
    if (!v) { selo.hidden = true; lic.textContent = ''; return; }
    const [classe, curto] = SELOS[v.licenca] || SELOS.duvida;
    selo.hidden = false;
    selo.className = 'voz-selo ' + classe;
    selo.textContent = curto;
    lic.className = 'voz-licenca ' + classe;
    lic.textContent = v.licenca_txt || '';
  }

  function encherIdiomas() {
    const sel = $('#vozIdioma');
    if (sel.options.length) return;
    const lista = (E.estado.idiomas || []).slice();
    // Português na frente, sempre. É o idioma de quem usa este estúdio, e deixar "Automático"
    // escolhendo foi o que fez a voz sair embaralhada nos testes que rodaram por aí.
    const pt = lista.filter((l) => /^pt/i.test(l.codigo));
    const resto = lista.filter((l) => !/^pt/i.test(l.codigo));
    const todos = pt.length ? pt.concat(resto) : [{ codigo: 'pt', nome: 'Português' }].concat(resto);
    sel.innerHTML = todos.map((l) => `<option value="${esc(l.codigo)}">${esc(l.nome)}</option>`).join('');
    sel.value = (todos.find((l) => /^pt.?br/i.test(l.codigo)) || todos[0]).codigo;
  }

  // ------------------------------------------------------------------ montar (uma vez só)
  function montarUmaVez() {
    if (E.iniciado) return;
    E.iniciado = true;

    $('#vozEstilos').innerHTML = ESTILOS.map((s) =>
      `<button type="button" aria-pressed="false" data-estilo="${esc(s)}">${esc(s)}</button>`).join('');
    $('#vozEmocoes').innerHTML = EMOCOES.map((s) =>
      `<button type="button" aria-pressed="false" data-emocao="${esc(s)}">${esc(s)}</button>`).join('');
    if (window.ic) $$('#vVoz [data-ic]').forEach((el) => { if (!el.firstElementChild) el.innerHTML = window.ic(el.dataset.ic); });

    $('#vozReprocurar').addEventListener('click', checar);
    $('#vozLigar').addEventListener('click', async () => {
      const bt = $('#vozLigar');
      bt.disabled = true;
      $('#vozOffDetalhe').textContent = 'Ligando… a primeira vez leva uns 30 segundos.';
      try {
        const r = await pedir('/api/voz/ligar', {});
        $('#vozOffDetalhe').textContent = r.recado || '';
        await checar();
      } catch (e) {
        $('#vozOffDetalhe').textContent = String(e.message || e).slice(0, 250);
      } finally { bt.disabled = false; }
    });
    $$('.voz-lado-bt').forEach((b) => b.addEventListener('click', () => trocarPagina(b.dataset.tela)));

    // --- texto para fala
    const ta = $('#vozTexto');
    ta.addEventListener('input', contar);
    contar();
    $('#vozLimpar').addEventListener('click', () => { ta.value = ''; contar(); ta.focus(); });
    $('#vozFalar').addEventListener('click', falar);
    try { montarMotorVoz(); } catch (e) { console.log('motor da voz', e); }
    try { montarDesenho(); } catch (e) { console.log('desenho da voz', e); }
    try { montarJeito(); } catch (e) { console.log('jeito de falar', e); }
    $('#vozVoz').addEventListener('change', (ev) => marcarVoz(ev.target.value));
    $('#vozVel').addEventListener('input', (ev) =>
      { $('#vozVelVal').textContent = Number(ev.target.value).toFixed(2).replace('.', ',') + '×'; });
    $('#vozSteps').addEventListener('input', (ev) =>
      { $('#vozStepsVal').textContent = ev.target.value; });

    $('#vozEmocoes').addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-emocao]');
      if (!b) return;
      const igual = E.emocao === b.dataset.emocao;
      E.emocao = igual ? null : b.dataset.emocao;   // clicar de novo desmarca
      $$('#vozEmocoes button').forEach((c) => c.setAttribute('aria-pressed', String(!igual && c === b)));
    });
    $('#vozIrCriar').addEventListener('click', () => {
      trocarPagina('desenhar');
      const d = $('#vozDesc');
      const i = instrucao();
      if (i && !d.value.includes(i)) d.value = (d.value + ', ' + i).trim();
      d.focus();
      descreverAgora();
    });

    // --- criar voz pela descrição
    $('#vozEstilos').addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-estilo]');
      if (!b) return;
      const igual = E.estilo === b.dataset.estilo;
      E.estilo = igual ? null : b.dataset.estilo;
      $$('#vozEstilos button').forEach((c) => c.setAttribute('aria-pressed', String(!igual && c === b)));
    });
    let t = null;
    $('#vozDesc').addEventListener('input', () => { clearTimeout(t); t = setTimeout(descreverAgora, 700); });
    $('#vozCriar').addEventListener('click', criarVoz);

    // --- clonar
    const up = $('#vozUp'), inp = $('input', up);
    inp.addEventListener('change', () => pegarArquivo(inp.files[0]));
    up.addEventListener('dragover', (ev) => { ev.preventDefault(); up.classList.add('sobre'); });
    up.addEventListener('dragleave', () => up.classList.remove('sobre'));
    up.addEventListener('drop', (ev) => {
      ev.preventDefault(); up.classList.remove('sobre');
      pegarArquivo(ev.dataTransfer.files[0]);
    });
    $('#vozClonar').addEventListener('click', clonar);
    $('#vozDescobrir').addEventListener('click', descobrirTexto);

    // --- apagar voz (07/11/2026)
    $('#vozApagar').addEventListener('click', pedirApagar);
    $('#vozApagarNao').addEventListener('click', () => {
      $('#vozApagarConfirma').hidden = true;
      $('#vozApagarStatus').textContent = '';
    });
    $('#vozApagarSim').addEventListener('click', apagarMesmo);
    $('#vozVoz').addEventListener('change', () => { $('#vozApagarConfirma').hidden = true; });
  }

  function trocarPagina(nome) {
    E.pagina = nome;
    $$('.voz-lado-bt').forEach((b) =>
      b.toggleAttribute('aria-current', b.dataset.tela === nome));
    $$('.voz-pagina').forEach((p) => { p.hidden = p.dataset.pagina !== nome; });
  }

  // A entrega: o que esta escrito na caixa manda; os botoes sao so atalhos para ela.
  function instrucao() {
    const livre = ($('#vozInstruct') && $('#vozInstruct').value.trim()) || '';
    if (livre) return livre;
    return E.emocao ? ('fale de um jeito ' + E.emocao) : '';
  }

  // ------------------------------------------------------------------ texto para fala
  function contar() {
    const n = $('#vozTexto').value.trim().length;
    $('#vozLetras').textContent = n.toLocaleString('pt-BR');
    const s = n / LETRAS_SEG;
    $('#vozEstimado').textContent = s < 60 ? s.toFixed(1).replace('.', ',') + ' s'
      : Math.floor(s / 60) + 'min ' + Math.round(s % 60) + 's';
  }

  async function falar() {
    if (E.ocupado) return;
    const texto = $('#vozTexto').value.trim();
    if (!texto) { avisar('Escreva o texto da narração primeiro.', 'aviso'); return; }
    const bt = $('#vozFalar');
    E.ocupado = true;
    bt.disabled = true;
    $('span:last-child', bt).textContent = 'Gerando…';
    if (E.motorVoz === 'nuvem') {
      $('span:last-child', bt).textContent = 'Gerando no ElevenLabs…';
      try {
        if (!$('#vozVoz').value) throw new Error('Escolha uma voz do ElevenLabs (ou cole a sua chave em "Vozes na nuvem").');
        const r = await pedir('/api/voz11/falar', { texto, voz: $('#vozVoz').value });
        mostrarAudio(r);
        if (r.creditos) { E.cred11 = r.creditos; mostrarSaldo11(); }
        avisar('Narração do ElevenLabs pronta. Gastou ' + r.gastos + ' créditos.', 'ok');
      } catch (e) {
        avisar(String(e.message || e).slice(0, 300), 'erro');
      } finally {
        E.ocupado = false;
        bt.disabled = false;
        $('span:last-child', bt).textContent = 'Gerar narração';
      }
      return;
    }
    const parar = await comecarBarra(texto.length);
    try {
      const r = await pedir('/api/voz/falar', {
        texto: comJeito(texto), voz: $('#vozVoz').value || null, idioma: $('#vozIdioma').value || 'pt',
        // os nomes sao os que o motor realmente aceita (conferidos na lista de ferramentas
        // dele): instruct = a entrega, speed = velocidade, steps = capricho.
        // A ENTREGA nao vai aqui: o motor so a aceita ao CRIAR ou CLONAR a voz
        // (conferido em 30/10 - generate_speech devolve 400 com ela).
        speed: Number($('#vozVel').value), steps: Number($('#vozSteps').value),
      });
      mostrarAudio(r);
    } catch (e) {
      avisar(String(e.message || e).slice(0, 300), 'erro');
    } finally {
      parar();
      E.ocupado = false;
      bt.disabled = false;
      $('span:last-child', bt).textContent = 'Gerar narração';
    }
  }

  // ------------------------------------------------- a barra de progresso (07/11/2026)
  // Ele clicou em Gerar e ficou sem saber quanto falta: "ficou so pensando e nao faco ideia
  // de quando terminar".
  //
  // ⚠️ O motor NAO manda progresso - e uma chamada so, que volta quando acaba. Entao aqui
  // nao existe porcentagem de verdade: o que existe e o CRONOMETRO (fato) e uma previsao
  // feita com os tempos que ja medimos nesta maquina. A tela diz qual e qual:
  //   - o tempo CORRIDO e sempre mostrado, porque e verdade;
  //   - a barra so aparece quando ha medida para prever, e vem rotulada "estimativa";
  //   - passando do previsto ela NAO fica presa em 99% fingindo: assume que errou e diz
  //     que ainda esta gerando. Barra que mente em 99% e pior do que barra nenhuma.
  function seg(n) {
    n = Math.max(0, Math.round(n));
    return n < 60 ? n + ' s' : Math.floor(n / 60) + ' min ' + String(n % 60).padStart(2, '0') + ' s';
  }

  async function comecarBarra(letras) {
    const caixa = $('#vozProgresso'), barra = $('#vozProgressoBarra'),
          txt = $('#vozProgressoTxt');
    if (!caixa) return () => {};
    let prev = null;
    try {
      const r = await pedir('/api/voz/previsao?letras=' + letras);
      if (r && r.segundos) prev = r;
    } catch (e) { /* sem previsao a barra some e fica so o cronometro */ }

    const t0 = Date.now();
    caixa.hidden = false;
    barra.parentElement.hidden = !prev;
    const tic = setInterval(() => {
      const passou = (Date.now() - t0) / 1000;
      if (!prev) {
        txt.textContent = 'Gerando há ' + seg(passou) + '. (Ainda não medi quanto isto '
          + 'costuma levar aqui — depois desta eu já consigo prever.)';
        return;
      }
      const pct = Math.min(99, Math.round((passou / prev.segundos) * 100));
      barra.style.width = pct + '%';
      if (passou < prev.segundos) {
        txt.textContent = pct + '% · faltam ~' + seg(prev.segundos - passou)
          + ' (estimativa, de ' + prev.amostras + ' geraç' + (prev.amostras === 1 ? 'ão' : 'ões')
          + ' medida' + (prev.amostras === 1 ? '' : 's') + ')'
          + (prev.frio ? ' · motor frio, a primeira é sempre mais lenta' : '');
      } else {
        barra.classList.add('passou');
        txt.textContent = 'Passou da estimativa (' + seg(prev.segundos) + ') e ainda está '
          + 'gerando — já são ' + seg(passou) + '. Errei a previsão; o motor não avisa '
          + 'quanto falta.';
      }
    }, 250);

    return () => {
      clearInterval(tic);
      caixa.hidden = true;
      barra.style.width = '0%';
      barra.classList.remove('passou');
      txt.textContent = '';
    };
  }

  function mostrarAudio(r) {
    $('#vozSaida').hidden = false;
    const a = $('#vozAudio');
    a.src = r.url + '?t=' + Date.now();
    a.load();
    $('#vozBaixar').href = r.url;
    $('#vozBaixar').setAttribute('download', r.arquivo || 'narracao.wav');
    carregarGuardadas();   // a que acabou de nascer ja entra na lista
    const real = r.segundos;
    const partes = [];
    if (real != null) partes.push('<b>' + String(real).replace('.', ',') + ' s</b> de verdade');
    if (r.estimado != null && real != null) {
      const dif = real - r.estimado;
      partes.push((Math.abs(dif) < 0.3 ? 'bate com a estimativa'
        : (dif > 0 ? '+' : '') + dif.toFixed(1).replace('.', ',') + ' s contra a estimativa'));
    }
    partes.push('gerado em ' + String(r.demorou).replace('.', ',') + ' s');
    $('#vozSaidaInfo').innerHTML = partes.join(' · ');
    // o número real é o que serve para encaixar o @segundo da narração; deixa visível em cima
    if (real != null) {
      const el = $('#vozReal');
      el.hidden = false;
      el.textContent = '· real: ' + String(real).replace('.', ',') + ' s';
    }
  }

  // ------------------------------------------------------------------ criar voz
  async function descreverAgora() {
    const d = $('#vozDesc').value.trim(), alvo = $('#vozEntendeu');
    if (d.length < 3) { alvo.textContent = ''; return; }
    let r;
    try {
      r = await pedir('/api/voz/descrever', { descricao: d });
    } catch (e) { alvo.textContent = ''; return; }
    const ent = Object.entries(r.entendeu || {});
    const ign = r.ignorou || [];
    let html = '';
    if (ent.length) html += '<span class="ok">Entendi: ' + esc(ent.map(([k, v]) => k + ' ' + v).join(', ')) + '</span>';
    // Isto é o ouro desta tela: dizer QUAL palavra não valeu nada, ENQUANTO ele escreve,
    // em vez de ele esperar a geração para descobrir.
    if (ign.length) html += '<span class="alerta">Não entendi: ' + esc(ign.join(', ')) + ' — troque por algo concreto.</span>';
    alvo.innerHTML = html;
  }

  async function criarVoz() {
    const desc = $('#vozDesc').value.trim();
    if (!desc) { avisar('Descreva a voz primeiro.', 'aviso'); return; }
    const bt = $('#vozCriar'), st = $('#vozCriarStatus');
    bt.disabled = true;
    st.className = 'nota'; st.style.cssText = '';
    st.textContent = '⏳ Processando: criando a voz… a primeira vez é a mais demorada.';
    try {
      const r = await pedir('/api/voz/desenhar', {
        descricao: E.estilo ? desc + ', entrega de ' + E.estilo : desc,
        nome: $('#vozDescNome').value.trim() || null,
        entrega: instrucao() || null,
      });
      E.vozes = r.vozes || E.vozes;
      encherVozes();
      $('#vozVoz').value = r.id;
      marcarVoz(r.id);
      // 28/12/2026: o aviso FICA aqui (antes a tela pulava e o "Pronto" ninguem via)
      st.className = 'nota laudo-ok';
      st.style.cssText = 'margin-top:14px;padding:12px 14px;border-radius:10px;font-weight:600;'
        + 'background:rgba(52,211,153,.12);border:1px solid rgba(52,211,153,.45);color:var(--ok,#34d399)';
      st.textContent = '✅ Voz criada com sucesso! Ela já está escolhida em "Texto para fala".';
      avisar('Voz criada com sucesso!', 'ok');
    } catch (e) {
      st.className = 'nota laudo-ruim'; st.style.cssText = 'margin-top:14px;color:var(--erro,#f87171);font-weight:600';
      st.textContent = '❌ Não deu para criar: ' + String(e.message || e).slice(0, 300);
    } finally {
      bt.disabled = false;
    }
  }

  // ------------------------------------------------------------------ clonar
  function pegarArquivo(f) {
    if (!f) return;
    E.arquivoRef = f;
    E.laudoRef = null;
    $('.up-txt', $('#vozUp')).textContent = f.name + ' · ' + Math.round(f.size / 1024) + ' KB';
    conferirRef(f);
  }

  // 07/11/2026: a conferência acontece ao ESCOLHER o arquivo, não ao clicar em Clonar. O clone
  // leva minutos; dizer "esse áudio tem música tocando o tempo todo" depois disso não serve de
  // nada. Foi o que aconteceu com a referência da YAMI em 06/11.
  async function conferirRef(f) {
    const st = $('#vozRefLaudo');
    if (!st) return;
    st.className = 'nota';
    st.textContent = 'Conferindo o áudio…';
    const fd = new FormData();
    fd.append('arquivo', f);
    try {
      const r = await pedir('/api/voz/conferir-ref', fd, true);
      E.laudoRef = r;
      const selo = { ok: '✅', alerta: '⚠️', ruim: '⛔' }[r.veredito] || '';
      st.className = 'nota laudo-' + (r.veredito || 'ok');
      st.textContent = selo + ' ' + (r.motivos || []).join(' ');
      // O botao NUNCA e desligado pelo laudo (07/11/2026). Ele avisa; quem decide e quem
      // esta com o audio. "Nem todo mundo vai saber disso" - e quem nao sabe nao pode ficar
      // preso numa tela que diz nao sem explicar como sair.
      $('#vozClonar').disabled = false;
    } catch (e) {
      // Falhar a conferência NÃO trava o clone: sem ffmpeg não há medida, e tentar é melhor
      // do que impedir. Só avisa que não deu para olhar.
      E.laudoRef = null;
      st.className = 'nota';
      st.textContent = 'Não deu para conferir o áudio (' + String(e.message || e).slice(0, 120) +
        '). Pode clonar, mas se sair embaralhado o problema está na referência.';
      $('#vozClonar').disabled = false;
    }
  }

  // ------------------------------------------------- 28/12/2026: voz LOCAL x ElevenLabs
  // Pedido do dono: "na hora que a gente for gerar o texto com voz, a opção que seja voz do
  // Eleven Labs e voz local. A local não gasta crédito; a do Eleven Labs gasta. E mostrar o
  // saldo." A chave é de QUEM USA (Vozes na nuvem); sem chave a opção avisa e abre a caixa.
  E.motorVoz = (function () { try { return localStorage.getItem('forja.voz.motor') === 'nuvem' ? 'nuvem' : 'local'; } catch (e) { return 'local'; } })();
  E.vozes11 = null;
  E.cred11 = null;
  function txtSaldo11() {
    const c = E.cred11;
    if (c && c.limite) {
      const resta = Math.max(0, c.limite - c.usados);
      return '☁ Saldo do ElevenLabs: ' + resta.toLocaleString('pt-BR') + ' créditos de '
        + c.limite.toLocaleString('pt-BR') + ' (1 crédito por letra)';
    }
    if (E.vozes11 && !E.vozes11.length) return '☁ ElevenLabs: sem chave. Para usar, cole a sua em "Vozes na nuvem" (opcional).';
    return '';
  }
  function mostrarSaldo11() {
    document.querySelectorAll('.voz-saldo11').forEach((el) => { el.textContent = txtSaldo11(); el.hidden = !el.textContent; });
  }
  async function carregar11(forcar) {
    try {
      const r = await pedir('/api/vozes11' + (forcar ? '?atualizar=1' : ''));
      E.vozes11 = r.vozes || [];
      E.cred11 = r.creditos || null;
    } catch (e) { E.vozes11 = []; E.cred11 = null; }
    mostrarSaldo11();
  }
  function chip11() {
    const sel = $('#vozVoz');
    const v = (E.vozes11 || []).find((x) => x.id === sel.value);
    $('#vozChipVoz').textContent = v ? '☁ ' + v.nome : 'Nenhuma voz do ElevenLabs';
    const selo = $('#vozChipLic');
    selo.hidden = false;
    selo.className = 'voz-selo';
    selo.textContent = 'gasta crédito';
    const lic = $('#vozLicenca');
    lic.className = 'voz-licenca';
    lic.textContent = 'ElevenLabs (nuvem): gasta crédito da sua conta, 1 por letra. Uso comercial conforme o seu plano de lá.';
  }
  function encher11() {
    const sel = $('#vozVoz'), antes = sel.value, l = E.vozes11 || [];
    sel.innerHTML = l.length
      ? l.map((v) => `<option value="${esc(v.id)}">☁ ${esc(v.nome)}${v.clonada ? ' · sua' : ''}</option>`).join('')
      : '<option value="">Sem vozes do ElevenLabs (falta a chave)</option>';
    if (l.some((v) => v.id === antes)) sel.value = antes;
    chip11();
  }
  async function escolherMotor(m, inicio) {
    E.motorVoz = m === 'nuvem' ? 'nuvem' : 'local';
    try { localStorage.setItem('forja.voz.motor', E.motorVoz); } catch (e) { /* sem localStorage */ }
    document.querySelectorAll('#vozMotorEscolha [data-motor]').forEach((b) => {
      const on = b.dataset.motor === E.motorVoz;
      b.setAttribute('aria-pressed', String(on));
      b.style.outline = on ? '2px solid var(--acento, #40cee8)' : '';
      b.style.fontWeight = on ? '700' : '';
    });
    if (E.motorVoz === 'nuvem' && E.vozes11 === null) await carregar11(false);
    encherVozes();
    const ap = $('#vozApagar');
    if (ap) ap.hidden = E.motorVoz === 'nuvem';
    const jt = $('#vozJeito');
    if (jt) jt.hidden = E.motorVoz === 'nuvem';
    if (E.motorVoz === 'nuvem' && !(E.vozes11 || []).length && !inicio) {
      avisar('Sem chave do ElevenLabs. Cole a sua em "Vozes na nuvem".', 'aviso');
      const nb = $('#nuvemBloco');
      if (nb) { nb.open = true; nb.scrollIntoView({ block: 'center' }); }
    }
  }
  function montarMotorVoz() {
    const sel = $('#vozVoz');
    if (!sel || $('#vozMotorEscolha')) return;
    const box = document.createElement('div');
    box.id = 'vozMotorEscolha';
    box.style.cssText = 'display:flex;flex-wrap:wrap;gap:8px;margin:2px 0 10px';
    box.innerHTML = '<button type="button" class="bt-sec" data-motor="local">🖥️ Voz local · grátis</button>'
      + '<button type="button" class="bt-sec" data-motor="nuvem">☁ ElevenLabs · gasta crédito</button>';
    sel.before(box);
    box.addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-motor]');
      if (b) escolherMotor(b.dataset.motor);
    });
    const s1 = document.createElement('p');
    s1.className = 'nota voz-saldo11';
    s1.hidden = true;
    sel.after(s1);
    const cl = $('#vozClonarStatus');   // o saldo também na página de clonar
    if (cl) {
      const s2 = document.createElement('p');
      s2.className = 'nota voz-saldo11';
      s2.hidden = true;
      s2.style.marginTop = '10px';
      cl.after(s2);
    }
    escolherMotor(E.motorVoz, true);
    carregar11(false).then(() => { if (E.motorVoz === 'nuvem') encherVozes(); });
  }

  // ------------------------------------------------- 28/12/2026: criar voz LOCAL por botões
  // "Quero criar uma voz sem referência nenhuma: só dizer se é sério, jovem, velho, homem,
  // mulher." Já existia a caixa de descrição (VoxCPM2 desenha a voz, local e de graça); os
  // botões só escrevem a descrição. Um por grupo; clicar de novo desmarca.
  const DESENHO = [
    ['Quem', ['homem', 'mulher', 'menino', 'menina']],
    ['Idade', ['jovem', 'adulto', 'idoso']],
    ['Tom', ['sério', 'alegre', 'calmo', 'animado', 'misterioso', 'acolhedor']],
    ['Timbre', ['grave', 'média', 'aguda']],
    ['Ritmo', ['fala devagar', 'ritmo normal', 'fala rápido']],
  ];
  E.desenho = {};
  E.descAuto = '';
  function textoDesenho() {
    const d = E.desenho, partes = [];
    if (d.Quem || d.Idade) partes.push([d.Quem || 'pessoa', d.Idade].filter(Boolean).join(' '));
    if (d.Timbre) partes.push('voz ' + d.Timbre);
    if (d.Tom) partes.push('tom ' + d.Tom);
    if (d.Ritmo) partes.push(d.Ritmo);
    if (partes.length) partes.push('sotaque brasileiro');
    return partes.join(', ');
  }
  function montarDesenho() {
    const ta = $('#vozDesc');
    if (!ta || $('#vozDesenhoBts')) return;
    const box = document.createElement('div');
    box.id = 'vozDesenhoBts';
    box.style.cssText = 'display:grid;gap:6px;margin:0 0 10px';
    box.innerHTML = '<p class="nota" style="margin:0">Monte com os botões (ou escreva do seu jeito na caixa):</p>'
      + DESENHO.map(([g, ops]) => '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">'
        + '<small style="min-width:54px;opacity:.75">' + esc(g) + '</small>'
        + ops.map((o) => `<button type="button" class="bt-sec" style="padding:4px 10px;font-size:13px" data-grupo="${esc(g)}" data-op="${esc(o)}" aria-pressed="false">${esc(o)}</button>`).join('')
        + '</div>').join('');
    ta.before(box);
    box.addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-op]');
      if (!b) return;
      const g = b.dataset.grupo;
      E.desenho[g] = E.desenho[g] === b.dataset.op ? '' : b.dataset.op;
      document.querySelectorAll('#vozDesenhoBts [data-grupo="' + g + '"]').forEach((x) => {
        const on = x.dataset.op === E.desenho[g];
        x.setAttribute('aria-pressed', String(on));
        x.style.outline = on ? '2px solid var(--acento, #40cee8)' : '';
        x.style.fontWeight = on ? '700' : '';
      });
      const novo = textoDesenho();
      const resto = ta.value.startsWith(E.descAuto) ? ta.value.slice(E.descAuto.length) : (ta.value ? ' ' + ta.value : '');
      ta.value = (novo + resto).trim();
      E.descAuto = novo;
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }

  // ------------------------------------------------- 28/12/2026: JEITO DE FALAR (voz local)
  // Pedido do dono: "que a IA local fale igual o v4 do ElevenLabs, com ênfase, pausado, mais
  // humano". O VoxCPM2 aceita uma instrução de estilo entre parênteses no COMEÇO do texto
  // ("(calmo, com pausas)Texto"), mesmo com voz clonada — está na documentação
  // do modelo. TESTADO em 28/12, 5 jeitos: nenhum leu a
  // instrução em voz alta; a instrução em INGLÊS deu mais pausa e mais entonação que em
  // português (17,4 s e 2,96 semitons contra 14,4 s e 2,35); reticências no começo fizeram a
  // voz engolir as primeiras palavras — por isso a auto-formatação nunca usa reticências.
  // 28/12/2026: o DONO OUVIU os 5 testes e escolheu o 2 (instrução em PORTUGUÊS), contra a
  // medida que apontava o inglês. O ouvido dele manda: todos os jeitos são escritos em
  // português, no molde do teste 2.
  const JEITOS = [
    ['natural', 'fala natural de conversa, calorosa e expressiva, ritmo calmo com pausas naturais, dá ênfase nas palavras importantes, como um amigo contando uma história'],
    ['animado', 'fala animada e empolgada, voz sorridente e cheia de energia, entonação viva, dá ênfase nas palavras importantes, com pausas naturais'],
    ['sério', 'fala séria e confiante, ritmo firme e pausado, voz clara, dá ênfase forte nas palavras importantes, com pausas naturais'],
    ['triste', 'fala triste e delicada, ritmo lento, voz suave e emocionada, pausas mais longas entre as frases'],
    ['suave', 'fala suave e tranquila, voz calma e acolhedora, ritmo lento e relaxado, com pausas naturais'],
    ['filme', 'narrador de trailer de cinema, voz grave e dramática, fala lenta e marcante, pausas dramáticas, entonação épica'],
    ['narração', 'narrador de documentário, fala clara e envolvente, ritmo medido, pausas naturais, dá ênfase nas palavras importantes'],
    ['apresentação', 'apresentador simpático falando para a câmera, fala clara, confiante e envolvente, ritmo natural, dá ênfase nas palavras importantes'],
    ['apresentação pausada', 'apresentador simpático falando devagar para a câmera, fala clara e calorosa, ritmo calmo, pausas bem marcadas entre as frases, dá ênfase nas palavras importantes'],
  ];
  E.jeito = (function () { try { return localStorage.getItem('forja.voz.jeito') || 'natural'; } catch (e) { return 'natural'; } })();
  function controleDoJeito() {
    const j = JEITOS.find((x) => x[0] === E.jeito);
    return j ? j[1] : '';
  }
  // O texto que vai para o motor: o jeito escolhido entra na frente, se a pessoa já não pôs um.
  function comJeito(texto) {
    const t = String(texto || '').trim();
    if (!t || /^\s*\(/.test(t) || !controleDoJeito()) return t;
    return '(' + controleDoJeito() + ')' + t;
  }
  // Arruma a pontuação de quem fala, sem trocar nenhuma palavra.
  function autoFormatar(txt) {
    let t = String(txt || '').replace(/\r/g, '');
    t = t.replace(/\.{2,}|…/g, ',');                 // reticências viram vírgula (medido: engolem palavra)
    t = t.replace(/[ \t]+/g, ' ').replace(/ *\n */g, '\n').replace(/\n{3,}/g, '\n\n');
    t = t.replace(/ +([,.!?;:])/g, '$1').replace(/([,.!?;:])(?=[^\s\d,.!?;:)\n])/g, '$1 ');
    t = t.replace(/,\s*,+/g, ',');
    // vírgula antes de "mas", "porém", "então", "só que" quando faltar (é onde a gente respira)
    t = t.replace(/([^\s,.!?;:\n])\s+(mas|porém|então|só que|ou seja|por isso)\s/gi, '$1, $2 ');
    // letra maiúscula depois de ponto
    t = t.replace(/([.!?]\s+)([a-záéíóúâêôãõç])/g, (m, a, b) => a + b.toUpperCase());
    t = t.replace(/(^|\n)\s*([a-záéíóúâêôãõç])/g, (m, a, b) => a + b.toUpperCase());
    // cada parágrafo termina com pontuação
    t = t.split('\n').map((l) => (l.trim() && !/[.!?:;,)]$/.test(l.trim()) ? l.trim() + '.' : l.trim())).join('\n');
    return t.trim();
  }
  function montarJeito() {
    const ta = $('#vozTexto');
    if (!ta || $('#vozJeito')) return;
    const box = document.createElement('div');
    box.id = 'vozJeito';
    box.style.cssText = 'display:grid;gap:6px;margin:10px 0 4px';
    box.innerHTML = '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">'
      + '<small style="opacity:.8;margin-right:4px">Jeito de falar:</small>'
      + JEITOS.map(([n]) => `<button type="button" class="bt-sec" style="padding:4px 10px;font-size:13px" data-jeito="${esc(n)}">${esc(n)}</button>`).join('')
      + '<button type="button" class="bt-sec" style="padding:4px 10px;font-size:13px" data-jeito="">sem estilo</button>'
      + '<button type="button" class="bt-sec" id="vozAutoFormatar" style="padding:4px 12px;font-size:13px;font-weight:700">✨ Auto-formatar</button>'
      + '</div><p class="nota" id="vozJeitoNota" style="margin:0"></p>';
    ta.after(box);
    const marcar = () => {
      box.querySelectorAll('[data-jeito]').forEach((x) => {
        const on = x.dataset.jeito === E.jeito;
        x.setAttribute('aria-pressed', String(on));
        x.style.outline = on ? '2px solid var(--acento, #40cee8)' : '';
        x.style.fontWeight = on ? '700' : '';
      });
      $('#vozJeitoNota').textContent = E.jeito
        ? 'A voz local vai falar no jeito "' + E.jeito + '" (com pausas e ênfase). Vale para cada fala, sem mudar a voz.'
        : 'Sem estilo: a voz fala do jeito dela.';
    };
    box.addEventListener('click', (ev) => {
      if (ev.target.closest('#vozAutoFormatar')) {
        const limpo = autoFormatar(ta.value.replace(/^\s*\([^()]*\)\s*/, ''));
        ta.value = limpo;
        ta.dispatchEvent(new Event('input', { bubbles: true }));
        avisar('Texto arrumado' + (E.jeito ? ' para o jeito "' + E.jeito + '"' : '') + '. Confira e clique em Gerar narração.', 'ok');
        return;
      }
      const b = ev.target.closest('[data-jeito]');
      if (!b) return;
      E.jeito = b.dataset.jeito;
      try { localStorage.setItem('forja.voz.jeito', E.jeito); } catch (e) { /* sem localStorage */ }
      marcar();
    });
    marcar();
    box.hidden = E.motorVoz === 'nuvem';
  }

  // 28/12/2026: ele clonou uma voz e nao viu nada: a tela pulava na hora para "Texto para
  // fala" e o "Pronto" ficava escrito na pagina que ele ja nao via. Pedido: "tenha la processando,
  // depois mostre voz clonada com sucesso" (gratis e paga). O motor de voz NAO manda progresso:
  // a barra e o tempo CORRIDO (fato) + uma estimativa pelas ultimas clonagens desta maquina,
  // guardadas no navegador. Na 1a vez nao ha estimativa: so o cronometro e a etapa.
  const CLONE_TEMPOS = 'forja.voz.clone.tempos';
  function tempoMedioClone() {
    try {
      const l = JSON.parse(localStorage.getItem(CLONE_TEMPOS) || '[]').filter((n) => n > 0);
      return l.length ? l.reduce((a, b) => a + b, 0) / l.length : 0;
    } catch (e) { return 0; }
  }
  function guardarTempoClone(s) {
    try {
      const l = JSON.parse(localStorage.getItem(CLONE_TEMPOS) || '[]');
      l.push(Math.round(s)); localStorage.setItem(CLONE_TEMPOS, JSON.stringify(l.slice(-5)));
    } catch (e) { /* sem localStorage: fica so o cronometro */ }
  }
  function caixaClone() {
    let c = $('#vozClonProgresso');
    if (c) return c;
    c = document.createElement('div');
    c.id = 'vozClonProgresso';
    c.className = 'voz-progresso';
    c.hidden = true;
    c.innerHTML = '<div class="voz-progresso-trilho"><div class="voz-progresso-barra" id="vozClonBarra"></div></div>'
      + '<p class="nota" id="vozClonTxt" aria-live="polite"></p>';
    $('#vozClonarStatus').before(c);
    return c;
  }
  function comecarBarraClone() {
    const caixa = caixaClone(), barra = $('#vozClonBarra'), txt = $('#vozClonTxt');
    const prev = tempoMedioClone(), t0 = Date.now();
    caixa.hidden = false;
    barra.style.width = '0%';
    barra.classList.remove('passou');
    const tic = setInterval(() => {
      const passou = (Date.now() - t0) / 1000;
      const fase = passou < 3 ? 'Enviando o áudio…'
        : (prev ? passou < prev * 0.45 : passou < 15) ? 'Ouvindo o áudio e escolhendo os melhores 25 s…'
        : 'Criando a voz…';
      if (prev) {
        const pct = Math.min(95, Math.round((passou / prev) * 100));
        barra.style.width = pct + '%';
        txt.textContent = passou < prev
          ? '⏳ Processando: ' + fase + ' ' + pct + '% · ' + seg(passou) + ' (estimativa: ~' + seg(prev) + ')'
          : '⏳ Processando: ' + fase + ' já são ' + seg(passou) + ', um pouco mais que das outras vezes.';
        if (passou >= prev) barra.classList.add('passou');
      } else {
        barra.style.width = Math.min(90, Math.round(passou * 3)) + '%';
        txt.textContent = '⏳ Processando: ' + fase + ' ' + seg(passou);
      }
    }, 250);
    return (ok) => {
      clearInterval(tic);
      const s = (Date.now() - t0) / 1000;
      if (ok) { guardarTempoClone(s); barra.style.width = '100%'; }
      setTimeout(() => { caixa.hidden = true; barra.style.width = '0%'; }, ok ? 600 : 0);
      return s;
    };
  }

  async function clonar() {
    if (!E.arquivoRef) { avisar('Envie o áudio de referência.', 'aviso'); return; }
    // 07/11/2026: AQUI havia "Escreva o que esta falado no audio - sem isso a voz sai
    // embaralhada", e o botao nao seguia. Contradizia o proprio rotulo do campo ("pode
    // deixar em branco") E o que foi medido em 31/10: com transcricao ERRADA a frase saiu
    // cortada em 2,6 s; SEM transcricao nenhuma saiu inteira em 6,2 s. Em branco o motor se
    // vira sozinho. Exigir o campo so empurrava a pessoa a inventar - que e o caso ruim.
    const tr = $('#vozTransc').value.trim();
    const nome = $('#vozClonNome').value.trim();
    const bt = $('#vozClonar'), st = $('#vozClonarStatus');
    const fd = new FormData();
    fd.append('arquivo', E.arquivoRef);
    fd.append('transcricao', tr);
    fd.append('nome', nome);
    fd.append('idioma', $('#vozIdioma').value || 'pt');
    if (instrucao()) fd.append('entrega', instrucao());
    bt.disabled = true;
    $('span:last-child', bt).textContent = 'Clonando…';
    st.className = 'nota';
    st.textContent = '';
    const parar = comecarBarraClone();
    try {
      const r = await pedir('/api/voz/clonar', fd, true);
      const s = parar(true);
      E.vozes = r.vozes || E.vozes;
      encherVozes();
      $('#vozVoz').value = r.id;
      marcarVoz(r.id);
      const v = (E.vozes || []).find((x) => String(x.id) === String(r.id));
      const nomeFeito = (v && v.nome) || nome || 'nova';
      // o aviso FICA nesta pagina (antes a tela pulava e ninguem via o "Pronto")
      st.className = 'nota laudo-ok';
      st.style.cssText = 'margin-top:14px;padding:12px 14px;border-radius:10px;font-weight:600;'
        + 'background:rgba(52,211,153,.12);border:1px solid rgba(52,211,153,.45);color:var(--ok,#34d399)';
      st.textContent = '';
      const linha = document.createElement('div');
      linha.textContent = '✅ Voz "' + nomeFeito + '" clonada com sucesso! (em ' + seg(s) + ')';
      const sub = document.createElement('div');
      sub.style.cssText = 'font-weight:400;margin-top:4px;color:var(--texto-2,inherit)';
      sub.textContent = 'Ela já está escolhida. Ouça um trecho curto antes de gerar a narração inteira.';
      const usar = document.createElement('button');
      usar.type = 'button';
      usar.className = 'bt-sec';
      usar.style.marginTop = '10px';
      usar.textContent = 'Usar esta voz agora';
      usar.addEventListener('click', () => { st.style.cssText = ''; st.textContent = ''; trocarPagina('falar'); });
      st.append(linha, sub, usar);
      avisar('Voz "' + nomeFeito + '" clonada com sucesso!', 'ok');
    } catch (e) {
      parar(false);
      st.className = 'nota laudo-ruim';
      st.style.cssText = 'margin-top:14px;color:var(--erro,#f87171);font-weight:600';
      st.textContent = '❌ Não deu para clonar: ' + String(e.message || e).slice(0, 300);
      avisar('A clonagem falhou. O motivo está embaixo do botão.', 'erro');
    } finally {
      bt.disabled = false;
      $('span:last-child', bt).textContent = 'Clonar a voz';
    }
  }

  // ------------------------------------------------------------------ apagar voz
  // 07/11/2026. Ele pediu: "poder gerenciar as vozes criadas, poder apagar". A confirmacao
  // MOSTRA O NOME em vez de perguntar "tem certeza?": o que protege e ver o que vai sumir,
  // nao clicar duas vezes. E o pedido leva o nome junto, para o servidor recusar se a lista
  // tiver mudado entre o clique e o envio.
  function vozEscolhida() {
    const id = $('#vozVoz').value;
    return (E.vozes || []).find((v) => String(v.id) === String(id)) || null;
  }

  function pedirApagar() {
    const v = vozEscolhida();
    const st = $('#vozApagarStatus');
    st.className = 'nota';
    if (!v) { st.textContent = 'Escolha uma voz primeiro.'; return; }
    $('#vozApagarNome').textContent = v.nome;
    $('#vozApagarConfirma').hidden = false;
    st.textContent = '';
  }

  async function apagarMesmo() {
    const v = vozEscolhida();
    if (!v) return;
    const st = $('#vozApagarStatus'), bt = $('#vozApagarSim');
    bt.disabled = true;
    st.className = 'nota';
    st.textContent = 'Apagando…';
    try {
      const r = await pedir('/api/voz/apagar', { id: v.id, nome: v.nome });
      E.vozes = r.vozes || [];
      encherVozes();
      $('#vozApagarConfirma').hidden = true;
      st.className = 'nota laudo-ok';
      st.textContent = '✅ "' + r.nome + '" foi apagada.';
    } catch (e) {
      st.className = 'nota laudo-ruim';
      st.textContent = String(e.message || e).slice(0, 300);
    } finally {
      bt.disabled = false;
    }
  }

  // ------------------------------------------------------- narracoes salvas (07/11/2026)
  // Ele pediu: "as narracoes ficar salvas nas narracoes mesmo". Elas SEMPRE foram gravadas
  // no disco - o que faltava era a tela mostrar. Le a pasta a cada vez que a aba abre e
  // depois de cada narracao nova; nao guarda estado proprio, para nunca mostrar uma lista
  // que nao existe mais no disco.
  function quando(seg) {
    const d = new Date(seg * 1000), hoje = new Date();
    const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    const mesmoDia = d.toDateString() === hoje.toDateString();
    if (mesmoDia) return 'hoje ' + hm;
    return String(d.getDate()).padStart(2, '0') + '/' +
           String(d.getMonth() + 1).padStart(2, '0') + ' ' + hm;
  }

  async function carregarGuardadas() {
    const caixa = $('#vozGuardadas'), lista = $('#vozGuardadasLista');
    if (!caixa) return;
    let r;
    try {
      r = await pedir('/api/voz/gravadas');
    } catch (e) {
      caixa.hidden = true;
      return;
    }
    const itens = r.narracoes || [];
    caixa.hidden = itens.length === 0;
    $('#vozGuardadasN').textContent = itens.length ? '(' + itens.length + ')' : '';
    lista.innerHTML = '';
    itens.forEach((n) => {
      const li = document.createElement('div');
      li.className = 'voz-guardada';
      const txt = n.texto ? n.texto : '(gerada antes desta lista existir)';
      li.innerHTML =
        '<div class="voz-guardada-cab">' +
          '<span class="voz-guardada-quando">' + quando(n.quando) + '</span>' +
          '<span class="voz-guardada-kb">' + n.kb + ' KB' +
            (n.segundos ? ' · ' + n.segundos + ' s' : '') + '</span>' +
        '</div>' +
        '<p class="voz-guardada-txt' + (n.texto ? '' : ' vazio') + '"></p>' +
        '<audio controls preload="none" src="' + n.url + '"></audio>' +
        '<div class="voz-guardada-bts">' +
          '<a class="voz-gerir-bt" download href="' + n.url + '">' +
            '<span data-ic="baixar"></span>Baixar</a>' +
          '<button type="button" class="voz-gerir-bt perigo" data-apagar="' + n.arquivo + '">Apagar</button>' +
        '</div>';
      // o texto entra por textContent, nunca por innerHTML: ele veio do que a pessoa digitou
      li.querySelector('.voz-guardada-txt').textContent = txt;
      li.querySelector('[data-apagar]').addEventListener('click', (ev) =>
        apagarGuardada(ev.currentTarget));
      lista.append(li);
    });
    if (window.ICONES && window.ICONES.pintar) window.ICONES.pintar(lista);
  }

  async function apagarGuardada(bt) {
    // Duas etapas no proprio botao: o primeiro clique vira "Apagar mesmo?" e volta sozinho
    // em 4 s. Narracao se refaz em segundos, entao nao merece a janela de confirmar - mas
    // merece nao sumir com um clique torto.
    if (bt.dataset.certeza !== '1') {
      bt.dataset.certeza = '1';
      bt.textContent = 'Apagar mesmo?';
      setTimeout(() => {
        if (bt.isConnected && bt.dataset.certeza === '1') {
          bt.dataset.certeza = '0';
          bt.textContent = 'Apagar';
        }
      }, 4000);
      return;
    }
    const st = $('#vozGuardadasStatus');
    bt.disabled = true;
    try {
      await pedir('/api/voz/gravadas/apagar', { arquivo: bt.dataset.apagar });
      st.className = 'nota';
      st.textContent = '';
      await carregarGuardadas();
    } catch (e) {
      bt.disabled = false;
      st.className = 'nota laudo-ruim';
      st.textContent = String(e.message || e).slice(0, 200);
    }
  }

  // --------------------------------------------------- descobrir o texto (07/11/2026)
  // "E quando eu nao sei?" - nao precisa saber. O motor transcreve, e transcreve o MESMO
  // trecho que vai ser clonado. O texto cai no campo para ele CONFERIR antes de clonar:
  // transcricao automatica tambem erra, e texto errado e pior que campo vazio.
  async function descobrirTexto() {
    if (!E.arquivoRef) {
      const st0 = $('#vozDescobrirStatus');
      st0.className = 'nota laudo-ruim';
      st0.textContent = 'Envie o áudio primeiro.';
      return;
    }
    const bt = $('#vozDescobrir'), st = $('#vozDescobrirStatus');
    bt.disabled = true;
    st.className = 'nota';
    st.textContent = 'Ouvindo o áudio…';
    const fd = new FormData();
    fd.append('arquivo', E.arquivoRef);
    fd.append('idioma', $('#vozIdioma').value || 'pt');
    try {
      const r = await pedir('/api/voz/transcrever-ref', fd, true);
      $('#vozTransc').value = r.texto || '';
      st.className = 'nota laudo-alerta';
      st.textContent = '⚠️ Isto foi o que ele ouviu nos ' + (r.segundos || 25) + ' s que vão ' +
        'ser clonados' + (r.trecho ? ' (a partir de ' + Math.round(r.trecho) + ' s)' : '') +
        '. LEIA e corrija o que estiver errado — ou apague tudo, que em branco também funciona.';
    } catch (e) {
      st.className = 'nota laudo-ruim';
      st.textContent = 'Não consegui transcrever (' + String(e.message || e).slice(0, 140) +
        '). Deixe o campo em branco: o motor se vira.';
    } finally {
      bt.disabled = false;
    }
  }

  window.VOZ = { abrir, checar };
})();

/* ---------------------------------------- vozes na nuvem: a chave de QUEM USA (03/11/2026)
   O pacote do GitHub nao leva chave nenhuma. Quem tiver conta no ElevenLabs poe a propria
   aqui; quem nao tiver nem precisa abrir isto, porque a voz local e de graca e e o padrao.
   A tela nunca MOSTRA a chave de volta - so diz se existe uma guardada. */
(function () {
  'use strict';
  const $ = (s) => document.querySelector(s);

  async function falar(caminho, corpo) {
    const r = await fetch(caminho, corpo === undefined ? undefined : {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(corpo),
    });
    let d = null;
    try { d = await r.json(); } catch (_) { /* sem JSON */ }
    if (!r.ok) throw new Error((d && (d.erro || d.mensagem)) || `O estúdio respondeu ${r.status}.`);
    return d;
  }

  function recado(texto, tipo) {
    const m = $('#nuvemMsg');
    if (!m) return;
    m.textContent = texto || '';
    m.className = 'nuvem-msg' + (tipo ? ' ' + tipo : '');
  }

  // 09/11/2026: o ponto verde acendia so por existir arquivo de chave, mesmo quando o
  // ElevenLabs nao devolvia voz nenhuma. Agora "serve" manda: luz verde = funciona.
  function selo(tem, serve) {
    const bom = serve === undefined ? !!tem : !!serve;
    const s = $('#nuvemSelo');
    if (s) {
      s.classList.toggle('on', bom);
      s.title = bom ? 'Uma chave está guardada e funcionando.'
        : tem ? 'Chave guardada, mas o ElevenLabs não devolveu nenhuma voz.'
              : 'Sem chave: só voz local.';
    }
    const i = $('#nuvemChave');
    if (i) i.placeholder = tem ? 'uma chave já está guardada — cole outra para trocar'
                               : 'cole a chave aqui';
  }

  async function olhar() {
    // O GET diz se EXISTE chave, nunca se ela funciona. Quem responde isso e a lista de
    // vozes: chave guardada + lista vazia = chave que nao serve.
    try {
      const d = await falar('/api/chave-nuvem');
      const tem = !!(d && d.tem);
      let serve = false;
      if (tem) {
        try {
          const v = await falar('/api/vozes11');
          serve = Array.isArray(v && v.vozes) && v.vozes.length > 0;
        } catch (_) { serve = false; }
      }
      selo(tem, serve);
    } catch (_) { /* estudio velho: o bloco so fica quieto */ }
  }

  function ligar() {
    const bloco = $('#nuvemBloco');
    if (!bloco) return;
    olhar();
    $('#nuvemSalvar').addEventListener('click', async () => {
      const campo = $('#nuvemChave');
      const chave = (campo.value || '').trim();
      if (!chave) { recado('Cole a chave antes de salvar.', 'ruim'); return; }
      recado('Conferindo a chave com o ElevenLabs…');
      try {
        const d = await falar('/api/chave-nuvem', { chave });
        campo.value = '';
        selo(d.tem, d.ok);
        recado(d.mensagem, d.ok ? 'bom' : 'ruim');
        if (d.ok && window.VOZ && window.VOZ.recarregarVozes) window.VOZ.recarregarVozes();
      } catch (e) {
        recado(String(e.message || e), 'ruim');
      }
    });
    $('#nuvemTirar').addEventListener('click', async () => {
      if (!confirm('Remover a chave do ElevenLabs desta máquina?\n\n'
                   + 'A narração continua funcionando com a voz local, de graça.')) return;
      try {
        const d = await falar('/api/chave-nuvem', { chave: '' });
        $('#nuvemChave').value = '';
        selo(false);
        recado(d.mensagem, 'bom');
        if (window.VOZ && window.VOZ.recarregarVozes) window.VOZ.recarregarVozes();
      } catch (e) {
        recado(String(e.message || e), 'ruim');
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', ligar);
  } else {
    ligar();
  }
})();
