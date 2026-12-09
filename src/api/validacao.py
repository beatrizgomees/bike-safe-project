"""Sistema de validação das ocorrências da comunidade.

Cada ocorrência (um problema num lugar: buraco, alagamento...) junta os reportes do
mesmo tipo feitos a até RAIO_M metros. Outros ciclistas podem confirmá-la, negá-la ou
enviar uma evidência (comentário e/ou foto). Com isso ela recebe um ÍNDICE DE
CONFIABILIDADE de 0 a 100:

    a favor = ciclistas que reportaram ou confirmaram + PESO_EVIDENCIA x ciclistas com evidência
    contra  = ciclistas que negaram
    índice  = 100 x a favor / (a favor + contra + PRIOR) x fator de tempo

PRIOR impede que poucos votos deem nota alta (um único reporte vale 25). O fator de
tempo é 1 até DIAS_SEM_DECAIR dias sem apoio novo e cai até 0,5 em DIAS_JANELA dias,
porque um problema antigo pode já ter sido resolvido.

Cada aparelho conta uma vez. Quem reportou e depois negou passa a contar só como
negação (mudou de ideia).

Estados:
  confirmada   -> pelo menos MIN_APOIOS ciclistas a favor e índice >= INDICE_CONFIRMA
  descartada   -> pelo menos MIN_NEGACOES negações e mais negações do que apoios (some do mapa)
  em_validacao -> os demais (aparecem no mapa para que outros possam validar)
"""
import math
import os

RAIO_M = float(os.getenv("OCORRENCIAS_RAIO_M", "100"))
DIAS_JANELA = int(os.getenv("OCORRENCIAS_DIAS", "90"))
DIAS_SEM_DECAIR = 30
MIN_APOIOS = int(os.getenv("OCORRENCIAS_MIN_APOIOS", "5"))
INDICE_CONFIRMA = int(os.getenv("OCORRENCIAS_INDICE_CONFIRMA", "60"))
MIN_NEGACOES = 3
PESO_EVIDENCIA = 0.5
PRIOR = 3


def distancia_m(lat1, lon1, lat2, lon2):
    """Distância em metros entre dois pontos (fórmula de haversine)."""
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def fator_tempo(ultimo_apoio, agora):
    """1 até DIAS_SEM_DECAIR dias sem apoio novo; cai linearmente até 0,5 em DIAS_JANELA."""
    if ultimo_apoio is None:
        return 0.5
    dias = (agora - ultimo_apoio).total_seconds() / 86_400
    if dias <= DIAS_SEM_DECAIR:
        return 1.0
    return max(0.5, 1 - 0.5 * (dias - DIAS_SEM_DECAIR) / (DIAS_JANELA - DIAS_SEM_DECAIR))


def avaliar(apoios, negacoes, evidencias, ultimo_apoio, agora):
    """apoios, negacoes e evidencias são CONJUNTOS de aparelhos."""
    negam = set(negacoes)
    a_favor = set(apoios) - negam
    com_evidencia = set(evidencias) - negam

    pontos = len(a_favor) + PESO_EVIDENCIA * len(com_evidencia)
    indice = round(100 * pontos / (pontos + len(negam) + PRIOR) * fator_tempo(ultimo_apoio, agora))

    if len(negam) >= MIN_NEGACOES and len(negam) > len(a_favor):
        estado = "descartada"
    elif len(a_favor) >= MIN_APOIOS and indice >= INDICE_CONFIRMA:
        estado = "confirmada"
    else:
        estado = "em_validacao"

    return {
        "indice": indice,
        "nivel": "alta" if indice >= 70 else "media" if indice >= 40 else "baixa",
        "estado": estado,
        "confirmacoes": len(a_favor),
        "negacoes": len(negam),
        "evidencias": len(com_evidencia),
    }
