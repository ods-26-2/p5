import json
import struct
import time
import numpy as np
from multiprocessing import shared_memory

NUM_SLOTS = 8
SLOT_SIZE = 8192
HEADER_SIZE = 8
SHM_NAME = "jetson_audio_ring_shm"

shm = shared_memory.SharedMemory(name=SHM_NAME)

def ler_slot(frame_id):
    slot_idx = frame_id % NUM_SLOTS
    offset = HEADER_SIZE + (slot_idx * SLOT_SIZE)
    
    tam_json, tam_audio = struct.unpack('<II', shm.buf[offset : offset + 8])
    json_raw = bytes(shm.buf[offset + 8 : offset + 8 + tam_json]).decode('utf-8')
    audio_raw = bytes(shm.buf[offset + 8 + tam_json : offset + 8 + tam_json + tam_audio])
    
    amostras_np = np.frombuffer(audio_raw, dtype=np.int16)
    return json.loads(json_raw), amostras_np

# Sincroniza com o frame atual no momento em que o consumidor inicia
ultimo_lido = struct.unpack('<Q', shm.buf[:8])[0]
print(f"Conectado à Shared Memory a partir do frame {ultimo_lido}...")

try:
    while True:
        ultimo_disponivel = struct.unpack('<Q', shm.buf[:8])[0]
        
        # Se o consumidor atrasou mais que 8 frames, avança para não ler dados sobrescritos
        if ultimo_disponivel - ultimo_lido > NUM_SLOTS:
            ultimo_lido = ultimo_disponivel - NUM_SLOTS
            
        # Lê todos os frames pendentes em ordem cronológica
        while ultimo_lido < ultimo_disponivel:
            ultimo_lido += 1
            meta, audio_np = ler_slot(ultimo_lido)
            
            # --- SEU PROCESSAMENTO NA JETSON ENTRA AQUI ---
            # audio_np já é um array numpy int16 pronto para TensorRT/PyTorch/NumPy
            print(f"Frame {meta['frame_id']} | TS: {meta['timestamp_sistema_ns']} | Samples: {len(audio_np)}")
            
        time.sleep(0.002)

except KeyboardInterrupt:
    print("\nConsumidor encerrado.")
finally:
    shm.close()