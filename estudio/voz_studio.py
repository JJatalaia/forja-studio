"""A voz local do Forja como fonte de narração do estúdio.

Desde 30/12/2026 o motor é NOSSO: `voz_motor.py`, com o VoxCPM 2 (Apache-2.0: pode publicar e
monetizar). Antes a narração dependia do programa de outra pessoa; o dono mandou tirar.
O motor roda num processo à parte, com o Python que o botão "Instalar a voz local" montou
(`requisitos.py`), e este arquivo fala com ele por JSON-RPC em http://127.0.0.1:3901/mcp/.

Com ele desligado tudo aqui degrada em silêncio: `estado()` devolve no_ar=False e a tela
mostra o cartão de "ligar", igual ao painel de música.

O QUE O MOTOR ATENDE:
  generate_speech(text, profile_id?, speed?, steps?)      -> áudio (base64 embutido)
  clone_voice(ref_audio_path | ref_audio_base64, ...)     -> profile_id
  design_voice(description)                               -> profile_id
  describe_voice / list_voices / list_languages / check_health / release
"""
import asyncio
import base64
import binascii
import json
import os
import unicodedata
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

URL = os.environ.get("ESTUDIO_VOZ_URL") or "http://127.0.0.1:3901"
MCP = URL.rstrip("/") + "/mcp/"
PROTOCOLO = "2025-06-18"
# A primeira geração depois de ligar é sempre a mais lenta (carrega os pesos e compila os
# kernels da CUDA). A documentação deles fala em ~8 s só de carga, e o tempo de espera aqui
# tem de caber uma narração inteira de 40 s, não só uma frase.
TEMPO_RAPIDO, TEMPO_FALA = 30, 600

_sessao = {"id": None, "ate": 0.0}        # id da sessão MCP (vem no cabeçalho mcp-session-id)
_cache = {"vozes": None, "ate": 0.0, "idiomas": None, "idiomas_ate": 0.0}
_vez = asyncio.Lock()                      # UMA geração por vez: a regra da casa vale aqui também

# ----------------------------------------------------------------- licença dos motores
# Medido em 30/10/2026 lendo os cards dos modelos. O que não estiver nesta lista entra como
# "não conferida" — que na tela é amarelo, nunca verde. Verde só com licença lida.
LICENCAS = {
    "voxcpm":     ("ok",       "Apache-2.0 — pode publicar e monetizar"),
    "whisper":    ("ok",       "MIT — transcrição"),
}


# nomes em português dos idiomas que ele devolve como código solto ("en", "es"...)
NOMES_IDIOMA = {
    "en": "Inglês", "es": "Espanhol", "fr": "Francês", "de": "Alemão", "it": "Italiano",
    "ru": "Russo", "ja": "Japonês", "ko": "Coreano", "zh": "Chinês", "ar": "Árabe",
    "hi": "Híndi", "tr": "Turco", "nl": "Holandês", "pl": "Polonês", "sv": "Sueco",
    "da": "Dinamarquês", "fi": "Finlandês", "no": "Norueguês", "el": "Grego",
}


# Onde a voz local está instalada: o server.py põe aqui a do disco que a pessoa escolheu para as
# IAs (<disco>\ForjaStudio-IAs\voz_local). É para lá que o botão de instalar manda tudo.
OUTRAS = []


def achar_backend():
    """A pasta da voz local instalada, ou None."""
    tentativas = [Path(p) for p in OUTRAS]
    if os.environ.get("ESTUDIO_VOZ_DIR"):
        tentativas.insert(0, Path(os.environ["ESTUDIO_VOZ_DIR"]))
    for p in tentativas:
        # O Windows pode RECUSAR olhar um caminho (WinError 448, "ponto de montagem nao
        # confiavel"). Em 14/11/2026 isso derrubava a lista de motores inteira e nenhum ligava.
        # Caminho que nao da para olhar = caminho que nao serve; segue para o proximo.
        try:
            if ((p / "instalada.json").is_file() and (p / "ambiente" / "Scripts" / "python.exe").is_file()
                    and (p / "modelo" / "model.safetensors").is_file()):
                return p
        except OSError:
            continue
    return None


OCIOSO_MIN = 3      # minutos parada até devolver a placa: ela é uma só, e o vídeo precisa dela


