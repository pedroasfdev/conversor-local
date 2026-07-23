# -*- coding: utf-8 -*-
"""
Extractor dedicado do ERP SIG Comercial (PostgreSQL 17).

Portado do projeto original (extractors/sig_extractor.py) para o contrato
formal Extractor/RawData. Regras preservadas (ver SKILL_SIG.md):

- codigoProduto = `estoque_produto_grade.id` — cada grade é um produto.
- EAN: `automacao_codigo_barra` tipo '13' com LENGTH entre 13 e 14 (EANs com
  zero à esquerda), ou tipo 'OT' com mais de 6 dígitos; `LTRIM(..., '0')`
  remove zeros à esquerda; fallback `epg.id::TEXT` quando sem EAN cadastrado.
- unidadeVenda/unidadeMedidaTributavel: `epg.grade`; nula, numérica ou com
  menos de 2 letras -> 'UN'.
- CST PIS/COFINS: exclui '50','70','73','75','98'; inteiro com fallback 7;
  alíquotas NULL (célula vazia) quando CST != 1.
- Filtros base: `ep.active = true AND ep.tipo = 'P' AND epg.active = true`.
- estadoId: parametrizado via RunConfig.estado_id (o original fixava 'MG').
"""
from erps.base import Extractor, RawData
from erps.registry import register

# --------------------------------------------------------------------------- #
# SQL das 5 abas (aliases já no nome de destino; variações como
# "unidadeTributavel"/"cofinsCst"/"valorPMZ" são canonizadas pelo RawData)
# --------------------------------------------------------------------------- #

