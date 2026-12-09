"""Analisa os resultados dos experimentos: tabelas (média, IC 95%, p95) e gráficos.

Tratamento estatístico (Jain, cap. 13): cada replicação gera UMA observação (a média da
replicação). Com R replicações, a média do nível e o intervalo de confiança de 95% saem da
distribuição t de Student com R-1 graus de liberdade.

Como usar (depois de rodar os experimentos):
    python -m pip install matplotlib
    python testes/analisar.py                        # usa o CSV mais recente de cada experimento
    python testes/analisar.py --exp1 arq.csv --exp2 arq.csv

Saída em testes/resultados/:
    tabelas.md                       tabelas prontas para o relatório
    fig_exp1_latencia.png            latência x intervalo entre eventos
    fig_exp2_tempo_resposta.png      tempo de resposta x usuários, por rota
    fig_exp2_vazao.png               vazão x usuários, por rota
"""
import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

from comum import PASTA_RESULTADOS

# t de Student bicaudal 95% por graus de liberdade
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
       9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
       16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086, 25: 2.060, 30: 2.042}

# Paleta categórica (azul, laranja, água) e marcadores diferentes: a rota não depende só da cor
CORES = ["#257de0", "#f47230", "#00b894"]
MARCADORES = ["o", "s", "^"]
TINTA, TINTA_2, GRADE = "#1f1f1f", "#5c5c5c", "#e6e6e6"


def t95(gl):
    if gl in T95:
        return T95[gl]
    menores = [k for k in T95 if k < gl]
    return T95[max(menores)] if gl <= 30 else 1.96


def media_ic(valores):
    """Média e meia-largura do IC 95% de uma lista de observações."""
    n = len(valores)
    if n == 0:
        return float("nan"), float("nan")
    m = sum(valores) / n
    if n == 1:
        return m, float("nan")
    s = math.sqrt(sum((v - m) ** 2 for v in valores) / (n - 1))
    return m, t95(n - 1) * s / math.sqrt(n)


def p95(valores):
    v = sorted(valores)
    return v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))] if v else float("nan")


def mais_recente(prefixo):
    arquivos = sorted(PASTA_RESULTADOS.glob(f"{prefixo}_*.csv"))
    return arquivos[-1] if arquivos else None