def ligar(saida_audio=None):
    """Sobe o motor SEM JANELA. Devolve (ok, recado).

    Ele só ocupa a placa na primeira fala, e a devolve sozinho depois de parado.
    """
    pasta = achar_backend()
    if not pasta:
        return False, ("A voz local ainda não está instalada neste computador. Na aba Narração, "
                       "clique em Instalar a voz local.")
    porta = URL.rsplit(":", 1)[-1].strip("/")
    comando = [str(pasta / "ambiente" / "Scripts" / "python.exe"), "-I", "-X", "utf8", "-u",
               str(Path(__file__).resolve().parent / "voz_motor.py"),
               "--modelo", str(pasta / "modelo"), "--vozes", str(pasta / "vozes"), "--porta", porta,
               "--base", str(saida_audio or Path.cwd()), "--ocioso", str(OCIOSO_MIN)]
    ff = _ffmpeg()
    if ff:
        comando += ["--ffmpeg", str(ff)]
    # quem criou vozes no motor antigo não perde nenhuma: elas são copiadas uma vez só
    if os.environ.get("APPDATA"):
        comando += ["--importar-de", str(Path(os.environ["APPDATA"]) / "OmniVoice")]
    try:
        with open(pasta / "voz_motor.log", "w", encoding="utf-8") as log:
            subprocess.Popen(comando, cwd=str(pasta), stdin=subprocess.DEVNULL, stdout=log,
                             stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return False, "Não consegui ligar a voz local: %s" % str(e)[:200]
    return True, "Ligando a voz local. Leva alguns segundos."


async def liberar():
    """Tira a voz da placa sem desligar o motor. Nunca levanta erro nem espera quem está desligado."""
    try:
        d = _json_do(await chamar("release", timeout=8))
        return bool(isinstance(d, dict) and d.get("released"))
    except Exception:
        return False


def licenca_de(nome):
    """(selo, explicação) a partir do nome do motor/voz. Sem certeza, nunca diz 'pode'."""
    n = re.sub(r"[^a-z0-9]", "", (nome or "").lower())
    for chave, (selo, txt) in LICENCAS.items():
        if chave in n:
            return selo, txt
    return "duvida", "Licença não conferida — não publique sem olhar o card do modelo"


# ----------------------------------------------------------------- conversa com o MCP
def _texto_do(res):
    """Junta os pedaços de texto de uma resposta do MCP num string só."""
    partes = []
    for c in (res or {}).get("content") or []:
        if isinstance(c, dict) and c.get("type") == "text" and c.get("text"):
            partes.append(str(c["text"]))
    return "\n".join(partes).strip()


def _talvez_json(v):
    """Ele devolve JSON DENTRO de texto, às vezes com duas camadas (medido em 30/10: o
    check_health voltou como a string '{"status": "ok", ...}' dentro de structuredContent.result).
    Desembrulha enquanto for string que parece JSON — no máximo 3 vezes, para não girar à toa."""
    for _ in range(3):
        if not isinstance(v, str):
            break
        t = v.strip()
        if not t or t[0] not in "[{\"":
            break
        try:
            v = json.loads(t)
        except Exception:
            break
    return v


def _json_do(res):
    """O que vier estruturado; senão tenta ler o texto como JSON; senão devolve o texto cru."""
    if isinstance(res, dict) and isinstance(res.get("structuredContent"), dict):
        d = res["structuredContent"]
        # alguns servidores embrulham tudo num "result"
        return _talvez_json(d.get("result", d))
    return _talvez_json(_texto_do(res)) or None


def _audio_do(res):
    """Acha os bytes do áudio na resposta, aceitando os três modos de saída dele.

    `resources` (padrão) devolve o WAV em base64 embutido; `files` devolve um caminho no disco
    e/ou uma URL. Aceitamos os três para não depender de como o aplicativo está configurado —
    é exatamente o tipo de coisa que quebra na máquina de outra pessoa.
    """
    for c in (res or {}).get("content") or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "audio" and c.get("data"):
            try:
                return base64.b64decode(c["data"]), None
            except (binascii.Error, ValueError):
                pass
        if c.get("type") == "resource":
            r = c.get("resource") or {}
            if r.get("blob"):
                try:
                    return base64.b64decode(r["blob"]), None
                except (binascii.Error, ValueError):
                    pass
    d = _json_do(res)
    if isinstance(d, dict):
        for campo in ("wav_base64", "audio_base64", "data"):
            if isinstance(d.get(campo), str) and len(d[campo]) > 256:
                try:
                    return base64.b64decode(d[campo]), None
                except (binascii.Error, ValueError):
                    pass
        caminho = d.get("output_path") or d.get("path")
        if caminho and Path(str(caminho)).is_file():
            return Path(str(caminho)).read_bytes(), None
        if d.get("audio_url"):
            return None, str(d["audio_url"])
    return None, None


async def _ler(resp):
    """A resposta pode vir JSON puro ou como fluxo SSE ('data: {...}'). Lê os dois."""
    bruto = (await resp.read()).decode("utf-8", "replace").strip()
    if not bruto:
        return None
    if "text/event-stream" in (resp.headers.get("Content-Type") or ""):
        for linha in bruto.splitlines():
            linha = linha.strip()
            if linha.startswith("data:"):
                try:
                    d = json.loads(linha[5:].strip())
                except Exception:
                    continue
                if isinstance(d, dict) and ("result" in d or "error" in d):
                    return d
        return None
    try:
        return json.loads(bruto)
    except Exception:
        return None


async def _abrir(ses):
    """Aperto de mão do MCP. Guarda o id da sessão por 10 min."""
    if _sessao["id"] and time.time() < _sessao["ate"]:
        return _sessao["id"]
    corpo = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOLO, "capabilities": {},
        "clientInfo": {"name": "estudio-local", "version": "1.0"}}}
    cab = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    async with ses.post(MCP, json=corpo, headers=cab,
                        timeout=aiohttp.ClientTimeout(total=TEMPO_RAPIDO)) as r:
        d = await _ler(r)
        sid = r.headers.get("mcp-session-id") or r.headers.get("Mcp-Session-Id")
    if d and d.get("error"):
        raise RuntimeError("A voz local recusou a conexão: %s" % str(d["error"])[:200])
    _sessao.update(id=sid or "", ate=time.time() + 600)
    cab2 = dict(cab)
    if sid:
        cab2["Mcp-Session-Id"] = sid
    try:  # aviso de "pronto": alguns servidores exigem, outros ignoram
        async with ses.post(MCP, json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                            headers=cab2, timeout=aiohttp.ClientTimeout(total=10)):
            pass
    except Exception:
        pass
    return _sessao["id"]


