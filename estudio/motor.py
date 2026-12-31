r"""Instala o MOTOR (a ComfyUI) sozinho, no disco que a pessoa escolheu.

13/11/2026. Ate aqui o instalador .exe punha o painel e parava: a ComfyUI era o "Passo 0"
do manual - baixar um .7z no GitHub, descompactar na pasta certa, instalar dois
complementos pelo Manager. Quem nao tem IA de codigo para fazer isso por ele parava ali.

O que este modulo faz, nesta ordem:

 1. baixa a ComfyUI portatil OFICIAL, numa versao FIXA (a mesma em que os workflows do
    pacote foram testados), com retomada se a internet cair;
 2. confere o tamanho e a assinatura SHA-256 que o proprio GitHub publica - o arquivo tem
    um Python inteiro dentro, e programa baixado nao se roda sem conferir;
 3. descompacta com o `tar.exe` do Windows ou, se o dele nao souber ler o arquivo (Windows
    mais antigo), com o 7zr.exe oficial do 7-Zip, que o painel baixa sozinho (0,6 MB);
 4. poe os 2 complementos que os workflows usam, cada um FIXADO num commit;
 5. instala a unica biblioteca que eles pedem (`gguf`), no Python da propria ComfyUI.

POR QUE VERSAO FIXA e nao "a mais nova": a ComfyUI sai nova quase toda semana, e workflow
que rodava numa pode parar na seguinte. A linha de partida do painel usa opcoes
(--use-ck-attention, --fast fp16_accumulation) que precisam existir na versao instalada -
conferido que existem na v0.46.0. Trocar a versao e trocar AS TRES constantes de cima,
e testar.

O que NAO faz: nao baixa modelo nenhum (isso e o ias.py), e nao escolhe a pasta (isso vem
do server.py, que sabe o disco que a pessoa escolheu).
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

# ------------------------------------------------------------------ o que e instalado
VERSAO = "v0.46.0"
ARQUIVO = "ComfyUI_windows_portable_nvidia.7z"
URL = f"https://github.com/Comfy-Org/ComfyUI/releases/download/{VERSAO}/{ARQUIVO}"
BYTES = 2085169944
SHA256 = "6a5255c7ec01fdc54bdbd8e4507073cf6acda2fbeea74ae1829a50681af5fac6"

# Os 2 complementos que os workflows do pacote usam (medido em 06/11/2026: de 78 tipos de
# no, 73 sao da ComfyUI de fabrica e os outros 5 vem destes dois). Fixados no commit do
# estudio de origem - "main" muda sem avisar.
COMPLEMENTOS = (
    ("ComfyUI-Easy-Media", "https://github.com/yolain/ComfyUI-Easy-Media",
     "f91dcda4b584a471454bc7fdc04f1380e833e029"),
    ("ComfyUI-GGUF", "https://github.com/city96/ComfyUI-GGUF",
     "6ea2651e7df66d7585f6ffee804b20e92fb38b8a"),
)
BIBLIOTECAS = ("gguf>=0.13.0",)

# 31/12/2026: num cliente o tar do Windows respondeu "LZMA codec is unsupported": o Windows mais
# antigo tem o tar, mas sem o formato do .7z. Ai entra o descompactador oficial do 7-Zip, que e um
# arquivo so, em versao FIXA e conferido pela assinatura publicada.
SETEZIP = {
    "url": "https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe",
    "bytes": 600064,
    "sha256": "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc",
}
SETEZIP_EXE = Path(__file__).resolve().parent.parent / "_ferramentas" / "7zip" / "7zr.exe"

PRECISA_GB = 12          # 1,8 do .7z + ~6 descompactado + folga para o pip e os temporarios
PASTA = "ComfyUI_windows_portable"

# Os nos que SAO NOSSOS e viajam dentro do pacote (estudio/nos/<nome>/). Nao ha o que baixar:
# e so copiar para a custom_nodes da ComfyUI. Hoje e um so, o `fz_score_guard`, que a musica
# do YuE2 usa para conferir a partitura antes de sintetizar (ver nos_do_pacote, la embaixo).
NOS = Path(__file__).resolve().parent / "nos"

_trava = threading.Lock()
_estado = {"fase": None, "baixados": 0, "total": BYTES, "erro": None, "comecou": None}
_parar = False


class _Parado(Exception):
    pass


# ---------------------------------------------------------------------------- consultas
def instalado(base):
    p = Path(base) / PASTA / "ComfyUI" / "main.py"
    try:        # vazio = descompactacao que falhou no meio, nao e motor instalado
        return p.is_file() and p.stat().st_size > 0
    except OSError:
        return False


def progresso():
    with _trava:
        return dict(_estado)


def _fase(nome, **mais):
    with _trava:
        _estado.update({"fase": nome, **mais})


def _tar():
    """O tar DO WINDOWS. O do Git (GNU tar) nao le .7z, e pode estar na frente no PATH."""
    p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    return p if p.is_file() else None


def _tar_le_7z(tar):
    """O tar deste Windows sabe LZMA? Ele mesmo diz, na linha da versao."""
    try:
        r = subprocess.run([str(tar), "--version"], capture_output=True, text=True, errors="replace",
                           timeout=30, creationflags=0x08000000 if os.name == "nt" else 0)
        return "liblzma" in r.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return False


# ------------------------------------------------------------------------------ baixar
def _baixar(url, destino, total=None, com_progresso=False):
    """Baixa com retomada. O pedaco ja baixado FICA se parar: continua de onde estava."""
    parte = Path(str(destino) + ".baixando")
    ja = parte.stat().st_size if parte.is_file() else 0
    if total and ja > total:                 # sobra de outra versao: recomeca
        parte.unlink()
        ja = 0
    pedido = urllib.request.Request(url, headers={"User-Agent": "forja-studio"})
    if ja:
        pedido.add_header("Range", f"bytes={ja}-")
    try:
        r = urllib.request.urlopen(pedido, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416 and total and ja == total:      # ja estava inteiro
            parte.replace(destino)
            return
        raise OSError(f"O servidor respondeu {e.code} ao baixar {Path(url).name}.") from e
    with r:
        if ja and r.status != 206:           # o servidor ignorou a retomada: comeca do zero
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
                if com_progresso:
                    with _trava:
                        _estado["baixados"] = feito
    if total and parte.stat().st_size != total:
        raise OSError(f"O download de {Path(url).name} veio com {parte.stat().st_size} bytes "
                      f"e deviam ser {total}. Tente de novo: ele continua de onde parou.")
    parte.replace(destino)


def _conferir_assinatura(arquivo):
    h = hashlib.sha256()
    with open(arquivo, "rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024 * 4), b""):
            if _parar:
                raise _Parado()
            h.update(bloco)
    if h.hexdigest() != SHA256:
        arquivo.unlink(missing_ok=True)
        raise OSError("A ComfyUI baixada NAO confere com a assinatura publicada pelo GitHub. "
                      "Apaguei o arquivo por seguranca. Tente de novo.")


# ------------------------------------------------------------------------ descompactar
def _setezip():
    """O 7zr.exe oficial, baixado uma vez so e conferido SEMPRE antes de rodar."""
    def confere():
        return SETEZIP_EXE.is_file() and hashlib.sha256(SETEZIP_EXE.read_bytes()).hexdigest() == SETEZIP["sha256"]
    if not confere():
        SETEZIP_EXE.parent.mkdir(parents=True, exist_ok=True)
        SETEZIP_EXE.unlink(missing_ok=True)
        _baixar(SETEZIP["url"], SETEZIP_EXE, SETEZIP["bytes"])
        if not confere():
            SETEZIP_EXE.unlink(missing_ok=True)
            raise OSError("o descompactador baixado nao confere com a assinatura publicada; apaguei por seguranca")
    return SETEZIP_EXE


def _descompactar(arquivo, base):
    def rodar(comando):
        r = subprocess.run(comando, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        if r.returncode == 0 and instalado(base):
            return None
        return (r.stderr or r.stdout or "").strip()[-300:] or f"codigo {r.returncode}"

    tar = _tar()
    if tar and _tar_le_7z(tar) and rodar([str(tar), "-xf", str(arquivo), "-C", str(base)]) is None:
        return
    # Windows sem tar, tar sem LZMA, ou tar que falhou no meio: o 7-Zip refaz por cima (-y)
    try:
        erro = rodar([str(_setezip()), "x", str(arquivo), "-o" + str(base), "-y", "-bso0", "-bsp0"])
    except OSError as e:
        erro = str(e)
    if erro:
        raise OSError("Nao consegui descompactar a ComfyUI. O arquivo baixado continua guardado: confira se ha "
                      f"espaco no disco e se o antivirus nao bloqueou, e clique de novo. ({erro})")


def _complemento(nome, repo, commit, base):
    destino = Path(base) / PASTA / "ComfyUI" / "custom_nodes" / nome
    if destino.is_dir() and any(destino.iterdir()):
        return
    zip_local = Path(base) / f"_{nome}.zip"
    _baixar(f"{repo}/archive/{commit}.zip", zip_local)
    try:
        with zipfile.ZipFile(zip_local) as z:
            raiz = z.namelist()[0].split("/")[0] + "/"      # o zip vem com <nome>-<commit>/
            for item in z.infolist():
                if not item.filename.startswith(raiz):
                    continue
                rel = item.filename[len(raiz):]
                if not rel:
                    continue
                alvo = (destino / rel).resolve()
                if destino.resolve() not in alvo.parents and alvo != destino.resolve():
                    raise OSError(f"O complemento {nome} tem um caminho estranho dentro do zip.")
                if item.is_dir():
                    alvo.mkdir(parents=True, exist_ok=True)
                else:
                    alvo.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(item) as origem, open(alvo, "wb") as f:
                        shutil.copyfileobj(origem, f)
    finally:
        zip_local.unlink(missing_ok=True)


def _bibliotecas(base):
    py = Path(base) / PASTA / "python_embeded" / "python.exe"
    r = subprocess.run([str(py), "-s", "-m", "pip", "install", *BIBLIOTECAS,
                        "--no-warn-script-location", "--disable-pip-version-check", "-q"],
                       capture_output=True, text=True, errors="replace",
                       creationflags=0x08000000 if os.name == "nt" else 0)
    if r.returncode != 0:
        raise OSError("Nao consegui instalar a biblioteca dos complementos (gguf): "
                      + (r.stderr or r.stdout or "").strip()[-300:])


# ------------------------------------------------------------------- os nos do pacote
def _iguais(a, b):
    """Os dois arquivos tem o mesmo conteudo? (a data nao serve: copia e clone do git mudam a data)"""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return a.read_bytes() == b.read_bytes()      # sao arquivos de poucos KB
    except OSError:
        return False


def nos_do_pacote(comfy_dir, avisar=print):
    r"""Copia os nos do pacote (estudio\nos\*) para <ComfyUI>\custom_nodes. Devolve um resumo.

    14/11/2026. A aba Musica passou a usar a MESMA ComfyUI da imagem e do video, e o YuE2
    precisa de um no pequeno, nosso (`fz_score_guard`), que nao existe em repositorio nenhum
    para o motor baixar. Entao ele viaja no pacote e e copiado em tres horas:
      1. no fim da instalacao do motor (`_trabalhar`);
      2. quando o estudio sobe (motor ja instalado por fora, ou pacote atualizado);
      3. logo antes de o estudio ligar a ComfyUI.
    Copia so o que FALTA ou esta DIFERENTE do pacote - assim uma atualizacao do pacote troca
    o no antigo, e quem ja esta em dia nao tem arquivo regravado a toa.

    NUNCA falha calado: cada copia e cada erro saem em `avisar` (o log do estudio), e o
    resumo volta para a tela poder dizer o que houve.
      {"ok": bool, "copiados": [nomes], "em_dia": [nomes], "erro": str|None,
       "reiniciar": bool}   <- reiniciar: copiou agora, a ComfyUI ligada so enxerga ao reiniciar
    """
    res = {"ok": True, "copiados": [], "em_dia": [], "erro": None, "reiniciar": False}
    comfy_dir = Path(comfy_dir)
    if not (comfy_dir / "main.py").is_file():
        res.update(ok=False, erro="a ComfyUI ainda nao esta instalada em %s" % comfy_dir)
        return res          # sem motor nao ha onde copiar: quem instala o motor copia no fim
    try:
        pastas = sorted(p for p in NOS.iterdir() if p.is_dir() and (p / "__init__.py").is_file())
    except OSError as exc:
        res.update(ok=False, erro="nao consegui ler a pasta dos nos do pacote (%s): %s" % (NOS, exc))
        avisar("[estudio] NOS DO PACOTE: " + res["erro"])
        return res
    for origem in pastas:
        destino = comfy_dir / "custom_nodes" / origem.name
        try:
            arquivos = [a for a in origem.rglob("*")
                        if a.is_file() and "__pycache__" not in a.parts and a.suffix != ".pyc"]
            diferentes = [a for a in arquivos if not _iguais(a, destino / a.relative_to(origem))]
            if not diferentes:
                res["em_dia"].append(origem.name)
                continue
            for a in diferentes:
                alvo = destino / a.relative_to(origem)
                alvo.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(a, alvo)
            res["copiados"].append(origem.name)
            res["reiniciar"] = True
            avisar("[estudio] no do pacote copiado para a ComfyUI: %s (%d arquivo(s)) -> %s"
                   % (origem.name, len(diferentes), destino))
        except OSError as exc:
            res.update(ok=False, erro="nao consegui copiar o no %s para %s: %s"
                       % (origem.name, destino, exc))
            avisar("[estudio] NOS DO PACOTE: " + res["erro"])
    return res


# ----------------------------------------------------------------------------- o trabalho
def _trabalhar(base):
    global _parar
    base = Path(base)
    arquivo = base / ARQUIVO
    try:
        base.mkdir(parents=True, exist_ok=True)
        livre = shutil.disk_usage(str(base)).free / 1024 ** 3
        if livre < PRECISA_GB:
            raise OSError(f"O motor precisa de {PRECISA_GB} GB livres e o disco de {base.anchor} "
                          f"tem {livre:.1f} GB. Escolha outro disco.")
        if not instalado(base):
            if not arquivo.is_file():
                _fase("baixando", baixados=0, total=BYTES)
                _baixar(URL, arquivo, BYTES, com_progresso=True)
            _fase("conferindo")
            _conferir_assinatura(arquivo)
            _fase("descompactando")
            _descompactar(arquivo, base)
        _fase("complementos")
        for nome, repo, commit in COMPLEMENTOS:
            if _parar:
                raise _Parado()
            _complemento(nome, repo, commit, base)
        _bibliotecas(base)
        # os nos que viajam no pacote (o da musica). Falha aqui PARA a instalacao com a frase
        # na tela: motor "pronto" sem o no deixaria a musica do YuE2 quebrada sem ninguem saber.
        nos = nos_do_pacote(base / PASTA / "ComfyUI")
        if not nos["ok"]:
            raise OSError("O motor foi instalado, mas " + (nos["erro"] or "os nos do pacote nao foram copiados") + ".")
        arquivo.unlink(missing_ok=True)       # so depois de tudo certo: 1,8 GB a menos
        _fase("pronto", erro=None)
    except _Parado:
        _fase(None, erro="Instalacao do motor parada. O que ja baixou fica guardado.")
    except Exception as exc:            # qualquer falha vira frase na tela, nunca silencio
        _fase(None, erro=str(exc))
    finally:
        _parar = False


def instalar(base):
    """Comeca a instalar em segundo plano. Devolve (comecou, recado)."""
    global _parar
    if os.name != "nt":
        return False, "A instalacao automatica do motor so existe no Windows."
    if instalado(base):
        return False, "O motor ja esta instalado neste disco."
    with _trava:
        if _estado["fase"] not in (None, "pronto"):
            return False, "O motor ja esta sendo instalado."
        _estado.update({"fase": "baixando", "baixados": 0, "total": BYTES, "erro": None,
                        "comecou": time.time()})
    _parar = False
    threading.Thread(target=_trabalhar, args=(str(base),), daemon=True).start()
    return True, "Comecando a instalar o motor."


# ------------------------------------------------------- atualizar um motor ja instalado
# 24/12/2026. Os cartoes do Qwen Image 2.1 usam nos que so existem na ComfyUI nova, e quem ja
# instalou tem a 0.36. Aqui o motor novo e montado INTEIRO ao lado (pasta _motor_novo), com os
# complementos; o antigo continua gerando enquanto isso. So no fim, com tudo desligado, as pastas
# trocam de nome e o que e da pessoa (modelos, criacoes, ajustes, nos que ela pos) passa para o
# motor novo por MUDANCA DE NOME no mesmo disco: nada e copiado nem apagado. Cada passo e anotado
# num diario; se algo falhar ou o computador desligar no meio, `recuperar` desfaz de tras para a
# frente e o motor antigo volta como estava.
NOVO = "_motor_novo"
DIARIO = "_troca_do_motor.json"
INSISTIR_S = 45                                        # quanto insistir numa pasta presa antes de desistir
FICA = {"temp", "__pycache__", ".git"}                 # sobra de trabalho: nao vai para o motor novo
DA_PESSOA = ("models", "input", "output", "user")      # existem vazias no motor novo: a da pessoa vale


def numeros(versao):
    n = [int(x) for x in re.findall(r"\d+", str(versao or ""))[:3]]
    return tuple(n + [0] * (3 - len(n)))


def versao_instalada(base):
    """'0.46.0', ou None se nao ha motor ou se nao deu para saber."""
    try:
        t = (Path(base) / PASTA / "ComfyUI" / "comfyui_version.py").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r'__version__\s*=\s*"([^"]+)"', t)
    return m.group(1) if m else None


def desatualizado(base):
    v = versao_instalada(base)
    return bool(v) and numeros(v) < numeros(VERSAO)


def _anotar(base, d):
    p = Path(base) / DIARIO
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _desfazer(base, passos):
    """De tras para a frente. Passo que nao chegou a acontecer (destino ausente) e pulado."""
    for de, para in reversed(passos):
        de, para = Path(de), Path(para)
        if para.exists() and not de.exists():
            de.parent.mkdir(parents=True, exist_ok=True)
            os.rename(para, de)


def recuperar(base):
    """Se uma troca parou no meio (queda de luz), volta o motor antigo. Chamado quando o estudio sobe."""
    p = Path(base) / DIARIO
    if not p.is_file():
        return None
    try:
        _desfazer(base, json.loads(p.read_text(encoding="utf-8"))["passos"])
        p.unlink()
        return "A troca do motor tinha parado no meio: o motor antigo voltou como estava."
    except (OSError, ValueError, KeyError) as exc:
        return f"A troca do motor parou no meio e nao consegui desfazer: {exc}"


def trocar(base):
    """Poe o motor de _motor_novo no lugar do antigo. Devolve a pasta onde o antigo ficou."""
    base = Path(base)
    velho_nome = PASTA + "_antigo_" + (versao_instalada(base) or "x").replace(".", "")
    guardado = base / velho_nome
    n = 2
    while guardado.exists():
        guardado = base / f"{velho_nome}_{n}"
        n += 1
    atual, novo = base / PASTA, base / NOVO / PASTA
    passos = []

    def mudar(de, para):
        passos.append([str(de), str(para)])
        _anotar(base, {"passos": passos})              # anota ANTES: a queda pode vir no meio
        ate = time.time() + INSISTIR_S
        while True:
            try:
                return os.rename(de, para)
            except PermissionError:                     # antivirus ou o Explorador lendo a pasta: passa logo
                if time.time() >= ate:
                    raise
                time.sleep(1)

    try:
        mudar(atual, guardado)
        mudar(novo, atual)
        a, b = guardado / "ComfyUI", atual / "ComfyUI"
        for item in sorted(a.iterdir(), key=lambda p: p.name):
            destino = b / item.name
            if item.name in FICA or item.name == "custom_nodes":
                continue
            if item.name in DA_PESSOA:
                if destino.exists():
                    mudar(destino, b / (item.name + "_vazia_do_motor_novo"))
            elif destino.exists():
                continue                                # e codigo do motor: vale o novo
            mudar(item, destino)
        nos = a / "custom_nodes"
        for item in sorted(nos.iterdir(), key=lambda p: p.name) if nos.is_dir() else []:
            if item.name not in FICA and not (b / "custom_nodes" / item.name).exists():
                mudar(item, b / "custom_nodes" / item.name)
        if not instalado(base):
            raise OSError("o motor novo nao ficou no lugar")
    except OSError as exc:
        _desfazer(base, passos)
        (base / DIARIO).unlink(missing_ok=True)
        raise OSError("Nao consegui trocar o motor e deixei o antigo como estava. Feche o que estiver "
                      f"usando a pasta {atual} e tente de novo. ({exc})") from exc
    (base / DIARIO).unlink(missing_ok=True)
    for nome in DA_PESSOA:                              # as pastas-modelo do motor novo (so avisos de "ponha aqui")
        shutil.rmtree(atual / "ComfyUI" / (nome + "_vazia_do_motor_novo"), ignore_errors=True)
    shutil.rmtree(base / NOVO, ignore_errors=True)
    return guardado


def _trabalhar_atualizacao(base, ocupado):
    global _parar
    base = Path(base)
    novo, arquivo = base / NOVO, base / ARQUIVO
    pronto = novo / "pronto.txt"
    try:
        livre = shutil.disk_usage(str(base)).free / 1024 ** 3
        if livre < PRECISA_GB:
            raise OSError(f"O motor precisa de {PRECISA_GB} GB livres e o disco de {base.anchor} "
                          f"tem {livre:.1f} GB. Libere espaco e tente de novo.")
        if not (pronto.is_file() and pronto.read_text(encoding="ascii") == VERSAO and instalado(novo)):
            shutil.rmtree(novo, ignore_errors=True)     # montagem que ficou pela metade
            if not arquivo.is_file():
                _fase("baixando", baixados=0, total=BYTES)
                _baixar(URL, arquivo, BYTES, com_progresso=True)
            _fase("conferindo")
            _conferir_assinatura(arquivo)
            _fase("descompactando")
            novo.mkdir(parents=True, exist_ok=True)
            _descompactar(arquivo, novo)
            _fase("complementos")
            for nome, repo, commit in COMPLEMENTOS:
                if _parar:
                    raise _Parado()
                _complemento(nome, repo, commit, novo)
            _bibliotecas(novo)
            nos = nos_do_pacote(novo / PASTA / "ComfyUI")
            if not nos["ok"]:
                raise OSError(nos["erro"] or "os nos do pacote nao foram copiados")
            pronto.write_text(VERSAO, encoding="ascii")
            arquivo.unlink(missing_ok=True)
        # daqui para a frente o motor antigo tem que estar desligado: espera, sem desligar nada de ninguem
        while True:
            if _parar:
                raise _Parado()
            motivo = ocupado()
            if not motivo:
                break
            _fase("esperando", erro=None, espera=motivo)
            time.sleep(3)
        _fase("trocando", espera=None)
        guardado = trocar(base)
        _fase("pronto", erro=None, guardado=str(guardado))
    except _Parado:
        _fase(None, erro="Atualizacao do motor parada. O que ja baixou fica guardado e o motor antigo continua valendo.")
    except Exception as exc:
        _fase(None, erro=str(exc))
    finally:
        _parar = False


def atualizar(base, ocupado):
    """Monta o motor novo e troca. `ocupado()` devolve None quando pode trocar, ou o motivo de esperar."""
    global _parar
    if os.name != "nt":
        return False, "A atualizacao automatica do motor so existe no Windows."
    if not instalado(base):
        return False, "Nao ha motor instalado neste disco para atualizar."
    if not desatualizado(base):
        return False, "O motor ja esta na versao certa."
    raiz = str((Path(base) / PASTA).resolve()).lower()
    if str(Path(sys.executable).resolve()).lower().startswith(raiz + os.sep):
        return False, ("O painel esta rodando com o Python do proprio motor, e por isso nao consegue troca-lo. "
                       "Instale o Forja pelo instalador (.exe), que traz o Python dele, e tente de novo.")
    with _trava:
        if _estado["fase"] not in (None, "pronto"):
            return False, "O motor ja esta sendo instalado."
        _estado.update({"fase": "baixando", "baixados": 0, "total": BYTES, "erro": None, "espera": None,
                        "comecou": time.time()})
    _parar = False
    threading.Thread(target=_trabalhar_atualizacao, args=(str(base), ocupado), daemon=True).start()
    return True, "Comecando a atualizar o motor. Voce pode continuar usando o painel enquanto ele baixa."


def parar():
    global _parar
    _parar = True
    return True
