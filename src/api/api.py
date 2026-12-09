"""API: lê (e, para reportes, grava) no banco e atende o Dashboard e o Mobile.

  GET  /                          página do dashboard (dashboard/index.html)
  GET  /api/resumo                totais do cruzamento
  GET  /api/acidentes?limite=200  acidentes com bike, com ciclovia e estação mais próximas
  GET  /api/acidentes/<protocolo> um acidente
  GET  /api/ciclovias[?rede=]     trechos de ciclovia/ciclofaixa (GeoJSON)
  GET  /api/estacoes              estações Bike PE com coordenada válida
  GET  /api/reportes?dispositivo= reportes feitos por um aparelho
  POST /api/reportes              novo reporte feito pelo app (entra numa ocorrência)
  PUT  /api/reportes/<id>         edita um reporte (só quem criou): tipo, descricao, endereco, lat/lon
  DELETE /api/reportes/<id>?dispositivo=   apaga um reporte (só quem criou)

  Sistema de validação (regras e índice de confiabilidade em validacao.py):
  GET  /api/ocorrencias?dispositivo=        ocorrências em validação e confirmadas
  GET  /api/ocorrencias/<id>?dispositivo=   uma ocorrência, com as evidências
  POST /api/ocorrencias/<id>/votos          {"dispositivo", "voto": "confirma"|"nega"}
  POST /api/ocorrencias/<id>/evidencias     {"dispositivo", "comentario"?, "foto"? (base64)}
  GET  /api/evidencias/<id>/foto            a foto de uma evidência
  GET  /api/reportes/comunidade             só as ocorrências confirmadas (compatibilidade)

Só usa a biblioteca padrão. Rodar:  python -m src.api.api   (porta API_PORT, padrão 8000)
"""
import base64
import json
import os
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from src.database.banco import Banco
from src.utils.geo import dentro_do_recife

from src.api.validacao import DIAS_JANELA, RAIO_M, avaliar, distancia_m

PAGINA = Path(__file__).resolve().parents[2] / "dashboard" / "index.html"