_SQL_DADOS = """
SELECT
    epg.id                                              AS "codigoProduto",
    COALESCE(LTRIM(acb.codigo_barra, '0'), epg.id::TEXT)            AS "eanTributavel",
    UPPER(COALESCE(epg.descricao, SPLIT_PART(epg.name, ' - ', 1), ep.name))             AS "descricao",
    UPPER(COALESCE(epg.descricao_resumida, LEFT(SPLIT_PART(epg.name, ' - ', 1), 40), LEFT(ep.name, 40))) AS "descricaoResumida",
    UPPER(COALESCE(epg.descricao, SPLIT_PART(epg.name, ' - ', 1), ep.name))             AS "descricaoExpandida",
    CASE WHEN ep.active = false THEN 'true' ELSE 'false' END  AS "bloqueadoVenda",
    CASE
        WHEN epg.grade IS NULL OR epg.grade ~ '^[0-9]+$' THEN 'UN'
        WHEN LENGTH(REGEXP_REPLACE(epg.grade, '[^A-Za-z]', '', 'g')) < 2 THEN 'UN'
        ELSE UPPER(LEFT(REGEXP_REPLACE(epg.grade, '[^A-Za-z]', '', 'g'), 2))
    END                                                 AS "unidadeVenda",
    COALESCE(ep.fabricante_id::TEXT, 'Local')           AS "marca",
    CASE WHEN ep.produto_de_balanca = true THEN 'true' ELSE 'false' END  AS "tipoPesoVariavel",
    CASE WHEN ep.produto_de_balanca = true THEN 'true' ELSE 'false' END  AS "vendaFracionada",
    CASE WHEN ep.kit_de_produtos = true THEN 'true' ELSE 'false' END     AS "composto",
    9999                                                AS "quantidadeMaxima",
    0                                                   AS "quantidadeMinima",
    epg.id                                              AS "idConcentrador",
    'true'                                              AS "etiquetaGondola",
    'false'                                             AS "etiquetaSeguranca",
    1                                                   AS "fatorConversao",
    1                                                   AS "fatorConversaoEntrada",
    'true'                                              AS "consultaRapida",
    CASE
        WHEN epg.grade IS NULL OR epg.grade ~ '^[0-9]+$' THEN 'UN'
        WHEN LENGTH(REGEXP_REPLACE(epg.grade, '[^A-Za-z]', '', 'g')) < 2 THEN 'UN'
        ELSE UPPER(LEFT(REGEXP_REPLACE(epg.grade, '[^A-Za-z]', '', 'g'), 2))
    END                                                 AS "unidadeTributavel",
    ''                                                  AS "codigoAnp",
    ''                                                  AS "pesoKg",
    COALESCE(ep.origem_mercadoria::TEXT, '0')           AS "origemNacionalidade",
    LPAD(fc_cest.fiscest_codigo::TEXT, 7, '0')          AS "cest",
    LPAD(fn.codigo::TEXT, 8, '0')                       AS "ncm",
    CASE WHEN pis.cst_codigo::integer = 1 THEN 'true' ELSE 'false' END  AS "incidePisCofins",
    COALESCE(pis.cst_codigo::integer, 7)                AS "pisCstSaida",
    CASE WHEN pis.cst_codigo::integer = 1
         THEN COALESCE(pis.aliquota, 0) ELSE NULL END   AS "pisAliquota",
    COALESCE(cofins.cst_codigo::integer, 7)             AS "cofinsCst",
    CASE WHEN cofins.cst_codigo::integer = 1
         THEN COALESCE(cofins.aliquota, 0) ELSE NULL END AS "cofinsAliquota"

FROM estoque_produto_grade epg
JOIN estoque_produto ep ON ep.id = epg.produto_id

LEFT JOIN LATERAL (
    SELECT codigo_barra
    FROM automacao_codigo_barra
    WHERE grade_id = epg.id
      AND active = true
      AND (
          autcba_tipo_barra = '13' AND LENGTH(codigo_barra) BETWEEN 13 AND 14
          OR (autcba_tipo_barra = 'OT' AND LENGTH(codigo_barra) > 6)
      )
    ORDER BY
        CASE WHEN autcba_tipo_barra = '13' AND LENGTH(codigo_barra) BETWEEN 13 AND 14 THEN 0 ELSE 1 END,
        id
    LIMIT 1
) acb ON true

LEFT JOIN fiscal_ncm fn ON fn.id = ep.ncm_id
LEFT JOIN fiscal_cest fc_cest ON fc_cest.id = ep.estpro_cest_id

LEFT JOIN LATERAL (
    SELECT
        fc.codigo  AS cst_codigo,
        fte.fisten_aliquota_venda AS aliquota
    FROM fiscal_tributacao_encargos fte
    JOIN fiscal_encargo fe  ON fe.id  = fte.encargo_id
    JOIN fiscal_cst fc      ON fc.id  = fte.cst_id
    WHERE fte.produto_id = ep.id
      AND fe.sigla = 'PIS'
      AND fc.codigo NOT IN ('50','70','73','75','98')
    ORDER BY fte.id
    LIMIT 1
) pis ON true

LEFT JOIN LATERAL (
    SELECT
        fc.codigo  AS cst_codigo,
        fte.fisten_aliquota_venda AS aliquota
    FROM fiscal_tributacao_encargos fte
    JOIN fiscal_encargo fe  ON fe.id  = fte.encargo_id
    JOIN fiscal_cst fc      ON fc.id  = fte.cst_id
    WHERE fte.produto_id = ep.id
      AND fe.sigla = 'COFINS'
      AND fc.codigo NOT IN ('50','70','73','75','98')
    ORDER BY fte.id
    LIMIT 1
) cofins ON true

WHERE ep.active = true
  AND ep.tipo = 'P'
  AND epg.active = true
ORDER BY epg.id
"""

