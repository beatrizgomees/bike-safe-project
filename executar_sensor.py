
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