TIPOS_REPORTE = (
    "colisao", "queda", "atropelamento", "quase_acidente",
    "buraco", "alagamento", "obstrucao", "iluminacao", "sinalizacao", "outro",
)
DDL_REPORTES = (
    """CREATE TABLE IF NOT EXISTS reportes (
        id           BIGSERIAL PRIMARY KEY,
        dispositivo  TEXT NOT NULL,
        criado_em    TIMESTAMPTZ NOT NULL DEFAULT now(),
        tipo         TEXT NOT NULL,
        descricao    TEXT,
        endereco     TEXT,
        lat          DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
        lon          DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180),
        status       TEXT NOT NULL DEFAULT 'recebido'
    )""",
    "CREATE INDEX IF NOT EXISTS ix_reportes_dispositivo ON reportes (dispositivo, criado_em DESC)",

    # Sistema de validação
    """CREATE TABLE IF NOT EXISTS ocorrencias (
        id            BIGSERIAL PRIMARY KEY,
        tipo          TEXT NOT NULL,
        lat           DOUBLE PRECISION NOT NULL,
        lon           DOUBLE PRECISION NOT NULL,
        endereco      TEXT,
        criado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
        atualizado_em TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS ix_ocorrencias_tipo ON ocorrencias (tipo, atualizado_em DESC)",
    "ALTER TABLE reportes ADD COLUMN IF NOT EXISTS ocorrencia_id BIGINT REFERENCES ocorrencias(id)",
    "CREATE INDEX IF NOT EXISTS ix_reportes_ocorrencia ON reportes (ocorrencia_id)",
    """CREATE TABLE IF NOT EXISTS ocorrencia_votos (
        ocorrencia_id BIGINT NOT NULL REFERENCES ocorrencias(id) ON DELETE CASCADE,
        dispositivo   TEXT NOT NULL,
        voto          TEXT NOT NULL CHECK (voto IN ('confirma', 'nega')),
        criado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (ocorrencia_id, dispositivo)
    )""",
    """CREATE TABLE IF NOT EXISTS ocorrencia_evidencias (
        id            BIGSERIAL PRIMARY KEY,
        ocorrencia_id BIGINT NOT NULL REFERENCES ocorrencias(id) ON DELETE CASCADE,
        dispositivo   TEXT NOT NULL,
        comentario    TEXT,
        foto          BYTEA,
        foto_tipo     TEXT,
        criado_em     TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS ix_evidencias_ocorrencia ON ocorrencia_evidencias (ocorrencia_id)",

    # nome da conta, só para exibir (quem é quem continua sendo o campo dispositivo)
    "ALTER TABLE reportes ADD COLUMN IF NOT EXISTS autor TEXT",
    "ALTER TABLE ocorrencia_evidencias ADD COLUMN IF NOT EXISTS autor TEXT",
)

SQL_ACIDENTES = """
SELECT b.protocolo, b.data, b.hora, b.bairro, b.endereco, b.numero, b.natureza,
       b.vitimas, b.vitimas_fatais, b.lat, b.lon, b.geo_precisao,
       (SELECT COALESCE(json_agg(json_build_object(
                  'rede', c.rede, 'rota', c.rota, 'tipo', c.tipo,
                  'dist_m', c.dist_m, 'na_ciclovia', c.na_ciclovia) ORDER BY c.rede), '[]'::json)
          FROM acidente_ciclovia c WHERE c.protocolo = b.protocolo) AS ciclovias,
       (SELECT json_build_object('codigo', e.codigo, 'nome', e.nome, 'dist_m', x.dist_m,
                                 'no_raio', x.no_raio, 'estacoes_no_raio', x.estacoes_no_raio)
          FROM acidente_estacao x JOIN estacoes_bike e ON e.codigo = x.estacao_codigo
         WHERE x.protocolo = b.protocolo) AS estacao
  FROM acidentes_bike b
"""

SQL_RESUMO = """
SELECT (SELECT COUNT(*) FROM acidentes)                                         AS acidentes_total,
       (SELECT COUNT(*) FROM acidentes_bike)                                    AS acidentes_bike,
       (SELECT COUNT(*) FROM acidentes_bike WHERE lat IS NOT NULL)              AS geocodificados,
       (SELECT COUNT(DISTINCT protocolo) FROM acidente_ciclovia WHERE na_ciclovia) AS em_ciclovia,
       (SELECT COUNT(*) FROM acidente_estacao WHERE no_raio)                    AS com_estacao_no_raio
"""

SQL_ESTACOES = """
SELECT codigo, nome, localizacao, bairro, capacidade, lat, lon
  FROM estacoes_bike WHERE coord_valida AND lat IS NOT NULL AND lon IS NOT NULL
 ORDER BY nome
"""

COLUNAS_REPORTE = "id, dispositivo, criado_em, tipo, descricao, endereco, lat, lon, status"

COLUNAS_REPORTE_COM_OCORRENCIA = COLUNAS_REPORTE + ", ocorrencia_id"

FOTO_MAX_BYTES = 1_500_000
EVIDENCIAS_POR_APARELHO = 3
LIMITE_CORPO = {"reporte": 10_000, "voto": 2_000, "evidencia": 2_200_000}

ROTA_OCORRENCIA = re.compile(r"^/api/ocorrencias/(\d+)$")
ROTA_VOTO = re.compile(r"^/api/ocorrencias/(\d+)/votos$")
ROTA_EVIDENCIA = re.compile(r"^/api/ocorrencias/(\d+)/evidencias$")
ROTA_REPORTE = re.compile(r"^/api/reportes/(\d+)$")
ROTA_FOTO = re.compile(r"^/api/evidencias/(\d+)/foto$")


class ErroRequisicao(Exception):
    """Pedido inválido: vira resposta 400 com a mensagem."""


class ErroPermissao(Exception):
    """Tentativa de mexer no reporte de outra pessoa: vira resposta 403."""


def ciclovias_geojson(banco, rede=None):
    sql = "SELECT rede, rota, bairro, tipo, sentido, extensao_m, geometria FROM ciclovia_trechos"
    linhas = banco.consultar(sql + (" WHERE rede = %s" if rede else ""), (rede,) if rede else ())

    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": l["geometria"],
                "properties": {k: l[k] for k in ("rede", "rota", "bairro", "tipo", "sentido", "extensao_m")},
            }
            for l in linhas
        ],
    }


