"""Experimento 2 — Tempo de resposta da API sob carga (metodologia de Raj Jain).

Métricas: tempo de resposta (ms) de cada requisição e vazão (requisições por segundo).
Fatores:  número de usuários simultâneos (padrão 1, 10, 25, 50)
          x tipo de consulta (rota): resumo (agregação), acidentes (lista com junções),
          ciclovias (resposta grande, GeoJSON).
Projeto:  fatorial completo 4 x 3, com R replicações por combinação (padrão 5).
Carga:    em cada replicação, N requisições (padrão 200) divididas entre os usuários,
          sem tempo de espera entre elas (carga em malha fechada). Antes de medir,
          20 requisições de aquecimento por rota, descartadas.

Como usar (com a API no ar em http://localhost:8000):
    python testes/exp2_api.py
    python testes/exp2_api.py --usuarios 1 10 25 50 --reps 5 --requisicoes 200

Saída: testes/resultados/exp2_api_<data>.csv  (uma linha por requisição)
"""
import argparse
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from comum import API_URL, PASTA_RESULTADOS, agora, http

ROTAS = {
    "resumo": "/api/resumo",
    "acidentes": "/api/acidentes?limite=100",
    "ciclovias": "/api/ciclovias",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--usuarios", type=int, nargs="+", default=[1, 10, 25, 50])
    ap.add_argument("--rotas", nargs="+", default=list(ROTAS), choices=list(ROTAS))
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--requisicoes", type=int, default=200, help="requisições por replicação")
    args = ap.parse_args()

    status, _, _ = http("GET", "/api/resumo")
    if status != 200:
        print(f"A API não respondeu em {API_URL} (status {status}). Suba a API antes.")
        return

    print(f"[{agora()}] aquecimento...")
    for rota in args.rotas:
        for _ in range(20):
            http("GET", ROTAS[rota])

    PASTA_RESULTADOS.mkdir(exist_ok=True)
    arquivo = PASTA_RESULTADOS / f"exp2_api_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with open(arquivo, "w", encoding="utf-8") as f:
        f.write("usuarios,rota,rep,status,tempo_ms,duracao_rodada_s\n")

    rodadas = [(u, r, k) for u in args.usuarios for r in args.rotas for k in range(1, args.reps + 1)]
    random.shuffle(rodadas)  # ordem aleatória: evita efeito de aquecimento/cache misturado ao fator

    for n, (usuarios, rota, rep) in enumerate(rodadas, 1):
        caminho = ROTAS[rota]
        inicio = time.perf_counter()
        with ThreadPoolExecutor(max_workers=usuarios) as pool:
            resultados = list(pool.map(lambda _: http("GET", caminho), range(args.requisicoes)))
        duracao = time.perf_counter() - inicio

        with open(arquivo, "a", encoding="utf-8") as f:
            for st, _, ms in resultados:
                f.write(f"{usuarios},{rota},{rep},{st},{ms:.2f},{duracao:.3f}\n")

        erros = sum(1 for st, _, _ in resultados if st != 200)
        print(f"[{agora()}] {n}/{len(rodadas)} usuarios={usuarios:<3} rota={rota:<9} rep={rep} "
              f"vazão={args.requisicoes / duracao:6.1f} req/s erros={erros}")

    print(f"\nDados brutos salvos em {arquivo}")
    print("Para tabelas e gráficos:  python testes/analisar.py")


if __name__ == "__main__":
    main()