async def chamar(ferramenta, argumentos=None, timeout=TEMPO_RAPIDO, _retentar=True):
    """Chama uma ferramenta do motor de voz. Devolve o resultado cru do MCP."""
    async with aiohttp.ClientSession() as ses:
        sid = await _abrir(ses)
        cab = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if sid:
            cab["Mcp-Session-Id"] = sid
        corpo = {"jsonrpc": "2.0", "id": int(time.time() * 1000) % 100000, "method": "tools/call",
                 "params": {"name": ferramenta, "arguments": argumentos or {}}}
        async with ses.post(MCP, json=corpo, headers=cab,
                            timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            if r.status in (400, 404) and _retentar:
                # sessão velha/derrubada (ele reinicia sozinho depois de 15 min parado)
                _sessao.update(id=None, ate=0.0)
                return await chamar(ferramenta, argumentos, timeout, _retentar=False)
            d = await _ler(r)
    if not d:
        raise RuntimeError("A voz local não respondeu direito. Ela está ligada?")
    if d.get("error"):
        raise RuntimeError(str(d["error"].get("message") or d["error"])[:300])
    res = d.get("result") or {}
    if res.get("isError"):
        raise RuntimeError(_texto_do(res)[:300] or "A voz local recusou o pedido.")
    return res


# ----------------------------------------------------------------- o que a tela usa
async def motor_ativo():
    """Qual motor de voz está ligado agora — e a licença DELE.

    Isto não vem pelo MCP: é uma rota HTTP comum do motor (`/engines`). Importa porque
    a lista de vozes não diz de qual motor cada voz é, e sem isso TODA voz apareceria como
    "licença não conferida" — um alerta que grita sempre não avisa nada. Com o motor ativo em
    mãos, a voz herda a licença dele.
    """
    try:
        async with aiohttp.ClientSession() as ses:
            async with ses.get(URL.rstrip("/") + "/engines",
                               timeout=aiohttp.ClientTimeout(total=15)) as r:
                d = await r.json()
    except Exception:
        return None
    t = (d or {}).get("tts") or {}
    ativo = t.get("active")
    if not ativo:
        return None
    nome = ativo
    for b in t.get("backends") or []:
        if b.get("id") == ativo:
            nome = b.get("display_name") or ativo
            break
    selo, txt = licenca_de(ativo)
    return {"id": ativo, "nome": nome, "modelo": t.get("active_model"),
            "licenca": selo, "licenca_txt": txt}


async def estado():
    """{no_ar, gpu, motor, detalhe} — nunca levanta erro: a tela precisa sempre de resposta."""
    try:
        res = await chamar("check_health", timeout=8)
    except Exception as e:
        return {"no_ar": False, "gpu": None, "motor": None, "detalhe": str(e)[:200]}
    d = _json_do(res) or {}
    gpu = None
    if isinstance(d, dict):
        gpu = d.get("device") or d.get("gpu") or d.get("active_device")
    return {"no_ar": True, "gpu": gpu, "motor": await motor_ativo(),
            "detalhe": d if isinstance(d, dict) else str(d)[:300]}


def _normalizar_vozes(d):
    """A lista vem em formatos diferentes conforme a versão. Aceita todos."""
    if isinstance(d, dict):
        d = d.get("voices") or d.get("profiles") or d.get("items") or []
    if not isinstance(d, list):
        return []
    saida = []
    for v in d:
        if isinstance(v, str):
            v = {"id": v, "name": v}
        if not isinstance(v, dict):
            continue
        vid = v.get("profile_id") or v.get("id") or v.get("voice_id") or v.get("name")
        if not vid:
            continue
        nome = v.get("name") or v.get("label") or str(vid)
        motor = v.get("engine") or v.get("model") or v.get("backend") or ""
        selo, txt = licenca_de(motor or nome)
        saida.append({"id": str(vid), "nome": str(nome), "motor": str(motor),
                      "tipo": v.get("type") or v.get("kind") or "",
                      "licenca": selo, "licenca_txt": txt})
    saida.sort(key=lambda v: ({"ok": 0, "limite": 1, "duvida": 2, "proibido": 3}[v["licenca"]], v["nome"].lower()))
    return saida


# ----------------------------------------------------------------- apagar uma voz
# Apagar é uma rota própria do motor: DELETE /profiles/<id>.
async def apagar_voz(pid):
    """Apaga uma voz. Devolve True se sumiu.

    É irreversível. Quem pergunta antes é a tela.
    """
    pid = str(pid or "").strip()
    if not pid:
        raise RuntimeError("Diga qual voz apagar.")
    alvo = URL.rstrip("/") + "/profiles/" + pid
    async with aiohttp.ClientSession() as ses:
        async with ses.delete(alvo, timeout=aiohttp.ClientTimeout(total=60)) as r:
            corpo = (await r.text())[:200]
            if r.status == 404:
                raise RuntimeError("Essa voz já não existe na voz local.")
            if r.status >= 400:
                raise RuntimeError("A voz local recusou apagar (HTTP %d): %s" % (r.status, corpo))
    _cache.update(vozes=None, ate=0.0)
    # Nao confiamos no 200: conferimos que ela sumiu MESMO da lista. Foi assim que
    # descobrimos, em outras partes deste projeto, resposta de sucesso sem efeito nenhum.
    restantes = await vozes(True)
    return not any(str(v.get("id")) == pid for v in restantes)


async def vozes(forcar=False):
    """[{id, nome, motor, licenca, licenca_txt}] — em cache por 2 min."""
    if not forcar and _cache["vozes"] is not None and time.time() < _cache["ate"]:
        return _cache["vozes"]
    try:
        lista = _normalizar_vozes(_json_do(await chamar("list_voices", timeout=20)))
    except Exception:
        return _cache["vozes"] or []
    # a voz não diz de qual motor é: herda a licença do motor LIGADO AGORA
    m = await motor_ativo()
    if m:
        for v in lista:
            if not v["motor"]:
                v.update(motor=m["nome"], licenca=m["licenca"], licenca_txt=m["licenca_txt"])
        lista.sort(key=lambda v: ({"ok": 0, "limite": 1, "duvida": 2, "proibido": 3}[v["licenca"]],
                                  v["nome"].lower()))
    # NÃO guardar lista vazia: durante os ~30 s de aquecimento ele responde sem as vozes, e
    # guardar isso deixava a tela dizendo "nenhuma voz" por 2 minutos depois de já estar
    # pronta. Resposta de quem ainda está acordando não é resposta.
    if lista:
        _cache.update(vozes=lista, ate=time.time() + 120)
    return lista


async def idiomas():
    if _cache["idiomas"] is not None and time.time() < _cache["idiomas_ate"]:
        return _cache["idiomas"]
    try:
        d = _json_do(await chamar("list_languages", timeout=20))
    except Exception:
        return _cache["idiomas"] or []
    # Ele devolve {"total": 646, "popular": ["en","es",...], "note": ...} — a lista inteira não
    # vem, e nem precisa: o que interessa é português. A nota dele diz, com todas as letras,
    # que **"pt" significa pt-BR** e que pt-PT é o de Portugal. Por isso pt-BR entra à mão em
    # primeiro lugar: deixar "automático" escolher foi o que fez a voz sair embaralhada por aí.
    if isinstance(d, dict):
        d = d.get("languages") or d.get("popular") or d.get("items") or []
    lista = [{"codigo": "pt", "nome": "Português do Brasil"},
             {"codigo": "pt-PT", "nome": "Português de Portugal"}]
    vistos = {"pt", "pt-pt"}
    for x in d if isinstance(d, list) else []:
        c = x if isinstance(x, str) else (x.get("code") or x.get("id") or x.get("language")) if isinstance(x, dict) else None
        if not c or str(c).lower() in vistos:
            continue
        vistos.add(str(c).lower())
        nome = NOMES_IDIOMA.get(str(c).lower(), x.get("name") if isinstance(x, dict) else None) or str(c)
        lista.append({"codigo": str(c), "nome": str(nome)})
    # mesma coisa: só guarda se veio algo ALÉM dos dois portugueses que a gente põe à mão,
    # senão uma falha de aquecimento congelava a lista curta por 10 minutos.
    if len(lista) > 2:
        _cache.update(idiomas=lista, idiomas_ate=time.time() + 600)
    return lista


# ------------------------------------------------------- a descrição em português vira o que o motor entende
# A tela mostra, ENQUANTO a pessoa escreve, o que dá para entender da descrição. Para o motor vai
# a descrição INTEIRA, como foi escrita: é ele que a transforma na frase que o modelo obedece e
# confere pelo tom se saiu homem ou mulher (voz_motor.py, 30/12/2026).
def _sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "").lower()) if unicodedata.category(c) != "Mn")


