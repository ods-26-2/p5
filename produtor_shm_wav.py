import json
import os
import struct
import time
import wave
import numpy as np
from datetime import datetime, timezone
from multiprocessing import shared_memory

# ==========================================
# 1. LISTA DOS 6 ÁUDIOS EM ORDEM
# ==========================================
ARQUIVOS_WAV = [
    "audio_1.wav",
    "audio_2.wav",
    "audio_3.wav",
    "audio_4.wav",
    "audio_5.wav",
    "audio_6.wav",
]

PAUSA_ENTRE_AUDIOS_S = 1.0  # Pausa de silêncio (em segundos) entre um .wav e o próximo
CHUNK = 1024
SOURCE_ID = "p5-wav-loop-test"

# ==========================================
# 2. CONTRATOS SHM (IDÊNTICO AO I5)
# ==========================================
RING_SHM_NAME = "jetson_audio_ring_shm"
RING_HEADER_FORMAT = "<Q"
RING_HEADER_SIZE = struct.calcsize(RING_HEADER_FORMAT)  # 8 bytes
RING_NUM_SLOTS = 8
RING_SLOT_SIZE = 8192
RING_TOTAL_SIZE = RING_HEADER_SIZE + (RING_NUM_SLOTS * RING_SLOT_SIZE)  # 65.544 bytes

SINGLE_SHM_NAME = "jetson_audio_stream_raw"
SINGLE_TOTAL_SIZE = 16384

PACKET_HEADER_FORMAT = "<II"
PACKET_HEADER_SIZE = struct.calcsize(PACKET_HEADER_FORMAT)


def criar_shm_limpa(nome: str, tamanho: int) -> shared_memory.SharedMemory:
    caminho_shm = f"/dev/shm/{nome}"
    if os.path.exists(caminho_shm):
        try:
            os.unlink(caminho_shm)
        except PermissionError:
            raise PermissionError(
                f"O segmento '{caminho_shm}' pertence a outro usuário. "
                f"Execute antes: sudo rm -f {caminho_shm}"
            )
    shm = shared_memory.SharedMemory(name=nome, create=True, size=tamanho)
    os.chmod(caminho_shm, 0o666)
    return shm


def carregar_wav_mono_s16(caminho: str) -> tuple[bytes, int]:
    """Lê um arquivo .wav e garante saída em PCM 16-bit (S16LE) Mono."""
    if not os.path.exists(caminho):
        raise FileNotFoundError(f"Arquivo de áudio não encontrado: {caminho}")

    with wave.open(caminho, "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        raw_bytes = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError(f"{caminho}: esperado WAV 16-bit (sampwidth=2), recebido sampwidth={sampwidth}")

    # Se o .wav for estéreo, converte para mono fazendo a média dos canais
    if n_channels > 1:
        arr = np.frombuffer(raw_bytes, dtype="<i2").reshape(-1, n_channels)
        mono_arr = arr.mean(axis=1).astype("<i2")
        raw_bytes = mono_arr.tobytes()

    return raw_bytes, framerate


shm_ring = None
shm_single = None

try:
    shm_ring = criar_shm_limpa(RING_SHM_NAME, RING_TOTAL_SIZE)
    shm_single = criar_shm_limpa(SINGLE_SHM_NAME, SINGLE_TOTAL_SIZE)
    shm_ring.buf[:RING_HEADER_SIZE] = struct.pack(RING_HEADER_FORMAT, 0)

    def publicar_frame(frame_id: int, meta_dict: dict, audio_bytes: bytes) -> None:
        json_bytes = json.dumps(meta_dict, ensure_ascii=False).encode("utf-8")
        tam_json = len(json_bytes)
        tam_audio = len(audio_bytes)
        total_packet = PACKET_HEADER_SIZE + tam_json + tam_audio

        if total_packet > RING_SLOT_SIZE:
            raise ValueError(f"Pacote ({total_packet} B) excede o slot ({RING_SLOT_SIZE} B)")

        pacote = (
            struct.pack(PACKET_HEADER_FORMAT, tam_json, tam_audio)
            + json_bytes
            + audio_bytes
        )

        # 1. Escreve no Ring Buffer (jetson_audio_ring_shm)
        slot_idx = frame_id % RING_NUM_SLOTS
        offset = RING_HEADER_SIZE + (slot_idx * RING_SLOT_SIZE)
        shm_ring.buf[offset : offset + total_packet] = pacote
        shm_ring.buf[:RING_HEADER_SIZE] = struct.pack(RING_HEADER_FORMAT, frame_id)

        # 2. Escreve na posição única (jetson_audio_stream_raw)
        shm_single.buf[:total_packet] = pacote

    print("[P5 - WAV LOOP] Iniciando transmissão em loop dos 6 áudios... Ctrl+C para sair.")
    frame_id = 1
    ciclo = 1

    while True:
        print(f"\n--- Ciclo {ciclo} ---")
        for idx, arquivo in enumerate(ARQUIVOS_WAV, start=1):
            audio_total, rate = carregar_wav_mono_s16(arquivo)
            bytes_por_chunk = CHUNK * 2  # 2 bytes por amostra (S16LE Mono)
            duracao_chunk_s = CHUNK / float(rate)

            print(f"[P5 - WAV] Tocando [{idx}/6]: {arquivo} ({rate} Hz, Mono)")

            for pos in range(0, len(audio_total), bytes_por_chunk):
                t_inicio = time.monotonic()
                chunk_bytes = audio_total[pos : pos + bytes_por_chunk]

                # Completa com zeros (silêncio) se o último pedaço for menor que CHUNK
                if len(chunk_bytes) < bytes_por_chunk:
                    chunk_bytes += b"\x00" * (bytes_por_chunk - len(chunk_bytes))

                now_utc = datetime.now(timezone.utc)
                ts_ns = time.time_ns()
                iso_utc = now_utc.isoformat()

                meta = {
                    "schema": "ods.p5.audio_chunk",
                    "source_id": SOURCE_ID,
                    "frame_id": frame_id,
                    "captured_at": iso_utc,
                    "timestamp_sistema_ns": ts_ns,
                    "timestamp_ns": ts_ns,
                    "horario_iso": iso_utc,
                    "iso": iso_utc,
                    "rate": rate,
                    "channels": 1,
                    "arquivo_teste": arquivo,
                    "payload": {
                        "chunk_index": frame_id,
                        "captured_at": iso_utc,
                        "sample_rate": rate,
                        "channels": 1,
                        "sample_format": "S16LE",
                        "source_id": SOURCE_ID,
                    },
                }

                publicar_frame(frame_id, meta, chunk_bytes)
                frame_id += 1

                # Mantém o ritmo de tempo real para o I5 processar sem atropelar slots
                decorrido = time.monotonic() - t_inicio
                atraso = duracao_chunk_s - decorrido
                if atraso > 0:
                    time.sleep(atraso)

            if PAUSA_ENTRE_AUDIOS_S > 0:
                time.sleep(PAUSA_ENTRE_AUDIOS_S)

        ciclo += 1

except KeyboardInterrupt:
    print("\n[P5 - WAV LOOP] Encerrando simulação...")
finally:
    for seg in (shm_ring, shm_single):
        if seg is not None:
            try:
                seg.close()
                seg.unlink()
            except FileNotFoundError:
                pass
    print("[P5 - WAV LOOP] Segmentos removidos de /dev/shm.")
