# Plano de Avaliação de Desempenho — Bike Safe (método de Raj Jain)

Este plano segue os 10 passos do Box 2.2 de Jain (1991). Os scripts desta pasta executam os passos 7 a 10 e geram as tabelas e os gráficos para a seção de Avaliação de Desempenho.

## 1. Objetivo e fronteira do sistema

**Objetivo:** verificar se a arquitetura do Bike Safe (1) entrega cada acidente ao usuário com baixa latência, mesmo com o aumento da taxa de eventos, e (2) atende às consultas do aplicativo com tempo de resposta aceitável, mesmo com o aumento do número de usuários simultâneos.

**Fronteira do sistema:** fazem parte do sistema avaliado o Sensor Virtual, o broker Mosquitto, o Módulo de Processamento, o PostgreSQL e a API Java, todos rodando em contêineres Docker em um único computador. O aplicativo Flutter e a rede externa ficam **fora** da fronteira. A API é exercitada por um cliente sintético, e o tempo de renderização do app não é medido.

## 2. Serviços e resultados possíveis

| Serviço | Resultado correto | Falhas possíveis |
|---|---|---|
| S1. Entrega de acidente em tempo real (sensor → broker → processamento → tópico do app) | O acidente enriquecido é publicado em `bikesafe/app/acidente` | Atraso alto; evento perdido; evento duplicado |
| S2. Consulta à API (resumo, acidentes, ciclovias) | Resposta HTTP 200 com os dados | Lentidão; erro 5xx; conexão recusada |

O estudo mede o desempenho no funcionamento **correto**. Os erros são contados (taxa de entrega, % de erros), mas não são o foco.

## 3. Métricas

| Métrica | Serviço | Definição |
|---|---|---|
| **M1. Latência ponta a ponta (ms)** | S1 | Tempo entre a publicação do acidente pelo Sensor Virtual e a publicação do resultado pelo Processamento, medido por um único observador MQTT, o que evita erro de sincronização de relógios |
| **M2. Tempo de resposta da API (ms)** | S2 | Tempo entre o envio da requisição HTTP e o recebimento da resposta completa |
| Auxiliares | S1 / S2 | Taxa de entrega (%), percentil 95 e vazão (req/s) |

## 4. Parâmetros

**Do sistema** (mantidos fixos e registrados pelo `ambiente.py`):
- CPU, memória e sistema operacional do computador;
- recursos alocados ao Docker;
- versões do Mosquitto, PostgreSQL, Python e Java;
- QoS 1 no MQTT;
- cache de geocodificação já aquecido;
- volume de dados no banco.

**Da carga de trabalho:**
- intervalo entre eventos do sensor;
- quantidade de eventos por rodada;
- número de usuários simultâneos;
- tipo de consulta (tamanho e custo da resposta);
- requisições por rodada.

## 5. Fatores e níveis

| Experimento | Fator | Níveis |
|---|---|---|
| E1 | Intervalo entre eventos (taxa de chegada) | 2,0 s · 1,0 s · 0,5 s · 0,1 s (0,5 a 10 eventos/s) |
| E2 | Usuários simultâneos | 1 · 10 · 25 · 50 |
| E2 | Tipo de consulta | resumo (agregação) · acidentes (lista com junções) · ciclovias (resposta grande) |

Todos os demais parâmetros ficam fixos. Os resultados valem para o hardware e as versões registradas.

## 6. Técnica de avaliação

**Medição** em protótipo, porque o sistema já está implementado.

## 7. Carga de trabalho

**Sintética:**
- **E1:** o próprio Sensor Virtual reemite acidentes reais das bases abertas do Recife, no ritmo definido pelo fator.
- **E2:** um cliente HTTP com várias threads envia requisições sem pausa entre elas (malha fechada), depois de 20 requisições de aquecimento por rota.

## 8. Projeto dos experimentos

| Experimento | Projeto | Combinações | Replicações | Execuções |
|---|---|---|---|---|
| E1 | Fator único | 4 | 5 (30 eventos cada) | 20 |
| E2 | Fatorial completo 4 × 3 | 12 | 5 (200 requisições cada) | 60 |

A ordem das execuções é **aleatória**, para não confundir o efeito do fator com o aquecimento do sistema.

## 9. Análise

- Cada replicação gera uma observação: a média da replicação.
- Para cada nível, a análise calcula a média e o **intervalo de confiança de 95%** pela distribuição t de Student (R−1 graus de liberdade), além do percentil 95 de todas as medições.
- **Duas médias são consideradas diferentes quando os intervalos de confiança não se sobrepõem.**

## 10. Apresentação

O `analisar.py` gera:
- `tabelas.md`, com as tabelas prontas para o relatório;
- `fig_exp1_latencia.png`, com a latência em função da taxa de chegada;
- `fig_exp2_tempo_resposta.png`, com o tempo de resposta por usuários e por rota;
- `fig_exp2_vazao.png`, com a vazão por usuários e por rota.

Complemente com screenshots do app, do MQTT Explorer e da rota `/api/tempo-real/status` durante os testes.

---

## Como executar

Todos os comandos rodam na raiz do `bike-safe-project`. Durante os experimentos, feche programas pesados e não use o computador, porque outras cargas fora do sistema distorcem as medidas.

```powershell
# 0. Dependências do cliente de teste (uma vez)
python -m pip install paho-mqtt matplotlib

# 1. Subir o sistema, SEM o sensor (os experimentos o disparam)
docker compose up -d postgres mosquitto processamento api

# 2. Registrar o ambiente (setup)
python testes/ambiente.py

# 3. Aquecer: uma transmissão completa, que enche o banco e o cache de geocodificação
docker compose run --rm sensor

# 4. Experimento 1 — latência (cerca de 30 a 40 min)
python testes/exp1_latencia.py --reps 5 --eventos 30

# 5. Experimento 2 — API (cerca de 5 a 10 min)
python testes/exp2_api.py --reps 5 --requisicoes 200

# 6. Tabelas e gráficos
python testes/analisar.py
```

Os dados brutos ficam em `testes/resultados/exp1_latencia_*.csv` e `exp2_api_*.csv` e servem de evidência.