_ROTULOS = {"male": "homem", "female": "mulher", "child": "criança", "teenager": "adolescente",
            "young adult": "jovem", "middle-aged": "adulto", "elderly": "idoso",
            "very low pitch": "voz muito grave", "low pitch": "voz grave", "moderate pitch": "voz média",
            "high pitch": "voz aguda", "very high pitch": "voz muito aguda", "whisper": "sussurro"}


def para_o_motor(descricao):
    """(descrição que o motor entende, {quem, idade, timbre, estilo} em português). Sem nada
    reconhecido devolve a descrição como veio — quem escreve em inglês continua sendo atendido."""
    s = " " + re.sub(r"[^a-z0-9]+", " ", _sem_acento(descricao)) + " "
    tem = lambda *pal: any((" " + p + " ") in s for p in pal)
    genero = idade = timbre = estilo = None
    if tem("mulher", "feminina", "feminino", "menina", "moca", "senhora", "garota", "idosa", "velha", "avo materna", "female", "woman", "girl"):
        genero = "female"
    elif tem("homem", "masculina", "masculino", "menino", "rapaz", "senhor", "garoto", "idoso", "velho", "male", "man", "boy"):
        genero = "male"
    m = re.search(r" (\d{1,3}) anos? ", s)
    if m:
        n = int(m.group(1))
        idade = "child" if n < 13 else "teenager" if n < 20 else "young adult" if n < 36 else "middle-aged" if n < 60 else "elderly"
    elif tem("menino", "menina", "crianca", "infantil", "garotinho", "garotinha", "child", "kid"):
        idade = "child"
    elif tem("adolescente", "teenager", "teen"):
        idade = "teenager"
    elif tem("idoso", "idosa", "velho", "velha", "velhinho", "velhinha", "senhor", "senhora", "avo", "vovo", "elderly", "old"):
        idade = "elderly"
    elif tem("adulto", "adulta", "meia idade", "maduro", "madura", "middle aged"):
        idade = "middle-aged"
    elif tem("jovem", "moco", "moca", "rapaz", "garoto", "garota", "young"):
        idade = "young adult"
    if tem("muito grave", "bem grave", "gravissima", "very low"):
        timbre = "very low pitch"
    elif tem("grave", "grossa", "grosso", "profunda", "low pitch", "deep"):
        timbre = "low pitch"
    elif tem("muito aguda", "bem aguda", "muito fina", "very high"):
        timbre = "very high pitch"
    elif tem("aguda", "agudo", "fina", "fininha", "high pitch"):
        timbre = "high pitch"
    elif tem("media", "medio", "moderate"):
        timbre = "moderate pitch"
    if tem("sussurro", "sussurrando", "sussurrada", "cochicho", "whisper"):
        estilo = "whisper"
    achou = [x for x in (genero, idade, timbre, estilo) if x]
    entendeu = {k: _ROTULOS[v] for k, v in (("quem", genero), ("idade", idade), ("timbre", timbre), ("estilo", estilo)) if v}
    return (", ".join(achou) if achou else str(descricao or "").strip()), entendeu


async def descrever(descricao):
    """O que ele entendeu da descrição, em português, ENQUANTO a pessoa escreve."""
    texto, entendeu = para_o_motor(descricao)
    d = _json_do(await chamar("describe_voice", {"description": texto}, timeout=25))
    if not isinstance(d, dict):
        return {"entendeu": entendeu, "ignorou": [], "cru": d}
    if not entendeu:  # veio em inglês ou em palavras que só o motor conhece
        entendeu = {k.lower(): v for k, v in (d.get("attrs") or {}).items() if v and v != "Auto"}
    return {"entendeu": entendeu, "ignorou": [], "cru": d}


async def desenhar(descricao, nome=None, idioma="pt", entrega=None):
    """Cria uma voz a partir de uma descrição escrita. Devolve o profile_id.

    `name` é OBRIGATÓRIO no design_voice (conferido na lista de ferramentas dele em 30/10):
    sem nome ele recusa. Então, se a pessoa não deu nome, a gente inventa um em vez de
    deixar o pedido quebrar na cara dela.
    """
    args = {"description": str(descricao or "").strip(), "name": (nome or "").strip() or "Voz nova", "language": idioma}
    d = _json_do(await chamar("design_voice", args, timeout=180))
    pid = ((d or {}).get("profile_id") or (d or {}).get("id")) if isinstance(d, dict) else None
    if not pid:
        raise RuntimeError("Não entendi a descrição. Diga pelo menos se é homem ou mulher, a idade "
                           "(jovem, adulto, idoso) ou o timbre (voz grave, média, aguda).")
    _cache.update(vozes=None, ate=0.0)
    return str(pid)


