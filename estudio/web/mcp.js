// MCP do Forja: a janela "Ligar uma IA no seu Forja" (30/12/2026, pedido do dono).
// Mostra o link e o comando para colar na IA, e a lista do que ela pode e não pode fazer.
// ⛔ Não tirar do painel. O MCP só USA o estúdio: não existe (nem pode ganhar) jeito de apagar.
(function () {
  'use strict';
  const q = (s) => document.querySelector(s);
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  let dados = null;

  function bloco(titulo, ajuda, texto, chave) {
    return `<section class="mcp-bloco">
      <h3>${esc(titulo)}</h3>
      <p class="mcp-ajuda">${esc(ajuda)}</p>
      <div class="mcp-codigo"><pre id="mcpTxt_${chave}">${esc(texto)}</pre>
        <button type="button" class="bt-sec mcp-copiar" data-mcp-copiar="${chave}">Copiar</button></div>
    </section>`;
  }

  function lista(itens, classe, marca) {
    return `<ul class="mcp-lista ${classe}">${(itens || []).map((t) => `<li><span aria-hidden="true">${marca}</span>${esc(t)}</li>`).join('')}</ul>`;
  }

  function desenhar() {
    const d = dados;
    const est = q('#mcpEstado');
    est.className = 'mcp-estado ' + (d.logado ? 'ok' : 'falta');
    est.textContent = d.logado
      ? 'Pronto para usar: o Forja está aberto e você está logado.'
      : 'Entre na sua conta do Forja primeiro. Sem login a IA não consegue usar.';
    const r = d.regras || {};
    const m = d.maquina || {};
    const num = (n) => String(n).replace('.', ',');
    const pc = [];
    if (m.placa && m.placa.nome) pc.push(m.placa.nome + (m.placa.memoria_gb ? ' de ' + num(m.placa.memoria_gb) + ' GB' : ''));
    if (m.instaladas) pc.push(m.instaladas.quantas + ' de ' + m.instaladas.de + ' IAs instaladas');
    if (m.pasta_das_ias) pc.push('IAs em ' + m.pasta_das_ias);
    const fixo = d.comando_fixo ? ' Este texto é igual em qualquer computador com o Forja.' : '';
    q('#mcpCorpo').innerHTML = `
      ${pc.length ? `<p class="mcp-pc"><b>Este computador:</b> ${esc(pc.join(' · '))}. A IA recebe isto e só pede o que roda aqui.</p>` : ''}
      ${bloco('1. O link', 'O jeito mais fácil. Cole onde a IA pede o endereço (URL) do servidor MCP. Serve no Cursor, no Hermes e em outras.', d.link, 'link')}
      ${bloco('2. Claude Code', 'Cole este comando no terminal, uma vez só.', d.claude_code, 'claude')}
      ${bloco('3. Claude no computador e outras (arquivo de configuração)', 'Cole dentro do arquivo de configuração da IA, na parte de servidores MCP. O botão Baixar o arquivo entrega isto pronto.' + fixo, d.json, 'json')}
      ${bloco('4. Codex', 'Cole no fim do arquivo config.toml do Codex.' + fixo, d.codex, 'codex')}
      <section class="mcp-bloco mcp-regras">
        <h3>O que a IA pode fazer</h3>
        ${lista(r.pode, 'pode', '✔')}
        <h3>O que a IA não pode fazer</h3>
        ${lista(r.nao_pode, 'nao', '✖')}
        <p class="mcp-ajuda">A fila aceita até ${esc(d.max_fila)} pedidos da IA esperando. A placa de vídeo faz um por vez.</p>
        <p class="mcp-ajuda">O Forja precisa estar aberto neste computador. De fora daqui ninguém entra.</p>
        ${d.guia ? `<p class="mcp-ajuda">Guia deste computador (o Forja regrava sozinho): <code>${esc(d.guia)}</code></p>` : ''}
      </section>`;
  }

  async function abrir() {
    const d = q('#dlgMCP');
    if (!d) return;
    q('#mcpMsg').textContent = 'Carregando…';
    q('#mcpCorpo').innerHTML = '';
    q('#mcpEstado').textContent = '';
    if (!d.open) d.showModal();
    q('#mcpFechar').onclick = () => d.close();
    try {
      const resp = await fetch('/api/mcp/info', { cache: 'no-store' });
      if (!resp.ok) throw new Error(resp.status === 404 ? 'Para ter esta parte, feche e abra o estúdio de novo.' : 'O estúdio não respondeu.');
      dados = await resp.json();
      q('#mcpMsg').textContent = '';
      desenhar();
    } catch (e) {
      q('#mcpMsg').textContent = e.message;
    }
  }

  async function copiar(bt) {
    const pre = q('#mcpTxt_' + bt.dataset.mcpCopiar);
    if (!pre) return;
    const txt = pre.textContent;
    try {
      await navigator.clipboard.writeText(txt);
    } catch (e) {            // janela sem permissão de área de transferência: o jeito antigo
      const ta = document.createElement('textarea');
      ta.value = txt;
      q('#dlgMCP').appendChild(ta);
      ta.select();
      try { document.execCommand('copy'); } finally { ta.remove(); }
    }
    const antes = bt.textContent;
    bt.textContent = 'Copiado';
    q('#mcpMsg').textContent = 'Copiado. Agora cole na sua IA.';
    setTimeout(() => { bt.textContent = antes; }, 1600);
  }

  // Na grátis o app.js não se mexe (é ele que gera) e não desenha este cartão. Então este arquivo põe a
  // linha "IA de fora (MCP)" no Início, ao lado da "IA de texto". No pago o app.js já desenha: aqui não faz nada.
  function porCartao() {
    if (document.getElementById('maqMcpLinha')) return;
    const vizinho = document.getElementById('maqTextoLinha');
    if (!vizinho || !vizinho.parentElement) return;
    const d = document.createElement('div');
    d.className = 'maq-linha maq-mcp';
    d.id = 'maqMcpLinha';
    const icone = typeof window.ic === 'function' ? window.ic('servidor') : '';
    d.innerHTML = `<span class="ic-caixa">${icone}</span>
      <div class="maq-texto">
        <div class="maq-rot"><span>IA de fora (MCP)</span></div>
        <p class="texto-status">Claude, Codex, Cursor ou Hermes usam o seu Forja</p>
        <div class="texto-acoes"><button type="button" class="bt-sec" data-mcp-abrir title="Mostra o link e o comando para ligar uma IA no seu Forja">Como ligar</button></div>
      </div>`;
    vizinho.parentElement.insertBefore(d, vizinho);
  }
  // O dono não achou o cartão lá embaixo (30/12/2026): este botão fica no alto do Início, logo abaixo das
  // tiras da faixa de boas-vindas. Fica FORA da #heroiTiras, que o app.js redesenha a toda hora. Não tirar.
  function porAtalho() {
    if (document.getElementById('heroiMcp')) return;
    const tiras = document.getElementById('heroiTiras');
    if (!tiras || !tiras.parentElement) return;
    const d = document.createElement('div');
    d.className = 'heroi-mcp';
    d.id = 'heroiMcp';
    const icone = typeof window.ic === 'function' ? window.ic('servidor') : '';
    d.innerHTML = `<button type="button" class="mcp-atalho" data-mcp-abrir title="Mostra o link e o comando para ligar o Claude, o Codex, o Cursor ou o Hermes no seu Forja">${icone}<span>Ligar uma IA no Forja <b>(MCP)</b></span></button>`;
    tiras.insertAdjacentElement('afterend', d);
  }
  let naFila = false;
  function olhar() {            // a tela se redesenha sozinha: confere de novo, no máximo uma vez por quadro
    if (naFila) return;
    naFila = true;
    setTimeout(() => { naFila = false; porCartao(); porAtalho(); }, 120);
  }
  new MutationObserver(olhar).observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener('DOMContentLoaded', () => { porCartao(); porAtalho(); });
  porCartao();
  porAtalho();

  document.addEventListener('click', (e) => {
    const a = e.target.closest('[data-mcp-abrir]');
    if (a) { e.preventDefault(); abrir(); return; }
    const c = e.target.closest('[data-mcp-copiar]');
    if (c) { e.preventDefault(); copiar(c); }
  });
  window.abrirMCPForja = abrir;
})();