_SQL_AGRUPAMENTO_EAN = """
SELECT
    epg.id                          AS "codigoProduto",
    LTRIM(acb.codigo_barra, '0')    AS "ean",
    CASE
        WHEN acb.id = primeiro.primeiro_id THEN 'S'
        ELSE 'N'
    END                             AS "principal",
    1                               AS "fator",
    NULL                            AS "precoVenda"

FROM estoque_produto_grade epg
JOIN estoque_produto ep ON ep.id = epg.produto_id

JOIN automacao_codigo_barra acb
    ON acb.grade_id = epg.id
    AND acb.active = true
    AND (
        acb.autcba_tipo_barra = '13' AND LENGTH(codigo_barra) BETWEEN 13 AND 14
        OR (acb.autcba_tipo_barra = 'OT' AND LENGTH(acb.codigo_barra) > 6)
    )

JOIN LATERAL (
    SELECT id AS primeiro_id
    FROM automacao_codigo_barra
    WHERE grade_id = epg.id
      AND active = true
      AND (
          autcba_tipo_barra = '13' AND LENGTH(codigo_barra) BETWEEN 13 AND 14
          OR (autcba_tipo_barra = 'OT' AND LENGTH(codigo_barra) > 6)
      )
    ORDER BY
        CASE WHEN autcba_tipo_barra = '13' AND LENGTH(codigo_barra) BETWEEN 13 AND 14 THEN 0 ELSE 1 END,
        id
    LIMIT 1
) primeiro ON true

WHERE ep.active = true
  AND ep.tipo = 'P'
  AND epg.active = true

UNION ALL

SELECT
    epg.id                          AS "codigoProduto",
    epg.id::TEXT                    AS "ean",
    CASE
        WHEN NOT EXISTS (
            SELECT 1
            FROM automacao_codigo_barra
            WHERE grade_id = epg.id
              AND active = true
              AND (
                  autcba_tipo_barra = '13' AND LENGTH(codigo_barra) BETWEEN 13 AND 14
                  OR (autcba_tipo_barra = 'OT' AND LENGTH(codigo_barra) > 6)
              )
        ) THEN 'S'
        ELSE 'N'
    END                             AS "principal",
    1                               AS "fator",
    NULL                            AS "precoVenda"

FROM estoque_produto_grade epg
JOIN estoque_produto ep ON ep.id = epg.produto_id

WHERE ep.active = true
  AND ep.tipo = 'P'
  AND epg.active = true

ORDER BY "codigoProduto", "principal" DESC, "ean"
"""

_SQL_PRECOS = """
SELECT
    1                                                   AS "numeroDaLoja",
    epg.id                                              AS "codigoProduto",
    REPLACE(
        CAST(ROUND(COALESCE(epv.preco_venda, 0), 2) AS TEXT),
        '.', ','
    )                                                   AS "valorVendaVarejo",
    REPLACE(
        CAST(ROUND(COALESCE(epc.estprc_custo_medio_contabil, 0), 2) AS TEXT),
        '.', ','
    )                                                   AS "valorCusto",
    REPLACE(
        CAST(ROUND(COALESCE(epc.estprc_custo_medio_contabil, 0), 2) AS TEXT),
        '.', ','
    )                                                   AS "valorPMZ",
    REPLACE(
        CAST(ROUND(COALESCE(eio.saldo_total, 0), 2) AS TEXT),
        '.', ','
    )                                                   AS "estoque"

FROM estoque_produto_grade epg
JOIN estoque_produto ep ON ep.id = epg.produto_id

LEFT JOIN LATERAL (
    SELECT preco_venda
    FROM automacao_precos ap
    JOIN automacao_codigo_barra acb ON acb.id = ap.codigo_barra_id
    WHERE acb.grade_id = epg.id
      AND acb.active = true
    ORDER BY ap.write_date DESC NULLS LAST, ap.id DESC
    LIMIT 1
) epv ON true

LEFT JOIN LATERAL (
    SELECT estprc_custo_corrigido, estprc_custo_medio_contabil
    FROM estoque_preco_custo
    WHERE produto_id = ep.id
    ORDER BY write_date DESC NULLS LAST, id DESC
    LIMIT 1
) epc ON true

LEFT JOIN (
    SELECT grade_id, SUM(saldo) AS saldo_total
    FROM estoque_inventario_oficial
    GROUP BY grade_id
) eio ON eio.grade_id = epg.id

WHERE ep.active = true
  AND ep.tipo = 'P'
  AND epg.active = true
ORDER BY epg.id
"""

_SQL_CLASSIFICACAO = """
SELECT
    epg.id                                  AS "codigoProduto",
    UPPER(COALESCE(ec_pai.name, 'GERAL'))   AS "departamento",
    UPPER(COALESCE(ec.name, 'GERAL'))       AS "categoria",
    'GERAL'                                 AS "subcategoria",
    'GERAL'                                 AS "segmento",
    'GERAL'                                 AS "subsegmento"

FROM estoque_produto_grade epg
JOIN estoque_produto ep ON ep.id = epg.produto_id

LEFT JOIN estoque_categoria ec ON ec.id = ep.categoria_id
LEFT JOIN estoque_categoria ec_pai ON ec_pai.id = ec.parent_id

WHERE ep.active = true
  AND ep.tipo = 'P'
  AND epg.active = true
ORDER BY epg.id
"""

