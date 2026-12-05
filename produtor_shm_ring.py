import json
import os
import struct
import time
import pyaudio
from datetime import datetime, timezone
from multiprocessing import shared_memory

# ==========================================
# 1. CONTRATOS SHM (RING BUFFER + SINGLE-SLOT)
# ==========================================
RING_SHM_NAME = "jetson_audio_ring_shm"
RING_HEADER_FORMAT = "<Q"
RING_HEADER_SIZE = struct.calcsize(RING_HEADER_FORMAT)  # 8 bytes
RING_NUM_SLOTS = 8
RING_SLOT_SIZE = 8192
RING_TOTAL_SIZE = RING_HEADER_SIZE + (RING_NUM_SLOTS * RING_SLOT_SIZE)  # 65.544 bytes

SINGLE_SHM_NAME = "jetson_audio_stream_raw"
SINGLE_TOTAL_SIZE = 16384  # 16 KB (compatível com I5 legado)

PACKET_HEADER_FORMAT = "<II"
PACKET_HEADER_SIZE = struct.calcsize(PACKET_HEADER_FORMAT)  # 8 bytes

# ==========================================
# 2. CONFIGURAÇÕES DE ÁUDIO (ALSA MONO)
# ==========================================
FORMAT = pyaudio.paInt16
SAMPLE_FORMAT_STR = "S16LE"
CHANNELS = 1
CHUNK = 1024
SOURCE_ID = "p5-mic-usbc-01"


def criar_shm_limpa(nome: str, tamanho: int) -> shared_memory.SharedMemory:
    caminho_shm = f"/dev/shm/{nome}"
    if os.path.exists(caminho_shm):
        try:
            os.unlink(caminho_shm)
        except PermissionError:
            raise PermissionError(
                f"O segmento '{caminho_shm}' pertence a outro usuário (ex: root). "
                f"Execute antes: sudo rm -f {caminho_shm}"
            )

    shm = shared_memory.SharedMemory(name=nome, create=True, size=tamanho)
    os.chmod(caminho_shm, 0o666)
    return shm


shm_ring = None
shm_single = None
p = None
stream = None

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

        # 2. Escreve na posição única a partir do byte 0 (jetson_audio_stream_raw)
        shm_single.buf[:total_packet] = pacote

    # ==========================================
    # 3. IDENTIFICAÇÃO DO MICROFONE E TAXA SUPORTADA
    # ==========================================
    p = pyaudio.PyAudio()
    device_index = None
    default_sr = 48000

    for i in range(p.get_device_count()):
        dev = p.get_device_info_by_host_api_device_index(0, i)
        nome = dev.get("name", "")
        if dev.get("maxInputChannels", 0) > 0 and ("USB" in nome.upper() or "AUDIO" in nome.upper()):
            device_index = i
            default_sr = int(dev.get("defaultSampleRate", 48000))
            print(f"[P5 - ALSA] Microfone USB encontrado: {nome} (Índice {i}, Padrão: {default_sr} Hz)")
            break

    if device_index is None:
        info_padrao = p.get_default_input_device_info()
        device_index = info_padrao["index"]
        default_sr = int(info_padrao.get("defaultSampleRate", 48000))
        print(f"[P5 - ALSA] Usando dispositivo padrão (Índice {device_index}, Padrão: {default_sr} Hz)")

    # Descobre automaticamente a sample rate aceita pelo hardware USB
    RATE = None
    for taxa_teste in [48000, default_sr, 44100, 16000, 32000]:
        try:
            if p.is_format_supported(
                taxa_teste,
                input_device=device_index,
                input_channels=CHANNELS,
                input_format=FORMAT,
            ):
                RATE = int(taxa_teste)
                print(f"[P5 - ALSA] Taxa de amostragem selecionada: {RATE} Hz")
                break
        except ValueError:
            continue

    if RATE is None:
        raise RuntimeError(f"Nenhuma taxa de amostragem compatível encontrada para o dispositivo {device_index}.")

    stream = p.open(
        format=FORMAT,
        channels=CHANNELS,
        rate=RATE,
        input=True,
        input_device_index=device_index,
        frames_per_buffer=CHUNK,
    )

    print(
        f"[P5 - SHM] Transmitindo ({RATE} Hz, Mono, S16LE) em '/dev/shm/{RING_SHM_NAME}' "
        f"e '/dev/shm/{SINGLE_SHM_NAME}'... Ctrl+C para encerrar."
    )
    frame_id = 1

    while True:
        audio_raw = stream.read(CHUNK, exception_on_overflow=False)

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
            "rate": RATE,
            "channels": CHANNELS,
            "payload": {
                "chunk_index": frame_id,
                "captured_at": iso_utc,
                "sample_rate": RATE,
                "channels": CHANNELS,
                "sample_format": SAMPLE_FORMAT_STR,
                "source_id": SOURCE_ID,
            },
        }

        publicar_frame(frame_id, meta, audio_raw)
        frame_id += 1

except KeyboardInterrupt:
    print("\n[P5 - SHM] Encerrando captura...")
finally:
    if stream is not None:
        stream.stop_stream()
        stream.close()
    if p is not None:
        p.terminate()
    for seg in (shm_ring, shm_single):
        if seg is not None:
            try:
                seg.close()
                seg.unlink()
            except FileNotFoundError:
                pass
    print("[P5 - SHM] Recursos encerrados e segmentos removidos de /dev/shm.")
