import json
import struct
import time
import pyaudio
from datetime import datetime, timezone
from multiprocessing import shared_memory

# ==========================================
# 1. CONTRATO SHM (IDÊNTICO AO I5)
# ==========================================
SHM_NAME = "jetson_audio_ring_shm"
RING_HEADER_FORMAT = "<Q"
RING_HEADER_SIZE = struct.calcsize(RING_HEADER_FORMAT)  # 8 bytes
RING_NUM_SLOTS = 8
RING_SLOT_SIZE = 8192
SHM_TOTAL_SIZE = RING_HEADER_SIZE + (RING_NUM_SLOTS * RING_SLOT_SIZE)  # 65.544 bytes

PACKET_HEADER_FORMAT = "<II"
PACKET_HEADER_SIZE = struct.calcsize(PACKET_HEADER_FORMAT)  # 8 bytes

# ==========================================
# 2. CONFIGURAÇÕES DE ÁUDIO
# ==========================================
FORMAT = pyaudio.paInt16
SAMPLE_FORMAT_STR = "S16LE"
CHANNELS = 1
RATE = 44100          # O I5 faz resample automático para 16kHz se necessário
CHUNK = 1024          # 2048 bytes em S16LE Mono (cabe com folga nos 8192 bytes do slot)
SOURCE_ID = "p5-mic-usbc-01"

# Inicializa ou limpa segmento existente em /dev/shm
try:
    shm = shared_memory.SharedMemory(name=SHM_NAME, create=True, size=SHM_TOTAL_SIZE)
except FileExistsError:
    old_shm = shared_memory.SharedMemory(name=SHM_NAME, create=False)
    old_shm.close()
    old_shm.unlink()
    shm = shared_memory.SharedMemory(name=SHM_NAME, create=True, size=SHM_TOTAL_SIZE)

# Zera o ponteiro global
shm.buf[:RING_HEADER_SIZE] = struct.pack(RING_HEADER_FORMAT, 0)


def escrever_slot(frame_id: int, meta_dict: dict, audio_bytes: bytes) -> None:
    json_bytes = json.dumps(meta_dict, ensure_ascii=False).encode("utf-8")
    tam_json = len(json_bytes)
    tam_audio = len(audio_bytes)
    total_packet = PACKET_HEADER_SIZE + tam_json + tam_audio

    if total_packet > RING_SLOT_SIZE:
        raise ValueError(f"Pacote ({total_packet} B) excede slot ({RING_SLOT_SIZE} B)")

    slot_idx = frame_id % RING_NUM_SLOTS
    offset = RING_HEADER_SIZE + (slot_idx * RING_SLOT_SIZE)

    # Escreve cabeçalho do pacote (<II) + JSON + PCM bruto
    shm.buf[offset : offset + PACKET_HEADER_SIZE] = struct.pack(
        PACKET_HEADER_FORMAT, tam_json, tam_audio
    )
    shm.buf[offset + PACKET_HEADER_SIZE : offset + PACKET_HEADER_SIZE + tam_json] = json_bytes
    shm.buf[
        offset + PACKET_HEADER_SIZE + tam_json : offset + total_packet
    ] = audio_bytes

    # Atualiza o cabeçalho global (<Q) indicando ao I5 que o frame está pronto
    shm.buf[:RING_HEADER_SIZE] = struct.pack(RING_HEADER_FORMAT, frame_id)


# ==========================================
# 3. IDENTIFICAÇÃO ALSA DO MICROFONE USB-C
# ==========================================
p = pyaudio.PyAudio()
device_index = None

for i in range(p.get_device_count()):
    dev = p.get_device_info_by_host_api_device_index(0, i)
    nome = dev.get("name", "")
    if dev.get("maxInputChannels", 0) > 0 and ("USB" in nome.upper() or "AUDIO" in nome.upper()):
        device_index = i
        print(f"[P5 - ALSA] Microfone USB encontrado: {nome} (Índice {i})")
        break

if device_index is None:
    device_index = p.get_default_input_device_info()["index"]
    print(f"[P5 - ALSA] Usando dispositivo padrão (Índice {device_index})")

stream = p.open(
    format=FORMAT,
    channels=CHANNELS,
    rate=RATE,
    input=True,
    input_device_index=device_index,
    frames_per_buffer=CHUNK,
)

print(f"[P5 - SHM] Publicando em '/dev/shm/{SHM_NAME}' ({SHM_TOTAL_SIZE} bytes)... Ctrl+C para sair.")
frame_id = 1

try:
    while True:
        audio_raw = stream.read(CHUNK, exception_on_overflow=False)

        # Relógio na mesma base UTC do vídeo
        now_utc = datetime.now(timezone.utc)
        ts_ns = time.time_ns()
        captured_at_iso = now_utc.isoformat()

        # Schema canônico ods.p5.audio_chunk compatível com I5
        meta = {
            "schema": "ods.p5.audio_chunk",
            "source_id": SOURCE_ID,
            "frame_id": frame_id,
            "captured_at": captured_at_iso,
            "timestamp_sistema_ns": ts_ns,
            "payload": {
                "chunk_index": frame_id,
                "captured_at": captured_at_iso,
                "sample_rate": RATE,
                "channels": CHANNELS,
                "sample_format": SAMPLE_FORMAT_STR,
                "source_id": SOURCE_ID,
            },
        }

        escrever_slot(frame_id, meta, audio_raw)
        frame_id += 1

except KeyboardInterrupt:
    print("\n[P5 - SHM] Encerrando captura...")
finally:
    stream.stop_stream()
    stream.close()
    p.terminate()
    shm.close()
    shm.unlink()
    print("[P5 - SHM] Segmento removido de /dev/shm.")