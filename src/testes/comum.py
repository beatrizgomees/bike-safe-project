"""Funções usadas por todos os testes: configuração, estatística, CSV, HTTP e MQTT."""
import csv
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

API_URL = os.getenv("API_URL", "http://localhost:8000")
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
PREFIXO = "bikesafe/"

PASTA_RESULTADOS = Path(__file__).resolve().parent / "resultados"


def agora():
    return datetime.now().strftime("%H:%M:%S")


def estatisticas(valores):
    """Resumo de uma lista de números (em ms): n, média, mediana, p95, mínimo e máximo."""
    if not valores:
        return {"n": 0}

    v = sorted(valores)

    def pct(p):
        return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]

    return {
        "n": len(v),
        "media": round(sum(v) / len(v), 1),
        "mediana": round(pct(50), 1),
        "p95": round(pct(95), 1),
        "min": round(v[0], 1),
        "max": round(v[-1], 1),
    }


def imprimir_estatisticas(titulo, est, unidade="ms"):
    if est.get("n", 0) == 0:
        print(f"  {titulo}: sem medições")
        return

    print(f"  {titulo}: n={est['n']}  média={est['media']} {unidade}  mediana={est['mediana']} {unidade}  "
          f"p95={est['p95']} {unidade}  mín={est['min']}  máx={est['max']}")


def salvar_csv(nome, linhas, colunas):
    PASTA_RESULTADOS.mkdir(exist_ok=True)
    caminho = PASTA_RESULTADOS / f"{nome}_{datetime.now():%Y%m%d_%H%M%S}.csv"

    with open(caminho, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=colunas, extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)

    print(f"  Resultados salvos em {caminho}")
    return caminho


def http(metodo, caminho, corpo=None, timeout=30):
    """Faz uma requisição e devolve (status, corpo_json_ou_texto, tempo_ms). Nunca lança erro de HTTP."""
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(
        API_URL + caminho,
        data=dados,
        method=metodo,
        headers={"Content-Type": "application/json"} if dados else {},
    )
    inicio = time.perf_counter()

    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            texto = r.read().decode("utf-8")
            status = r.status
    except urllib.error.HTTPError as e:
        texto = e.read().decode("utf-8", "replace")
        status = e.code
    except Exception as e:  # sem conexão, tempo esgotado
        return 0, str(e), (time.perf_counter() - inicio) * 1000

    ms = (time.perf_counter() - inicio) * 1000

    try:
        return status, json.loads(texto), ms
    except ValueError:
        return status, texto, ms


def novo_cliente_mqtt(nome):
    """Cria um cliente paho-mqtt compatível com as versões 1.x e 2.x."""
    import paho.mqtt.client as mqtt

    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=nome)
    except AttributeError:  # paho-mqtt 1.x
        return mqtt.Client(client_id=nome)


def achar_protocolo(obj):
    """Procura o campo 'protocolo' em qualquer nível de uma mensagem JSON."""
    if isinstance(obj, dict):
        if obj.get("protocolo") is not None:
            return str(obj["protocolo"])
        for v in obj.values():
            p = achar_protocolo(v)
            if p:
                return p
    elif isinstance(obj, list):
        for v in obj:
            p = achar_protocolo(v)
            if p:
                return p
    return None