# ----------------------------------------------------------------- a referência do clone
# O motor pede **5 a 30 segundos** de fala limpa. Mandar o arquivo inteiro não melhora nada, então
# cortamos para 25 s e preferimos mandar o CAMINHO (`ref_audio_path`): o áudio não viaja dentro do
# pedido. Se ficar fora da pasta combinada, vai em base64, que nesse tamanho cabe.
REF_SEGUNDOS = 25


def _ffmpeg():
    """O ffmpeg do projeto, o do PATH, ou None."""
    perto = Path(__file__).resolve().parent.parent / "_ferramentas" / "ffmpeg" / "bin" / "ffmpeg.exe"
    if perto.is_file():
        return str(perto)
    return shutil.which("ffmpeg")


# ------------------------------------------------------------- conferir a referencia
# 07/11/2026. Antes disso o painel cortava os PRIMEIROS 25 s do arquivo e mandava, sem olhar
# o que tinha dentro. A referencia da YAMI tem musica tocando nos 252 s INTEIROS - zero
# trecho de silencio abaixo de -30 dB em todo o arquivo - e um laco de ~21 s repetido. O
# clone saiu lixo (0 de 4 falas certas, contra 4 de 4 na voz do Cris) e a tela nao disse
# nada: so "Pronto. Ouca um trecho curto".
#
# A licao: nao era o motor, era a referencia. Trocar de motor nao conserta audio com musica.
#
# Agora: antes de clonar, MEDIMOS o arquivo e dizemos o que ha de errado em portugues. E em
# vez de pegar os primeiros 25 s, escolhemos a melhor janela de 25 s do arquivo - a que tem
# mais PAUSAS, porque pausa e o que separa fala de musica: gente respira, trilha nao.
MIN_SEGUNDOS = 5.0          # menos que isso o motor nao tem o que copiar
MAX_SEGUNDOS = 30.0         # a ficha do clone_voice pede 5 a 30; mais nao melhora e estoura o pedido
PAUSAS_MINIMAS = 1          # uma referencia de 25 s de fala de verdade tem ao menos uma pausa


def _ffprobe():
    perto = Path(__file__).resolve().parent.parent / "_ferramentas" / "ffmpeg" / "bin" / "ffprobe.exe"
    if perto.is_file():
        return str(perto)
    return shutil.which("ffprobe")