_SQL_FISCAIS_ESTADUAIS = """
SELECT
    1                                                   AS "loja",
    epg.id                                              AS "codigoProduto",
    :estado_id                                          AS "estadoId",
    ''                                                  AS "tributacao",
    REPLACE(
        CAST(ROUND(COALESCE(ft.aliquota, 0)::numeric, 2) AS TEXT),
        '.', ','
    )                                                   AS "aliquotaOriginal",
    REPLACE(
        CAST(ROUND(
            (COALESCE(ft.aliquota, 0) * COALESCE(ft.base, 100) / 100)::numeric, 2
        ) AS TEXT),
        '.', ','
    )                                                   AS "aliquotaEfetiva",
    REPLACE(
        CAST(ROUND(
            (100 - COALESCE(ft.base, 100))::numeric, 2
        ) AS TEXT),
        '.', ','
    )                                                   AS "reducao",
    ''                                                  AS "aliquotaIBPTFederal",
    ''                                                  AS "aliquotaIBPTEstadual",
    COALESCE(ft.cst_codigo, '00')                       AS "cstIcms",
    COALESCE(ft.fistri_codigo_beneficio, '')            AS "codigoBeneficioFiscal",
    REPLACE(
        CAST(ROUND(COALESCE(ft.fistri_aliquota_fcp, 0)::numeric, 2) AS TEXT),
        '.', ','
    )                                                   AS "aliquotaFCPICMS",
    ''                                                  AS "aliquotaADRem",
    ''                                                  AS "codigoAnp",
    ''                                                  AS "pesoKg",
    ''                                                  AS "codigoMotivoDesoneracao",
    ''                                                  AS "aliquotaDesoneracao"

FROM estoque_produto_grade epg
JOIN estoque_produto ep ON ep.id = epg.produto_id

LEFT JOIN LATERAL (
    SELECT
        fc.codigo                           AS cst_codigo,
        ft.aliquota,
        ft.base,
        ft.fistri_aliquota_fcp,
        ft.fistri_codigo_beneficio
    FROM fiscal_tributacao_encargos fte
    JOIN fiscal_encargo fe      ON fe.id  = fte.encargo_id
    JOIN fiscal_cst fc          ON fc.id  = fte.cst_id
    JOIN fiscal_tributacao ft   ON ft.id  = fte.tributacao_id
    WHERE fte.produto_id = ep.id
      AND fe.sigla = 'ICMS'
      AND fc.codigo NOT IN ('50','70','73','75','98')
    ORDER BY fte.id
    LIMIT 1
) ft ON true

WHERE ep.active = true
  AND ep.tipo = 'P'
  AND epg.active = true
ORDER BY epg.id
"""


@register
class SigExtractor(Extractor):
    """Extractor SIG: as 5 abas saem prontas do SQL (nomes de destino)."""

    name = "sig"
    label = "SIG (PostgreSQL)"
    dbtypes = ("postgresql",)
    capabilities = frozenset({"produtos"})

    def extract_produtos(self) -> RawData:
        self.log.info("SIG: extraindo dados...")
        produtos = self.q(_SQL_DADOS)
        self.log.info("SIG: %d produtos extraídos (dados)", len(produtos))

        self.log.info("SIG: extraindo agrupamentoEan...")
        eans = self.q(_SQL_AGRUPAMENTO_EAN)
        self.log.info("SIG: %d linhas (agrupamentoEan)", len(eans))

        self.log.info("SIG: extraindo precos...")
        precos = self.q(_SQL_PRECOS)
        self.log.info("SIG: %d linhas (precos)", len(precos))

        self.log.info("SIG: extraindo classificacaoMercadologica...")
        classificacao = self.q(_SQL_CLASSIFICACAO)
        self.log.info("SIG: %d linhas (classificacaoMercadologica)",
                      len(classificacao))

        self.log.info("SIG: extraindo dadosFiscaisEstaduais...")
        fiscais = self.q(_SQL_FISCAIS_ESTADUAIS,
                         {"estado_id": self.config.estado_id.upper()[:2]})
        self.log.info("SIG: %d linhas (dadosFiscaisEstaduais)", len(fiscais))

        return RawData(produtos=produtos, eans=eans, precos=precos,
                       classificacao=classificacao, fiscais=fiscais)
