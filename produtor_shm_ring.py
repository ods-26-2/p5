import json
import struct
import time
import pyaudio
from datetime import datetime
from multiprocessing import shared_memory

# ==========================================
# 1. CONFIGURAÇÕES
# ==========================================
FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 44100
CHUNK = 1024

NUM_SLOTS = 8          # Buffer circular de 8 frames (~185 ms de histórico em RAM)
SLOT_SIZE = 8192       # 8 KB por slot (comporta JSON + 2048 bytes de áudio PCM)
HEADER_SIZE = 8        # 8 bytes globais para indicar o último frame_id escrito
SHM_NAME = "jetson_audio_ring_shm"
SHM_TOTAL_SIZE = HEADER_SIZE + (NUM_SLOTS * SLOT_SIZE)

try:
    shm = shared_memory.SharedMemory(name=SHM_NAME, create=True, size=SHM_TOTAL_SIZE)
except FileExistsError:
    shm = shared_memory.SharedMemory(name=SHM_NAME, create=False, size=SHM_TOTAL_SIZE)

# Zera o cabeçalho global inicialmente
shm.buf[:HEADER_SIZE] = struct.pack('<Q', 0)

def escrever_slot(frame_id, meta_dict, audio_bytes):
    slot_idx = frame_id % NUM_SLOTS
    offset = HEADER_SIZE + (slot_idx * SLOT_SIZE)
    
    json_bytes = json.dumps(meta_dict).encode('utf-8')
    tam_json = len(json_bytes)
    tam_audio = len(audio_bytes)
    
    if 8 + tam_json + tam_audio > SLOT_SIZE:
        raise ValueError("Pacote excede o tamanho do slot")

    # Escreve dentro do slot: [tam_json (4B)] + [tam_audio (4B)] + [JSON] + [PCM]
    shm.buf[offset : offset + 8] = struct.pack('<II', tam_json, tam_audio)
    shm.buf[offset + 8 : offset + 8 + tam_json] = json_bytes
    shm.buf[offset + 8 + tam_json : offset + 8 + tam_json + tam_audio] = audio_bytes
    
    # Atualiza o ponteiro global (uint64) indicando que este frame está pronto
    shm.buf[:8] = struct.pack('<Q', frame_id)

# ==========================================
# 2. INICIALIZAÇÃO ALSA E LOOP DE CAPTURA
# ==========================================
p = pyaudio.PyAudio()
device_index = None

for i in range(p.get_device_count()):
    dev = p.get_device_info_by_host_api_device_index(0, i)
    nome = dev.get("name", "")
    if dev.get("maxInputChannels", 0) > 0 and ("USB" in nome.upper() or "AUDIO" in nome.upper()):
        device_index = i
        print(f"[Jetson ALSA] Microfone conectado: {nome} (Índice {i})")
        break

if device_index is None:
    device_index = p.get_default_input_device_info()["index"]

stream = p.open(format=FORMAT, channels=CHANNELS, rate=RATE, input=True,
                input_device_index=device_index, frames_per_buffer=CHUNK)

print("Gravando stream contínuo na Shared Memory... (Ctrl+C para sair)")
frame_id = 1

try:
    while True:
        audio_raw = stream.read(CHUNK, exception_on_overflow=False)
        
        meta = {
            "frame_id": frame_id,
            "timestamp_sistema_ns": time.time_ns(),
            "horario_iso": datetime.now().isoformat(),
            "rate": RATE,
            "channels": CHANNELS
        }
        
        escrever_slot(frame_id, meta, audio_raw)
        frame_id += 1

except KeyboardInterrupt:
    print("\nEncerrando produtor...")
finally:
    stream.stop_stream()
    stream.close()
    p.terminate()
    shm.close()
    shm.unlink()