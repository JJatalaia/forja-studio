/* Vitrine do Inicio (11/12/2026): as duas criacoes mais recentes aparecem empilhadas no
   heroi, como cartoes inclinados. So le /api/trabalhos; nao muda nada do app.js.
   Sem criacao nenhuma (ou com a tela estreita), o heroi fica com a foto da placa. */
(function () {
  'use strict';
  var corpo = document.querySelector('#vInicio .heroi-corpo');
  if (!corpo) return;
  var ehVid = function (a) { return /\.(mp4|webm|mov|mkv)$/i.test(a || ''); };
  var ehImg = function (a) { return /\.(png|jpe?g|webp)$/i.test(a || ''); };
  var feito = '';
  function cartao(j, lado) {
    var arq = j.saidas[0].arquivo, url = '/api/midia/' + encodeURIComponent(j.id) + '/0';
    var s = document.createElement('span');
    s.className = 'hp hp-' + lado;
    var m = document.createElement(ehVid(arq) ? 'video' : 'img');
    if (ehVid(arq)) { m.muted = true; m.preload = 'metadata'; m.playsInline = true; m.src = url + '#t=0.1'; }
    else { m.alt = ''; m.decoding = 'async'; m.src = url; }
    m.addEventListener('error', function () { s.remove(); conferir(); });
    s.appendChild(m);
    return s;
  }
  function conferir() {
    var p = corpo.querySelector('.heroi-pilha');
    var tem = !!(p && p.children.length);
    corpo.classList.toggle('com-pilha', tem);
    if (p && !tem) p.remove();
  }
  async function montar() {
    try {
      var r = await fetch('/api/trabalhos?limite=200');
      if (!r.ok) return;
      var d = await r.json();
      var lista = Array.isArray(d) ? d : (d.trabalhos || d.jobs || d.lista || []);
      var prontos = lista.filter(function (j) {
        var a = j && j.estado === 'concluido' && j.saidas && j.saidas[0] && j.saidas[0].arquivo;
        return a && (ehVid(a) || ehImg(a));
      }).sort(function (a, b) { return (b.criado || 0) - (a.criado || 0); });
      if (!prontos.length) return;
      // de preferencia uma imagem atras e um video na frente; senao, as duas mais novas
      var img = prontos.find(function (j) { return ehImg(j.saidas[0].arquivo); });
      var vid = prontos.find(function (j) { return ehVid(j.saidas[0].arquivo); });
      var par = img && vid ? [img, vid] : prontos.slice(0, 2);
      // reserva: se o video nao mostrar quadro em 5 s, entra no lugar a imagem seguinte
      var reserva = prontos.find(function (j) { return ehImg(j.saidas[0].arquivo) && par.indexOf(j) < 0; });
      var sig = par.map(function (j) { return j.id; }).join('|');
      if (sig === feito) return;
      feito = sig;
      var velha = corpo.querySelector('.heroi-pilha');
      if (velha) velha.remove();
      var p = document.createElement('div');
      p.className = 'heroi-pilha';
      p.setAttribute('aria-hidden', 'true');
      p.appendChild(cartao(par[0], 'a'));
      if (par[1]) p.appendChild(cartao(par[1], 'b'));
      corpo.appendChild(p);
      conferir();
      var v = p.querySelector('.hp-b video');
      if (v) setTimeout(function () {
        if (v.readyState >= 2 || !v.isConnected) return;
        var c = v.parentNode;
        if (reserva) c.parentNode.replaceChild(cartao(reserva, 'b'), c); else c.remove();
        conferir();
      }, 5000);
    } catch (e) { /* sem vitrine: fica a foto da placa */ }
  }
  montar();
  window.addEventListener('hashchange', function () {
    if (location.hash === '' || location.hash === '#/' || location.hash === '#') montar();
  });
})();
