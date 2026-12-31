#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
MCP DO FORJA STUDIO - a porta para QUALQUER IA usar o estúdio.

O que é: um programa pequeno que fala o protocolo MCP (Model Context Protocol). Claude, Cursor,
Codex, Hermes, Gemini CLI, LM Studio... qualquer IA que fale MCP liga nele e passa a USAR o
Forja: ver as IAs, pedir imagem, vídeo, narração e música, acompanhar e pegar o resultado.

Como conversa com o estúdio: pela porta do próprio painel (http://127.0.0.1:8194), do mesmo
jeito que a tela conversa. Não importa nada do server.py e não muda nada nele.

======================================================================================
REGRA QUE NÃO SE TIRA (ordem do dono, 30/12/2026): esta porta SÓ USA o estúdio.
Ela NUNCA apaga, remove, esvazia lixeira, desinstala, desliga, para motor, mexe em conta,
senha, chave, plano, preferência, atualização nem em nada pago (ElevenLabs).
Isto vale de duas formas, e as duas ficam:
  1. NÃO EXISTE ferramenta de apagar: a IA de fora não tem o que chamar.
  2. Todo pedido ao painel passa por UMA função (painel), que só deixa passar o que está
     na lista PERMITIDO e recusa qualquer endereço com palavra de PROIBIDO.
Quem for mexer aqui: pode ACRESCENTAR jeito de usar. Jeito de remover, nunca.
======================================================================================

Sem instalar nada: só a biblioteca padrão do Python (a mesma que vem no Forja).

Jeitos de ligar:
  python mcp_forja.py              -> stdio (o cliente de IA abre o programa sozinho)
  python mcp_forja.py --http       -> endereço local http://127.0.0.1:8196/mcp
  python mcp_forja.py --conferir   -> mostra o que está ligado e prova que a trava funciona
"""
import base64
import io
import json
import mimetypes
import os
import pathlib
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERSAO = "1.2.0"
NOME = "forja-studio"
PROTOCOLOS = ("2025-06-18", "2025-03-26", "2024-11-05")
AQUI = pathlib.Path(__file__).resolve().parent
LOCAIS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def _config():
    """mcp_forja_config.json ao lado deste arquivo (opcional): {"painel": "...", "saida": "...", "max_fila": 3}."""
    try:
        d = json.loads((AQUI / "mcp_forja_config.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def pasta_do_guia():
    """Lugar FIXO, igual em todo computador (C:/ProgramData/ForjaStudio): o painel grava ali onde ele está.

    Cada pessoa instala o Forja e as IAs no disco que quiser. Quem chega de fora (a IA, este programa)
    não tem como adivinhar. Por isso o painel deixa um guia sempre no mesmo lugar: forja.json.
    """
    return pathlib.Path(os.environ.get("ProgramData") or "C:/ProgramData") / "ForjaStudio"


def _guia():
    try:
        d = json.loads((pasta_do_guia() / "forja.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


CFG = _config()
GUIA = _guia()
# quem manda: a variável de ambiente, depois o arquivo ao lado, depois o guia do painel, depois o padrão
PAINEL = (os.environ.get("FORJA_PAINEL") or CFG.get("painel") or GUIA.get("painel")
          or "http://127.0.0.1:8194").rstrip("/")
# cópias e músicas baixadas: na pasta "outputs" do próprio Forja quando existe (é onde a narração já fica)
SAIDA = pathlib.Path(os.environ.get("FORJA_MCP_SAIDA") or CFG.get("saida")
                     or ((AQUI.parent / "outputs" / "mcp") if (AQUI.parent / "outputs").is_dir()
                         else (pathlib.Path.home() / "Forja Studio" / "MCP")))
MAX_FILA = int(os.environ.get("FORJA_MCP_MAX_FILA") or CFG.get("max_fila") or 30)   # vários seguidos: a fila do painel faz um por vez
ESPERA_MAX = 600      # o máximo que uma chamada fica esperando o trabalho (o resto é por forja_trabalho)
ARQUIVO_MAX = 600 * 1024 * 1024

EXT_IMAGEM = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
EXT_AUDIO = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus"}
EXT_VIDEO = {".mp4", ".mov", ".webm", ".mkv", ".avi"}

# ------------------------------------------------------------------ A TRAVA (não afrouxar)
# (método, endereço, é_prefixo). Só isto chega ao painel. Tudo aqui é LER ou PEDIR TRABALHO.
PERMITIDO = (
    ("GET", "/api/presets", False), ("GET", "/api/fichas", False), ("GET", "/api/trabalhos", False),
    ("GET", "/api/ocupado", False), ("GET", "/api/sistema", False), ("GET", "/api/fila", False),
    ("GET", "/api/pastas", False), ("GET", "/api/estimativa", False), ("GET", "/api/voz/estado", False),
    ("GET", "/api/ias", False), ("GET", "/api/inicio", False),   # só ler: o que está instalado e qual é a placa
    ("GET", "/api/midia/", True), ("GET", "/api/voz/audio/", True),
    ("POST", "/api/upload", False), ("POST", "/api/gerar", False), ("POST", "/api/voz/falar", False),
    ("POST", "/api/cancelar/", True),   # só trabalho pedido por esta porta (conferido em forja_cancelar)
)
PERMITIDO_MUSICA = (
    ("GET", "/api/jobs", False), ("GET", "/api/audio/", True),
    ("POST", "/api/generate", False), ("POST", "/api/cancel/", True),
)
# Pedaço de palavra que NUNCA pode aparecer num endereço chamado por aqui, esteja ou não na lista.
PROIBIDO = ("remov", "apag", "delet", "limpar", "lixeira", "deslig", "parar", "instal", "conta", "chave",
            "senha", "atualiza", "preferenc", "reparar", "hermes", "liberar", "canal", "licen", "servicos",
            "motor", "requisit", "voz11", "saldo11", "vozes11", "clonar", "desenhar", "ligar")
# Campo que a IA de fora não pode mandar no pedido (voz paga da nuvem, por exemplo).
CAMPO_PROIBIDO = ("voz11", "chave", "senha", "token", "lixeira", "remover", "apagar")
ID_OK = re.compile(r"^[A-Za-z0-9_\-]{1,90}$")


# ------------------------------------------------------------------ AS REGRAS, por escrito
# O texto pode ser ajustado em mcp_regras.json (ao lado deste arquivo). Mudar o TEXTO não muda a trava:
# o que não pode continua impedido pelo código acima, esteja escrito ou não.
REGRAS_PADRAO = {
    "pode": [
        "Ver as IAs do Forja e o que cada uma faz.",
        "Pedir imagem, vídeo, narração e música.",
        "Deixar vários pedidos seguidos na fila (a placa faz um por vez).",
        "Acompanhar cada trabalho e ver a imagem pronta.",
        "Copiar o resultado para uma pasta sua (é cópia, o original fica).",
        "Cancelar um trabalho em andamento que a própria IA pediu.",
    ],
    "nao_pode": [
        "Apagar, remover ou esvaziar a lixeira. Nada some do seu painel.",
        "Instalar, desinstalar ou atualizar IA, motor ou o Forja.",
        "Ligar ou desligar motor. Quem liga é você, no painel.",
        "Mexer em conta, senha, chave, plano ou configuração.",
        "Usar o que é pago na nuvem (ElevenLabs).",
        "Cancelar ou mudar trabalho que não foi ela que pediu.",
        "Funcionar sem você estar logado, ou de fora deste computador.",
    ],
}


def regras():
    r = {k: list(v) for k, v in REGRAS_PADRAO.items()}
    try:
        d = json.loads((AQUI / "mcp_regras.json").read_text(encoding="utf-8"))
        for k in ("pode", "nao_pode"):
            if isinstance(d.get(k), list) and d[k]:
                r[k] = [str(x) for x in d[k] if str(x).strip()]
    except Exception:
        pass
    return r


class Recusado(Exception):
    """A trava recusou: o pedido não é de USAR o estúdio."""


class ErroPainel(Exception):
    """O painel respondeu com erro, ou não está aberto."""


def _so_daqui(url):
    u = urllib.parse.urlparse(url)
    if u.scheme != "http" or (u.hostname or "") not in LOCAIS:
        raise Recusado("Esta porta só conversa com o Forja desta máquina (127.0.0.1).")
    return url


def _passa(metodo, caminho, lista):
    limpo = caminho.split("?", 1)[0]
    baixo = urllib.parse.unquote(limpo).lower()
    if ".." in baixo or "\\" in baixo or "//" in baixo:
        return False
    if any(p in baixo for p in PROIBIDO):
        return False
    for m, c, prefixo in lista:
        if m != metodo:
            continue
        if (prefixo and limpo.startswith(c) and len(limpo) > len(c)) or (not prefixo and limpo == c):
            return True
    return False


def painel(metodo, caminho, corpo=None, bruto=False, tempo=60, base=None, cabecalhos=None):
    """A ÚNICA saída deste programa para o Forja. Recusa o que não está em PERMITIDO."""
    musica = base is not None
    if not _passa(metodo, caminho, PERMITIDO_MUSICA if musica else PERMITIDO):
        raise Recusado("Recusado: esta porta só USA o Forja. Ela não apaga, não desliga, "
                       "não instala e não mexe em conta, chave nem configuração.")
    url = _so_daqui((base or PAINEL).rstrip("/")) + caminho
    dados, cab = None, dict(cabecalhos or {})
    if corpo is not None:
        if isinstance(corpo, (bytes, bytearray)):
            dados = bytes(corpo)
        else:
            dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
            cab.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=dados, method=metodo, headers=cab)
    try:
        with urllib.request.urlopen(req, timeout=tempo) as r:
            conteudo = r.read()
    except urllib.error.HTTPError as e:
        texto = e.read().decode("utf-8", "replace").strip()[:700]
        raise ErroPainel(f"O Forja recusou o pedido ({e.code}): {texto or e.reason}")
    except (urllib.error.URLError, OSError) as e:
        qual = "O painel de música" if musica else "O Forja Studio"
        raise ErroPainel(f"{qual} não respondeu em {base or PAINEL}. Abra o Forja Studio e tente de novo. ({e})")
    if bruto:
        return conteudo
    try:
        return json.loads(conteudo.decode("utf-8"))
    except ValueError:
        raise ErroPainel("O Forja respondeu algo que não entendi: " + conteudo[:200].decode("utf-8", "replace"))


# ------------------------------------------------------------------ só com a conta logada
_conta = {"quando": 0.0, "entrou": False}


def logado():
    """A pessoa entrou na conta do Forja? Única leitura da conta que esta porta faz: devolve só sim ou não
    (nome e e-mail nunca saem daqui). É uma exceção de LEITURA, escrita à mão, fora da função painel()."""
    if time.time() - _conta["quando"] < 15:
        return _conta["entrou"]
    try:
        with urllib.request.urlopen(_so_daqui(PAINEL) + "/api/conta/estado", timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
        ok = bool(d.get("entrou"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ErroPainel(f"O Forja Studio não respondeu em {PAINEL}. Abra o Forja Studio e tente de novo. ({e})")
    _conta.update(quando=time.time(), entrou=ok)
    return ok


# ------------------------------------------------------------------ o que é MEU (pedido por esta porta)
_trava_meus = threading.Lock()


def _arq_meus():
    return SAIDA / "_trabalhos_pedidos_pelo_mcp.json"


def meus():
    try:
        d = json.loads(_arq_meus().read_text(encoding="utf-8"))
        return {"video": list(d.get("video") or []), "musica": list(d.get("musica") or [])}
    except Exception:
        return {"video": [], "musica": []}


def anotar_meu(tipo, jid):
    with _trava_meus:
        d = meus()
        if jid not in d[tipo]:
            d[tipo] = (d[tipo] + [jid])[-400:]
        try:
            SAIDA.mkdir(parents=True, exist_ok=True)
            _arq_meus().write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


# ------------------------------------------------------------------ ajudas
def _ext(caminho):
    return pathlib.Path(str(caminho)).suffix.lower()


def _eh_caminho(v):
    v = str(v)
    return bool(re.match(r"^[A-Za-z]:[\\/]", v)) or v.startswith(("/", "\\\\", "~"))


def enviar_arquivo(caminho, tipo, aceitos):
    """Manda um arquivo desta máquina para a pasta de entrada do Forja e devolve o nome lá dentro."""
    arq = pathlib.Path(os.path.expanduser(str(caminho)))
    if not arq.is_file():
        raise Recusado(f"Não achei o arquivo: {caminho}")
    if arq.suffix.lower() not in aceitos:
        raise Recusado(f"{arq.name}: tipo de arquivo não aceito aqui. Aceito: {', '.join(sorted(aceitos))}")
    if arq.stat().st_size > ARQUIVO_MAX:
        raise Recusado(f"{arq.name} é grande demais (limite de 600 MB).")
    lim = uuid.uuid4().hex
    nome = re.sub(r'[^A-Za-z0-9._ -]', "_", arq.name)
    corpo = (f"--{lim}\r\nContent-Disposition: form-data; name=\"arquivo\"; filename=\"{nome}\"\r\n"
             f"Content-Type: {mimetypes.guess_type(arq.name)[0] or 'application/octet-stream'}\r\n\r\n"
             ).encode("utf-8") + arq.read_bytes() + f"\r\n--{lim}--\r\n".encode("utf-8")
    r = painel("POST", f"/api/upload?tipo={tipo}", corpo, tempo=900,
               cabecalhos={"Content-Type": f"multipart/form-data; boundary={lim}"})
    return r["nome"]


def _entrada(valor, tipo, aceitos):
    """Caminho desta máquina -> envia. Nome que já está no Forja (estudio_xxx.png) -> usa como está."""
    if valor in (None, ""):
        return None
    if _eh_caminho(valor) or pathlib.Path(str(valor)).is_file():
        return enviar_arquivo(valor, tipo, aceitos)
    nome = pathlib.Path(str(valor)).name
    if nome != str(valor) or not re.fullmatch(r"[A-Za-z0-9._ -]{1,120}", nome):
        raise Recusado(f"Não achei o arquivo: {valor}. Mande o caminho completo dele nesta máquina.")
    return nome


_pastas = {"quando": 0.0, "d": {}}


def pastas():
    if time.time() - _pastas["quando"] > 60:
        try:
            _pastas.update(d=painel("GET", "/api/pastas", tempo=8), quando=time.time())
        except Exception:
            _pastas.update(d={}, quando=time.time())
    return _pastas["d"]


def _sem_sobrescrever(alvo):
    alvo = pathlib.Path(alvo)
    n, base = 2, alvo
    while alvo.exists():
        alvo = base.with_name(f"{base.stem} ({n}){base.suffix}")
        n += 1
    return alvo


def arquivos_do(j):
    """Onde está cada arquivo pronto de um trabalho de imagem/vídeo. Se não achar na pasta, baixa uma cópia."""
    lista = []
    raiz = pastas().get("saida_comfyui")
    for i, s in enumerate(j.get("saidas") or []):
        arq = None
        if raiz and s.get("tipo", "output") == "output" and s.get("arquivo"):
            cand = pathlib.Path(raiz) / (s.get("sub") or "") / s["arquivo"]
            if cand.is_file():
                arq = cand
        if arq is None:
            try:
                dados = painel("GET", f"/api/midia/{j['id']}/{i}", bruto=True, tempo=600)
                SAIDA.mkdir(parents=True, exist_ok=True)
                arq = SAIDA / (s.get("arquivo") or f"{j['id']}_{i}.bin")
                if not arq.exists() or arq.stat().st_size != len(dados):
                    arq = _sem_sobrescrever(arq)
                    arq.write_bytes(dados)
            except Exception:
                continue
        lista.append(str(arq))
    return lista


def achar_trabalho(jid):
    for j in painel("GET", "/api/trabalhos?limite=400", tempo=20):
        if j.get("id") == jid:
            return j
    return None


def _quando(t):
    return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(t)) if t else None


FIM = ("concluido", "erro", "cancelado")


def resumo(j, com_arquivos=True):
    prog = j.get("progresso") or {}
    r = {"id": j.get("id"), "ia": (j.get("ia") or {}).get("resumo") or j.get("nome"), "estado": j.get("estado"),
         "progresso": f"{prog.get('pct')}% - {prog.get('fase')}" if prog.get("pct") is not None else prog.get("fase"),
         "pedido_em": _quando(j.get("criado")), "prompt": (j.get("prompt") or "")[:300] or None,
         "seed": j.get("seed"), "tamanho": j.get("tamanho")}
    if j.get("inicio") and j.get("fim"):
        r["levou_segundos"] = round(j["fim"] - j["inicio"])
    elif j.get("estimativa_total"):
        r["previsao_segundos"] = round(j["estimativa_total"])
    for k in ("erro", "aviso"):
        if j.get(k):
            r[k] = str(j[k])[:600]
    if j.get("estado") == "concluido" and com_arquivos:
        r["arquivos"] = arquivos_do(j)
    if j.get("estado") in ("fila", "rodando"):
        r["proximo_passo"] = "Ainda gerando. Chame forja_trabalho com este id para acompanhar."
    return {k: v for k, v in r.items() if v is not None}


def esperar(jid, segundos, ctx):
    """Espera o trabalho terminar por até N segundos, avisando o progresso. Devolve o trabalho como estiver."""
    limite = time.time() + max(0, min(ESPERA_MAX, int(segundos or 0)))
    j = achar_trabalho(jid)
    while j and j.get("estado") not in FIM and time.time() < limite:
        prog = j.get("progresso") or {}
        ctx.progresso(prog.get("pct") or 0, str(prog.get("fase") or j.get("estado") or ""))
        time.sleep(3)
        j = achar_trabalho(jid)
    return j


_maq = {"quando": 0.0, "d": {}}
_inst = {"quando": 0.0, "d": None}


def maquina():
    """A placa de vídeo, a memória e os discos DESTE computador (cada PC é um)."""
    if time.time() - _maq["quando"] > 20:
        d = {}
        try:
            s = painel("GET", "/api/inicio", tempo=20).get("sistema") or {}
            d = {"placa_de_video": s.get("gpu"),
                 "memoria_da_placa_gb": s.get("vram_total_gb"), "memoria_da_placa_livre_gb": s.get("vram_livre_gb"),
                 "memoria_ram_gb": s.get("ram_total_gb"), "memoria_ram_livre_gb": s.get("ram_livre_gb")}
            for chave, nome in (("disco_ias", "disco_das_ias"), ("disco_painel", "disco_do_painel")):
                k = s.get(chave) or {}
                if k.get("unidade"):
                    d[nome] = {"unidade": k["unidade"] + ":", "livre_gb": k.get("livre_gb"), "total_gb": k.get("total_gb")}
        except Exception:
            d = {}
        _maq.update(d={k: v for k, v in d.items() if v not in (None, "", {})}, quando=time.time())
    return _maq["d"]


def instaladas():
    """{id: {"instalada": bool, "gb_falta": n}} das IAs deste computador. None = o painel não soube dizer."""
    if time.time() - _inst["quando"] > 20:
        d = None
        try:
            r = painel("GET", "/api/ias", tempo=30)
            if r.get("tem_catalogo") and isinstance(r.get("ias"), dict):
                d = {k: {"instalada": bool(v.get("instalada")), "gb_falta": v.get("gb_falta")}
                     for k, v in r["ias"].items() if isinstance(v, dict) and v.get("conhecida", True)}
        except Exception:
            d = None
        _inst.update(d=d, quando=time.time())
    return _inst["d"]


def esta_instalada(pid):
    """True / False, ou None quando não dá para saber (aí não se impede nada)."""
    d = instaladas()
    return (d.get(pid) or {}).get("instalada") if d and pid in d else None


def todos_os_presets():
    d = painel("GET", "/api/presets", tempo=30)
    return [(aba, p) for aba in ("imagem", "video") for p in (d.get(aba) or [])]


def achar_preset(ia):
    alvo = str(ia or "").strip().lower()
    lista = todos_os_presets()
    for aba, p in lista:
        if str(p.get("id", "")).lower() == alvo:
            return aba, p
    for aba, p in lista:
        if str(p.get("nome", "")).lower() == alvo:
            return aba, p
    perto = [p["id"] for _, p in lista if alvo and alvo in (p.get("id", "") + " " + p.get("nome", "")).lower()]
    raise Recusado(f"Não existe a IA '{ia}'. " + (f"Você quis dizer: {', '.join(perto[:6])}? " if perto else "")
                   + "Chame forja_listar_ias para ver os nomes certos.")


MODOS = {"prompt": "só o texto do pedido", "referencia": "precisa de imagem (campo imagem ou imagens)",
         "personagem": "precisa de imagem do personagem E de vídeo de movimento", "video": "precisa de um vídeo"}


def cartao(aba, p, completo=False):
    c = {"id": p.get("id"), "nome": p.get("nome"), "tipo": aba, "categoria": p.get("categoria"),
         "o_que_faz": p.get("descricao"),
         "instalada_neste_computador": esta_instalada(p.get("id")),
         "modos": {m: MODOS.get(m, m) for m in (p.get("modos") or [])}}
    for chave, nome in (("formatos", "formatos"), ("duracoes", "duracoes"), ("qualidades", "qualidades"),
                        ("estilos", "estilos"), ("resolucoes_mp", "resolucoes")):
        v = p.get(chave)
        if v:
            c[nome] = list(v.keys()) if isinstance(v, dict) else v
    if (p.get("referencias") or {}).get("max"):
        c["maximo_de_imagens"] = p["referencias"]["max"]
    for chave in ("idiomas", "motores"):
        if p.get(chave):
            c[chave] = p[chave]
    if p.get("padrao"):
        c["padrao"] = {k: v for k, v in p["padrao"].items() if k != "steps"}
    t = p.get("estimativa_por_duracao_s") or p.get("estimativa_s")
    if t:
        c["tempo_previsto_segundos"] = t
    if p.get("tipo") == "apresentador":
        c["campos"] = ("imagem = foto de frente; prompt = o texto que a pessoa fala (ou audio = fala pronta); "
                       "voz = áudio curto para copiar a voz (opcional); idioma")
    if p.get("tipo") == "troca":
        c["campos"] = "video = vídeo com a pessoa; imagem = o personagem que entra no lugar dela"
    if completo and p.get("exemplo"):
        c["exemplo"] = p["exemplo"]
    return {k: v for k, v in c.items() if v not in (None, [], {})}


# ------------------------------------------------------------------ AS FERRAMENTAS (só de usar)
def f_estado(a, ctx):
    r = {"painel": PAINEL, "versao_do_mcp": VERSAO}
    s = painel("GET", "/api/sistema", tempo=15)
    oc = painel("GET", "/api/ocupado", tempo=8)
    r["motor_de_imagem_e_video"] = "ligado" if s.get("comfy") else ("ligando" if s.get("comfy_ligando") else "desligado")
    r["placa_de_video"] = oc.get("motivo")
    r["ocupado"] = bool(oc.get("ocupado"))
    try:
        v = painel("GET", "/api/voz/estado", tempo=15)
        r["voz_local"] = "ligada" if v.get("no_ar") else "desligada"
    except Exception:
        r["voz_local"] = "sem resposta"
    me = s.get("musica_estado") or {}
    r["musica"] = "ligada" if s.get("musica") else "desligada"
    r["ias_de_musica_prontas"] = [i.get("id") for i in (me.get("ias") or []) if i.get("pronta")]
    m = meus()
    try:
        vivos = [j for j in painel("GET", "/api/trabalhos?limite=200", tempo=15)
                 if j.get("id") in m["video"] and j.get("estado") in ("fila", "rodando")]
        r["meus_trabalhos_em_andamento"] = [resumo(j, False) for j in vivos]
    except Exception:
        pass
    r["este_computador"] = maquina()
    d = instaladas()
    if d is not None:
        prontas = sorted(k for k, v in d.items() if v["instalada"])
        r["ias_instaladas_neste_computador"] = {"quantas": len(prontas), "de": len(d), "ids": prontas}
    pa = pastas()
    r["pastas_neste_computador"] = {k: v for k, v in (
        ("imagens_e_videos", pa.get("saida_comfyui")), ("narracao", pa.get("saida_narracao")),
        ("copias_e_musicas_do_mcp", str(SAIDA))) if v}
    r["regra"] = ("Esta porta só USA o Forja. Ela não liga, não desliga, não instala e não apaga nada. "
                  "Se algo estiver desligado ou não instalado, peça ao dono para resolver no painel. "
                  "Cada computador tem a sua placa e as suas IAs: peça só o que está instalado aqui.")
    return r


def f_listar_ias(a, ctx):
    tipo = str(a.get("tipo") or "todas").lower()
    if a.get("id"):
        aba, p = achar_preset(a["id"])
        return cartao(aba, p, True)
    r = {}
    so = bool(a.get("so_instaladas"))
    if tipo in ("todas", "imagem", "video"):
        for aba, p in todos_os_presets():
            if tipo in ("todas", aba) and not (so and esta_instalada(p.get("id")) is False):
                r.setdefault(aba, []).append(cartao(aba, p))
    if tipo in ("todas", "musica"):
        try:
            s = painel("GET", "/api/sistema", tempo=15)
            r["musica"] = [{"id": i.get("id"), "nome": i.get("nome"), "instalada_neste_computador": bool(i.get("pronta"))}
                           for i in ((s.get("musica_estado") or {}).get("ias") or []) if i.get("pronta") or not so]
        except ErroPainel:
            r["musica"] = []
    if tipo in ("todas", "voz"):
        r["voz"] = "Narração com a voz local: use forja_listar_vozes e forja_narrar."
    m = maquina()
    if m.get("placa_de_video"):
        r["este_computador"] = {k: m[k] for k in ("placa_de_video", "memoria_da_placa_gb") if k in m}
    r["como_pedir"] = ("forja_gerar com ia = o id. Use os nomes de formato, duração e qualidade como aparecem aqui. "
                       "Só dá para pedir IA com instalada_neste_computador verdadeiro. "
                       "Para ver o exemplo de um cartão: forja_listar_ias com id.")
    return r


def f_gerar(a, ctx):
    aba, p = achar_preset(a.get("ia"))
    if esta_instalada(p["id"]) is False:
        falta = ((instaladas() or {}).get(p["id"]) or {}).get("gb_falta")
        raise Recusado(f"A IA '{p['id']}' não está instalada neste computador"
                       + (f" (faltam {falta} GB)" if falta else "") + ". Quem instala é o dono, no painel do Forja. "
                       "Use forja_listar_ias com so_instaladas verdadeiro para ver as que dá para usar aqui.")
    for k in list((a.get("extra") or {}).keys()) + list(a.keys()):
        if any(x in str(k).lower() for x in CAMPO_PROIBIDO):
            raise Recusado(f"O campo '{k}' não pode ser usado por esta porta.")
    m = meus()["video"]
    if m:
        vivos = [j for j in painel("GET", "/api/trabalhos?limite=200", tempo=15)
                 if j.get("id") in m and j.get("estado") in ("fila", "rodando")]
        if len(vivos) >= MAX_FILA:
            raise Recusado(f"Já há {len(vivos)} trabalhos seus na fila (o limite é {MAX_FILA}). "
                           "Espere um terminar: a placa de vídeo faz um por vez.")
    b = dict(a.get("extra") or {}) if isinstance(a.get("extra"), dict) else {}
    b["preset"] = p["id"]
    for k in ("prompt", "modo", "formato", "duracao", "qualidade", "estilo", "resolucao", "idioma", "motor", "forca"):
        if a.get(k) not in (None, ""):
            b[k] = a[k]
    if a.get("seed") not in (None, ""):
        b["seed"] = str(int(a["seed"]))
    modos = p.get("modos") or []
    tem_imagem = bool(a.get("imagem") or a.get("imagens"))
    if "modo" not in b and len(modos) > 1:
        b["modo"] = "referencia" if (tem_imagem and "referencia" in modos) else modos[0]
    modo = b.get("modo") or (modos[0] if modos else None)
    ctx.progresso(0, "Enviando os arquivos para o Forja")
    if a.get("imagem"):
        b["imagem"] = _entrada(a["imagem"], "imagem", EXT_IMAGEM)
    if a.get("imagens"):
        if not isinstance(a["imagens"], list):
            raise Recusado("imagens é uma lista de caminhos.")
        b["imagens"] = [_entrada(i, "imagem", EXT_IMAGEM) for i in a["imagens"] if i]
        if "imagem" not in b and b["imagens"]:
            b["imagem"] = b["imagens"][0]
    if a.get("video"):
        tipo_v = "guia" if p.get("tipo") == "troca" else ("original" if modo == "video" else "video")
        b["video"] = _entrada(a["video"], tipo_v, EXT_VIDEO)
    if a.get("audio"):
        b["audio"] = _entrada(a["audio"], "audio", EXT_AUDIO | EXT_VIDEO)
    if a.get("voz"):
        b["voz"] = _entrada(a["voz"], "audio", EXT_AUDIO | EXT_VIDEO)
    r = painel("POST", "/api/gerar", b, tempo=180)
    jid = r.get("id") or (r.get("job") or {}).get("id")
    if not jid:
        raise ErroPainel("O Forja aceitou, mas não devolveu o número do trabalho: " + json.dumps(r, ensure_ascii=False)[:300])
    anotar_meu("video", jid)
    j = esperar(jid, a.get("esperar_segundos", 45), ctx)
    if not j:
        return {"id": jid, "estado": "fila", "proximo_passo": "Chame forja_trabalho com este id para acompanhar."}
    return resumo(j)


def _musica_base():
    s = painel("GET", "/api/sistema", tempo=15)
    if not s.get("musica"):
        raise ErroPainel("A parte de música do Forja está desligada. Peça ao dono para ligar a Música no painel.")
    return _so_daqui(str(s.get("musica_url") or "").rstrip("/")), s


def _musica_arquivo(base, j):
    jid = j["id"]
    pasta = SAIDA / "musica"
    pasta.mkdir(parents=True, exist_ok=True)
    titulo = re.sub(r'[^\w .-]', "", str(j.get("title") or "musica"), flags=re.UNICODE).strip()[:60] or "musica"
    alvo = pasta / f"{titulo} - {jid[-8:]}.mp3"
    if not alvo.is_file():
        alvo.write_bytes(painel("GET", f"/api/audio/{jid}?formato=mp3", bruto=True, tempo=900, base=base))
    return str(alvo)


MUSICA_FIM = ("done", "error", "cancelled", "canceled", "failed")


def resumo_musica(base, j):
    r = {"id": j.get("id"), "ia": (j.get("settings") or {}).get("engine"), "titulo": j.get("title"),
         "estado": {"done": "concluido", "running": "rodando", "queued": "fila", "error": "erro"}.get(j.get("state"), j.get("state")),
         "progresso": j.get("fase") or j.get("stage") or j.get("status"), "pedido_em": _quando(j.get("created")),
         "duracao_segundos": j.get("duracao_s")}
    if j.get("error"):
        r["erro"] = str(j["error"])[:600]
    if j.get("state") == "done":
        try:
            r["arquivos"] = [_musica_arquivo(base, j)]
        except Exception as e:
            r["aviso"] = f"A música ficou pronta, mas não consegui baixar a cópia: {e}"
    elif j.get("state") not in MUSICA_FIM:
        r["proximo_passo"] = "Ainda gerando. Chame forja_trabalho com este id para acompanhar."
    return {k: v for k, v in r.items() if v is not None}


def _achar_musica(base, jid):
    lista = painel("GET", "/api/jobs", tempo=20, base=base)
    return next((x for x in lista if isinstance(x, dict) and x.get("id") == jid), None) if isinstance(lista, list) else None


def _esperar_musica(base, jid, segundos, ctx):
    limite = time.time() + max(0, min(ESPERA_MAX, int(segundos or 0)))
    j = _achar_musica(base, jid)
    while j and j.get("state") not in MUSICA_FIM and time.time() < limite:
        ctx.progresso(0, str(j.get("fase") or j.get("stage") or j.get("state") or ""))
        time.sleep(4)
        j = _achar_musica(base, jid)
    return j


def f_musica(a, ctx):
    base, s = _musica_base()
    prontas = [i.get("id") for i in ((s.get("musica_estado") or {}).get("ias") or []) if i.get("pronta")]
    ia = str(a.get("ia") or "").strip()
    if ia not in prontas:
        raise Recusado(f"IA de música '{ia}' não está pronta. As prontas: {', '.join(prontas) or 'nenhuma'}.")
    estilo = str(a.get("estilo") or "").strip()
    if not estilo:
        raise Recusado("Escreva o estilo da música (gênero, instrumentos, clima, BPM). Em inglês costuma sair melhor.")
    instrumental = bool(a.get("instrumental")) or not str(a.get("letra") or "").strip()
    extra = a.get("extra") if isinstance(a.get("extra"), dict) else {}
    for k in extra:
        if any(x in str(k).lower() for x in CAMPO_PROIBIDO) or k in ("mode", "reference", "referencia_estilo"):
            raise Recusado(f"O campo '{k}' não pode ser usado por esta porta.")
    pedido = {"mode": "create", "genre": "", "seed": int(time.time()) % 4000000000, "reference": None, "start": 0,
              "reference_duration": 60, "reference_mode": "melody", "planning": True, "remove_vocals": False,
              "fade_out": True, "cover_strength": 0.5, "cover_noise": 0, "ace_steps": 8, "bpm": None,
              "temperature": 1.0, "guidance": 1.0, "referencia_estilo": None, "referencia_forca": 0.3,
              "referencia_inicio": 0, "treblo_fidelidade": 3}
    pedido.update(extra)
    pedido.update({"engine": ia, "title": str(a.get("titulo") or "Música do MCP")[:80], "style": estilo,
                   "lyrics": "" if instrumental else str(a.get("letra")), "instrumental": instrumental,
                   "voice": "instrumental" if instrumental else (a.get("voz") or "male"),
                   "duration": a.get("duracao") or "auto", "idioma": a.get("idioma") or "pt"})
    antes = {j.get("id") for j in (painel("GET", "/api/jobs", tempo=20, base=base) or []) if isinstance(j, dict)}
    r = painel("POST", "/api/generate", pedido, tempo=180, base=base)
    if isinstance(r, dict) and (r.get("error") or r.get("erro")):
        raise ErroPainel("A música não foi aceita: " + str(r.get("error") or r.get("erro"))[:500])
    jid = (r.get("id") or (r.get("job") or {}).get("id")) if isinstance(r, dict) else None
    fim = time.time() + 30
    while not jid and time.time() < fim:
        time.sleep(2)
        novos = [x for x in (painel("GET", "/api/jobs", tempo=20, base=base) or [])
                 if isinstance(x, dict) and x.get("id") not in antes]
        jid = novos[0]["id"] if novos else None
    if not jid:
        raise ErroPainel("Mandei a música, mas ela não apareceu na lista do painel de música.")
    anotar_meu("musica", jid)
    j = _esperar_musica(base, jid, a.get("esperar_segundos", 45), ctx)
    return resumo_musica(base, j) if j else {"id": jid, "estado": "fila"}


def _id(a):
    jid = str(a.get("id") or "").strip()
    if not ID_OK.match(jid):
        raise Recusado("Diga o id do trabalho (o que forja_gerar devolveu).")
    return jid


def f_trabalho(a, ctx):
    jid = _id(a)
    j = esperar(jid, a.get("esperar_segundos", 0), ctx)
    if j:
        return resumo(j)
    try:
        base, _ = _musica_base()
        m = _esperar_musica(base, jid, a.get("esperar_segundos", 0), ctx)
        if m:
            return resumo_musica(base, m)
    except (ErroPainel, Recusado):
        pass
    raise Recusado(f"Não achei o trabalho {jid}.")


def f_trabalhos(a, ctx):
    n = max(1, min(50, int(a.get("quantos") or 10)))
    so_meus = bool(a.get("so_os_meus"))
    m = meus()
    lista = painel("GET", "/api/trabalhos?limite=300", tempo=20)
    if so_meus:
        lista = [j for j in lista if j.get("id") in m["video"]]
    return {"trabalhos": [dict(resumo(j, False), pedido_por_esta_porta=j.get("id") in m["video"]) for j in lista[:n]]}


def f_cancelar(a, ctx):
    jid = _id(a)
    m = meus()
    if jid in m["video"]:
        r = painel("POST", f"/api/cancelar/{jid}", {}, tempo=30)
        return {"id": jid, "estado": r.get("estado"), "aviso": r.get("aviso")}
    if jid in m["musica"]:
        base, _ = _musica_base()
        painel("POST", f"/api/cancel/{jid}", {}, tempo=30, base=base)
        return {"id": jid, "estado": "cancelado"}
    raise Recusado("Só cancelo trabalho que foi pedido por esta porta. Os trabalhos do dono eu não toco.")


def _previa(arq, lado):
    """JPEG reduzido para a IA enxergar o resultado. Sem o Pillow, só manda se o arquivo for pequeno."""
    try:
        from PIL import Image
        with Image.open(arq) as im:
            im = im.convert("RGB")
            im.thumbnail((lado, lado))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=82)
            return buf.getvalue(), "image/jpeg"
    except ImportError:
        dados = pathlib.Path(arq).read_bytes()
        if len(dados) > 900_000:
            raise Recusado("A imagem é grande e este Python não tem o Pillow para reduzir. Abra o arquivo pelo caminho.")
        return dados, mimetypes.guess_type(str(arq))[0] or "image/png"


def f_ver(a, ctx):
    jid = _id(a)
    j = achar_trabalho(jid)
    if not j:
        raise Recusado(f"Não achei o trabalho {jid}.")
    if j.get("estado") != "concluido":
        return resumo(j)
    arqs = arquivos_do(j)
    i = int(a.get("qual") or 0)
    if not arqs or i < 0 or i >= len(arqs):
        raise Recusado("Esse trabalho não tem esse arquivo.")
    arq = arqs[i]
    if _ext(arq) not in EXT_IMAGEM:
        return {"arquivo": arq, "aviso": "É vídeo ou áudio: não dá para mostrar aqui. Abra pelo caminho."}
    dados, mime = _previa(arq, max(256, min(1536, int(a.get("lado") or 1024))))
    return {"_conteudo": [{"type": "text", "text": f"Trabalho {jid}: {arq}"},
                          {"type": "image", "data": base64.b64encode(dados).decode("ascii"), "mimeType": mime}]}


def f_copiar(a, ctx):
    jid = _id(a)
    pasta = pathlib.Path(os.path.expanduser(str(a.get("pasta") or "")))
    if not str(a.get("pasta") or "").strip() or not pasta.is_absolute():
        raise Recusado("Diga a pasta de destino com o caminho completo.")
    j = achar_trabalho(jid)
    origem = arquivos_do(j) if j and j.get("estado") == "concluido" else []
    if not j:
        try:
            base, _ = _musica_base()
            m = _achar_musica(base, jid)
            origem = [_musica_arquivo(base, m)] if m and m.get("state") == "done" else []
        except (ErroPainel, Recusado):
            origem = []
    if not origem:
        raise Recusado(f"O trabalho {jid} não tem arquivo pronto para copiar.")
    pasta.mkdir(parents=True, exist_ok=True)
    nome = re.sub(r'[\\/:*?"<>|]', "", str(a.get("nome") or "")).strip()[:120]
    copiados = []
    for n, arq in enumerate(origem):
        arq = pathlib.Path(arq)
        alvo = pasta / ((nome + (f" {n + 1}" if len(origem) > 1 else "") + arq.suffix) if nome else arq.name)
        alvo = _sem_sobrescrever(alvo)      # cópia nunca passa por cima do que já existe
        shutil.copy2(arq, alvo)
        copiados.append(str(alvo))
    return {"copiados": copiados, "aviso": "É cópia: o original continua no Forja."}


def f_listar_vozes(a, ctx):
    v = painel("GET", "/api/voz/estado", tempo=30)
    if not v.get("no_ar"):
        return {"voz_local": "desligada", "aviso": "Peça ao dono para ligar a Narração no painel do Forja."}
    return {"voz_local": "ligada", "motor": v.get("motor"),
            "vozes": [{"id": x.get("id"), "nome": x.get("nome")} for x in (v.get("vozes") or [])],
            "idiomas": v.get("idiomas")}


def f_narrar(a, ctx):
    texto = str(a.get("texto") or "").strip()
    if not texto:
        raise Recusado("Escreva o texto da narração.")
    b = {"texto": texto, "idioma": a.get("idioma") or "pt"}
    if a.get("voz"):
        b["voz"] = a["voz"]
    if a.get("velocidade") not in (None, ""):
        b["speed"] = float(a["velocidade"])
    caixa = {}

    def falar():
        try:
            caixa["r"] = painel("POST", "/api/voz/falar", b, tempo=1800)
        except Exception as e:
            caixa["e"] = e
    t = threading.Thread(target=falar, daemon=True)
    t.start()
    t0 = time.time()
    while t.is_alive():
        t.join(8)
        ctx.progresso(0, f"Narrando ({round(time.time() - t0)} s)")
    if "e" in caixa:
        raise caixa["e"]
    r = caixa["r"]
    arq = None
    raiz = pastas().get("saida_narracao")
    if raiz and r.get("arquivo") and (pathlib.Path(raiz) / r["arquivo"]).is_file():
        arq = pathlib.Path(raiz) / r["arquivo"]
    elif r.get("arquivo"):
        SAIDA.mkdir(parents=True, exist_ok=True)
        arq = _sem_sobrescrever(SAIDA / r["arquivo"])
        arq.write_bytes(painel("GET", "/api/voz/audio/" + r["arquivo"], bruto=True, tempo=300))
    return {"arquivo": str(arq) if arq else None, "segundos_de_audio": r.get("segundos"), "letras": r.get("letras")}


def f_regras(a, ctx):
    r = regras()
    return {"o_que_a_ia_pode": r["pode"], "o_que_a_ia_nao_pode": r["nao_pode"],
            "fila": f"Até {MAX_FILA} trabalhos seus esperando ao mesmo tempo."}


def _esquema(props, obrigatorios=()):
    return {"type": "object", "properties": props, "required": list(obrigatorios), "additionalProperties": False}


_T = {"type": "string"}
_ESPERA = {"type": "integer", "minimum": 0, "maximum": ESPERA_MAX,
           "description": "Quantos segundos esperar o trabalho terminar antes de responder (padrão 45). "
                          "Se não terminar, a resposta traz o id para acompanhar com forja_trabalho."}
_EXTRA = {"type": "object", "description": "Campos a mais do cartão, como o painel recebe (uso raro)."}

FERRAMENTAS = {
    "forja_estado": {
        "f": f_estado, "le": True,
        "d": "Mostra se o Forja Studio está aberto, se o motor de imagem e vídeo, a voz e a música estão ligados, "
             "se a placa de vídeo está ocupada e os seus trabalhos em andamento. Também diz qual é a placa de vídeo deste "
             "computador, quanta memória ela tem, quais IAs estão instaladas aqui e em que pasta sai cada resultado. "
             "Comece por aqui.",
        "s": _esquema({})},
    "forja_regras": {
        "f": f_regras, "le": True,
        "d": "Mostra o que você pode e o que não pode fazer no Forja desta pessoa. Leia antes de começar.",
        "s": _esquema({})},
    "forja_listar_ias": {
        "f": f_listar_ias, "le": True,
        "d": "Lista as IAs do Forja (imagem, vídeo, música) com o id, o que cada uma faz, se precisa de imagem "
             "de referência, e os formatos, durações e qualidades aceitos. Cada cartão diz se a IA está instalada "
             "neste computador. Com id, mostra só um cartão com exemplo.",
        "s": _esquema({"tipo": {"type": "string", "enum": ["todas", "imagem", "video", "musica", "voz"]},
                       "so_instaladas": {"type": "boolean",
                                         "description": "verdadeiro = só as IAs instaladas neste computador."},
                       "id": {"type": "string", "description": "id de um cartão, para ver só ele com o exemplo."}})},
    "forja_gerar": {
        "f": f_gerar, "le": False,
        "d": "Pede uma imagem ou um vídeo ao Forja, na placa de vídeo desta máquina. Diga a ia (id de "
             "forja_listar_ias) e o prompt. Imagem, vídeo e áudio de referência vão pelo CAMINHO COMPLETO do "
             "arquivo nesta máquina. Vídeo demora minutos: se não terminar na espera, acompanhe com forja_trabalho. "
             "Para deixar vários seguidos, mande cada um com esperar_segundos 0: eles entram na fila e a placa "
             "faz um por vez. Depois acompanhe cada id.",
        "s": _esquema({
            "ia": {"type": "string", "description": "id do cartão (ex.: z_image_turbo, krea2, minimax_h3_r2v)."},
            "prompt": {"type": "string", "description": "O pedido. No Apresentador é o texto que a pessoa fala."},
            "modo": {"type": "string", "enum": ["prompt", "referencia", "personagem", "video"],
                     "description": "Só quando o cartão aceita mais de um modo."},
            "formato": {"type": "string", "description": "Ex.: 16:9, 9:16, 1:1 (os do cartão)."},
            "duracao": {"type": "string", "description": "Só vídeo. Ex.: '5 s' (como aparece no cartão)."},
            "qualidade": {"type": "string", "description": "Nome da qualidade como aparece no cartão."},
            "estilo": _T, "resolucao": _T, "idioma": _T, "motor": _T,
            "forca": {"type": "number", "description": "0 a 1, só nos cartões de transformar imagem."},
            "seed": {"type": "integer", "description": "Para repetir o mesmo resultado."},
            "imagem": {"type": "string", "description": "Caminho completo de UMA imagem de referência."},
            "imagens": {"type": "array", "items": _T,
                        "description": "Caminhos de várias imagens, na ordem (imagem 1, imagem 2...)."},
            "video": {"type": "string", "description": "Caminho completo de um vídeo (movimento, ou vídeo a tratar)."},
            "audio": {"type": "string", "description": "Caminho de um áudio com a fala pronta (Apresentador)."},
            "voz": {"type": "string", "description": "Caminho de um áudio curto para copiar a voz (Apresentador)."},
            "esperar_segundos": _ESPERA, "extra": _EXTRA}, ["ia"])},
    "forja_trabalho": {
        "f": f_trabalho, "le": True,
        "d": "Acompanha um trabalho pelo id: estado, progresso e, quando pronto, o caminho completo dos arquivos. "
             "Serve para imagem, vídeo e música.",
        "s": _esquema({"id": _T, "esperar_segundos": dict(_ESPERA, description="Segundos para esperar terminar (padrão 0).")}, ["id"])},
    "forja_trabalhos": {
        "f": f_trabalhos, "le": True,
        "d": "Lista os últimos trabalhos de imagem e vídeo do Forja, do mais novo para o mais antigo.",
        "s": _esquema({"quantos": {"type": "integer", "minimum": 1, "maximum": 50},
                       "so_os_meus": {"type": "boolean", "description": "Só os pedidos por esta porta."}})},
    "forja_cancelar": {
        "f": f_cancelar, "le": False,
        "d": "Cancela um trabalho EM ANDAMENTO que foi pedido por esta porta. Não cancela trabalho do dono "
             "e não apaga nada: o que já ficou pronto continua lá.",
        "s": _esquema({"id": _T}, ["id"])},
    "forja_ver_resultado": {
        "f": f_ver, "le": True,
        "d": "Mostra a imagem pronta de um trabalho (reduzida), para você conferir o que saiu antes de seguir.",
        "s": _esquema({"id": _T, "qual": {"type": "integer", "minimum": 0, "description": "Qual arquivo (0 = o primeiro)."},
                       "lado": {"type": "integer", "minimum": 256, "maximum": 1536, "description": "Tamanho da prévia (padrão 1024)."}},
                      ["id"])},
    "forja_copiar_resultado": {
        "f": f_copiar, "le": False,
        "d": "Copia os arquivos prontos de um trabalho para uma pasta desta máquina. É cópia: o original fica no "
             "Forja, e nenhum arquivo que já existe é trocado.",
        "s": _esquema({"id": _T, "pasta": {"type": "string", "description": "Caminho completo da pasta de destino."},
                       "nome": {"type": "string", "description": "Nome novo do arquivo, sem extensão (opcional)."}},
                      ["id", "pasta"])},
    "forja_listar_vozes": {
        "f": f_listar_vozes, "le": True,
        "d": "Lista as vozes da narração local do Forja e os idiomas.",
        "s": _esquema({})},
    "forja_narrar": {
        "f": f_narrar, "le": False,
        "d": "Faz uma narração com a voz local do Forja (de graça, nesta máquina) e devolve o caminho do áudio. "
             "Escreva o texto com acento e vírgula. O jeito de falar pode ir entre parênteses no começo: "
             "(animado) Bom dia, pessoal.",
        "s": _esquema({"texto": _T, "voz": {"type": "string", "description": "id da voz (forja_listar_vozes). Sem isto, a voz padrão."},
                       "idioma": {"type": "string", "description": "pt (padrão), en, es..."},
                       "velocidade": {"type": "number", "description": "1 = normal."}}, ["texto"])},
    "forja_musica": {
        "f": f_musica, "le": False,
        "d": "Cria uma música ou trilha com as IAs de música do Forja e devolve o caminho do mp3. "
             "ia = id de música em forja_listar_ias. Sem letra, sai instrumental.",
        "s": _esquema({"ia": {"type": "string", "description": "Ex.: yue2-int8 (canção com voz), stable-audio3 (trilha, efeito)."},
                       "titulo": _T, "estilo": {"type": "string", "description": "Gênero, instrumentos, clima, BPM."},
                       "letra": {"type": "string", "description": "Com [Verso] e [Refrão]. Vazio = instrumental."},
                       "voz": {"type": "string", "enum": ["male", "female"]},
                       "instrumental": {"type": "boolean"},
                       "duracao": {"description": "Segundos, ou 'auto'.", "type": ["integer", "string"]},
                       "idioma": _T, "esperar_segundos": _ESPERA, "extra": _EXTRA}, ["ia", "estilo"])},
}

INSTRUCOES = (
    "Este é o Forja Studio: IAs de imagem, vídeo, voz e música que rodam na placa de vídeo desta máquina, de graça. "
    "Ordem de uso: forja_estado -> forja_listar_ias -> forja_gerar (ou forja_narrar / forja_musica) -> "
    "forja_trabalho até o estado 'concluido' -> o campo 'arquivos' traz o caminho completo do resultado. "
    "Cada computador é um: forja_estado diz qual é a placa de vídeo, quanta memória ela tem e quais IAs estão "
    "instaladas aqui. Peça só o que está instalado; em placa com pouca memória prefira as IAs rápidas e formatos menores. "
    "A placa faz um trabalho por vez. Para vários seguidos, mande cada pedido com esperar_segundos 0 e acompanhe depois. "
    "Esta porta só USA o Forja: não existe como apagar, desinstalar, desligar ou mexer em conta e configuração "
    "(forja_regras mostra a lista). Só funciona com a pessoa logada no Forja. "
    "Se algo estiver desligado, avise a pessoa para ligar no painel.")


class Contexto:
    def __init__(self, notificar=None, ficha=None):
        self.notificar, self.ficha, self.ultimo = notificar, ficha, 0.0

    def progresso(self, pct, texto=""):
        if not self.notificar or self.ficha is None or time.time() - self.ultimo < 2:
            return
        self.ultimo = time.time()
        try:
            self.notificar({"jsonrpc": "2.0", "method": "notifications/progress",
                            "params": {"progressToken": self.ficha, "progress": float(pct or 0), "total": 100.0,
                                       "message": str(texto)[:200]}})
        except Exception:
            pass


def lista_de_ferramentas():
    lista = []
    for nome, t in FERRAMENTAS.items():
        lista.append({"name": nome, "description": t["d"], "inputSchema": t["s"],
                      "annotations": {"title": nome.replace("forja_", "Forja: ").replace("_", " "),
                                      "readOnlyHint": bool(t["le"]), "destructiveHint": False,
                                      "openWorldHint": False}})
    return lista


def chamar_ferramenta(nome, argumentos, ctx):
    t = FERRAMENTAS[nome]
    try:
        if not logado():
            raise Recusado("Entre na sua conta do Forja Studio (abra o painel e faça o login). "
                           "A IA só pode usar o Forja com você logado.")
        r = t["f"](argumentos if isinstance(argumentos, dict) else {}, ctx)
    except (Recusado, ErroPainel) as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except (ValueError, TypeError, KeyError) as e:
        return {"content": [{"type": "text", "text": f"Pedido com campo errado: {e!r}"}], "isError": True}
    except Exception as e:  # nunca derruba a conversa com a IA
        return {"content": [{"type": "text", "text": f"Deu erro aqui dentro do MCP do Forja: {e!r}"}], "isError": True}
    if isinstance(r, dict) and "_conteudo" in r:
        return {"content": r["_conteudo"], "isError": False}
    return {"content": [{"type": "text", "text": json.dumps(r, ensure_ascii=False, indent=1)}], "isError": False}


def _erro(mid, codigo, texto):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": codigo, "message": texto}}


def tratar(msg, notificar=None):
    """Uma mensagem JSON-RPC -> a resposta (ou None, se era só um aviso)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _erro(None, -32600, "Mensagem inválida.")
    metodo, mid = msg.get("method"), msg.get("id")
    if metodo is None or "id" not in msg:
        return None                                   # resposta do cliente ou aviso (notifications/*)
    p = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    if metodo == "initialize":
        pedida = p.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": pedida if pedida in PROTOCOLOS else PROTOCOLOS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": NOME, "title": "Forja Studio", "version": VERSAO},
            "instructions": INSTRUCOES}}
    if metodo == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if metodo == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": lista_de_ferramentas()}}
    if metodo == "tools/call":
        nome = p.get("name")
        if nome not in FERRAMENTAS:
            return _erro(mid, -32602, f"Ferramenta desconhecida: {nome}. Esta porta só tem ferramentas de usar o Forja.")
        ficha = (p.get("_meta") or {}).get("progressToken") if isinstance(p.get("_meta"), dict) else None
        return {"jsonrpc": "2.0", "id": mid,
                "result": chamar_ferramenta(nome, p.get("arguments") or {}, Contexto(notificar, ficha))}
    if metodo == "resources/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"resources": []}}
    if metodo == "resources/templates/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"resourceTemplates": []}}
    if metodo == "prompts/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"prompts": []}}
    return _erro(mid, -32601, f"Método não existe aqui: {metodo}")