def ler(caminho):
    with open(caminho, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def estilo(ax, titulo, xlabel, ylabel):
    ax.set_title(titulo, loc="left", fontsize=12, color=TINTA, pad=12)
    ax.set_xlabel(xlabel, color=TINTA_2)
    ax.set_ylabel(ylabel, color=TINTA_2)
    ax.grid(axis="y", color=GRADE, linewidth=0.8)
    ax.set_axisbelow(True)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    for lado in ("left", "bottom"):
        ax.spines[lado].set_color("#bdbdbd")
    ax.tick_params(colors=TINTA_2)
    ax.set_ylim(bottom=0)


# ---------------------------------------------------------------- Experimento 1

def analisar_exp1(caminho, plt, saida):
    linhas = ler(caminho)
    por_rep = defaultdict(list)            # (intervalo, rep) -> latências
    emitidos, processados = defaultdict(int), defaultdict(int)
    todas = defaultdict(list)

    for l in linhas:
        chave = (float(l["intervalo_s"]), int(l["rep"]))
        emitidos[chave[0]] += 1
        if l["processado"] == "sim":
            processados[chave[0]] += 1
            ms = float(l["latencia_ms"])
            por_rep[chave].append(ms)
            todas[chave[0]].append(ms)

    niveis = sorted(emitidos, reverse=True)  # do mais lento (2 s) ao mais rápido (0,1 s)
    tabela = ["### Experimento 1 — Latência ponta a ponta",
              "",
              "| Intervalo entre eventos (s) | Taxa de chegada (eventos/s) | Replicações | Latência média (ms) | IC 95% (±ms) | p95 (ms) | Entrega (%) |",
              "|---|---|---|---|---|---|---|"]
    medias, ics = [], []

    for nivel in niveis:
        obs = [sum(v) / len(v) for (i, _), v in por_rep.items() if i == nivel and v]
        m, ic = media_ic(obs)
        medias.append(m)
        ics.append(ic)
        entrega = 100 * processados[nivel] / emitidos[nivel] if emitidos[nivel] else float("nan")
        tabela.append(f"| {nivel:g} | {1 / nivel:.1f} | {len(obs)} | {m:.1f} | {ic:.1f} | "
                      f"{p95(todas[nivel]):.1f} | {entrega:.1f} |")

    if plt:
        fig, ax = plt.subplots(figsize=(7, 4.2), dpi=200)
        x = list(range(len(niveis)))
        ax.errorbar(x, medias, yerr=[0 if math.isnan(i) else i for i in ics], color=CORES[0],
                    linewidth=2, marker="o", markersize=7, capsize=5, elinewidth=1.2,
                    markeredgecolor="white", markeredgewidth=2)
        for xi, m in zip(x, medias):
            ax.annotate(f"{m:.0f} ms", (xi, m), textcoords="offset points", xytext=(0, 10),
                        ha="center", fontsize=9, color=TINTA)
        ax.set_xticks(x, [f"{n:g} s\n({1 / n:.1f} ev/s)" for n in niveis])
        estilo(ax, "Latência média do evento até o resultado processado (IC 95%)",
               "Intervalo entre eventos do Sensor Virtual (taxa de chegada)", "Latência (ms)")
        fig.tight_layout()
        fig.savefig(saida / "fig_exp1_latencia.png")
        plt.close(fig)

    return tabela


# ---------------------------------------------------------------- Experimento 2

def analisar_exp2(caminho, plt, saida):
    linhas = ler(caminho)
    tempos = defaultdict(list)                 # (usuarios, rota, rep) -> tempos das requisições OK
    duracao, total, erros = {}, defaultdict(int), defaultdict(int)

    for l in linhas:
        chave = (int(l["usuarios"]), l["rota"], int(l["rep"]))
        duracao[chave] = float(l["duracao_rodada_s"])
        total[chave] += 1
        if l["status"] == "200":
            tempos[chave].append(float(l["tempo_ms"]))
        else:
            erros[chave] += 1

    usuarios = sorted({k[0] for k in total})
    rotas = [r for r in ("resumo", "acidentes", "ciclovias") if any(k[1] == r for k in total)]

    tabela = ["### Experimento 2 — Desempenho da API",
              "",
              "| Rota | Usuários | Tempo de resposta médio (ms) | IC 95% (±ms) | p95 (ms) | Vazão (req/s) | IC 95% (±req/s) | Erros (%) |",
              "|---|---|---|---|---|---|---|---|"]
    resultado = {}

    for rota in rotas:
        for u in usuarios:
            reps = sorted(k for k in total if k[0] == u and k[1] == rota)
            obs_t = [sum(tempos[k]) / len(tempos[k]) for k in reps if tempos[k]]
            obs_v = [total[k] / duracao[k] for k in reps]
            mt, it = media_ic(obs_t)
            mv, iv = media_ic(obs_v)
            todos = [t for k in reps for t in tempos[k]]
            perc_erro = 100 * sum(erros[k] for k in reps) / max(1, sum(total[k] for k in reps))
            resultado[(rota, u)] = (mt, it, mv, iv)
            tabela.append(f"| {rota} | {u} | {mt:.1f} | {it:.1f} | {p95(todos):.1f} | "
                          f"{mv:.1f} | {iv:.1f} | {perc_erro:.1f} |")

    if plt:
        for indice, nome, rotulo_y, titulo in (
                (0, "fig_exp2_tempo_resposta.png", "Tempo de resposta (ms)",
                 "Tempo de resposta médio da API por número de usuários (IC 95%)"),
                (2, "fig_exp2_vazao.png", "Vazão (requisições/s)",
                 "Vazão da API por número de usuários simultâneos (IC 95%)")):
            fig, ax = plt.subplots(figsize=(7, 4.2), dpi=200)
            for j, rota in enumerate(rotas):
                ys = [resultado[(rota, u)][indice] for u in usuarios]
                es = [resultado[(rota, u)][indice + 1] for u in usuarios]
                ax.errorbar(usuarios, ys, yerr=[0 if math.isnan(e) else e for e in es],
                            color=CORES[j], marker=MARCADORES[j], linewidth=2, markersize=7,
                            capsize=4, elinewidth=1.1, markeredgecolor="white", markeredgewidth=1.5,
                            label=rota)
                ax.annotate(rota, (usuarios[-1], ys[-1]), textcoords="offset points",
                            xytext=(8, 0), va="center", fontsize=9, color=TINTA)
            ax.set_xticks(usuarios)
            ax.set_xlim(right=usuarios[-1] * 1.15)
            estilo(ax, titulo, "Usuários simultâneos", rotulo_y)
            ax.legend(frameon=False, loc="upper left", fontsize=9, labelcolor=TINTA)
            fig.tight_layout()
            fig.savefig(saida / nome)
            plt.close(fig)

    return tabela


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp1", type=Path)
    ap.add_argument("--exp2", type=Path)
    args = ap.parse_args()

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib não instalado: gerando só as tabelas (python -m pip install matplotlib).")
        plt = None

    exp1 = args.exp1 or mais_recente("exp1_latencia")
    exp2 = args.exp2 or mais_recente("exp2_api")
    partes = []

    if exp1:
        partes += analisar_exp1(exp1, plt, PASTA_RESULTADOS) + [""]
    if exp2:
        partes += analisar_exp2(exp2, plt, PASTA_RESULTADOS) + [""]
    if not partes:
        print("Nenhum resultado encontrado em testes/resultados/. Rode os experimentos antes.")
        return

    texto = "\n".join(partes)
    (PASTA_RESULTADOS / "tabelas.md").write_text(texto, encoding="utf-8")
    print(texto)
    print(f"Tabelas e figuras salvas em {PASTA_RESULTADOS}")


if __name__ == "__main__":
    main()
