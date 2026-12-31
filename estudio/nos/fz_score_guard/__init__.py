import importlib.util
import json
import sys
from pathlib import Path

# Upstream native-dialect parser; source and scope recorded in SOURCE.txt.
spec = importlib.util.spec_from_file_location('fz_native_abc', Path(__file__).with_name('abc_tools.py'))
abc = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = abc
spec.loader.exec_module(abc)


class FZScoreGuard:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'score': ('STRING', {'multiline': True}),
                             'instrumental': ('BOOLEAN', {'default': False}),
                             'require_vocal': ('BOOLEAN', {'default': False})}}

    RETURN_TYPES = ('STRING',)
    FUNCTION = 'check'
    CATEGORY = 'audio/yue2'
    OUTPUT_NODE = True

    def check(self, score, instrumental=False, require_vocal=False):
        try:
            parsed = abc.parse_abc(score)
        except ValueError as exc:
            raise ValueError('Nao foi possivel validar a partitura no formato suportado. '
                             'A geracao foi parada antes da sintese. Detalhe: ' + str(exc)) from exc
        original = score
        if instrumental:
            # Retain the native timing and chord symbols, replacing only sung notes.
            lines = score.splitlines(keepends=True)
            for index, voice in parsed.music_lines.items():
                if voice == 'Vocal':
                    def silence(match):
                        if match.group('note') is not None:
                            return 'z' + match.group('duration')
                        return match.group(0)
                    lines[index] = abc.TOKEN.sub(silence, lines[index])
            score = ''.join(lines)
            checked = abc.parse_abc(score)
            if checked.voices['Vocal'].notes:
                raise ValueError('A partitura instrumental ainda contem notas vocais.')
            if parsed.voices['Ins'].notes != checked.voices['Ins'].notes:
                raise ValueError('A verificacao detectou alteracao na melodia instrumental.')
            parsed = checked
        elif require_vocal and not parsed.voices['Vocal'].notes:
            raise ValueError('Nao foram encontradas notas de canto na referencia. '
                             'Escolha um trecho com voz ou use Criar musica.')
        summary = {'bpm': parsed.bpm,
                   'vocal_notes': len(parsed.voices['Vocal'].notes),
                   'instrumental_notes': len(parsed.voices['Ins'].notes),
                   'instrumental': instrumental,
                   'scope': 'Estrutura simbolica; nao confirma qualidade do audio ou diccao.'}
        return {'ui': {'text': [json.dumps(summary, ensure_ascii=False)],
                       'score_original': [original], 'score_used': [score]}, 'result': (score,)}


class FZAudioHeadroom:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'audio': ('AUDIO',)}}

    RETURN_TYPES = ('AUDIO',)
    FUNCTION = 'protect'
    CATEGORY = 'audio'
    OUTPUT_NODE = True

    def protect(self, audio):
        import torch
        waveform = audio['waveform']
        if not torch.isfinite(waveform).all():
            raise ValueError('Audio contem valores invalidos; exportacao interrompida.')
        peak = waveform.abs().amax(dim=(-2, -1), keepdim=True)
        # Attenuation only, linked stereo gain; no limiting or compression.
        gain = (10 ** (-1.5 / 20) / peak.clamp_min(1e-12)).clamp(max=1)
        result = {**audio, 'waveform': waveform * gain}
        return {'ui': {'text': [json.dumps({'peak_before': peak.flatten().tolist(),
                                           'gain': gain.flatten().tolist()})]},
                'result': (result,)}


NODE_CLASS_MAPPINGS = {'FZScoreGuard': FZScoreGuard, 'FZAudioHeadroom': FZAudioHeadroom}
NODE_DISPLAY_NAME_MAPPINGS = {'FZScoreGuard': 'FZ - Verificar partitura'}


# 22/11/2026 — ESTALOS no Stable Audio 3. Com a ComfyUI ligada em "--use-ck-attention", a atenção vira INT8
# (comfy_kitchen); o DiT e o VAE do SA3 pedem low_precision_attention=False, mas a ComfyUI 0.36 só respeita isso em
# float32 e o SA3 roda em bf16/fp16. Resultado medido na mesma música e semente: 1.213 estalos com a ck-attention,
# 11–14 sem ela (a "fp16_accumulation" sozinha não causa). Aqui SÓ o áudio volta para a atenção do PyTorch;
# imagem e vídeo continuam com a aceleração.
def _audio_sem_int8():
    try:
        from comfy.ldm.modules.attention import attention_pytorch
        import comfy.ldm.audio.dit as _dit
        trocados = ['dit']
        _dit.optimized_attention = attention_pytorch
        try:
            import comfy.ldm.audio.vae_sa3 as _vae
            _vae.optimized_attention = attention_pytorch
            trocados.append('vae_sa3')
        except ImportError:
            pass
        print('[fz_score_guard] audio (Stable Audio) usa a atencao do PyTorch, sem INT8: ' + ', '.join(trocados), flush=True)
    except Exception as exc:  # nunca impede a ComfyUI de subir
        print('[fz_score_guard] nao deu para tirar o INT8 do audio: ' + repr(exc), flush=True)


_audio_sem_int8()