def _duracao(caminho):
    fp = _ffprobe()
    if not fp:
        return None
    try:
        saida = subprocess.run([fp, "-v", "error", "-show_entries", "format=duration",
                                "-of", "csv=p=0", str(caminho)], capture_output=True, text=True,
                               timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return round(float(saida.strip().splitlines()[0]), 1)
    except Exception:
        return None


# 07/11/2026, MEDIDO: -30 dB / 0,35 s era apertado demais e REPROVOU audio bom. Ele mandou
# uma fala do ElevenLabs de 34 s e deu "0 pausas" - as respiradas da fala sintetica sao mais
# curtas e menos fundas que as de gravacao humana. Nos cinco arquivos que eu tinha:
#
#                                  -30 dB/0,35 s     -35 dB/0,20 s
#   fala do ElevenLabs 33 s             0                14
#   fala do ElevenLabs 10 s             -                 4
#   voz do Cris 258 s                  10                 5
#   voz do Cris, 34 s                   2                 3
#   MUSICA (a YAMI velha) 252 s         0                 0      <- e 0 ate a -50 dB
#
# A -35 dB / 0,20 s a separacao e limpa: fala tem pausa, musica nao tem nenhuma em limiar
# nenhum. A licao: eu calibrei a regra em DOIS arquivos e tratei o resultado como lei.
SILENCIO_DB = -35
SILENCIO_S = 0.20


def _pausas(caminho, inicio=None, duracao=None):
    """Instantes (em segundos) onde comeca uma pausa (SILENCIO_S abaixo de SILENCIO_DB).

    E a medida que tenta separar fala de musica. Fala tem pausa; trilha de fundo nao tem.
    """
    ff = _ffmpeg()
    if not ff:
        return None
    cmd = [ff, "-v", "info"]
    if inicio is not None:
        cmd += ["-ss", str(inicio)]
    if duracao is not None:
        cmd += ["-t", str(duracao)]
    cmd += ["-i", str(caminho),
            "-af", "silencedetect=noise=%ddB:d=%s" % (SILENCIO_DB, SILENCIO_S),
            "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None
    achados = []
    for linha in (r.stderr or "").splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", linha)
        if m:
            try:
                achados.append(round(float(m.group(1)), 2))
            except ValueError:
                pass
    return achados


def melhor_janela(caminho, segundos=None):
    """Onde comeca a melhor janela de `segundos` - a que tem mais pausas.

    Devolve (inicio, pausas_na_janela, pausas_no_arquivo). Sem ffmpeg, devolve (0.0, None, None):
    sem medida nao ha escolha, e tentar com o comeco e melhor que nao tentar.
    """
    segundos = segundos or REF_SEGUNDOS
    dur = _duracao(caminho)
    todas = _pausas(caminho)
    if todas is None or dur is None or dur <= segundos:
        return 0.0, (len(todas) if todas is not None else None), \
               (len(todas) if todas is not None else None)
    # desliza de 5 em 5 s e conta quantas pausas caem dentro; empate fica com a mais ao inicio,
    # que costuma ser onde a pessoa fala com mais calma.
    melhor, quantas = 0.0, -1
    passo = 5.0
    inicio = 0.0
    while inicio + segundos <= dur:
        n = sum(1 for t in todas if inicio < t < inicio + segundos)
        if n > quantas:
            melhor, quantas = inicio, n
        inicio += passo
    return melhor, max(quantas, 0), len(todas)


def conferir_referencia(caminho):
    """Olha o audio ANTES de clonar e diz o que ha de errado, em portugues.

    Devolve dict com: segundos, pausas, trecho (inicio escolhido), veredito
    ('ok' | 'alerta' | 'ruim') e `motivos` - as frases que a tela mostra.
    """
    p = Path(caminho)
    dur = _duracao(p)
    inicio, pausas_janela, pausas_total = melhor_janela(p)
    motivos, veredito = [], "ok"

    if dur is None:
        return {"segundos": None, "pausas": None, "trecho": 0.0, "veredito": "alerta",
                "motivos": ["Não consegui medir o áudio (ffmpeg não encontrado). "
                            "Vou tentar com os primeiros %.0f s." % REF_SEGUNDOS]}

    if dur < MIN_SEGUNDOS:
        veredito = "ruim"
        motivos.append("Áudio de %.1f s. O motor pede ao menos %.0f s de fala — "
                       "com menos ele não tem o que copiar." % (dur, MIN_SEGUNDOS))
    elif dur > MAX_SEGUNDOS:
        motivos.append("O áudio tem %.0f s, e o motor usa no máximo %.0f s. Não há problema: "
                       "eu recorto %.0f s daqui a pouco — mandar o arquivo inteiro não melhora "
                       "o clone e estoura o pedido." % (dur, MAX_SEGUNDOS, REF_SEGUNDOS))

    if pausas_total == 0:
        # 07/11/2026: isto JA FOI "ruim" e travava o botao. Reprovou um audio bom dele, e a
        # conta era minha: regra calibrada em dois arquivos nao manda em quem tem ouvido.
        # Agora avisa e deixa passar - quem decide e ele, olhando o proprio audio.
        veredito = "alerta" if veredito == "ok" else veredito
        motivos.append("Não achei nenhuma pausa em %.0f s. Em geral isso é música ou ruído "
                       "tocando por cima da fala, que estraga o clone — mas se o áudio for "
                       "só a voz, sem trilha, pode clonar: a medida erra em fala muito "
                       "corrida." % dur)
    elif pausas_janela is not None and pausas_janela < PAUSAS_MINIMAS:
        veredito = "alerta" if veredito == "ok" else veredito
        motivos.append("O melhor trecho que achei tem pouca pausa. Se o clone sair embolado, "
                       "grave um pedaço falando mais devagar.")

    if inicio > 0:
        motivos.append("Vou usar os %.0f s a partir de %.0f s — é o trecho com mais pausas, "
                       "não o começo do arquivo." % (REF_SEGUNDOS, inicio))

    if veredito == "ok" and not motivos:
        motivos.append("Áudio bom: %.0f s, %d pausas. Pode clonar." % (dur, pausas_total or 0))

    return {"segundos": dur, "pausas": pausas_total, "pausas_no_trecho": pausas_janela,
            "trecho": round(inicio, 1), "veredito": veredito, "motivos": motivos}


def _recortar_referencia(origem, pasta, inicio=0.0):
    """REF_SEGUNDOS em WAV mono 24 kHz dentro de `pasta`, a partir de `inicio`.

    Sem ffmpeg, devolve o original — melhor tentar com o arquivo inteiro do que não tentar.

    `inicio` vem de `melhor_janela()`: até 07/11/2026 isto pegava sempre os primeiros 25 s,
    e por isso a referência da YAMI (música tocando nos 252 s inteiros) passou direto.
    """
    ff = _ffmpeg()
    if not ff:
        return Path(origem)
    pasta = Path(pasta)
    try:
        pasta.mkdir(parents=True, exist_ok=True)
    except Exception:
        return Path(origem)
    limpo = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(origem).stem)[:40] or "ref"
    destino = pasta / ("%s_%ds_de_%ds.wav" % (limpo, int(REF_SEGUNDOS), int(inicio)))
    cmd = [ff, "-y", "-v", "error"]
    if inicio and inicio > 0:
        cmd += ["-ss", str(inicio)]
    cmd += ["-i", str(origem), "-t", str(REF_SEGUNDOS),
            "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(destino)]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return Path(origem)
    return destino if destino.is_file() and destino.stat().st_size > 1024 else Path(origem)


async def transcrever_referencia(caminho_audio, idioma="pt", base_mcp=None):
    """Descobre o que esta falado no audio de referencia. Devolve o texto, ou "".

    07/11/2026. Ele perguntou: "e quando eu nao sei?" - o campo da transcricao pode ficar em
    branco, mas texto CERTO ajuda o clone. O motor sabe transcrever (`transcribe`), entao a
    pessoa nao precisa saber: o painel descobre.

    ⚠️ Transcreve o MESMO trecho de REF_SEGUNDOS que vai ser clonado, nao o arquivo inteiro.
    Se transcrevesse tudo, o texto descreveria audio que o motor nunca ouve - que e
    exatamente a falha medida em 31/10: transcricao que nao bate com o audio fez a fala sair
    CORTADA PELA METADE. Texto errado e pior que campo vazio, e "certo para outro pedaco" e
    uma forma de errado.
    """
    p = Path(caminho_audio)
    if not p.is_file():
        raise RuntimeError("Nao achei o audio: %s" % p)

    pasta_ref = (Path(base_mcp) / "refs") if base_mcp else p.parent
    laudo = await asyncio.to_thread(conferir_referencia, p)
    curto = await asyncio.to_thread(_recortar_referencia, p, pasta_ref, laudo.get("trecho") or 0.0)

    base = {"language": idioma} if idioma else {}
    vias = []
    if base_mcp:
        try:
            rel = curto.resolve().relative_to(Path(base_mcp).resolve())
            vias.append({"audio_path": str(rel).replace("\\", "/")})
        except ValueError:
            pass
    vias.append({"audio_base64": base64.b64encode(curto.read_bytes()).decode()})

    ultimo = None
    for extra in vias:
        try:
            d = _json_do(await chamar("transcribe", {**base, **extra}, timeout=300))
        except Exception as e:
            ultimo = str(e)
            continue
        if isinstance(d, dict) and d.get("error"):
            ultimo = str(d["error"])[:200]
            continue
        texto = ""
        if isinstance(d, dict):
            texto = str(d.get("text") or d.get("transcript") or d.get("transcription") or "")
        elif isinstance(d, str):
            texto = d
        texto = texto.strip()
        if texto:
            return {"texto": texto, "trecho": laudo.get("trecho") or 0.0,
                    "segundos": REF_SEGUNDOS, "por": "motor"}
        ultimo = "ele respondeu sem texto"

    # O nosso motor não transcreve. Quem ouve é o faster-whisper, se este computador tiver.
    try:
        texto = await asyncio.to_thread(_ouvir_local, curto, idioma or "pt")
    except Exception as e:
        print("[voz] transcricao falhou | motor: %s | local: %s"
              % ((ultimo or "?")[:120], str(e)[:200]), flush=True)
        # A mensagem ENSINA. Quem instalou o pacote hoje nao tem o faster-whisper, e um
        # erro tecnico ("nenhum python com faster-whisper") nao diz a ninguem o que fazer.
        raise RuntimeError(
            "Nao consegui descobrir o texto. Isto precisa do faster-whisper, que nao vem no "
            "pacote. Para ligar, rode uma vez:  pip install faster-whisper  (no Python do "
            "painel). Ele baixa ~464 MB na primeira transcricao. Sem isso, deixe o campo em "
            "branco: o motor se vira sozinho, e esta e a opcao recomendada na duvida.")
    if not texto:
        raise RuntimeError("Nao ouvi palavra nenhuma nesse trecho. Deixe o campo em branco.")
    return {"texto": texto, "trecho": laudo.get("trecho") or 0.0,
            "segundos": REF_SEGUNDOS, "por": "whisper"}


_OUVIR = r"""
import sys, json
from faster_whisper import WhisperModel
m = WhisperModel("small", device="cpu", compute_type="int8")
segs, _ = m.transcribe(sys.argv[1], language=sys.argv[2], beam_size=5)
print(json.dumps({"texto": " ".join(s.text.strip() for s in segs)}, ensure_ascii=False))
"""


def _pythons_com_whisper():
    """Onde procurar o faster-whisper, na ordem.

    07/11/2026: isto comecou chamando `py -3.12` fixo, copiado do `prova_voz.py`. Errado
    para quem INSTALA: `py -3.12` e uma particularidade desta maquina. O certo e tentar PRIMEIRO o python que esta rodando o painel - se a biblioteca
    estiver nele, funciona em qualquer instalacao sem depender de mais nada.
    """
    vias = [sys.executable]
    vias += ["py -3.12", "py -3.11"]   # so para quem ja tinha, como esta maquina
    return vias


def _ouvir_local(arquivo, idioma="pt"):
    """Transcreve com o faster-whisper. Devolve o texto.

    Numa instalacao sem a biblioteca isto FALHA - e tudo bem: quem chama transforma a falha
    em instrucao ("instale assim, ou deixe o campo em branco"), que e honesto e funciona.
    """
    erros = []
    for via in _pythons_com_whisper():
        cmd = (via.split() if " " in via else [via]) + ["-c", _OUVIR, str(arquivo), idioma]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=900,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            erros.append("%s: %s" % (via, e))
            continue
        linhas = [l for l in (r.stdout or "").splitlines() if l.strip().startswith("{")]
        if linhas:
            return json.loads(linhas[-1]).get("texto", "").strip()
        erros.append("%s: %s" % (via, (r.stderr or "").strip()[-120:] or "sem resposta"))
    raise RuntimeError(" | ".join(erros[:2]) or "nenhum python com faster-whisper")


async def clonar(caminho_audio, nome=None, transcricao=None, idioma="pt", entrega=None,
                 base_mcp=None):
    """Clona a voz de um áudio de referência. Devolve o profile_id.

    A transcrição NO IDIOMA CERTO é o que separa clone bom de voz embaralhada: foi assim que
    os dois vídeos de 18 e 19/10 produziram áudio ininteligível — a referência estava marcada
    como inglês. Por isso aqui ela é pedida, não opcional de verdade.

    `base_mcp` é a pasta que o motor recebeu em --base. Com ela, o
    áudio vai por caminho e não por dentro do pedido (ver o comentário do REF_SEGUNDOS).
    """
    p = Path(caminho_audio)
    if not p.is_file():
        raise RuntimeError("Não achei o áudio de referência: %s" % p)

    # 07/11/2026: conferimos o áudio ANTES, para AVISAR — nunca para impedir.
    #
    # Isto já recusou: áudio sem pausa era "ruim" e o botão ficava desligado. Reprovou uma
    # fala boa do ElevenLabs, e o dono cortou o assunto: "tem que deixar ele aceitando a
    # clonagem de voz sem ajustar o áudio original, porque nem todo mundo vai saber disso".
    # Está certo. Uma regra minha calibrada em dois arquivos não pode mandar em quem tem o
    # áudio na mão e ouvido para julgar.
    #
    # Quem recusa é o MOTOR, com o motivo dele, que é verdade. Nós só mostramos o que medimos.
    laudo = await asyncio.to_thread(conferir_referencia, p)
    if laudo.get("veredito") == "ruim":
        print("[voz] clonando mesmo com aviso: %s" % " ".join(laudo.get("motivos") or []),
              flush=True)

    pasta_ref = (Path(base_mcp) / "refs") if base_mcp else p.parent
    curto = await asyncio.to_thread(_recortar_referencia, p, pasta_ref, laudo.get("trecho") or 0.0)

    # Os nomes dos campos vêm da lista de ferramentas dele (30/10): é `ref_text`, não
    # "transcript", e `name` é obrigatório.
    # 28/12/2026: uma voz clonada falou 1 min 28 s de outro assunto no lugar do texto. O dono
    # colou na transcrição o roteiro INTEIRO do áudio (120 s), mas o motor só recebe o trecho
    # recortado de REF_SEGUNDOS. Com texto maior que o áudio, ele "lê" primeiro o que sobrou do
    # roteiro e só depois a frase pedida. Regra: se o áudio foi recortado, a transcrição que a
    # pessoa escreveu não serve mais e NÃO vai (sem texto o clone sai certo, medido em 31/10).
    if transcricao:
        d_orig, d_curto = _duracao(p), _duracao(curto)
        if Path(curto) != p and (d_orig is None or d_curto is None or d_orig > d_curto + 1.0):
            print("[voz] transcrição ignorada: o áudio tem %ss e a referência usa só %ss"
                  % (d_orig, d_curto), flush=True)
            transcricao = None
    base = {"name": (nome or "").strip() or "Voz clonada", "language": idioma}
    if transcricao:
        base["ref_text"] = transcricao
    if entrega:
        base["instruct"] = entrega

    vias = []
    if base_mcp:
        try:
            rel = curto.resolve().relative_to(Path(base_mcp).resolve())
            vias.append(("caminho", {"ref_audio_path": str(rel).replace("\\", "/")}))
        except ValueError:
            pass  # o recorte não ficou dentro da pasta base: só resta o base64
    vias.append(("base64", {"ref_audio_base64": base64.b64encode(curto.read_bytes()).decode()}))

    ultimo = None
    for _via, extra in vias:
        try:
            d = _json_do(await chamar("clone_voice", {**base, **extra}, timeout=300))
        except Exception as e:
            ultimo = str(e)
            continue
        if isinstance(d, dict) and d.get("error"):
            ultimo = str(d["error"])[:200]
            continue
        pid = (d or {}).get("profile_id") if isinstance(d, dict) else None
        if pid:
            _cache.update(vozes=None, ate=0.0)
            return str(pid)
        ultimo = "ele respondeu sem a voz"

    raise RuntimeError("Não consegui clonar: %s. O áudio precisa ser limpo, sem música e sem "
                       "outra pessoa falando junto." % (ultimo or "sem resposta"))


AJUSTES_REAIS = ("speed", "steps")
# MEDIDO em 30/10, um por um, contra o motor rodando:
#   speed    ok   — velocidade da fala
#   steps    ok   — capricho (mais passos, mais tempo de placa)
#   instruct NÃO  — a lista de ferramentas ANUNCIA o campo, mas o generate_speech devolve
#                   400 com ele, mesmo com uma voz escolhida. Ele vale no clone_voice e no
#                   design_voice: a ENTREGA entra na VOZ, não em cada fala.
#   temperature / cfg / top_p — não existem (eu tinha chutado).
# Anunciado não é o mesmo que aceito: o que vale é o que respondeu OK no teste.


async def falar(texto, saida, voz_id=None, idioma="pt", formato="wav", ajustes=None):
    """Gera a fala e salva em `saida`. Devolve {segundos, caminho, demorou}.

    Se a versão instalada recusar algum ajuste por campo desconhecido, repetimos sem eles —
    a narração sair sem o ajuste fino é melhor do que não sair.
    """
    texto = (texto or "").strip()
    if not texto:
        raise RuntimeError("Sem texto para falar.")
    base = {"text": texto, "format": formato}
    if voz_id:
        base["profile_id"] = voz_id
    if idioma:
        base["language"] = idioma
    extras = {k: v for k, v in (ajustes or {}).items()
              if k in AJUSTES_REAIS and v not in (None, "")}

    async with _vez:  # uma geração por vez
        t0 = time.time()
        try:
            res = await chamar("generate_speech", {**base, **extras}, timeout=TEMPO_FALA)
        except RuntimeError as e:
            # Ele recusa campo desconhecido com um "400 Bad Request" seco, sem dizer qual.
            # Por isso a repetição vale para QUALQUER recusa quando havia extras: a narração
            # sair sem o ajuste fino é melhor do que não sair.
            if not extras:
                raise
            res = await chamar("generate_speech", base, timeout=TEMPO_FALA)
        demorou = time.time() - t0

    dados, url = _audio_do(res)
    if dados is None and url:
        endereco = url if url.startswith("http") else URL.rstrip("/") + "/" + url.lstrip("/")
        async with aiohttp.ClientSession() as ses:
            async with ses.get(endereco, timeout=aiohttp.ClientTimeout(total=120)) as r:
                dados = await r.read()
    if not dados:
        raise RuntimeError("A voz local respondeu, mas sem áudio. Tente de novo.")
    p = Path(saida)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(dados)
    return {"caminho": str(p), "bytes": len(dados), "demorou": round(demorou, 1),
            "segundos": _duracao_wav(dados)}


async def transcrever(caminho_audio, idioma="pt"):
    """Ouve um áudio e devolve o texto. É com isto que a gente confere a própria voz.

    Manda o áudio em base64 e NÃO pelo caminho: por caminho ele exige uma pasta configurada
    no servidor (`--base`) e, sem ela, responde um ERRO que parece
    transcrição vazia. Foi assim que a primeira prova acusou "1 de 68 palavras" num áudio
    que estava perfeito — verificador que mente é pior que verificador nenhum.
    """
    p = Path(caminho_audio)
    if not p.is_file():
        raise RuntimeError("Não achei o áudio: %s" % p)
    d = _json_do(await chamar("transcribe", {
        "audio_base64": base64.b64encode(p.read_bytes()).decode(),
        "language": idioma}, timeout=300))
    if isinstance(d, dict):
        if d.get("error"):
            raise RuntimeError(str(d["error"])[:300])
        return str(d.get("text") or d.get("transcript") or d.get("result") or "").strip()
    return str(d or "").strip()


def _duracao_wav(dados):
    """Duração do WAV lendo o cabeçalho — sem ffmpeg, sem biblioteca.

    É este número que importa para a narração: a conta de "13,2 letras por segundo" é
    estimativa, e só o áudio gerado confirma onde cada fala cai de verdade.
    """
    try:
        if dados[:4] != b"RIFF" or dados[8:12] != b"WAVE":
            return None
        i, taxa, bloco = 12, None, None
        while i + 8 <= len(dados):
            pedaco, tam = dados[i:i + 4], int.from_bytes(dados[i + 4:i + 8], "little")
            corpo = dados[i + 8:i + 8 + tam]
            if pedaco == b"fmt " and len(corpo) >= 16:
                taxa = int.from_bytes(corpo[4:8], "little")
                bloco = int.from_bytes(corpo[12:14], "little")
            elif pedaco == b"data" and taxa and bloco:
                return round(tam / (taxa * bloco), 2)
            i += 8 + tam + (tam % 2)
    except Exception:
        pass
    return None