# ---------------------------------------------------------------- ocorrências

def vincular_reporte(banco, reporte):
    """Liga o reporte à ocorrência do mesmo tipo a até RAIO_M metros, ou cria uma."""
    folga = 0.002  # ~200 m: só pré-filtro; a distância exata é calculada abaixo
    candidatas = banco.consultar(
        "SELECT id, lat, lon FROM ocorrencias "
        "WHERE tipo = %s AND atualizado_em >= now() - make_interval(days => %s) "
        "AND lat BETWEEN %s AND %s AND lon BETWEEN %s AND %s",
        (reporte["tipo"], DIAS_JANELA, reporte["lat"] - folga, reporte["lat"] + folga,
         reporte["lon"] - folga, reporte["lon"] + folga))

    perto = sorted(
        (distancia_m(c["lat"], c["lon"], reporte["lat"], reporte["lon"]), c["id"]) for c in candidatas)
    perto = [p for p in perto if p[0] <= RAIO_M]

    if perto:
        ocorrencia_id = perto[0][1]
    else:
        ocorrencia_id = banco.consultar(
            "INSERT INTO ocorrencias (tipo, lat, lon, endereco, criado_em, atualizado_em) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (reporte["tipo"], reporte["lat"], reporte["lon"], reporte["endereco"],
             reporte["criado_em"], reporte["criado_em"]))[0]["id"]

    banco.consultar("UPDATE reportes SET ocorrencia_id = %s WHERE id = %s RETURNING id",
                    (ocorrencia_id, reporte["id"]))

    # o ponto da ocorrência é a média das posições reportadas
    banco.consultar(
        "UPDATE ocorrencias o SET lat = m.lat, lon = m.lon, "
        "endereco = COALESCE(o.endereco, %s), atualizado_em = GREATEST(o.atualizado_em, %s) "
        "FROM (SELECT avg(lat) AS lat, avg(lon) AS lon FROM reportes WHERE ocorrencia_id = %s) m "
        "WHERE o.id = %s RETURNING o.id",
        (reporte["endereco"], reporte["criado_em"], ocorrencia_id, ocorrencia_id))

    return ocorrencia_id


def vincular_reportes_antigos(banco):
    """Reportes de antes do sistema de validação entram nas ocorrências, em ordem."""
    soltos = banco.consultar(
        f"SELECT {COLUNAS_REPORTE} FROM reportes WHERE ocorrencia_id IS NULL ORDER BY criado_em")
    for r in soltos:
        vincular_reporte(banco, r)
    return len(soltos)


def recalcular_ocorrencia(banco, ocorrencia_id):
    """Depois que um reporte sai da ocorrência: atualiza o ponto médio ou, se ela
    ficou sem reportes e sem apoio de ninguém, apaga a ocorrência."""
    if ocorrencia_id is None:
        return

    restantes = banco.consultar(
        "SELECT avg(lat) AS lat, avg(lon) AS lon, count(*) AS n FROM reportes WHERE ocorrencia_id = %s",
        (ocorrencia_id,))[0]

    if restantes["n"]:
        banco.consultar("UPDATE ocorrencias SET lat = %s, lon = %s WHERE id = %s RETURNING id",
                        (restantes["lat"], restantes["lon"], ocorrencia_id))
        return

    apoio = banco.consultar(
        "SELECT (SELECT count(*) FROM ocorrencia_votos WHERE ocorrencia_id = %s AND voto = 'confirma') "
        "     + (SELECT count(*) FROM ocorrencia_evidencias WHERE ocorrencia_id = %s) AS n",
        (ocorrencia_id, ocorrencia_id))[0]["n"]

    if not apoio:  # ninguém mais confirmou: a ocorrência some (votos e evidências vão junto)
        banco.consultar("DELETE FROM ocorrencias WHERE id = %s RETURNING id", (ocorrencia_id,))


