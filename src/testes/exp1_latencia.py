"""Experimento 1 — Latência ponta a ponta do caminho em tempo real (metodologia de Raj Jain).

Métrica:  latência (ms) entre o Sensor Virtual publicar um acidente (bikesafe/eventos/acidente)
          e o Módulo de Processamento publicar o resultado (bikesafe/app/acidente).
          Também registra a taxa de entrega (processados / emitidos).
Fator:    intervalo entre eventos do sensor (carga de trabalho), níveis padrão 2.0, 1.0, 0.5 e 0.1 s.
Projeto:  fator único, com R replicações por nível (padrão 5).

Um único observador (este script) vê a publicação e o resultado, então os dois instantes
vêm do mesmo relógio: não há erro de sincronização entre máquinas.

Como usar (na raiz do bike-safe-project, com postgres, mosquitto, processamento e api no ar):
    docker compose up -d postgres mosquitto processamento api
    python testes/exp1_latencia.py
    python testes/exp1_latencia.py --intervalos 2 1 0.5 0.1 --reps 5 --eventos 30

Cada rodada executa:  docker compose run --rm -e INTERVALO_S=... -e LIMITE_EVENTOS=... sensor
Saída: testes/resultados/exp1_latencia_<data>.csv  (uma linha por acidente emitido)
"""
import argparse
import json
import subprocess
import threading
import time
from datetime import datetime

from comum import (MQTT_HOST, MQTT_PORT, PREFIXO, PASTA_RESULTADOS, achar_protocolo,
                   agora, novo_cliente_mqtt)

TOPICO_EVENTO = PREFIXO + "eventos/acidente"


def normalizar(protocolo):
    """Mesmo acidente pode vir como "293267,0", "293267.0", 293267.0 ou "293267"."""
    p = str(protocolo).strip().replace(",", ".")
    try:
        f = float(p)
        return str(int(f)) if f.is_integer() else p
    except ValueError:
        return p
TOPICO_PROCESSADO = PREFIXO + "app/acidente"


class Monitor:
    """Assina os dois tópicos e guarda o instante em que cada protocolo aparece em cada um."""

    def __init__(self):
        self.trava = threading.Lock()
        self.ativo = False
        self.emitidos, self.processados = {}, {}
        self.nao_casados = 0
        self.cliente = novo_cliente_mqtt(f"exp1-monitor-{int(time.time())}")
        self.cliente.on_connect = lambda c, *_: c.subscribe([(TOPICO_EVENTO, 1), (TOPICO_PROCESSADO, 1)])
        self.cliente.on_message = self._ao_receber

    def conectar(self):
        self.cliente.connect(MQTT_HOST, MQTT_PORT)
        self.cliente.loop_start()
        time.sleep(1)

    def comecar_rodada(self):
        with self.trava:
            self.emitidos, self.processados = {}, {}
            self.nao_casados = 0
            self.ativo = True

    def terminar_rodada(self):
        with self.trava:
            self.ativo = False
            return dict(self.emitidos), dict(self.processados)

    def _ao_receber(self, _c, _d, msg):
        t = time.perf_counter()
        if not self.ativo:
            return
        try:
            protocolo = achar_protocolo(json.loads(msg.payload.decode("utf-8")))
        except ValueError:
            return
        if not protocolo:
            return
        protocolo = normalizar(protocolo)
        if msg.topic == TOPICO_PROCESSADO and protocolo not in self.emitidos:
            self.nao_casados += 1
        with self.trava:
            if msg.topic == TOPICO_EVENTO:
                self.emitidos.setdefault(protocolo, t)
            elif msg.topic == TOPICO_PROCESSADO and protocolo in self.emitidos:
                self.processados.setdefault(protocolo, t)

    def fechar(self):
        self.cliente.loop_stop()
        self.cliente.disconnect()


def rodar_sensor(intervalo, eventos, cruzamento):
    cmd = ["docker", "compose", "run", "--rm",
           "-e", f"INTERVALO_S={intervalo}",
           "-e", f"LIMITE_EVENTOS={eventos}",
           "-e", f"LIMITE_CRUZAMENTO={cruzamento}",
           "sensor"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-1500:], r.stderr[-1500:])
        raise RuntimeError("O sensor terminou com erro (veja a saída acima).")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--intervalos", type=float, nargs="+", default=[2.0, 1.0, 0.5, 0.1])
    ap.add_argument("--reps", type=int, default=5, help="replicações por nível")
    ap.add_argument("--eventos", type=int, default=30, help="acidentes transmitidos por rodada")
    ap.add_argument("--cruzamento", type=int, default=10,
                    help="LIMITE_CRUZAMENTO da carga das bases (menor = rodada mais curta)")
    ap.add_argument("--espera", type=float, default=10, help="segundos de espera após o sensor terminar")
    args = ap.parse_args()

    PASTA_RESULTADOS.mkdir(exist_ok=True)
    arquivo = PASTA_RESULTADOS / f"exp1_latencia_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with open(arquivo, "w", encoding="utf-8") as f:
        f.write("intervalo_s,rep,protocolo,latencia_ms,processado\n")

    monitor = Monitor()
    monitor.conectar()

    # ordem aleatória das rodadas evita confundir o efeito do fator com o aquecimento do sistema
    import random
    rodadas = [(i, r) for i in args.intervalos for r in range(1, args.reps + 1)]
    random.shuffle(rodadas)

    try:
        for n, (intervalo, rep) in enumerate(rodadas, 1):
            print(f"[{agora()}] rodada {n}/{len(rodadas)}: intervalo={intervalo}s rep={rep}")
            monitor.comecar_rodada()
            rodar_sensor(intervalo, args.eventos, args.cruzamento)
            time.sleep(args.espera)
            emitidos, processados = monitor.terminar_rodada()

            latencias = []
            with open(arquivo, "a", encoding="utf-8") as f:
                for p, t0 in emitidos.items():
                    t1 = processados.get(p)
                    ms = round((t1 - t0) * 1000, 2) if t1 else ""
                    if t1:
                        latencias.append(ms)
                    f.write(f"{intervalo},{rep},{p},{ms},{'sim' if t1 else 'nao'}\n")

            media = sum(latencias) / len(latencias) if latencias else float("nan")
            print(f"           emitidos={len(emitidos)} processados={len(latencias)} "
                  f"latência média={media:.0f} ms")
            if emitidos and not latencias:
                print(f"           ATENÇÃO: nenhum resultado casou com os eventos "
                      f"({monitor.nao_casados} resultados com outro protocolo chegaram em app/acidente).")
    finally:
        monitor.fechar()

    print(f"\nDados brutos salvos em {arquivo}")
    print("Para tabelas e gráficos:  python testes/analisar.py")


if __name__ == "__main__":
    main()