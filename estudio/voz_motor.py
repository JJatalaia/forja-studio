# -*- coding: utf-8 -*-
"""Voz local do Forja: o servidor de voz, com o VoxCPM 2 (OpenBMB, Apache-2.0).

30/12/2026, pedido do dono: a narração do Forja não depender do programa de outra pessoa.
Este arquivo é inteiro nosso. Usa a biblioteca padrão do Python e mais voxcpm, torch, numpy,
librosa e soundfile, todas de licença aberta e comercial.

Quem liga é o `voz_studio.py` (painel), com o Python do ambiente que o botão "Instalar a voz
local" montou (`requisitos.py`). Os dois conversam por JSON-RPC em http://127.0.0.1:3901/mcp/.
Só atende este computador, roda sem internet e devolve a placa quando fica parado.
"""
import argparse
import base64
import io
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("TQDM_DISABLE", "1")       # a barra de progresso só enchia o registro

VERSAO = "1.0"
PROTOCOLO = "2025-06-18"
MOTOR_ID = "voxcpm2"
MOTOR_NOME = "VoxCPM 2 (voz local do Forja)"

# Os 30 idiomas da ficha oficial do modelo. O "pt" primeiro: é o que interessa aqui.
IDIOMAS = ["pt", "en", "es", "fr", "de", "it", "nl", "pl", "ru", "tr", "ar", "zh", "ja", "ko", "hi",
           "id", "ms", "vi", "th", "sv", "da", "no", "fi", "el", "he", "sw", "tl", "my", "km", "lo"]

# A frase que a voz criada por descrição fala para virar a referência dela. Como o texto é
# nosso, a transcrição da referência é EXATA — sem precisar de transcritor nenhum.
FRASE_DE_AMOSTRA = {
    "pt": "Olá, esta é a minha voz. Eu vou narrar os seus vídeos com calma e clareza, "
          "do começo ao fim, do jeito que você pedir.",
    "es": "Hola, esta es mi voz. Voy a narrar tus vídeos con calma y claridad, "
          "de principio a fin, como tú lo pidas.",
    "en": "Hello, this is my voice. I will narrate your videos calmly and clearly, "
          "from start to finish, the way you ask.",
}

TAMANHO_DO_PEDACO = 220      # letras por pedaço no texto longo
PAUSA_ENTRE_PEDACOS = 0.30   # segundos de silêncio na emenda
ID_OK = re.compile(r"^[a-z0-9]{8,32}$")


# ------------------------------------------------------------------------------ o motor
class Motor:
    """O VoxCPM 2 carregado na placa. Uma geração por vez; descarrega sozinho quando ocioso."""

    def __init__(self, pasta_modelo, ocioso_min=15):
        self.pasta = str(pasta_modelo)
        self.ocioso = max(0, int(ocioso_min)) * 60
        self.modelo = None
        self.taxa = 48000
        self.fase = "desligado"          # desligado | carregando | pronto | erro
        self.erro = None
        self.carregou_em = None          # quantos segundos levou
        self.ultimo_uso = time.time()
        self._vez = threading.Lock()     # uma geração por vez
        self._carga = threading.Lock()
        threading.Thread(target=self._vigiar, daemon=True).start()

    def carregar(self):
        with self._carga:
            if self.modelo is not None:
                return
            self.fase, self.erro = "carregando", None
            t0 = time.time()
            try:
                from voxcpm import VoxCPM
                # optimize=False: sem torch.compile, que no Windows pede compilador C++
                self.modelo = VoxCPM(voxcpm_model_path=self.pasta, zipenhancer_model_path=None,
                                     enable_denoiser=False, optimize=False)
                self.taxa = int(self.modelo.tts_model.sample_rate)
                self.carregou_em = round(time.time() - t0, 1)
                self.fase = "pronto"
                self.ultimo_uso = time.time()
                print("[voz] modelo carregado em %ss" % self.carregou_em, flush=True)
            except Exception as e:
                self.modelo = None
                self.fase, self.erro = "erro", str(e)[:300]
                self._esvaziar()
                print("[voz] NAO carregou: %s" % self.erro, flush=True)
                raise

    def carregar_por_tras(self):
        if self.modelo is None and self.fase != "carregando":
            threading.Thread(target=self._tentar, daemon=True).start()

    def _tentar(self):
        try:
            self.carregar()
        except Exception:
            pass

    def liberar(self):
        """Tira o modelo da placa. O servidor continua de pé; a próxima fala carrega de novo."""
        with self._vez, self._carga:
            if self.modelo is None:
                return False
            self.modelo = None
            self._esvaziar()
            self.fase = "desligado"
            print("[voz] placa liberada", flush=True)
            return True

    @staticmethod
    def _esvaziar():
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def _vigiar(self):
        while True:
            time.sleep(30)
            if self.ocioso and self.modelo is not None and not self._vez.locked() \
                    and time.time() - self.ultimo_uso > self.ocioso:
                try:
                    self.liberar()
                except Exception:
                    pass

    def placa(self):
        try:
            import torch
            if not torch.cuda.is_available():
                return {"device": "cpu", "nome": "sem placa NVIDIA (CPU)"}
            return {"device": "cuda", "nome": torch.cuda.get_device_name(0),
                    "em_uso_gb": round(torch.cuda.memory_allocated() / 1024 ** 3, 2),
                    "pico_gb": round(torch.cuda.max_memory_allocated() / 1024 ** 3, 2)}
        except Exception as e:
            return {"device": "?", "nome": str(e)[:80]}

    def gerar(self, texto, referencia=None, texto_da_referencia=None, passos=10, cfg=2.0):
        """Um pedaço de fala. Devolve a onda (numpy, mono, na taxa do modelo)."""
        self.carregar()
        pedido = {"text": texto, "cfg_value": float(cfg), "inference_timesteps": int(passos)}
        if referencia:
            pedido["reference_wav_path"] = str(referencia)
            if texto_da_referencia:      # clone fiel: o áudio de referência + o texto EXATO dele
                pedido["prompt_wav_path"] = str(referencia)
                pedido["prompt_text"] = texto_da_referencia
        onda = self.modelo.generate(**pedido)
        self.ultimo_uso = time.time()
        return onda