def _reporte_do_dono(banco, reporte_id, dispositivo):
    achados = banco.consultar(
        f"SELECT {COLUNAS_REPORTE_COM_OCORRENCIA} FROM reportes WHERE id = %s", (reporte_id,))
    if not achados:
        return None
    if achados[0]["dispositivo"] != dispositivo:
        raise ErroPermissao("só quem criou o reporte pode alterá-lo")
    return achados[0]


def apagar_reporte(banco, reporte_id, dispositivo):
    reporte = _reporte_do_dono(banco, reporte_id, dispositivo)
    if reporte is None:
        return None

    banco.consultar("DELETE FROM reportes WHERE id = %s RETURNING id", (reporte_id,))
    recalcular_ocorrencia(banco, reporte["ocorrencia_id"])
    return {"apagado": reporte_id}


def editar_reporte(banco, reporte_id, dados):
    dispositivo = _dispositivo(dados)
    atual = _reporte_do_dono(banco, reporte_id, dispositivo)
    if atual is None:
        return None

    novo = {
        "tipo": atual["tipo"], "descricao": atual["descricao"], "endereco": atual["endereco"],
        "lat": atual["lat"], "lon": atual["lon"],
    }

    if "tipo" in dados:
        tipo = str(dados["tipo"] or "").strip().lower()
        if tipo not in TIPOS_REPORTE:
            raise ErroRequisicao(f"tipo deve ser um de: {', '.join(TIPOS_REPORTE)}")
        novo["tipo"] = tipo
    if "descricao" in dados:
        novo["descricao"] = str(dados["descricao"] or "").strip()[:500] or None
    if "endereco" in dados:
        novo["endereco"] = str(dados["endereco"] or "").strip()[:200] or None
    if "lat" in dados or "lon" in dados:
        try:
            lat, lon = float(dados["lat"]), float(dados["lon"])
        except (KeyError, TypeError, ValueError):
            raise ErroRequisicao("para mudar o local, envie lat e lon numéricos")
        if not dentro_do_recife(lat, lon):
            raise ErroRequisicao("a localização precisa estar no Recife")
        novo["lat"], novo["lon"] = lat, lon

    mudou_lugar = (novo["tipo"] != atual["tipo"]
                   or distancia_m(novo["lat"], novo["lon"], atual["lat"], atual["lon"]) > 1)

    editado = banco.consultar(
        "UPDATE reportes SET tipo = %s, descricao = %s, endereco = %s, lat = %s, lon = %s "
        f"WHERE id = %s RETURNING {COLUNAS_REPORTE}",
        (novo["tipo"], novo["descricao"], novo["endereco"], novo["lat"], novo["lon"], reporte_id))[0]

    if mudou_lugar:
        # outro tipo ou outro lugar: sai da ocorrência antiga e entra na certa
        banco.consultar("UPDATE reportes SET ocorrencia_id = NULL WHERE id = %s RETURNING id", (reporte_id,))
        recalcular_ocorrencia(banco, atual["ocorrencia_id"])
        editado["ocorrencia_id"] = vincular_reporte(banco, editado)
    else:
        editado["ocorrencia_id"] = atual["ocorrencia_id"]

    return editado


