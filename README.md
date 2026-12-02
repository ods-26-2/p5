# \# P5 — Captura de Áudio ALSA e Streaming via Shared Memory (NVIDIA Jetson)

# 

# Módulo produtor de áudio em tempo real do componente \*\*P5\*\*, projetado para capturar áudio de um microfone USB-C via driver \*\*ALSA\*\* (`PyAudio`) na \*\*NVIDIA Jetson\*\* e transmitir os blocos de áudio bruto (PCM) e metadados diretamente para o componente \*\*I5 (`inf\_i5`)\*\* através de \*\*POSIX Shared Memory (`/dev/shm`)\*\* em estrutura de \*Ring Buffer\*.

# 

# \---

# 

# \## Arquitetura e Integração com o I5

# 

# Para eliminar a latência de rede e evitar sobrecarga em brokers externos durante o processamento em tempo real na borda, o P5 escreve diretamente na memória RAM compartilhada com o consumidor do I5 (`ShmAudioConsumer`):

# 

# ```text

# \[ Microfone USB-C ] ──(ALSA)──> \[ produtor\_shm\_ring.py ]

# &#x20;                                        │

# &#x20;                            (Escrita em /dev/shm)

# &#x20;                                        ▼

# &#x20;                 ┌─────────────────────────────────────────────┐

# &#x20;                 │   Shared Memory: "jetson\_audio\_ring\_shm"    │

# &#x20;                 │   Total: 65.544 bytes (8B Header + 8 Slots) │

# &#x20;                 └─────────────────────────────────────────────┘

# &#x20;                                        │

# &#x20;                            (Leitura em /dev/shm)

# &#x20;                                        ▼

# &#x20;                       \[ I5: ShmAudioConsumer (ring) ]

# ```

# 

# \### Contrato Binário da Shared Memory

# \* \*\*Nome do Segmento:\*\* `jetson\_audio\_ring\_shm` (`/dev/shm/jetson\_audio\_ring\_shm`)

# \* \*\*Tamanho Total:\*\* `65.544 bytes`

# \* \*\*Cabeçalho Global (`0..7`):\*\* `uint64` (`<Q`) indicando o último `frame\_id` escrito (iniciando em `1`).

# \* \*\*Slots (`8` slots × `8.192` bytes):\*\* Índice calculado por `frame\_id % 8`. Cada slot contém:

# &#x20; \* \*\*Bytes `0..3` (`<I`):\*\* Tamanho do payload JSON (`tam\_json`).

# &#x20; \* \*\*Bytes `4..7` (`<I`):\*\* Tamanho do áudio PCM bruto (`tam\_audio`).

# &#x20; \* \*\*Payload JSON:\*\* Metadados no schema canônico `ods.p5.audio\_chunk`.

# &#x20; \* \*\*Payload PCM:\*\* Amostras de áudio brutas (`S16LE` / `int16`, Mono, `44.1 kHz`).

# 

# \### Schema de Metadados (`ods.p5.audio\_chunk`) e Base Temporal

# Para permitir que o I5 calcule a diferença de tempo (\*skew\*) em relação aos frames de vídeo, o relógio é registrado na mesma base \*\*UTC (ISO 8601)\*\* e em nanossegundos do sistema:

# 

# ```json

# {

# &#x20; "schema": "ods.p5.audio\_chunk",

# &#x20; "source\_id": "p5-mic-usbc-01",

# &#x20; "frame\_id": 1,

# &#x20; "captured\_at": "2026-12-02T13:50:00.123456+00:00",

# &#x20; "timestamp\_sistema\_ns": 1764683400123456000,

# &#x20; "payload": {

# &#x20;   "chunk\_index": 1,

# &#x20;   "captured\_at": "2026-12-02T13:50:00.123456+00:00",

# &#x20;   "sample\_rate": 44100,

# &#x20;   "channels": 1,

# &#x20;   "sample\_format": "S16LE",

# &#x20;   "source\_id": "p5-mic-usbc-01"

# &#x20; }

# }

# ```

# 

# \---

# 

# \## Pré-requisitos e Instalação

# 

# Na NVIDIA Jetson (Ubuntu / JetPack), instale as dependências de áudio:

# 

# ```bash

# sudo apt update

# sudo apt install python3-pyaudio portaudio19-dev -y

# ```

# 

# Verifique se o microfone USB-C foi reconhecido pelo ALSA:

# 

# ```bash

# arecord -l

# ```

# 

# \---

# 

# \## Como Executar e Validar

# 

# \### 1. Iniciar o Produtor P5

# Execute o produtor antes (ou durante) a execução do I5. Caso exista um segmento antigo em `/dev/shm`, o script realiza o `unlink()` e recria a memória limpa automaticamente (acionando a reconexão por \*inode\* no I5):

# 

# ```bash

# python3 produtor\_shm\_ring.py

# ```

# 

# \### 2. Verificar o Segmento na Jetson

# Em outro terminal, confirme que o segmento foi criado com o tamanho exato esperado pelo I5 (`65544` bytes):

# 

# ```bash

# ls -l /dev/shm/jetson\_audio\_ring\_shm

# ```

# 

# \### 3. Configurar o Ambiente do I5 (se necessário)

# Garanta que o serviço `inf\_i5` esteja apontando para o segmento em modo `ring`:

# 

# ```bash

# export P5\_SHM\_NAME="jetson\_audio\_ring\_shm"

# export P5\_SHM\_MODE="ring"

# ```

# 

# \### Encerramento

# Pressione `Ctrl + C` no terminal do produtor. O script encerrará o stream ALSA e removerá `/dev/shm/jetson\_audio\_ring\_shm` automaticamente.

# 

# \---

# 

# \## Estrutura do Repositório

# 

# \* `produtor\_shm\_ring.py`: Captura contínua de áudio via ALSA e escrita no \*Ring Buffer\* da Shared Memory seguindo o contrato `ods.p5.audio\_chunk`.

# \* `consumidor\_shm\_ring.py`: Script auxiliar local para testes isolados de leitura do \*Ring Buffer\* sem depender do pipeline completo do I5.

