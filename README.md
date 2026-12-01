# Captura de Áudio ALSA e Streaming via Shared Memory (NVIDIA Jetson)

Sistema de captura de áudio em tempo real utilizando microfone USB-C via driver **ALSA** (`PyAudio`) e transmissão de baixa latência entre processos na **NVIDIA Jetson** através de **Memória Compartilhada (`multiprocessing.shared_memory`)** estruturada como um *Ring Buffer* circular.

---

## Arquitetura do Sistema

Para evitar gargalos de escrita em disco (eMMC/NVMe) e eliminar a latência de brokers de rede (MQTT/Redis), o projeto utiliza um bloco de memória RAM compartilhada diretamente pelo kernel Linux (`/dev/shm`):

```text
[ Microfone USB-C ] ──(ALSA)──> [ produtor_shm_ring.py ]
                                         │
                                  (Escrita em RAM)
                                         ▼
                        ┌─────────────────────────────────┐
                        │   Shared Memory (Ring Buffer)   │
                        │    8 Slots × 8 KB (JSON + PCM)  │
                        └─────────────────────────────────┘
                                         │
                                  (Leitura em RAM)
                                         ▼
                               [ consumidor_shm_ring.py ] ──> [ Pipeline IA / Controle ]
```

### Estrutura do Pacote em Memória (Por Slot)

Cada um dos 8 slots armazena um frame completo composto por cabeçalho, metadados e áudio bruto:

* **Bytes `0..3` (`uint32`):** Tamanho do payload JSON.
* **Bytes `4..7` (`uint32`):** Tamanho dos bytes de áudio PCM.
* **Payload JSON:** `frame_id`, `timestamp_sistema_ns` (relógio do sistema em nanossegundos), `horario_iso`, `rate` e `channels`.
* **Payload PCM:** Amostras brutas de áudio (`int16`, 44.1 kHz, Mono).

---

## Pré-requisitos e Instalação

No terminal da NVIDIA Jetson (Ubuntu / JetPack), instale as dependências de áudio e Python:

```bash
sudo apt update
sudo apt install python3-pyaudio portaudio19-dev python3-numpy -y
```

*(Opcional)* Verifique se o microfone USB-C foi reconhecido pelo ALSA:

```bash
arecord -l
```

---

## Como Executar

Como os scripts se comunicam diretamente via memória RAM, eles operam como processos independentes e devem ser executados simultaneamente em dois terminais (ou com o produtor em segundo plano).

### 1. Iniciar o Produtor (`produtor_shm_ring.py`)

Responsável por identificar o microfone USB no ALSA, alocar a Shared Memory e gravar continuamente os frames de áudio e timestamps:

```bash
python3 produtor_shm_ring.py
```

### 2. Iniciar o Consumidor (`consumidor_shm_ring.py`)

Conecta-se ao bloco de memória existente, acompanha o ponteiro global do *Ring Buffer* e converte os bytes de áudio diretamente para arrays `NumPy`:

```bash
python3 consumidor_shm_ring.py
```

### Encerramento

1. Pressione `Ctrl + C` no terminal do **Consumidor**.
2. Pressione `Ctrl + C` no terminal do **Produtor** (executa `shm.unlink()` automaticamente para liberar a RAM alocada).

---

## Arquivos do Repositório

* `produtor_shm_ring.py`: Captura o stream ALSA, gera os metadados com timestamp do sistema e alimenta o buffer circular na RAM.
* `consumidor_shm_ring.py`: Lê os frames pendentes em ordem cronológica sem perda de pacotes e disponibiliza os tensores `NumPy` para processamento.