def listar_ocorrencias(banco, dispositivo=None, ocorrencia_id=None):
    """Ocorrências com índice, estado e contagens. Nunca devolve ids de aparelho."""
    if ocorrencia_id is None:
        ocorrencias = banco.consultar(
            "SELECT id, tipo, lat, lon, endereco, criado_em FROM ocorrencias "
            "WHERE atualizado_em >= now() - make_interval(days => %s)", (DIAS_JANELA,))
    else:
        ocorrencias = banco.consultar(
            "SELECT id, tipo, lat, lon, endereco, criado_em FROM ocorrencias WHERE id = %s",
            (ocorrencia_id,))

    if not ocorrencias:
        return []

    ids = [o["id"] for o in ocorrencias]
    reportes = banco.consultar(
        "SELECT ocorrencia_id, dispositivo, autor, criado_em FROM reportes WHERE ocorrencia_id = ANY(%s)", (ids,))
    votos = banco.consultar(
        "SELECT ocorrencia_id, dispositivo, voto, criado_em FROM ocorrencia_votos "
        "WHERE ocorrencia_id = ANY(%s)", (ids,))
    evidencias = banco.consultar(
        "SELECT ocorrencia_id, dispositivo, criado_em FROM ocorrencia_evidencias "
        "WHERE ocorrencia_id = ANY(%s)", (ids,))

    def por_ocorrencia(linhas):
        grupos = {}
        for l in linhas:
            grupos.setdefault(l["ocorrencia_id"], []).append(l)
        return grupos

    rep, vot, evi = por_ocorrencia(reportes), por_ocorrencia(votos), por_ocorrencia(evidencias)
    agora = datetime.now(timezone.utc)
    resultado = []

    for o in ocorrencias:
        r, v, e = rep.get(o["id"], []), vot.get(o["id"], []), evi.get(o["id"], [])

        reportaram = {x["dispositivo"] for x in r}
        confirmaram = {x["dispositivo"] for x in v if x["voto"] == "confirma"}
        negaram = {x["dispositivo"] for x in v if x["voto"] == "nega"}
        datas_apoio = ([x["criado_em"] for x in r] + [x["criado_em"] for x in e]
                       + [x["criado_em"] for x in v if x["voto"] == "confirma"])
        ultimo_apoio = max(datas_apoio) if datas_apoio else None

        avaliacao = avaliar(reportaram | confirmaram, negaram, {x["dispositivo"] for x in e},
                            ultimo_apoio, agora)

        if avaliacao["estado"] == "descartada" and ocorrencia_id is None:
            continue  # descartadas somem da lista (o detalhe ainda responde)

        meu_voto = None
        if dispositivo:
            if dispositivo in negaram:
                meu_voto = "nega"
            elif dispositivo in confirmaram:
                meu_voto = "confirma"
            elif dispositivo in reportaram:
                meu_voto = "reportou"

        # quem reportou primeiro (só o nome, nunca o identificador)
        primeiro = min(r, key=lambda x: x["criado_em"]) if r else None

        resultado.append({
            **o, **avaliacao,
            "ultimo_apoio_em": ultimo_apoio,
            "meu_voto": meu_voto,
            "reportado_por": primeiro["autor"] if primeiro else None,
            "reportantes": len(reportaram),
        })

    resultado.sort(key=lambda x: (x["estado"] != "confirmada", -x["indice"]))
    return resultado


def detalhe_ocorrencia(banco, ocorrencia_id, dispositivo=None):
    achadas = listar_ocorrencias(banco, dispositivo, ocorrencia_id)
    if not achadas:
        return None

    detalhe = achadas[0]
    detalhe["lista_evidencias"] = [
        {**e, "foto_url": f"/api/evidencias/{e['id']}/foto" if e.pop("tem_foto") else None}
        for e in banco.consultar(
            "SELECT id, autor, comentario, criado_em, foto IS NOT NULL AS tem_foto "
            "FROM ocorrencia_evidencias WHERE ocorrencia_id = %s ORDER BY criado_em DESC LIMIT 20",
            (ocorrencia_id,))
    ]
    return detalhe


def _autor(dados):
    """Nome da conta para exibir (opcional, até 60 caracteres)."""
    return str(dados.get("nome") or "").strip()[:60] or None


def _dispositivo(dados):
    dispositivo = str(dados.get("dispositivo") or "").strip()
    if not 8 <= len(dispositivo) <= 64:
        raise ErroRequisicao("dispositivo inválido")
    return dispositivo


