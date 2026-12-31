r"""O que esta maquina ainda precisa de FORA para o estudio funcionar inteiro.

14/11/2026, regra do dono: "tudo que eu tiver que criar conta, baixar, tem que estar na
pagina inicial, tem que mostrar o passo a passo. A pessoa vai instalar na casa dela, e se
ela tiver problema, nao vale."

Ate aqui dois pre-requisitos so existiam num manual (INSTALAR.md):

  ffmpeg        o painel usa para converter audio e video que a pessoa envia. Sem ele,
                enviar um MP3 ou um video respondia "o ffmpeg nao foi encontrado".
  voz local     o motor da VOZ (narracao). Desde 30/12/2026 e nosso (voz_motor.py) com o
                VoxCPM 2: o botao baixa as bibliotecas e o modelo e monta tudo sozinho.

Este modulo baixa os dois pelo botao da tela, cada um numa versao FIXA e conferindo o
SHA-256 que o GitHub publica - sao programas, e programa baixado nao se roda sem conferir.

  - o ffmpeg e so descompactado dentro da pasta do estudio (_ferramentas\ffmpeg\bin): nao
    mexe no PATH do Windows nem pede administrador;
  - a voz local fica inteira em <disco das IAs>\voz_local, em versoes FECHADAS (pasta
    voz_travas), cada arquivo conferido por SHA-256. Nada vai para o C: nem para o PATH.

Nenhum dos dois vai dentro do instalador do Forja: o ffmpeg tem 118 MB e a voz perto de 8 GB,
e nem todo mundo quer voz.
"""
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent
FFMPEG_DIR = RAIZ / "_ferramentas" / "ffmpeg" / "bin"
BAIXADOS = RAIZ / "_baixados"

# Versoes FIXAS. Trocar e trocar os quatro campos, e testar.
FFMPEG = {
    "nome": "ffmpeg-2026-11-09-git-16a345b022-essentials_build.zip",
    "url": ("https://github.com/GyanD/codexffmpeg/releases/download/2026-11-09-git-16a345b022/"
            "ffmpeg-2026-11-09-git-16a345b022-essentials_build.zip"),
    "bytes": 117769418,
    "sha256": "eb2e1e721ae0a160b244a33d1284d5e0e98f30b00910d4a662d02ca68c0c3cb3",
}
# A voz local (VoxCPM 2). "pasta" quem preenche e o server.py (o disco das IAs).
VOZ = {
    "pasta": None,
    "montador": {       # o uv monta o ambiente Python da voz; e um arquivo so
        "nome": "uv-x86_64-pc-windows-msvc.zip", "bytes": 15809813,
        "url": "https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip",
        "sha256": "4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f",
    },
    # O site do PyTorch repete bibliotecas comuns SEM assinatura: de la so vem o torch.
    "travas": [("trava_torch.txt", "https://download.pytorch.org/whl/cu128"),
               ("trava_bibliotecas.txt", "https://pypi.org/simple")],
    "bytes_bibliotecas": 3040000000,    # o que se baixa; no disco viram ~4,97 GB
    "disco_bibliotecas": 4970000000,
}
VOZ_TRAVAS = AQUI / "voz_travas"