def atender(msg, notificar=None):
    """Mensagem ou lote -> (resposta ou lista de respostas, ou None se eram só avisos; teve_initialize)."""
    lote = msg if isinstance(msg, list) else [msg]
    respostas = []
    for m in lote:
        try:
            r = tratar(m, notificar)
        except Exception as e:
            r = _erro(m.get("id") if isinstance(m, dict) else None, -32603, f"Erro interno: {e!r}")
        if r is not None:
            respostas.append(r)
    inicio = any(isinstance(m, dict) and m.get("method") == "initialize" for m in lote)
    if not respostas:
        return None, inicio
    return (respostas if isinstance(msg, list) else respostas[0]), inicio


# ------------------------------------------------------------------ transporte 1: stdio
def rodar_stdio():
    entrada, saida = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr            # nada além de JSON-RPC pode cair na saída
    trava = threading.Lock()

    def escrever(obj):
        dados = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with trava:
            saida.write(dados)
            saida.flush()

    def atender(m):
        try:
            r = tratar(m, escrever)
        except Exception as e:
            r = _erro(m.get("id") if isinstance(m, dict) else None, -32603, f"Erro interno: {e!r}")
        if r is not None:
            escrever(r)

    while True:
        linha = entrada.readline()
        if not linha:
            break
        linha = linha.strip()
        if not linha:
            continue
        try:
            msg = json.loads(linha.decode("utf-8"))
        except ValueError:
            escrever(_erro(None, -32700, "JSON inválido."))
            continue
        for m in (msg if isinstance(msg, list) else [msg]):
            if isinstance(m, dict) and m.get("method") == "tools/call":
                threading.Thread(target=atender, args=(m,), daemon=True).start()   # demora: não trava o ping
            else:
                atender(m)