def registrar_voto(banco, ocorrencia_id, dados):
    dispositivo = _dispositivo(dados)
    voto = str(dados.get("voto") or "").strip().lower()

    if voto not in ("confirma", "nega"):
        raise ErroRequisicao('voto deve ser "confirma" ou "nega"')

    if not banco.consultar("SELECT id FROM ocorrencias WHERE id = %s", (ocorrencia_id,)):
        return None

    # um voto por aparelho: votar de novo troca o voto
    banco.consultar(
        "INSERT INTO ocorrencia_votos (ocorrencia_id, dispositivo, voto) VALUES (%s, %s, %s) "
        "ON CONFLICT (ocorrencia_id, dispositivo) DO UPDATE SET voto = EXCLUDED.voto, criado_em = now() "
        "RETURNING ocorrencia_id", (ocorrencia_id, dispositivo, voto))

    if voto == "confirma":  # confirmação mantém a ocorrência ativa
        banco.consultar("UPDATE ocorrencias SET atualizado_em = now() WHERE id = %s RETURNING id",
                        (ocorrencia_id,))

    return detalhe_ocorrencia(banco, ocorrencia_id, dispositivo)


def _ler_foto(texto):
    if "," in texto[:100]:  # aceita "data:image/jpeg;base64,...."
        texto = texto.split(",", 1)[1]
    try:
        foto = base64.b64decode(texto, validate=True)
    except ValueError:
        raise ErroRequisicao("foto deve estar em base64")

    if len(foto) > FOTO_MAX_BYTES:
        raise ErroRequisicao("foto grande demais (máximo 1,5 MB)")
    if foto[:3] == b"\xff\xd8\xff":
        return foto, "image/jpeg"
    if foto[:8] == b"\x89PNG\r\n\x1a\n":
        return foto, "image/png"
    raise ErroRequisicao("foto deve ser JPEG ou PNG")