# ------------------------------------------------------------------------------ as vozes
class Vozes:
    """As vozes salvas: <id>.wav (a referência) + vozes.json (nome, tipo, texto da referência)."""

    def __init__(self, pasta):
        self.pasta = Path(pasta)
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.ficha = self.pasta / "vozes.json"
        self._trava = threading.Lock()

    def _ler(self):
        try:
            d = json.loads(self.ficha.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def _gravar(self, d):
        tmp = self.ficha.with_suffix(".json.novo")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.ficha)

    def lista(self):
        with self._trava:
            d = self._ler()
        return [dict(v, profile_id=k) for k, v in sorted(d.items(), key=lambda kv: kv[1].get("criada", 0))
                if (self.pasta / (k + ".wav")).is_file() or v.get("pendente")]

    def pegar(self, pid):
        if not ID_OK.match(str(pid or "")):
            return None
        with self._trava:
            v = self._ler().get(pid)
        arq = self.pasta / (pid + ".wav")
        if not v or not (arq.is_file() or v.get("pendente")):
            return None
        return dict(v, profile_id=pid, arquivo=arq)

    def completar(self, pid, onda, taxa, frase):
        """A voz que só tinha descrição ganha a amostra dela, e daí em diante é sempre a mesma."""
        import soundfile as sf
        sf.write(str(self.pasta / (pid + ".wav")), onda, taxa, subtype="PCM_16")
        with self._trava:
            d = self._ler()
            if pid in d:
                d[pid].update(ref_text=frase)
                d[pid].pop("pendente", None)
                self._gravar(d)

    def importar(self, raiz):
        """Traz as vozes que a pessoa criou no motor de voz antigo, com o MESMO código de cada uma.

        Só LÊ o que é de lá: nada é apagado nem movido. Cada voz vem uma vez só (a lista fica em
        importadas.json), para a que a pessoa apagar aqui não voltar. Devolve quantas vieram.
        """
        import soundfile as sf
        raiz, marca = Path(raiz), self.pasta / "importadas.json"
        banco = raiz / "omnivoice.db"
        if not banco.is_file():
            return 0
        try:
            feitas = set(json.loads(marca.read_text(encoding="utf-8")))
        except Exception:
            feitas = set()
        con = sqlite3.connect(banco.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        try:
            con.row_factory = sqlite3.Row
            linhas = [dict(r) for r in con.execute("select * from voice_profiles")]
        finally:
            con.close()
        novas = {}
        for r in linhas:
            pid = str(r.get("id") or "")
            if r.get("is_demo") or pid in feitas or not ID_OK.match(pid):
                continue
            desenho = r.get("kind") == "design"
            entrega = str(r.get("instruct") or "")
            ficha = {"name": str(r.get("name") or "Voz")[:80], "type": "design" if desenho else "clone",
                     "language": str(r.get("language") or "pt"), "engine": MOTOR_ID,
                     "ref_text": str(r.get("ref_text") or ""), "instruct": "" if desenho else entrega,
                     "description": (entrega or str(r.get("description") or "")) if desenho else "",
                     "criada": int(r.get("created_at") or 0)}
            nome = str(r.get("locked_audio_path") or r.get("ref_audio_path") or "")
            origem = next((x for x in (Path(nome), raiz / "voices" / Path(nome).name) if nome and x.is_file()), None)
            try:
                if origem:
                    onda, taxa = sf.read(str(origem), dtype="float32", always_2d=True)
                    onda = onda.mean(axis=1)
                    if len(onda) > 40 * taxa:
                        onda, ficha["ref_text"] = onda[:30 * taxa], ""
                    sf.write(str(self.pasta / (pid + ".wav")), onda, taxa, subtype="PCM_16")
                elif desenho and ficha["description"]:
                    ficha["pendente"] = True
                else:
                    continue
            except Exception as e:
                print("[voz] não trouxe a voz %s: %s" % (pid, str(e)[:120]), flush=True)
                continue
            novas[pid] = ficha
        if novas:
            with self._trava:
                d = self._ler()
                for k, v in novas.items():
                    d.setdefault(k, v)
                self._gravar(d)
            marca.write_text(json.dumps(sorted(feitas | set(novas))), encoding="utf-8")
        return len(novas)

    def salvar(self, onda, taxa, nome, tipo, idioma, texto_ref=None, entrega=None, descricao=None):
        import soundfile as sf
        pid = secrets.token_hex(8)
        sf.write(str(self.pasta / (pid + ".wav")), onda, taxa, subtype="PCM_16")
        with self._trava:
            d = self._ler()
            d[pid] = {"name": str(nome)[:80], "type": tipo, "language": idioma, "engine": MOTOR_ID,
                      "ref_text": texto_ref or "", "instruct": entrega or "",
                      "description": descricao or "", "criada": int(time.time())}
            self._gravar(d)
        return pid

    def apagar(self, pid):
        if not ID_OK.match(str(pid or "")):
            return False
        with self._trava:
            d = self._ler()
            if pid not in d:
                return False
            d.pop(pid)
            self._gravar(d)
        try:
            (self.pasta / (pid + ".wav")).unlink()
        except OSError:
            pass
        return True


# ------------------------------------------------------------------------------ o texto
def separar_estilo(texto):
    """("(jeito de falar)", resto). O estilo entre parênteses no começo é do próprio VoxCPM 2."""
    m = re.match(r"^\s*(\([^()]{1,300}\))\s*", texto)
    return (m.group(1), texto[m.end():]) if m else ("", texto)


# A descrição da voz vira uma FRASE NATURAL EM INGLÊS antes de ir para o motor.
# MEDIDO na bancada (30/12/2026), pelo tom da voz: com a descrição em português, ou em palavras
# soltas em inglês ("male, middle-aged, low pitch"), pedir homem deu tom de mulher várias vezes.
# A frase inteira ("A middle-aged man with a deep, calm voice") acertou 12 de 12, mas outras
# ainda erraram ("homem jovem": 4 de 6 agudos). Por isso a frase ajuda e NÃO basta: quem garante
# é o `gerar_conferindo`, que mede o tom do que saiu e tenta de novo.
# A pessoa continua escrevendo em português; a troca é aqui dentro.
_ADJETIVOS = [
    (("muito grave", "bem grave", "very low"), "very deep"),
    (("grave", "grossa", "profunda", "low pitch", "deep"), "deep"),
    (("muito aguda", "bem aguda", "very high"), "very high-pitched"),
    (("aguda", "fina", "high pitch"), "bright, high-pitched"),
    (("rouca", "rouco", "hoarse"), "hoarse"),
    (("calmo", "calma", "tranquilo", "tranquila", "sereno", "serena", "calm"), "calm"),
    (("animado", "animada", "alegre", "feliz", "empolgado", "empolgada", "cheerful"), "cheerful"),
    (("serio", "seria", "serious"), "serious"),
    (("doce", "suave", "gentil", "carinhosa", "gentle"), "gentle"),
    (("triste", "sad"), "sad"),
    (("clara", "claro", "nitida", "clear"), "clear"),
]
_MODOS = [
    (("sussurro", "sussurrando", "cochicho", "whisper"), "whispering"),
    (("devagar", "lento", "lenta", "pausada", "pausado", "slow", "slowly"), "speaking slowly"),
    (("rapido", "rapida", "depressa", "fast"), "speaking quickly"),
    (("falando baixo", "fala baixo", "voz baixa"), "speaking softly"),
    (("professora", "professor", "teacher"), "in the tone of a teacher"),
    (("locutor", "locutora", "radio"), "in the tone of a radio host"),
    (("narrador", "narradora", "documentario", "narrator"), "in the tone of a documentary narrator"),
]


def frase_da_voz(descricao):
    """A descrição como frase em inglês, ou None se não der para saber se é homem ou mulher."""
    s = "".join(c for c in unicodedata.normalize("NFD", str(descricao or "").lower())
                if unicodedata.category(c) != "Mn")
    s = " " + re.sub(r"[^a-z0-9]+", " ", s) + " "

    def tem(*palavras):
        return any(" " + p + " " in s for p in palavras)

    if tem("mulher", "feminina", "feminino", "menina", "moca", "senhora", "garota", "idosa", "velha",
           "professora", "locutora", "narradora", "female", "woman", "girl"):
        mulher = True
    elif tem("homem", "masculina", "masculino", "menino", "rapaz", "senhor", "garoto", "idoso", "velho",
             "professor", "locutor", "narrador", "male", "man", "boy"):
        mulher = False
    else:
        return None
    anos = re.search(r" (\d{1,3}) anos? ", s)
    n = int(anos.group(1)) if anos else None
    if (n is not None and n < 13) or tem("menino", "menina", "crianca", "infantil", "child"):
        quem = "A little girl" if mulher else "A little boy"
    elif (n is not None and n < 20) or tem("adolescente", "teenager"):
        quem = "A teenage girl" if mulher else "A teenage boy"
    elif (n is not None and n >= 60) or tem("idoso", "idosa", "velho", "velha", "senhor", "senhora", "elderly"):
        quem = "An elderly woman" if mulher else "An elderly man"
    elif (n is not None and n < 36) or tem("jovem", "moca", "rapaz", "garoto", "garota", "young"):
        quem = "A young woman" if mulher else "A young man"
    else:
        quem = "A middle-aged woman" if mulher else "A middle-aged man"
    adj = []
    for pal, en in _ADJETIVOS:
        if tem(*pal) and not (en in ("deep", "bright, high-pitched") and any(x.startswith("very") for x in adj)):
            adj.append(en)
    modo = [en for pal, en in _MODOS if tem(*pal)]
    adj = (adj or ["natural"]) + ([] if quem.startswith(("A little", "A teenage")) else
                                  ["feminine" if mulher else "masculine"])
    return ", ".join([quem + " with a " + ", ".join(adj) + " voice"] + modo)


TENTATIVAS = 5
HOMEM_ATE, MULHER_DESDE = 175, 175      # Hz; criança e adolescente não são conferidos


def tom_da_voz(onda, taxa, segundos=4.0):
    """O tom (mediana, em Hz) dos primeiros segundos de fala, ou None se não der para medir."""
    import librosa
    import numpy as np
    y = librosa.resample(np.asarray(onda[:int(segundos * taxa)], dtype="float32"), orig_sr=taxa, target_sr=16000)
    f0, voz, _ = librosa.pyin(y, fmin=60, fmax=450, sr=16000, frame_length=1024)
    f0 = f0[voz & ~np.isnan(f0)]
    return float(np.median(f0)) if len(f0) > 20 else None


def gerar_conferindo(motor, estilo, texto, **kw):
    """Gera uma voz por descrição e confere se saiu do sexo pedido. Devolve (onda, tentativas, tom).

    O tom é uma régua grossa (há homem de voz fina e mulher de voz grossa), mas pega o erro que
    importa: pedir homem e ouvir mulher. Se nenhuma tentativa acertar, fica a que chegou mais perto.
    """
    e = " " + re.sub(r"[^a-z]+", " ", estilo.lower()) + " "
    homem, mulher = " man " in e, " woman " in e
    melhor = None
    for n in range(1, TENTATIVAS + 1):
        onda = motor.gerar(estilo + texto, **kw)
        if not (homem or mulher):
            return onda, n, None
        hz = tom_da_voz(onda, motor.taxa)
        if hz is None:
            return onda, n, None
        erro = max(0.0, hz - HOMEM_ATE) if homem else max(0.0, MULHER_DESDE - hz)
        if melhor is None or erro < melhor[0]:
            melhor = (erro, onda, hz)
        if erro == 0:
            break
    return melhor[1], n, round(melhor[2])


def cortar(texto, limite=TAMANHO_DO_PEDACO):
    """Corta o texto em pedaços de até `limite` letras, sempre no fim de uma frase.

    Frase maior que o limite é cortada na vírgula; sem vírgula, no espaço. Nunca no meio da palavra.
    """
    frases = [f.strip() for f in re.split(r"(?<=[.!?…;:])\s+|\n+", texto) if f.strip()]
    miudas = []
    for f in frases:
        while len(f) > limite:
            corte = max(f.rfind(", ", 0, limite), f.rfind(" — ", 0, limite))
            if corte < limite // 3:
                corte = f.rfind(" ", 0, limite)
            if corte <= 0:
                corte = limite
            miudas.append(f[:corte + 1].strip())
            f = f[corte + 1:].strip()
        if f:
            miudas.append(f)
    pedacos, atual = [], ""
    for f in miudas:
        if atual and len(atual) + 1 + len(f) > limite:
            pedacos.append(atual)
            atual = f
        else:
            atual = (atual + " " + f).strip()
    if atual:
        pedacos.append(atual)
    return pedacos


# ------------------------------------------------------------------------------ o áudio
def para_wav(onda, taxa):
    import soundfile as sf
    b = io.BytesIO()
    sf.write(b, onda, taxa, format="WAV", subtype="PCM_16")
    return b.getvalue()


def mudar_velocidade(wav, fator, ffmpeg):
    """Acelera ou desacelera SEM mudar o tom (filtro atempo do ffmpeg). Devolve (wav, aplicou)."""
    if not ffmpeg or abs(fator - 1.0) < 0.01:
        return wav, abs(fator - 1.0) < 0.01
    fator = min(2.0, max(0.5, fator))
    try:
        import wave
        with wave.open(io.BytesIO(wav)) as w:
            taxa, canais = w.getframerate(), w.getnchannels()
        # Sai som CRU e o cabeçalho é montado aqui. Pedir WAV direto pelo cano deixa o tamanho
        # errado no cabeçalho (o ffmpeg não consegue voltar para corrigir): a fala de 5 s
        # aparecia com 12 horas. Achado no primeiro teste da bancada, 30/12/2026.
        r = subprocess.run([ffmpeg, "-v", "error", "-f", "wav", "-i", "pipe:0", "-filter:a",
                            "atempo=%.3f" % fator, "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"],
                           input=wav, capture_output=True, timeout=300,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode == 0 and len(r.stdout) > 1000:
            b = io.BytesIO()
            with wave.open(b, "wb") as o:
                o.setnchannels(canais)
                o.setsampwidth(2)
                o.setframerate(taxa)
                o.writeframes(r.stdout)
            return b.getvalue(), True
    except Exception:
        pass
    return wav, False


class Recusa(Exception):
    """Pedido que não dá para atender; a mensagem vai para a tela, em português."""


# ------------------------------------------------------------------------------ os pedidos
class Servico:
    def __init__(self, motor, vozes, base=None, ffmpeg=None):
        self.motor, self.vozes = motor, vozes
        self.base = Path(base).resolve() if base else None
        self.ffmpeg = ffmpeg if ffmpeg and Path(ffmpeg).is_file() else None

    # --- saúde, listas
    def check_health(self, a):
        p = self.motor.placa()
        return {"status": "ok", "engine": MOTOR_ID, "device": p.get("nome") or p.get("device"),
                "model": self.motor.fase, "model_error": self.motor.erro,
                "load_seconds": self.motor.carregou_em, "gpu_detail": p, "version": VERSAO}

    def list_voices(self, a):
        return {"voices": [{"profile_id": v["profile_id"], "name": v["name"], "type": v.get("type", ""),
                            "engine": MOTOR_ID, "language": v.get("language", "")}
                           for v in self.vozes.lista()]}

    def list_languages(self, a):
        return {"total": len(IDIOMAS), "popular": IDIOMAS,
                "note": "pt é o português do Brasil. O idioma vem do texto: o motor não precisa de etiqueta."}

    def describe_voice(self, a):
        d = str(a.get("description") or "").strip()
        return {"description": d, "attrs": {}, "unmatched": [],
                "note": "O VoxCPM 2 entende a descrição escrita por extenso, em português também."}

    # --- criar voz por descrição
    def design_voice(self, a):
        desc = str(a.get("description") or "").strip()
        if not desc:
            raise Recusa("Descreva a voz: quem fala, a idade e o timbre.")
        idioma = str(a.get("language") or "pt").lower()[:5]
        entrega = str(a.get("instruct") or "").strip()
        frase = FRASE_DE_AMOSTRA.get(idioma[:2], FRASE_DE_AMOSTRA["en"])
        jeito = desc if not entrega else desc + ", " + entrega
        with self.motor._vez:
            onda, vezes, hz = gerar_conferindo(self.motor, "(%s)" % (frase_da_voz(jeito) or jeito), frase,
                                               passos=int(a.get("steps") or 10))
        pid = self.vozes.salvar(onda, self.motor.taxa, a.get("name") or "Voz nova", "design", idioma,
                                texto_ref=frase, entrega=entrega, descricao=desc)
        return {"profile_id": pid, "name": a.get("name") or "Voz nova",
                "sample_seconds": round(len(onda) / self.motor.taxa, 2), "tries": vezes, "pitch_hz": hz}

    # --- clonar de um áudio
    def _audio_do_pedido(self, a):
        if a.get("ref_audio_path"):
            if not self.base:
                raise Recusa("Este servidor não recebeu a pasta base; mande o áudio dentro do pedido.")
            alvo = (self.base / str(a["ref_audio_path"])).resolve()
            if self.base not in alvo.parents or not alvo.is_file():
                raise Recusa("Não achei o áudio de referência dentro da pasta do painel.")
            return alvo.read_bytes()
        if a.get("ref_audio_base64"):
            try:
                return base64.b64decode(a["ref_audio_base64"], validate=False)
            except Exception:
                raise Recusa("O áudio de referência chegou quebrado.")
        raise Recusa("Faltou o áudio de referência.")

    def clone_voice(self, a):
        import numpy as np
        import soundfile as sf
        bruto = self._audio_do_pedido(a)
        try:
            onda, taxa = sf.read(io.BytesIO(bruto), dtype="float32", always_2d=True)
        except Exception:
            raise Recusa("Não consegui ler esse áudio. Mande em WAV, FLAC, OGG ou MP3.")
        onda = onda.mean(axis=1)
        segundos = len(onda) / float(taxa)
        if segundos < 3:
            raise Recusa("O áudio de referência tem %.1f s. Mande pelo menos 5 segundos de fala limpa." % segundos)
        if segundos > 40:            # o painel já recorta em 25 s; isto é só a rede de proteção
            onda = onda[:int(30 * taxa)]
        pico = float(np.abs(onda).max()) or 1.0
        if pico < 0.02:
            raise Recusa("Esse áudio está praticamente mudo.")
        pid = self.vozes.salvar(onda, int(taxa), a.get("name") or "Voz clonada", "clone",
                                str(a.get("language") or "pt"), texto_ref=str(a.get("ref_text") or "").strip(),
                                entrega=str(a.get("instruct") or "").strip())
        return {"profile_id": pid, "name": a.get("name") or "Voz clonada", "ref_seconds": round(min(segundos, 30), 2)}

    # --- falar
    def generate_speech(self, a):
        import numpy as np
        texto = str(a.get("text") or "").strip()
        if not texto:
            raise Recusa("Sem texto para falar.")
        voz = None
        if a.get("profile_id"):
            voz = self.vozes.pegar(str(a["profile_id"]))
            if not voz:
                raise Recusa("Essa voz já não existe na voz local.")
        passos = int(a.get("steps") or 10)
        passos = min(50, max(4, passos))
        velocidade = float(a.get("speed") or 1.0)
        fiel = str(a.get("mode") or "") == "fiel"          # só para a bancada comparar os dois jeitos

        estilo, corpo = separar_estilo(texto)
        if voz and voz.get("instruct") and not estilo:     # a "entrega" guardada na voz
            estilo = "(%s)" % voz["instruct"]
        if not voz and estilo:                             # sem voz: os parênteses descrevem quem fala
            estilo = "(%s)" % (frase_da_voz(estilo) or estilo[1:-1])
        if fiel:
            # MEDIDO na bancada (30/12/2026): no clone fiel o motor LÊ o jeito em voz alta
            # ("animado, sorrindo, hoje eu vou…"). O jeito só vale no clone por referência.
            estilo = ""
        pedacos = cortar(corpo) or [corpo]

        t0 = time.time()
        ondas, taxa = [], self.motor.taxa
        ref = str(voz["arquivo"]) if voz else None
        ref_txt = (voz.get("ref_text") or None) if (voz and fiel) else None
        provisoria, vezes, hz = None, 1, None
        with self.motor._vez:
            if voz and voz.get("pendente"):
                frase = FRASE_DE_AMOSTRA["pt"]
                desc = voz.get("description") or ""
                amostra, _, _ = gerar_conferindo(self.motor, "(%s)" % (frase_da_voz(desc) or desc), frase)
                self.vozes.completar(voz["profile_id"], amostra, self.motor.taxa, frase)
            taxa = self.motor.taxa
            for i, p in enumerate(pedacos):
                # Sem voz escolhida, os parênteses DESCREVEM a voz, e só valem no 1º pedaço: nos
                # outros quem manda é a referência. MEDIDO na bancada (30/12/2026): mandando a
                # descrição em todos, o tom pulou de ~240 Hz para ~390 Hz no meio da narração.
                jeito = estilo if (voz or i == 0) else ""
                kw = dict(referencia=ref, texto_da_referencia=ref_txt, passos=passos,
                          cfg=min(5.0, max(1.0, float(a.get("cfg") or 2.0))))
                if jeito and not voz:
                    onda, vezes, hz = gerar_conferindo(self.motor, jeito, p, **kw)
                else:
                    onda = self.motor.gerar(jeito + p, **kw)
                taxa = self.motor.taxa
                ondas.append(np.asarray(onda, dtype="float32"))
                if ref is None and len(pedacos) > 1:
                    # Sem voz escolhida, cada pedaço sairia com uma voz diferente. O primeiro
                    # pedaço vira a referência dos outros: a narração inteira fica com UMA voz.
                    import soundfile as sf
                    provisoria = self.vozes.pasta / ("_provisoria_%s.wav" % secrets.token_hex(4))
                    sf.write(str(provisoria), ondas[0], taxa, subtype="PCM_16")
                    ref = str(provisoria)
        if provisoria:
            try:
                provisoria.unlink()
            except OSError:
                pass
        silencio = np.zeros(int(PAUSA_ENTRE_PEDACOS * taxa), dtype="float32")
        junto = ondas[0] if len(ondas) == 1 else np.concatenate(
            [x for o in ondas for x in (o, silencio)][:-1])
        wav = para_wav(junto, taxa)
        wav, aplicou = mudar_velocidade(wav, velocidade, self.ffmpeg)
        info = {"seconds": round(len(junto) / taxa, 2), "took": round(time.time() - t0, 2),
                "chunks": len(pedacos), "sample_rate": taxa, "steps": passos,
                "speed_applied": aplicou, "tries": vezes, "pitch_hz": hz, "voice": voz["profile_id"] if voz else None,
                "peak_gpu_gb": self.motor.placa().get("pico_gb")}
        return {"__audio__": wav, **info}

    def transcribe(self, a):
        return {"error": "A voz local do Forja não transcreve. O painel usa o transcritor dele."}

    def release(self, a):
        return {"released": self.motor.liberar()}

    FERRAMENTAS = ("check_health", "list_voices", "list_languages", "describe_voice",
                   "design_voice", "clone_voice", "generate_speech", "transcribe", "release")


# ------------------------------------------------------------------------------ a rede
class Servidor(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # o painel desistiu de esperar (aba fechada, pressa): não é erro nosso, não suja o registro
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def fazer_porteiro(servico, parar):
    hosts_ok = ("127.0.0.1", "localhost", "[::1]")

    class Porteiro(BaseHTTPRequestHandler):
        server_version = "ForjaVoz/" + VERSAO
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _de_casa(self):
            """Só atende quem fala com 127.0.0.1 e não vem de página de outro site."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
            if host not in hosts_ok:
                return False
            origem = (self.headers.get("Origin") or "").lower()
            if origem and not re.match(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", origem):
                return False
            return True

        def _json(self, codigo, corpo, extra=None):
            dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(dados)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(dados)

        def _vazio(self, codigo):
            self.send_response(codigo)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if not self._de_casa():
                return self._json(403, {"erro": "Só atendo este computador."})
            caminho = self.path.split("?", 1)[0].rstrip("/")
            if caminho == "/engines":
                return self._json(200, {"tts": {"active": MOTOR_ID, "active_model": "openbmb/VoxCPM2",
                                                "backends": [{"id": MOTOR_ID, "display_name": MOTOR_NOME}]}})
            if caminho in ("", "/health"):
                return self._json(200, servico.check_health({}))
            return self._json(404, {"erro": "Não tem isso aqui."})

        def do_DELETE(self):
            if not self._de_casa():
                return self._json(403, {"erro": "Só atendo este computador."})
            m = re.match(r"^/profiles/([^/?]+)/?$", self.path)
            if not m:
                return self._json(404, {"erro": "Não tem isso aqui."})
            if not servico.vozes.apagar(m.group(1)):
                return self._json(404, {"erro": "Essa voz já não existe."})
            return self._json(200, {"ok": True})

        def do_POST(self):
            if not self._de_casa():
                return self._json(403, {"erro": "Só atendo este computador."})
            caminho = self.path.split("?", 1)[0].rstrip("/")
            tam = int(self.headers.get("Content-Length") or 0)
            if tam > 64 * 1024 * 1024:
                return self._json(413, {"erro": "Pedido grande demais."})
            bruto = self.rfile.read(tam) if tam else b""
            if caminho == "/desligar":
                self._json(200, {"ok": True})
                parar.set()
                return
            if caminho != "/mcp":
                return self._json(404, {"erro": "Não tem isso aqui."})
            try:
                p = json.loads(bruto.decode("utf-8") or "{}")
            except Exception:
                return self._json(400, {"jsonrpc": "2.0", "id": None,
                                        "error": {"code": -32700, "message": "Pedido ilegível."}})
            metodo, pid = p.get("method"), p.get("id")
            if metodo == "initialize":
                return self._json(200, {"jsonrpc": "2.0", "id": pid, "result": {
                    "protocolVersion": PROTOCOLO, "capabilities": {"tools": {}},
                    "serverInfo": {"name": "forja-voz-local", "version": VERSAO}}},
                    {"Mcp-Session-Id": secrets.token_hex(8)})
            if pid is None:                       # aviso, sem resposta ("notifications/initialized")
                return self._vazio(202)
            if metodo == "tools/list":
                return self._json(200, {"jsonrpc": "2.0", "id": pid, "result": {"tools": [
                    {"name": n, "description": "Voz local do Forja: " + n,
                     "inputSchema": {"type": "object"}} for n in Servico.FERRAMENTAS]}})
            if metodo != "tools/call":
                return self._json(200, {"jsonrpc": "2.0", "id": pid,
                                        "error": {"code": -32601, "message": "Não conheço esse pedido."}})
            par = p.get("params") or {}
            nome, args = par.get("name"), par.get("arguments") or {}
            if nome not in Servico.FERRAMENTAS:
                return self._json(200, {"jsonrpc": "2.0", "id": pid,
                                        "error": {"code": -32602, "message": "Não conheço essa ferramenta."}})
            try:
                r = getattr(servico, nome)(args)
                conteudo = []
                audio = r.pop("__audio__", None) if isinstance(r, dict) else None
                if audio is not None:
                    conteudo.append({"type": "audio", "mimeType": "audio/wav",
                                     "data": base64.b64encode(audio).decode("ascii")})
                conteudo.append({"type": "text", "text": json.dumps(r, ensure_ascii=False)})
                res = {"content": conteudo, "structuredContent": r, "isError": False}
            except Recusa as e:
                res = {"content": [{"type": "text", "text": str(e)}], "isError": True}
            except Exception as e:
                print("[voz] erro em %s: %r" % (nome, e), flush=True)
                frase = "A voz local falhou: %s" % str(e)[:200]
                if "out of memory" in str(e).lower():
                    servico.motor._esvaziar()
                    frase = ("Não coube na placa de vídeo. Espere a geração que está rodando terminar, ou "
                             "clique em Liberar memória, e tente de novo.")
                res = {"content": [{"type": "text", "text": frase}],
                       "isError": True}
            return self._json(200, {"jsonrpc": "2.0", "id": pid, "result": res})

    return Porteiro


def main():
    ap = argparse.ArgumentParser(description="Voz local do Forja (VoxCPM 2)")
    ap.add_argument("--modelo", required=True, help="pasta com model.safetensors e audiovae.pth")
    ap.add_argument("--vozes", required=True, help="pasta onde as vozes salvas ficam")
    ap.add_argument("--porta", type=int, default=3901)
    ap.add_argument("--base", default=None, help="pasta dos áudios do painel (para receber por caminho)")
    ap.add_argument("--ffmpeg", default=None, help="ffmpeg.exe, para mudar a velocidade")
    ap.add_argument("--importar-de", default=None, help="pasta do motor de voz antigo, para trazer as vozes")
    ap.add_argument("--ocioso", type=int, default=15, help="minutos parado até liberar a placa (0 = nunca)")
    ap.add_argument("--carregar-ja", action="store_true", help="começa a carregar o modelo ao ligar")
    a = ap.parse_args()

    if not (Path(a.modelo) / "model.safetensors").is_file():
        print("Não achei o modelo em %s" % a.modelo)
        return 2
    motor = Motor(a.modelo, a.ocioso)
    vozes = Vozes(a.vozes)
    if a.importar_de:
        try:
            n = vozes.importar(a.importar_de)
            if n:
                print("[voz] trouxe %d vozes do motor antigo" % n, flush=True)
        except Exception as e:
            print("[voz] não consegui trazer as vozes antigas: %s" % str(e)[:200], flush=True)
    servico = Servico(motor, vozes, a.base, a.ffmpeg)
    parar = threading.Event()
    srv = Servidor(("127.0.0.1", a.porta), fazer_porteiro(servico, parar))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("[voz] voz local do Forja em http://127.0.0.1:%d (versão %s)" % (a.porta, VERSAO), flush=True)
    if a.carregar_ja:
        motor.carregar_por_tras()
    try:
        while not parar.wait(1.0):
            pass
    except KeyboardInterrupt:
        pass
    srv.shutdown()
    motor.liberar()
    print("[voz] desligado", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
