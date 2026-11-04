import json
import time
import wave
import pyaudio
from datetime import datetime

# ==========================================
# 1. CONFIGURAÇÕES DE ÁUDIO E ARQUIVOS
# ==========================================
FORMAT = pyaudio.paInt16  # Resolução de 16 bits
CHANNELS = 1              # Mono
RATE = 48000              # Taxa de amostragem (44.1 kHz)
CHUNK = 1024              # Tamanho do bloco de áudio
RECORD_SECONDS = 6        # Tempo total da gravação em segundos

OUTPUT_WAV = "gravacao_audio.wav"
OUTPUT_JSON = "telemetria_sistema.json"

# ==========================================
# 2. IDENTIFICAÇÃO DINÂMICA DO DISPOSITIVO ALSA
# ==========================================
p = pyaudio.PyAudio()
device_index = None

print("Procurando por microfone USB no ALSA...")
for i in range(p.get_device_count()):
    dev_info = p.get_device_info_by_host_api_device_index(0, i)
    nome_dispositivo = dev_info.get("name", "")
    canais_entrada = dev_info.get("maxInputChannels", 0)
    
    if canais_entrada > 0 and ("USB" in nome_dispositivo.upper() or "AUDIO" in nome_dispositivo.upper()):
        device_index = i
        print(f"Microfone encontrado! Índice ALSA: {i} | Nome: {nome_dispositivo}")
        break

if device_index is None:
    print("Microfone USB não identificado pelo nome. Usando dispositivo padrão ALSA.")
    device_index = p.get_default_input_device_info()["index"]

# ==========================================
# 3. CAPTURA DE ÁUDIO E REGISTRO DE HORÁRIO
# ==========================================
stream = p.open(
    format=FORMAT,
    channels=CHANNELS,
    rate=RATE,
    input=True,
    input_device_index=device_index,
    frames_per_buffer=CHUNK
)

print("\nIniciando gravação...")

frames = []
telemetria = []

total_loops = int(RATE / CHUNK * RECORD_SECONDS)
tempo_inicial_ns = time.time_ns()  # Timestamp inicial do sistema em nanossegundos

for i in range(total_loops):
    # Captura o bloco de áudio do microfone
    data = stream.read(CHUNK, exception_on_overflow=False)
    frames.append(data)
    
    # Captura os timestamps do sistema no momento exato do frame
    tempo_atual_ns = time.time_ns()                           # Nanossegundos (Alta precisão)
    tempo_decorrido_ns = tempo_atual_ns - tempo_inicial_ns    # Nanossegundos desde o início
    horario_iso = datetime.now().isoformat()                  # Data/Hora formatada do sistema
    
    # Adiciona os registros no log de telemetria
    telemetria.append({
        "frame_id": i,
        "timestamp_sistema_ns": tempo_atual_ns,
        "tempo_decorrido_ms": round(tempo_decorrido_ns / 1_000_000, 3), # Milissegundos decorridos
        "horario_sistema_iso": horario_iso
    })

print("Gravação finalizada.")

# Encerra o PyAudio
stream.stop_stream()
stream.close()
p.terminate()

# ==========================================
# 4. SALVANDO O ARQUIVO WAV
# ==========================================
with wave.open(OUTPUT_WAV, 'wb') as wf:
    wf.setnchannels(CHANNELS)
    wf.setsampwidth(p.get_sample_size(FORMAT))
    wf.setframerate(RATE)
    wf.writeframes(b''.join(frames))

print(f"Áudio salvo em: {OUTPUT_WAV}")

# ==========================================
# 5. SALVANDO O ARQUIVO JSON
# ==========================================
dados_json = {
    "configuracoes": {
        "taxa_amostragem": RATE,
        "canais": CHANNELS,
        "tamanho_chunk": CHUNK,
        "duracao_segundos": RECORD_SECONDS,
        "arquivo_audio": OUTPUT_WAV,
        "inicio_gravacao_iso": datetime.now().isoformat()
    },
    "telemetria": telemetria
}

with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
    json.dump(dados_json, f, indent=4, ensure_ascii=False)

print(f"Dados do sistema salvos em: {OUTPUT_JSON}")
