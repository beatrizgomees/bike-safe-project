"""Roda o Sensor Virtual dentro do Docker (serviço "sensor" do compose.yaml).

Por padrão, só faz a carga dos dados:
  1. espera o Módulo de Processamento ficar online no broker;
  2. publica as bases (acidentes, ciclovias, estações) e espera o MP processar e gravar;
  3. encerra.

A transmissão de acidentes um a um ("tempo real") fica DESLIGADA. Ela só roda quando
LIMITE_EVENTOS for maior que 0 — o experimento de latência (testes/exp1_latencia.py)
liga essa etapa sozinho, porque precisa dela para medir.

Ajustes pelo .env ou com -e (opcionais):
  LIMITE_CRUZAMENTO  acidentes cruzados com a malha (vazio = padrão, "todos" = todos)  padrão 50
  LIMITE_EVENTOS     acidentes transmitidos um a um (0 = não transmite)              padrão 0
  INTERVALO_S        segundos entre um acidente e outro, se transmitir                padrão 2
"""
import os
import time

from src.sensor.sensor_virtual import SensorVirtual


def numero(nome, padrao, tipo=int):
    valor = os.getenv(nome, "").strip()
    if valor == "":
        return padrao
    if valor.lower() in ("none", "todos"):
        return None
    return tipo(valor)


def main():
    limite_cruzamento = numero("LIMITE_CRUZAMENTO", 50)
    limite_eventos = numero("LIMITE_EVENTOS", 0)
    intervalo_s = numero("INTERVALO_S", 2.0, float)

    sv = SensorVirtual.padrao()

    try:
        sv.iniciar()
        print("[SV] aguardando o Módulo de Processamento ficar online...")
        sv.mqtt.aguardar_online(["mp"])

        resposta = sv.publicar_bases(limite_cruzamento=limite_cruzamento)

        if "erro" in resposta:
            raise RuntimeError(f"O MP falhou: {resposta['erro']}")

        print("[SV] MP concluiu:", resposta["resumo"])

        if limite_eventos:
            sv.transmitir_acidentes(limite=limite_eventos, intervalo_s=intervalo_s)
            time.sleep(5)  # deixa o MP tratar e enviar o último evento
            print("[SV] transmissão concluída.")

        print("[SV] carga concluída.")
    finally:
        sv.parar()


if __name__ == "__main__":
    main()