# A IA de texto: o llama.cpp oficial (b10964) + os tres arquivos de modelo. Tudo com o
# SHA-256 publicado. "pasta_modelos" quem preenche e o server.py (o disco das IAs).
_LLAMA = "https://github.com/ggml-org/llama.cpp/releases/download/b10964/"
_HF = "https://huggingface.co/unsloth/"
LLAMA_DIR = RAIZ / "_ferramentas" / "llama.cpp"
TEXTO = {
    "pasta_modelos": None,
    "programas": [      # (arquivo, para qual subpasta, bytes, sha256)
        {"nome": "llama-b10964-bin-win-cpu-x64.zip", "para": "cpu", "bytes": 18427629,
         "sha256": "917f39c076402c421224824607397af20f53625a60defc20e8dd22446bf4c5d7"},
        {"nome": "llama-b10964-bin-win-cuda-13.3-x64.zip", "para": "gpu", "bytes": 149703589,
         "sha256": "cd63ae76ad78a1540aa0f30f6c6284bab14c146d99a58f70c3f0a38cb9c62351"},
        {"nome": "cudart-llama-bin-win-cuda-13.3-x64.zip", "para": "gpu", "bytes": 390970417,
         "sha256": "1462a050eb4c684921ba51dcc4cc488a036674c3e73e9945ee705b854808d03e"},
    ],
    "modelos": [
        {"nome": "mmproj-F16.gguf", "pasta": "qwen3.5-9b", "bytes": 918166080,
         "url": _HF + "Qwen3.5-9B-GGUF/resolve/main/mmproj-F16.gguf",
         "sha256": "f70dc3509053962b0d0d3ee8a7eacebf5d60aa560cad78254ae8698516ae029f"},
        {"nome": "Qwen3.5-9B-UD-Q4_K_XL.gguf", "pasta": "qwen3.5-9b", "bytes": 5966095584,
         "url": _HF + "Qwen3.5-9B-GGUF/resolve/main/Qwen3.5-9B-UD-Q4_K_XL.gguf",
         "sha256": "6f5d30666c2d8ae16a306e616d95341dcf3cc46810df84d7e6f5a7d1e4c1b293"},
        {"nome": "Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf", "pasta": "qwen3.6-35b-a3b", "bytes": 13211155424,
         "url": _HF + "Qwen3.6-35B-A3B-GGUF/resolve/main/Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf",
         "sha256": "9c964e657212fea1f24905dd7b0a89b82fd807d19fab0b41da14251b07b88fbe"},
    ],
}
for _p in TEXTO["programas"]:
    _p["url"] = _LLAMA + _p["nome"]

_base = 0       # bytes ja contados dos arquivos anteriores (instalacao com varios arquivos)
_trava = threading.Lock()
_estado = {"id": None, "fase": None, "baixados": 0, "total": 0, "erro": None, "erro_de": None,
           "pronto": None}
_parar = False


class _Parado(Exception):
    pass


# ----------------------------------------------------------------------------- consultas
def ffmpeg_onde():
    """O caminho do ffmpeg que o painel vai usar, ou None."""
    proprio = FFMPEG_DIR / "ffmpeg.exe"
    if proprio.is_file():
        return str(proprio)
    return shutil.which("ffmpeg")


def ativar_ffmpeg():
    """Poe o ffmpeg DO ESTUDIO na frente do PATH deste processo (nao no do Windows).

    O painel chama "ffmpeg" pelo nome. Sem isto, ter o arquivo na pasta do estudio nao
    adiantava nada: so o PATH do Windows era olhado.
    """
    if (FFMPEG_DIR / "ffmpeg.exe").is_file():
        atual = os.environ.get("PATH", "")
        if str(FFMPEG_DIR).lower() not in atual.lower():
            os.environ["PATH"] = str(FFMPEG_DIR) + os.pathsep + atual
        return True
    return False


def progresso():
    with _trava:
        return dict(_estado)


def _fase(**mais):
    with _trava:
        _estado.update(mais)