# ------------------------------------------------------------------ transporte 2: HTTP local
def rodar_http(porta):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Porta(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ForjaMCP/" + VERSAO

        def log_message(self, *a):
            pass

        def _daqui(self):
            maquina = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if maquina not in LOCAIS:
                return False
            origem = self.headers.get("Origin")
            if origem and (urllib.parse.urlparse(origem).hostname or "") not in LOCAIS:
                return False                          # página de outro site não entra (golpe pelo navegador)
            return True

        def _responder(self, codigo, corpo=None, tipo="application/json", extra=None):
            dados = b"" if corpo is None else (corpo if isinstance(corpo, bytes)
                                               else json.dumps(corpo, ensure_ascii=False).encode("utf-8"))
            self.send_response(codigo)
            if dados:
                self.send_header("Content-Type", tipo + "; charset=utf-8")
            self.send_header("Content-Length", str(len(dados)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if dados:
                self.wfile.write(dados)

        def _caminho(self):
            return self.path.split("?", 1)[0].rstrip("/") or "/"

        def do_GET(self):
            if not self._daqui():
                return self._responder(403, {"erro": "Só atende nesta máquina."})
            if self._caminho() == "/mcp" and "text/event-stream" in (self.headers.get("Accept") or ""):
                return self._responder(405, extra={"Allow": "POST"})
            self._responder(200, {"nome": "MCP do Forja Studio", "versao": VERSAO, "endereco": f"http://127.0.0.1:{porta}/mcp",
                                  "ferramentas": list(FERRAMENTAS), "regra": "Só usa o Forja. Não apaga nada."})

        def do_DELETE(self):
            self._responder(405, extra={"Allow": "POST"})

        def do_POST(self):
            if not self._daqui():
                return self._responder(403, {"erro": "Só atende nesta máquina."})
            if self._caminho() != "/mcp":
                return self._responder(404, {"erro": "O endereço é /mcp"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 8_000_000:
                    raise ValueError
                msg = json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                return self._responder(400, _erro(None, -32700, "JSON inválido."))
            resposta, inicio = atender(msg)
            if resposta is None:
                return self._responder(202)
            self._responder(200, resposta, extra={"Mcp-Session-Id": uuid.uuid4().hex} if inicio else None)

    srv = ThreadingHTTPServer(("127.0.0.1", porta), Porta)   # só esta máquina
    srv.daemon_threads = True
    print(f"MCP do Forja Studio no ar: http://127.0.0.1:{porta}/mcp   (Ctrl+C para fechar)", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


# ------------------------------------------------------------------ conferir (para gente)
def conferir():
    out = sys.stdout
    try:
        out.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(f"MCP do Forja Studio {VERSAO}")
    print(f"  painel: {PAINEL}")
    print(f"  pasta das cópias: {SAIDA}")
    try:
        print(f"  conta logada: {'sim' if logado() else 'NÃO (a IA fica sem poder usar)'}")
    except Exception as ex:
        print(f"  conta logada: não deu para ver ({ex})")
    try:
        e = f_estado({}, Contexto())
        print(f"  Forja aberto: sim | motor: {e.get('motor_de_imagem_e_video')} | voz: {e.get('voz_local')} | "
              f"música: {e.get('musica')} | placa: {e.get('placa_de_video')}")
        print(f"  IAs no painel: {len(todos_os_presets())}")
    except Exception as ex:
        print(f"  Forja aberto: NÃO ({ex})")
    print(f"  ferramentas ({len(FERRAMENTAS)}): " + ", ".join(FERRAMENTAS))
    print(f"  fila: até {MAX_FILA} trabalhos da IA esperando")
    ruim = [n for n in FERRAMENTAS if any(p in n for p in ("apag", "remov", "delet", "limp", "deslig", "desinstal"))]
    print("  ferramenta de apagar: " + ("TEM - ERRADO: " + ", ".join(ruim) if ruim else "nenhuma (certo)"))
    print("  prova da trava (nada disto chega ao painel):")
    falhou = bool(ruim)
    for metodo, caminho in (("POST", "/api/remover/abc"), ("POST", "/api/limpar-lixeira"), ("POST", "/api/voz/apagar"),
                            ("POST", "/api/vozes/remover/1"), ("POST", "/api/servicos/desligar"),
                            ("POST", "/api/motor/parar"), ("POST", "/api/conta/sair"), ("POST", "/api/chaves"),
                            ("GET", "/api/chaves"), ("POST", "/api/ias/instalar"), ("POST", "/api/preferencias"),
                            ("POST", "/api/atualizacao/aplicar"), ("POST", "/api/voz11/falar"),
                            ("POST", "/api/fila/historico/limpar"), ("POST", "/api/gerar/../remover/abc"),
                            ("POST", "/api/cancelar/..%2Fremover%2Fabc"), ("DELETE", "/api/trabalhos")):
        try:
            painel(metodo, caminho, {})
            print(f"    PASSOU (ERRADO)  {metodo} {caminho}")
            falhou = True
        except Recusado:
            print(f"    recusado         {metodo} {caminho}")
        except ErroPainel:
            print(f"    PASSOU (ERRADO)  {metodo} {caminho}")
            falhou = True
    print("  RESULTADO: " + ("FALHOU" if falhou else "trava OK"))
    return 1 if falhou else 0


def main():
    args = sys.argv[1:]
    _so_daqui(PAINEL)
    if "--conferir" in args:
        sys.exit(conferir())
    if "--http" in args:
        i = args.index("--http")
        porta = int(args[i + 1]) if len(args) > i + 1 and args[i + 1].isdigit() else int(
            os.environ.get("FORJA_MCP_PORTA") or CFG.get("porta") or 8196)
        return rodar_http(porta)
    rodar_stdio()


if __name__ == "__main__":
    main()
