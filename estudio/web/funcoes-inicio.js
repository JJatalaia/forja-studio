/* Funcoes separadas do Inicio e do menu (11/12/2026).
   Um link com data-fn="rota:funcao" abre a tela que ja existe e aperta, por ele, o botao de
   "O que voce quer fazer?". Nao gera nada, nao fala com o servidor: so poupa dois cliques.
   Arquivo a parte de proposito: se ele faltar ou quebrar, os links continuam abrindo a tela. */
(function () {
  'use strict';
  var DICAS = {
    roupa: { titulo: 'Diga a roupa nova. Exemplos:', exemplo: 'Troque a roupa por uma camisa social branca e paletó azul-marinho. Mantenha o rosto e o fundo.',
      botoes: { 'Terno escuro': 'Troque a roupa por um terno escuro com gravata. Mantenha o rosto e o fundo.',
        'Camisa de time': 'Troque a roupa por uma camisa de time de futebol. Mantenha o rosto e o fundo.',
        'Jaqueta de couro': 'Troque a roupa por uma jaqueta de couro preta. Mantenha o rosto e o fundo.',
        'Roupa de frio': 'Troque a roupa por um casaco de lã e cachecol. Mantenha o rosto e o fundo.' } },
    cenario: { titulo: 'Diga o lugar novo. Exemplos:', exemplo: 'Troque o fundo por uma praia ao pôr do sol. Mantenha a pessoa e a roupa.',
      botoes: { 'Escritório': 'Troque o fundo por um escritório moderno. Mantenha a pessoa e a roupa.',
        'Praia': 'Troque o fundo por uma praia ao pôr do sol. Mantenha a pessoa e a roupa.',
        'Estúdio de gravação': 'Troque o fundo por um estúdio de gravação com luzes. Mantenha a pessoa e a roupa.',
        'Rua à noite': 'Troque o fundo por uma rua à noite com luzes da cidade. Mantenha a pessoa e a roupa.' } },
    livre: { titulo: 'Diga o que muda na foto. Exemplos:', exemplo: 'Deixe a pessoa de braços cruzados, sorrindo.',
      botoes: { 'Mudar a pose': 'Deixe a pessoa de braços cruzados.', 'Mudar a expressão': 'Deixe a pessoa sorrindo, olhando para a câmera.',
        'Tirar um objeto': 'Remova o objeto da mão da pessoa.' } }
  };
  var AVISOS = {
    fundo: 'Para tirar o fundo: nas suas criações, ao lado, toque em "Sem fundo" na imagem que você quer recortar.',
    ampliar: 'Para ampliar: nas suas criações, ao lado, toque em "Aumentar" na imagem que você quer maior.'
  };
  function avisar(msg, tipo) { if (typeof window.aviso === 'function') window.aviso(msg, tipo || 'ok', 9000); }
  function tirarDica() { var d = document.getElementById('fnDica'); if (d) d.remove(); }
  function porDica(qual) {
    tirarDica();
    var d = DICAS[qual], campo = document.getElementById('prompt');
    if (!d || !campo) return;
    var cx = document.createElement('div'); cx.className = 'fn-dica'; cx.id = 'fnDica';
    var t = document.createElement('span'); t.textContent = d.titulo; cx.appendChild(t);
    Object.keys(d.botoes).forEach(function (nome) {
      var b = document.createElement('button'); b.type = 'button'; b.textContent = nome;
      b.addEventListener('click', function () {
        campo.value = d.botoes[nome];
        campo.dispatchEvent(new Event('input', { bubbles: true }));
        campo.focus();
      });
      cx.appendChild(b);
    });
    campo.parentNode.insertBefore(cx, campo);
    campo.placeholder = d.exemplo;
  }
  document.addEventListener('click', function (ev) {
    if (ev.isTrusted && ev.target.closest && ev.target.closest('#funcoes [data-f]')) { tirarDica(); return; }
    var a = ev.target.closest && ev.target.closest('a[data-fn]');
    if (!a) return;
    var par = a.dataset.fn.split(':'), rota = par[0], f = par[1], dica = a.dataset.dica || '';
    tirarDica();
    if (AVISOS[dica]) { avisar(AVISOS[dica]); return; }          // o link segue o caminho normal
    if (!f) return;
    var n = 0, t = setInterval(function () {
      var naTela = !document.getElementById('vGerador').hidden
        && document.querySelector('#nav a[data-rota="' + rota + '"][aria-current]');
      var b = naTela && document.querySelector('#funcoes [data-f="' + f + '"]');
      if (b) {
        clearInterval(t);
        if (b.classList.contains('sem-ia')) { avisar('Nenhuma IA instalada para esta função ainda.', 'aviso'); return; }
        if (b.getAttribute('aria-pressed') !== 'true') b.click();
        if (dica) setTimeout(function () { porDica(dica); }, 200);
      } else if (++n > 60) { clearInterval(t); }
    }, 100);
  });
  window.addEventListener('hashchange', tirarDica);
  // Uma tela que o app.js tirou do menu (IA nao instalada, por exemplo) some tambem do Inicio:
  // linha que nao abre parece defeito.
  function acertar() {
    document.querySelectorAll('.fn-linha, .fn-passo').forEach(function (l) {
      var rota = (l.getAttribute('href') || '').replace('#/', '');
      var noMenu = document.querySelector('#nav a[data-rota="' + rota + '"]');
      l.hidden = !!(noMenu && noMenu.hidden);
    });
  }
  var nav = document.getElementById('nav');
  if (nav && window.MutationObserver) new MutationObserver(acertar).observe(nav, { attributes: true, subtree: true, attributeFilter: ['hidden'] });
  acertar();
})();