def registrar_evidencia(banco, ocorrencia_id, dados):
    dispositivo = _dispositivo(dados)
    autor = _autor(dados)
    comentario = str(dados.get("comentario") or "").strip()[:300] or None
    foto, foto_tipo = _ler_foto(str(dados["foto"])) if dados.get("foto") else (None, None)

    if not comentario and foto is None:
        raise ErroRequisicao("envie um comentário, uma foto ou os dois")

    if not banco.consultar("SELECT id FROM ocorrencias WHERE id = %s", (ocorrencia_id,)):
        return None

    enviadas = banco.consultar(
        "SELECT COUNT(*) AS n FROM ocorrencia_evidencias WHERE ocorrencia_id = %s AND dispositivo = %s",
        (ocorrencia_id, dispositivo))[0]["n"]
    if enviadas >= EVIDENCIAS_POR_APARELHO:
        raise ErroRequisicao(f"limite de {EVIDENCIAS_POR_APARELHO} evidências por ocorrência")

    banco.consultar(
        "INSERT INTO ocorrencia_evidencias (ocorrencia_id, dispositivo, autor, comentario, foto, foto_tipo) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (ocorrencia_id, dispositivo, autor, comentario, foto, foto_tipo))
    banco.consultar("UPDATE ocorrencias SET atualizado_em = now() WHERE id = %s RETURNING id",
                    (ocorrencia_id,))

    return detalhe_ocorrencia(banco, ocorrencia_id, dispositivo)


def validar_reporte(dados):
    if not isinstance(dados, dict):
        raise ErroRequisicao("corpo deve ser um objeto JSON")

    dispositivo = str(dados.get("dispositivo") or "").strip()

    if not 8 <= len(dispositivo) <= 64:
        raise ErroRequisicao("dispositivo inválido")

    tipo = str(dados.get("tipo") or "").strip().lower()

    if tipo not in TIPOS_REPORTE:
        raise ErroRequisicao(f"tipo deve ser um de: {', '.join(TIPOS_REPORTE)}")

    try:
        lat, lon = float(dados["lat"]), float(dados["lon"])
    except (KeyError, TypeError, ValueError):
        raise ErroRequisicao("lat e lon são obrigatórios e numéricos")

    if not dentro_do_recife(lat, lon):
        raise ErroRequisicao("a localização precisa estar no Recife")

    descricao = str(dados.get("descricao") or "").strip()[:500] or None
    endereco = str(dados.get("endereco") or "").strip()[:200] or None

    return dispositivo, tipo, descricao, endereco, lat, lon


class Handler(BaseHTTPRequestHandler):
    def _responder(self, corpo, tipo="application/json; charset=utf-8", status=200):
        if not isinstance(corpo, bytes):
            corpo = json.dumps(corpo, ensure_ascii=False, default=str).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Access-Control-Allow-Origin", "*")  # o app pode estar em outra origem
        self.end_headers()
        self.wfile.write(corpo)

    def do_OPTIONS(self):
        # pré-voo do CORS: o navegador pergunta antes de enviar um POST com JSON
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        caminho = url.path.rstrip("/") or "/"
        consulta = parse_qs(url.query)

        try:
            if caminho == "/":
                return self._responder(PAGINA.read_bytes(), "text/html; charset=utf-8")

            banco = Banco()

            try:
                if caminho == "/api/resumo":
                    return self._responder(banco.consultar(SQL_RESUMO)[0])

                if caminho == "/api/ciclovias":
                    return self._responder(ciclovias_geojson(banco, consulta.get("rede", [None])[0]))

                if caminho == "/api/estacoes":
                    return self._responder(banco.consultar(SQL_ESTACOES))

                dispositivo = consulta.get("dispositivo", [""])[0].strip() or None

                if caminho == "/api/ocorrencias":
                    return self._responder(listar_ocorrencias(banco, dispositivo))

                if caminho == "/api/reportes/comunidade":
                    return self._responder(
                        [o for o in listar_ocorrencias(banco) if o["estado"] == "confirmada"])

                if achado := ROTA_OCORRENCIA.match(caminho):
                    detalhe = detalhe_ocorrencia(banco, int(achado.group(1)), dispositivo)
                    if detalhe:
                        return self._responder(detalhe)

                if achado := ROTA_FOTO.match(caminho):
                    fotos = banco.consultar(
                        "SELECT foto, foto_tipo FROM ocorrencia_evidencias WHERE id = %s AND foto IS NOT NULL",
                        (int(achado.group(1)),))
                    if fotos:
                        return self._responder(bytes(fotos[0]["foto"]), fotos[0]["foto_tipo"])

                if caminho == "/api/reportes":
                    dispositivo = consulta.get("dispositivo", [""])[0].strip()

                    if not dispositivo:
                        raise ErroRequisicao("informe ?dispositivo=")

                    return self._responder(banco.consultar(
                        f"SELECT {COLUNAS_REPORTE} FROM reportes WHERE dispositivo = %s "
                        "ORDER BY criado_em DESC LIMIT 200", (dispositivo,)))

                if caminho == "/api/acidentes":
                    limite = min(int(consulta.get("limite", ["200"])[0]), 2000)
                    return self._responder(banco.consultar(
                        SQL_ACIDENTES + " ORDER BY b.data DESC, b.hora DESC LIMIT %s", (limite,)))

                if caminho.startswith("/api/acidentes/"):
                    protocolo = caminho.rsplit("/", 1)[1]
                    achados = banco.consultar(SQL_ACIDENTES + " WHERE b.protocolo = %s", (protocolo,))

                    if achados:
                        return self._responder(achados[0])
            finally:
                banco.fechar()

            self._responder({"erro": "não encontrado"}, status=404)

        except ErroRequisicao as erro:
            self._responder({"erro": str(erro)}, status=400)
        except Exception as erro:
            self._responder({"erro": f"{type(erro).__name__}: {erro}"}, status=500)

    def _ler_json(self, limite):
        tamanho = int(self.headers.get("Content-Length") or 0)

        if not 0 < tamanho <= limite:
            raise ErroRequisicao("corpo ausente ou grande demais")

        try:
            dados = json.loads(self.rfile.read(tamanho).decode("utf-8"))
        except ValueError:
            raise ErroRequisicao("JSON inválido")

        if not isinstance(dados, dict):
            raise ErroRequisicao("corpo deve ser um objeto JSON")
        return dados

    def do_POST(self):
        caminho = urlparse(self.path).path.rstrip("/")

        try:
            if caminho == "/api/reportes":
                dados = self._ler_json(LIMITE_CORPO["reporte"])
                campos = validar_reporte(dados) + (_autor(dados),)
                banco = Banco()

                try:
                    criado = banco.consultar(
                        "INSERT INTO reportes (dispositivo, tipo, descricao, endereco, lat, lon, autor) "
                        f"VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING {COLUNAS_REPORTE}", campos)[0]
                    criado["ocorrencia_id"] = vincular_reporte(banco, criado)
                finally:
                    banco.fechar()

                return self._responder(criado, status=201)

            voto, evidencia = ROTA_VOTO.match(caminho), ROTA_EVIDENCIA.match(caminho)

            if not (voto or evidencia):
                return self._responder({"erro": "não encontrado"}, status=404)

            dados = self._ler_json(LIMITE_CORPO["voto" if voto else "evidencia"])
            banco = Banco()

            try:
                if voto:
                    resposta = registrar_voto(banco, int(voto.group(1)), dados)
                else:
                    resposta = registrar_evidencia(banco, int(evidencia.group(1)), dados)
            finally:
                banco.fechar()

            if resposta is None:
                return self._responder({"erro": "ocorrência não encontrada"}, status=404)

            self._responder(resposta, status=201 if evidencia else 200)

        except ErroRequisicao as erro:
            self._responder({"erro": str(erro)}, status=400)
        except Exception as erro:
            self._responder({"erro": f"{type(erro).__name__}: {erro}"}, status=500)

    def do_PUT(self):
        caminho = urlparse(self.path).path.rstrip("/")

        try:
            achado = ROTA_REPORTE.match(caminho)
            if not achado:
                return self._responder({"erro": "não encontrado"}, status=404)

            dados = self._ler_json(LIMITE_CORPO["reporte"])
            banco = Banco()
            try:
                editado = editar_reporte(banco, int(achado.group(1)), dados)
            finally:
                banco.fechar()

            if editado is None:
                return self._responder({"erro": "reporte não encontrado"}, status=404)
            self._responder(editado)

        except ErroPermissao as erro:
            self._responder({"erro": str(erro)}, status=403)
        except ErroRequisicao as erro:
            self._responder({"erro": str(erro)}, status=400)
        except Exception as erro:
            self._responder({"erro": f"{type(erro).__name__}: {erro}"}, status=500)

    def do_DELETE(self):
        url = urlparse(self.path)
        caminho = url.path.rstrip("/")

        try:
            achado = ROTA_REPORTE.match(caminho)
            if not achado:
                return self._responder({"erro": "não encontrado"}, status=404)

            dispositivo = _dispositivo({"dispositivo": parse_qs(url.query).get("dispositivo", [""])[0]})
            banco = Banco()
            try:
                resposta = apagar_reporte(banco, int(achado.group(1)), dispositivo)
            finally:
                banco.fechar()

            if resposta is None:
                return self._responder({"erro": "reporte não encontrado"}, status=404)
            self._responder(resposta)

        except ErroPermissao as erro:
            self._responder({"erro": str(erro)}, status=403)
        except ErroRequisicao as erro:
            self._responder({"erro": str(erro)}, status=400)
        except Exception as erro:
            self._responder({"erro": f"{type(erro).__name__}: {erro}"}, status=500)

    def log_message(self, formato, *args):
        pass  # sem uma linha de log por requisição


def garantir_tabelas():
    banco = Banco()
    try:
        for comando in DDL_REPORTES:
            banco.con.execute(comando)

        vinculados = vincular_reportes_antigos(banco)
        if vinculados:
            print(f"[API] {vinculados} reportes antigos ligados às ocorrências")
    finally:
        banco.fechar()


def criar_servidor(porta=None, host="0.0.0.0"):
    return ThreadingHTTPServer((host, porta or int(os.getenv("API_PORT", "8000"))), Handler)


def main():
    garantir_tabelas()
    servidor = criar_servidor()
    print(f"[API] http://localhost:{servidor.server_port}  (dashboard em /)")

    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()


if __name__ == "__main__":
    main()