# -------------------------------------------------------------------------------- baixar
def _baixar(info, destino):
    """Baixa com retomada e confere tamanho e SHA-256. O pedaco baixado fica se parar."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    parte = Path(str(destino) + ".baixando")
    ja = parte.stat().st_size if parte.is_file() else 0
    if ja > info["bytes"]:
        parte.unlink()
        ja = 0
    if ja < info["bytes"]:
        pedido = urllib.request.Request(info["url"], headers={"User-Agent": "forja-studio"})
        if ja:
            pedido.add_header("Range", f"bytes={ja}-")
        try:
            r = urllib.request.urlopen(pedido, timeout=60)
        except urllib.error.HTTPError as e:
            raise OSError(f"O servidor respondeu {e.code} ao baixar {info['nome']}.") from e
        with r:
            if ja and r.status != 206:
                ja = 0
            with open(parte, "ab" if ja else "wb") as f:
                feito = ja
                while True:
                    if _parar:
                        raise _Parado()
                    bloco = r.read(1024 * 256)
                    if not bloco:
                        break
                    f.write(bloco)
                    feito += len(bloco)
                    with _trava:
                        _estado["baixados"] = _base + feito
    if parte.stat().st_size != info["bytes"]:
        raise OSError(f"O download de {info['nome']} veio incompleto. Clique de novo: ele "
                      "continua de onde parou.")
    _fase(fase="conferindo")
    if _parar:
        raise _Parado()
    h = hashlib.sha256()
    with open(parte, "rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024 * 4), b""):
            h.update(bloco)
    if h.hexdigest() != info["sha256"]:
        parte.unlink(missing_ok=True)
        raise OSError(f"O arquivo {info['nome']} NAO confere com a assinatura publicada. "
                      "Apaguei por seguranca. Tente de novo.")
    parte.replace(destino)


def _instalar_ffmpeg():
    zip_local = BAIXADOS / FFMPEG["nome"]
    if not zip_local.is_file():
        _baixar(FFMPEG, zip_local)
    _fase(fase="descompactando")
    FFMPEG_DIR.mkdir(parents=True, exist_ok=True)
    quero = {"ffmpeg.exe", "ffprobe.exe"}
    with zipfile.ZipFile(zip_local) as z:
        for item in z.infolist():
            nome = item.filename.replace("\\", "/").rsplit("/", 1)[-1]
            if nome in quero and "/bin/" in "/" + item.filename.replace("\\", "/"):
                with z.open(item) as origem, open(FFMPEG_DIR / nome, "wb") as f:
                    shutil.copyfileobj(origem, f)
                quero.discard(nome)
    if quero:
        raise OSError("O pacote do ffmpeg veio sem " + ", ".join(sorted(quero)) + ".")
    zip_local.unlink(missing_ok=True)       # 118 MB a menos; os dois .exe ja estao no lugar
    ativar_ffmpeg()
    return "O ffmpeg esta instalado na pasta do estudio."


def _voz_modelo():
    return json.loads((VOZ_TRAVAS / "trava_modelo.json").read_text(encoding="utf-8"))


def _voz_selo():
    """Muda quando as versoes travadas mudam: ai o ambiente e atualizado."""
    h = hashlib.sha256()
    for nome, _ in VOZ["travas"]:
        h.update((VOZ_TRAVAS / nome).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def _voz_ambiente_pronto(pasta):
    marca = pasta / "ambiente" / ".pronto"
    try:
        return (pasta / "ambiente" / "Scripts" / "python.exe").is_file() and marca.read_text() == _voz_selo()
    except OSError:
        return False


def voz_falta():
    """(bytes que ainda faltam baixar, o que falta) da voz local."""
    pasta = Path(VOZ["pasta"]) if VOZ["pasta"] else None
    falta, nomes = 0, []
    if not (pasta and _voz_ambiente_pronto(pasta)):
        falta += VOZ["montador"]["bytes"] + VOZ["bytes_bibliotecas"]
        nomes.append("bibliotecas")
    for a in _voz_modelo()["arquivos"]:
        arq = pasta / "modelo" / a["nome"] if pasta else None
        if not (arq and arq.is_file() and arq.stat().st_size == a["bytes"]):
            falta += a["bytes"]
            nomes.append(a["nome"])
    return falta, nomes


def _tamanho(pasta):
    n = 0
    for raiz, _, arqs in os.walk(pasta):
        for a in arqs:
            try:
                n += os.path.getsize(os.path.join(raiz, a))
            except OSError:
                pass
    return n


def _voz_rodar(comando, amb, medir=None):
    """Roda o montador mostrando o andamento e obedecendo ao botao de parar."""
    tmp = Path(amb["TMP"])
    with open(tmp / "montador.log", "w", encoding="utf-8", errors="replace") as log:
        proc = subprocess.Popen(comando, env=amb, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        while proc.poll() is None:
            for _ in range(8):
                if _parar:
                    proc.terminate()
                    proc.wait(20)
                    raise _Parado()
                if proc.poll() is not None:
                    break
                time.sleep(0.5)
            if medir:           # o montador nao diz quanto baixou: medimos a pasta crescendo
                parte = min(0.99, _tamanho(tmp) / VOZ["disco_bibliotecas"])
                _fase(baixados=_base + int(parte * VOZ["bytes_bibliotecas"]))
    if proc.returncode:
        fim = (tmp / "montador.log").read_text(encoding="utf-8", errors="replace").strip()[-400:]
        raise OSError("Nao consegui montar a voz local. Tente de novo: continua de onde parou. (%s)" % fim)


def _voz_copia_local(arq):
    """O modelo pode ja estar neste computador (baixado por outro programa): copiar poupa 5 GB."""
    pastas = [os.environ.get("HF_HOME") and Path(os.environ["HF_HOME"]) / "hub",
              Path.home() / ".cache" / "huggingface" / "hub",
              os.environ.get("LOCALAPPDATA") and Path(os.environ["LOCALAPPDATA"]) / "OmniVoice" / "hf_cache"]
    for p in pastas:
        try:
            for s in (Path(p) / "models--openbmb--VoxCPM2" / "snapshots").iterdir() if p else ():
                c = s / arq["nome"]
                if c.is_file() and c.stat().st_size == arq["bytes"]:
                    return c
        except OSError:
            continue
    return None


def _instalar_voz():
    global _base
    if not VOZ["pasta"]:
        raise OSError("Nao sei em que disco por a voz local.")
    pasta = Path(VOZ["pasta"])
    pasta.mkdir(parents=True, exist_ok=True)
    falta, nomes = voz_falta()
    precisa = falta * 1.4 + 1024 ** 3
    livre = shutil.disk_usage(pasta).free
    if livre < precisa:
        raise OSError("Faltam %.1f GB livres em %s para a voz local. Libere espaco ou escolha outro disco em "
                      "\"IAs aprovadas\"." % ((precisa - livre) / 1024 ** 3, pasta.anchor))
    py, tmp = pasta / "ambiente" / "Scripts" / "python.exe", pasta / "temporario"
    _base = 0
    if "bibliotecas" in nomes:
        tmp.mkdir(exist_ok=True)
        uv, m = pasta / "montador" / "uv.exe", VOZ["montador"]
        if not uv.is_file():
            _fase(fase="baixando", arquivo="montador")
            _baixar(m, uv.parent / m["nome"])
            with zipfile.ZipFile(uv.parent / m["nome"]) as z:
                dentro = next(n for n in z.namelist() if n.rsplit("/", 1)[-1] == "uv.exe")
                uv.write_bytes(z.read(dentro))
            (uv.parent / m["nome"]).unlink(missing_ok=True)
        _base += m["bytes"]
        # Nenhuma configuracao de Python da pessoa interfere, e nada sai desta pasta.
        amb = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("UV_", "PIP_", "PYTHON", "VIRTUAL_ENV", "CONDA"))}
        amb.update(UV_CACHE_DIR=str(tmp / "cache"), UV_PYTHON_INSTALL_DIR=str(pasta / "python"), TMP=str(tmp),
                   TEMP=str(tmp), UV_NO_CONFIG="1", UV_PYTHON_PREFERENCE="only-managed", UV_LINK_MODE="hardlink",
                   UV_PYTHON_INSTALL_BIN="0", UV_PYTHON_INSTALL_REGISTRY="0", UV_NO_PROGRESS="1",
                   UV_HTTP_TIMEOUT="120")
        _fase(fase="baixando", arquivo="bibliotecas da voz")
        if not py.is_file():
            _voz_rodar([str(uv), "venv", str(pasta / "ambiente"), "--python", "3.11", "--allow-existing"], amb)
        for nome, indice in VOZ["travas"]:
            _voz_rodar([str(uv), "pip", "install", "--python", str(py), "--require-hashes", "--no-deps",
                        "--index-url", indice, "-r", str(VOZ_TRAVAS / nome)], amb, medir=True)
        _fase(fase="configurando")
        _voz_rodar([str(py), "-I", "-X", "utf8", "-c", "import torch, voxcpm, librosa, soundfile"], amb)
        (pasta / "ambiente" / ".pronto").write_text(_voz_selo())
        _base += VOZ["bytes_bibliotecas"]
    ficha = _voz_modelo()
    for a in ficha["arquivos"]:
        if a["nome"] not in nomes:
            continue
        _fase(fase="baixando", arquivo=a["nome"], baixados=_base)
        destino = pasta / "modelo" / a["nome"]
        destino.parent.mkdir(parents=True, exist_ok=True)
        info = dict(a, url="https://huggingface.co/%s/resolve/%s/%s" % (ficha["repo"], ficha["revisao"], a["nome"]))
        copia, parte = _voz_copia_local(a), Path(str(destino) + ".baixando")
        if copia and not parte.is_file():
            try:
                shutil.copyfile(copia, parte)
                _baixar(info, destino)          # ja completo: aqui so confere a assinatura
            except OSError:
                parte.unlink(missing_ok=True)
        if not destino.is_file():
            _baixar(info, destino)
        _base += a["bytes"]
    (pasta / "instalada.json").write_text(json.dumps({"quando": time.strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
    _fase(fase="configurando", arquivo="limpando os temporarios")
    shutil.rmtree(tmp, ignore_errors=True)      # so a pasta que este instalador criou
    return "A voz local esta instalada. Na aba Narracao, clique em Ligar a voz local."


def texto_falta():
    """(bytes que ainda faltam baixar, lista do que falta) da IA de texto."""
    falta, nomes = 0, []
    for p in TEXTO["programas"]:
        marca = "llama-server.exe" if p["nome"].startswith("llama-") else "cudart64_13.dll"
        if not (LLAMA_DIR / p["para"] / marca).is_file():
            falta += p["bytes"]
            nomes.append(p["nome"])
    pasta = TEXTO["pasta_modelos"]
    for m in TEXTO["modelos"]:
        arq = Path(pasta) / m["pasta"] / m["nome"] if pasta else None
        if not (arq and arq.is_file() and arq.stat().st_size == m["bytes"]):
            falta += m["bytes"]
            nomes.append(m["nome"])
    return falta, nomes


def _instalar_texto():
    global _base
    pasta = TEXTO["pasta_modelos"]
    if not pasta:
        raise OSError("Nao sei em que disco por os modelos de texto.")
    pasta = Path(pasta)
    falta, nomes = texto_falta()
    pasta.mkdir(parents=True, exist_ok=True)
    # o que ja esta pela metade conta a favor: nao precisa de espaco de novo
    meio = sum(f.stat().st_size for f in pasta.rglob("*.baixando"))
    livre = shutil.disk_usage(pasta).free
    if livre < falta - meio + 2 * 1024 ** 3:
        raise OSError("Faltam %.1f GB livres em %s para a IA de texto (precisa de %.1f GB). "
                      "Libere espaco ou escolha outro disco em \"IAs aprovadas\"."
                      % ((falta - meio + 2 * 1024 ** 3 - livre) / 1024 ** 3, pasta.anchor,
                         (falta - meio) / 1024 ** 3))
    _base = 0
    for p in TEXTO["programas"]:
        if p["nome"] not in nomes:
            continue
        _fase(fase="baixando", arquivo=p["nome"])
        zip_local = BAIXADOS / p["nome"]
        _baixar(p, zip_local)
        _fase(fase="descompactando")
        destino = LLAMA_DIR / p["para"]
        destino.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_local) as z:
            for item in z.infolist():       # os pacotes sao planos; nada de subpasta nem ".."
                nome = item.filename.replace("\\", "/").rsplit("/", 1)[-1]
                if not nome or item.is_dir():
                    continue
                with z.open(item) as origem, open(destino / nome, "wb") as f:
                    shutil.copyfileobj(origem, f)
        zip_local.unlink(missing_ok=True)
        _base += p["bytes"]
    for m in TEXTO["modelos"]:
        if m["nome"] not in nomes:
            continue
        _fase(fase="baixando", arquivo=m["nome"])
        _baixar(m, pasta / m["pasta"] / m["nome"])
        _base += m["bytes"]
    _fase(fase="configurando")
    import texto                    # so aqui: o texto.py puxa o aiohttp
    if not texto.escrever_ini():
        raise OSError("Baixei tudo, mas nao consegui gravar a configuracao dos modelos.")
    return "A IA de texto esta instalada. Ela liga sozinha quando voce pedir um texto."


_COMO = {"ffmpeg": (_instalar_ffmpeg, FFMPEG), "voz": (_instalar_voz, None),
         "texto": (_instalar_texto, None)}


def _trabalhar(qual):
    global _parar
    try:
        recado = _COMO[qual][0]()
        _fase(id=None, fase=None, erro=None, erro_de=None, pronto={"id": qual, "recado": recado,
                                                                  "quando": time.time()})
    except _Parado:
        _fase(id=None, fase=None, erro="Download parado. O que ja baixou fica guardado.", erro_de=qual)
    except Exception as exc:            # toda falha vira frase na tela, nunca silencio
        _fase(id=None, fase=None, erro=str(exc), erro_de=qual)
    finally:
        _parar = False


def instalar(qual):
    """Comeca em segundo plano. Devolve (comecou, recado)."""
    global _parar
    if qual not in _COMO:
        return False, "Nao sei instalar isso."
    if os.name != "nt":
        return False, "Esta instalacao automatica so existe no Windows."
    with _trava:
        if _estado["id"]:
            return False, "Ja ha um download em andamento. Espere terminar."
        total = {"texto": texto_falta, "voz": voz_falta}[qual]()[0] if qual in ("texto", "voz") else _COMO[qual][1]["bytes"]
        _estado.update({"id": qual, "fase": "baixando", "baixados": 0, "arquivo": None,
                        "total": total, "erro": None, "erro_de": None, "pronto": None})
    global _base
    _base = 0
    _parar = False
    threading.Thread(target=_trabalhar, args=(qual,), daemon=True).start()
    return True, "Comecando a baixar."


def parar():
    global _parar
    _parar = True
    return True
