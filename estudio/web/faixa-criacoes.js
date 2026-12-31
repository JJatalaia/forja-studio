/* Forja Studio - faixa "Minhas criacoes" no rodape das telas de gerar (11/12/2026).

   Nas telas Imagem, Video e Pessoa falando a galeria ao lado so mostra o tipo daquela tela.
   Esta faixa fica presa embaixo e mostra as ultimas criacoes de TODOS os tipos, com abas
   por tipo; um clique abre o visor grande que o painel ja tem (abrirLupa, do app.js).

   Arquivo a parte de proposito: so le /api/trabalhos e so chama abrirLupa. Se este arquivo
   faltar ou der erro, o painel continua igual ao que era. */
(function () {
  'use strict';
  const $ = (s, r) => (r || document).querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ehVid = (n) => /\.(mp4|webm|mov|mkv)$/i.test(String(n || ''));
  const ehSom = (n) => /\.(mp3|wav|flac|ogg|m4a)$/i.test(String(n || ''));

  const MAXIMO = 60;            // miniaturas na faixa; o resto esta em "Ver todas"
  const CHAVE = 'forja.faixaCriacoes.fechada';
  const E = { jobs: [], tipo: '', lista: [], sig: '', timer: null, carregando: false, olho: null };

  function tipoDe(j) {
    if (j.aba === 'imagem') return 'imagem';
    if (j.preset === 'apresentador') return 'apresentador';
    return 'video';
  }
  const ABAS = [['', 'Tudo'], ['imagem', 'Imagens'], ['video', 'Vídeos'], ['apresentador', 'Pessoa falando']];
  const CLASSE = { imagem: 't-imagem', video: 't-video', apresentador: 't-voz' };
  const vivo = (j) => j.estado === 'rodando' || j.estado === 'fila';
  const pronto = (j) => j.estado === 'concluido' && (j.saidas || []).length > 0;

  function fechada() { try { return localStorage.getItem(CHAVE) === '1'; } catch (e) { return false; } }
  function guardar(v) { try { localStorage.setItem(CHAVE, v ? '1' : '0'); } catch (e) { /* sem armazenamento: so nao lembra */ } }

  function montar() {
    if ($('#faixaCri')) return $('#faixaCri');
    const s = document.createElement('section');
    s.id = 'faixaCri';
    s.className = 'faixa-cri';
    s.hidden = true;
    s.setAttribute('aria-label', 'Minhas criações');
    s.innerHTML =
      '<div class="faixa-cab">' +
        '<button type="button" class="faixa-tit" id="faixaAbre" aria-expanded="true" title="Mostrar ou esconder a faixa">' +
          '<span class="faixa-seta" aria-hidden="true"></span><b>Minhas criações</b></button>' +
        '<div class="faixa-abas" id="faixaAbas" role="group" aria-label="Filtrar por tipo"></div>' +
        '<a class="faixa-todas" href="#/tudo">Ver todas</a>' +
      '</div>' +
      '<div class="faixa-trilho" id="faixaTrilho"></div>';
    document.body.appendChild(s);

    $('#faixaAbre', s).addEventListener('click', () => { guardar(!fechada()); aplicar(); });
    $('#faixaAbas', s).addEventListener('click', (ev) => {
      const b = ev.target.closest('button[data-v]');
      if (!b) return;
      E.tipo = b.dataset.v;
      E.sig = '';
      pintar();
      $('#faixaTrilho').scrollLeft = 0;
    });
    $('#faixaTrilho', s).addEventListener('click', (ev) => {
      const b = ev.target.closest('button[data-i]');
      if (!b) return;
      const i = +b.dataset.i;
      if (typeof abrirLupa === 'function') abrirLupa(E.lista, i);
      else window.open('/api/midia/' + encodeURIComponent(E.lista[i].id) + '/0', '_blank', 'noopener');
    });
    // a roda do mouse anda a faixa para os lados
    $('#faixaTrilho', s).addEventListener('wheel', (ev) => {
      if (Math.abs(ev.deltaY) <= Math.abs(ev.deltaX)) return;
      const t = ev.currentTarget;
      if (t.scrollWidth <= t.clientWidth) return;
      t.scrollLeft += ev.deltaY;
      ev.preventDefault();
    }, { passive: false });
    return s;
  }

  // so carrega a midia da miniatura quando ela entra na parte visivel da faixa
  function olhar(raiz) {
    if (E.olho) E.olho.disconnect();
    const alvos = raiz.querySelectorAll('[data-src]');
    if (!('IntersectionObserver' in window)) {
      alvos.forEach((el) => { el.src = el.dataset.src; el.removeAttribute('data-src'); });
      return;
    }
    E.olho = new IntersectionObserver((entradas) => {
      entradas.forEach((en) => {
        if (!en.isIntersecting) return;
        const el = en.target;
        el.src = el.dataset.src;
        el.removeAttribute('data-src');
        E.olho.unobserve(el);
      });
    }, { root: raiz, rootMargin: '0px 400px' });
    alvos.forEach((el) => E.olho.observe(el));
  }

  function pintar() {
    const s = $('#faixaCri');
    if (!s) return;
    const conta = { '': 0 };
    const uteis = E.jobs.filter((j) => pronto(j) || vivo(j));
    uteis.forEach((j) => { const t = tipoDe(j); conta[t] = (conta[t] || 0) + 1; conta['']++; });
    if (E.tipo && !conta[E.tipo]) E.tipo = '';
    $('#faixaAbas').innerHTML = ABAS.filter(([v]) => v === '' || conta[v]).map(([v, r]) =>
      '<button type="button" data-v="' + v + '" aria-pressed="' + (E.tipo === v) + '">' + esc(r) +
      ' <span>' + (conta[v] || 0) + '</span></button>').join('');

    E.lista = uteis.filter((j) => !E.tipo || tipoDe(j) === E.tipo).slice(0, MAXIMO);
    const sig = E.tipo + '|' + E.lista.map((j) => j.id + ':' + j.estado).join(',');
    if (sig === E.sig) return;
    E.sig = sig;

    const trilho = $('#faixaTrilho');
    if (!E.lista.length) {
      trilho.innerHTML = '<p class="faixa-vazia">Nada gerado ainda. O que você criar aparece aqui.</p>';
      return;
    }
    trilho.innerHTML = E.lista.map((j, i) => {
      const t = tipoDe(j);
      const rotulo = esc(String(j.prompt || '(sem prompt)').slice(0, 90));
      if (!pronto(j)) {
        return '<div class="faixa-item ' + CLASSE[t] + ' gerando" title="' + rotulo + '"><span class="faixa-gira"></span>' +
          '<small>' + (j.estado === 'fila' ? 'na fila' : 'gerando…') + '</small></div>';
      }
      const arq = j.saidas[0].arquivo;
      const url = '/api/midia/' + encodeURIComponent(j.id) + '/0';
      const midia = ehVid(arq)
        ? '<video data-src="' + url + '#t=0.1" preload="metadata" muted playsinline tabindex="-1"></video><span class="faixa-play" aria-hidden="true"></span>'
        : ehSom(arq) ? '<span class="faixa-som" aria-hidden="true"></span>'
          : '<img data-src="' + url + '" alt="" decoding="async">';
      return '<button type="button" class="faixa-item ' + CLASSE[t] + '" data-i="' + i + '" title="' + rotulo + '" aria-label="Ver: ' + rotulo + '">' +
        midia + '</button>';
    }).join('');
    olhar(trilho);
  }

  async function carregar() {
    if (E.carregando) return;
    E.carregando = true;
    try {
      const r = await fetch('/api/trabalhos?limite=400');
      if (r.ok) {
        const lista = await r.json();
        E.jobs = (Array.isArray(lista) ? lista : []).sort((a, b) => (b.criado || 0) - (a.criado || 0));
        pintar();
      }
    } catch (e) { /* servidor ocupado: tenta de novo na proxima volta */ }
    E.carregando = false;
  }

  function naTelaDeGerar() {
    const g = $('#vGerador');
    return !!g && !g.hidden && window.matchMedia('(min-width: 981px)').matches;
  }

  function aplicar() {
    const s = montar();
    const mostra = naTelaDeGerar();
    const fech = fechada();
    s.hidden = !mostra;
    s.classList.toggle('fechada', fech);
    $('#faixaAbre', s).setAttribute('aria-expanded', String(!fech));
    document.body.classList.toggle('com-faixa', mostra && !fech);
    document.body.classList.toggle('com-faixa-fechada', mostra && fech);
    clearInterval(E.timer);
    if (!mostra) return;
    carregar();
    // enquanto a faixa esta na tela: de 8 em 8 s se ha algo gerando, senao de 30 em 30 s
    E.timer = setInterval(() => {
      if (document.hidden || !naTelaDeGerar() || fechada()) return;
      E.volta = (E.volta || 0) + 1;
      if (E.jobs.some(vivo) || E.volta % 4 === 0) carregar();
    }, 8000);
  }

  function ligar() {
    const g = $('#vGerador');
    if (!g) return;
    new MutationObserver(aplicar).observe(g, { attributes: true, attributeFilter: ['hidden'] });
    window.addEventListener('resize', () => { clearTimeout(E.rz); E.rz = setTimeout(aplicar, 200); });
    aplicar();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ligar);
  else ligar();
})();
