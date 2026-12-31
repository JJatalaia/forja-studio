/* Forja Studio — o botão "Instalar a voz local" da aba Narração (30/12/2026).

   O botão pede ao nosso servidor (/api/voz/instalar) para baixar e montar a voz sozinho; aqui só
   se mostra o andamento. Arquivo à parte de propósito, e o mesmo na versão completa e na grátis. */
(() => {
  const $ = (s) => document.querySelector(s);
  let relogio = null, ultimo = {};

  const gb = (n) => ((n || 0) / 1073741824).toFixed(1).replace('.', ',');

  function pintar(d) {
    const cx = $('#vozInstalarCx'), bt = $('#vozInstalar'), parar = $('#vozInstalarParar'), est = $('#vozInstalarEstado');
    if (!cx || !bt || !est) return;
    ultimo = d;
    const a = d.andamento || {}, meu = a.id === 'voz', outro = a.id && !meu;
    cx.classList.toggle('instalada', !!d.instalada);
    // sem a voz instalada, "Ligar" e os passos de ligar só confundem: fica apenas o de instalar
    $('#vozOff').classList.toggle('sem-voz', !d.instalada);
    bt.hidden = !!d.instalada || meu;
    bt.disabled = !!outro;
    const rot = bt.querySelector('[data-rotulo]');
    if (rot) rot.textContent = 'Instalar a voz local — ' + String(d.gb || 0).replace('.', ',') + ' GB';
    if (parar) parar.hidden = !(meu && a.fase === 'baixando');
    let txt = '';
    if (meu) {
      if (a.fase === 'baixando') {
        const pc = a.total ? Math.min(99, Math.floor((a.baixados / a.total) * 100)) : 0;
        txt = 'Baixando e montando… ' + pc + '% (' + gb(a.baixados) + ' de ' + gb(a.total) + ' GB)';
      } else if (a.fase === 'conferindo') txt = 'Conferindo os arquivos…';
      else txt = 'Terminando de configurar…';
    } else if (a.erro && a.erro_de === 'voz') txt = a.erro;
    else if (d.instalada) txt = 'A voz local está instalada. Clique em Ligar a voz local, aqui em cima.';
    else if (outro) txt = 'Há outro download em andamento. Espere terminar.';
    est.textContent = txt;
    est.classList.toggle('erro', !!(a.erro && a.erro_de === 'voz' && !meu));
    // quem ainda não instalou vê o botão sem ter de adivinhar onde clicar
    const ajuda = cx.closest('details');
    if (ajuda && (!d.instalada || meu) && !ajuda.dataset.abriu) { ajuda.open = true; ajuda.dataset.abriu = '1'; }
  }

  async function ler() {
    clearTimeout(relogio);
    if (!$('#vozInstalarCx')) return;
    try {
      const r = await fetch('/api/voz/instalacao');
      if (!r.ok) return;
      const d = await r.json();
      pintar(d);
      if ((d.andamento || {}).id === 'voz') relogio = setTimeout(ler, 2000);
    } catch (e) { relogio = setTimeout(ler, 5000); }
  }

  async function instalar() {
    const est = $('#vozInstalarEstado');
    if (!confirm('Instalar a voz local?\n\nO painel vai baixar ' + String(ultimo.gb || 8).replace('.', ',') + ' GB para '
      + (ultimo.pasta || 'o disco das IAs') + ' e montar tudo sozinho. Pode demorar, conforme a sua internet. '
      + 'Se cair no meio, clique de novo: continua de onde parou.')) return;
    try {
      const r = await fetch('/api/voz/instalar', { method: 'POST' });
      const resp = await r.json().catch(() => ({}));
      if (!r.ok && est) { est.textContent = resp.mensagem || 'Não deu para começar.'; return; }
    } catch (e) { if (est) est.textContent = 'Não consegui falar com o estúdio.'; return; }
    ler();
  }

  // o baixador é um só; a rota de parar tem nome diferente na versão completa e na grátis
  async function pararTudo() {
    const r = await fetch('/api/requisitos/parar', { method: 'POST' }).catch(() => null);
    if (!r || !r.ok) await fetch('/api/texto/instalar/parar', { method: 'POST' }).catch(() => null);
    setTimeout(ler, 800);
  }

  function ligar() {
    const bt = $('#vozInstalar'), parar = $('#vozInstalarParar'), rever = $('#vozReprocurar');
    if (!bt) return;
    bt.addEventListener('click', instalar);
    if (parar) parar.addEventListener('click', pararTudo);
    window.addEventListener('hashchange', () => { if (location.hash.indexOf('voz') >= 0) ler(); });
    if (rever) rever.addEventListener('click', () => setTimeout(ler, 600));
    ler();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ligar);
  else ligar();
})();
