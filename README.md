# P5 — Captura de Áudio ALSA e Streaming via Shared Memory (NVIDIA Jetson)

Módulo produtor de áudio em tempo real do componente **P5**, projetado para capturar áudio de um microfone USB-C via driver **ALSA** (`PyAudio`) na **NVIDIA Jetson** e transmitir os blocos de áudio bruto (PCM) e metadados diretamente para o componente **I5 (`inf_i5`)** através de **POSIX Shared Memory (`/dev/shm`)** em estrutura de *Ring Buffer*.

---

## Arquitetura e Integração com o I5

Para eliminar a latência de rede e evitar sobrecarga em brokers externos durante o processamento em tempo real na borda, o P5 escreve diretamente na memória RAM compartilhada com o consumidor do I5 (`ShmAudioConsumer`):

```text
[ Microfone USB-C ] ──(ALSA)──> [ produtor_shm_ring.py ]
                                         │
                             (Escrita em /dev/shm)
                                         ▼
                  ┌─────────────────────────────────────────────┐
                  │   Shared Memory: "jetson_audio_ring_shm"    │
                  │   Total: 65.544 bytes (8B Header + 8 Slots) │
                  └─────────────────────────────────────────────┘
                                         │
                             (Leitura em /dev/shm)
                                         ▼
                        [ I5: ShmAudioConsumer (ring) ]
```

### Contrato Binário da Shared Memory
* **Nome do Segmento:** `jetson_audio_ring_shm` (`/dev/shm/jetson_audio_ring_shm`)
* **Tamanho Total:** `65.544 bytes`
* **Cabeçalho Global (`0..7`):** `uint64` (`<Q`) indicando o último `frame_id` escrito (iniciando em `1`).
* **Slots (`8` slots × `8.192` bytes):** Índice calculado por `frame_id % 8`. Cada slot contém:
  * **Bytes `0..3` (`<I`):** Tamanho do payload JSON (`tam_json`).
  * **Bytes `4..7` (`<I`):** Tamanho do áudio PCM bruto (`tam_audio`).
  * **Payload JSON:** Metadados no schema canônico `ods.p5.audio_chunk`.
  * **Payload PCM:** Amostras de áudio brutas (`S16LE` / `int16`, Mono, `44.1 kHz`).

### Schema de Metadados (`ods.p5.audio_chunk`) e Base Temporal
Para permitir que o I5 calcule a diferença de tempo (*skew*) em relação aos frames de vídeo, o relógio é registrado na mesma base **UTC (ISO 8601)** e em nanossegundos do sistema:

```json
{
  "schema": "ods.p5.audio_chunk",
  "source_id": "p5-mic-usbc-01",
  "frame_id": 1,
  "captured_at": "2026-12-02T13:50:00.123456+00:00",
  "timestamp_sistema_ns": 1764683400123456000,
  "payload": {
    "chunk_index": 1,
    "captured_at": "2026-12-02T13:50:00.123456+00:00",
    "sample_rate": 44100,
    "channels": 1,
    "sample_format": "S16LE",
    "source_id": "p5-mic-usbc-01"
  }
}
```

---

## Pré-requisitos e Instalação

Na NVIDIA Jetson (Ubuntu / JetPack), instale as dependências de áudio:

```bash
sudo apt update
sudo apt install python3-pyaudio portaudio19-dev -y
```

Verifique se o microfone USB-C foi reconhecido pelo ALSA:

```bash
arecord -l
```

---

## Como Executar e Validar

### 1. Iniciar o Produtor P5
Execute o produtor antes (ou durante) a execução do I5. Caso exista um segmento antigo em `/dev/shm`, o script realiza o `unlink()` e recria a memória limpa automaticamente (acionando a reconexão por *inode* no I5):

```bash
python3 produtor_shm_ring.py
```

### 2. Verificar o Segmento na Jetson
Em outro terminal, confirme que o segmento foi criado com o tamanho exato esperado pelo I5 (`65544` bytes):

```bash
ls -l /dev/shm/jetson_audio_ring_shm
```

### 3. Configurar o Ambiente do I5 (se necessário)
Garanta que o serviço `inf_i5` esteja apontando para o segmento em modo `ring`:

```bash
export P5_SHM_NAME="jetson
