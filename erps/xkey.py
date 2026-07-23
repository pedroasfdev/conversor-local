# -*- coding: utf-8 -*-
"""
Extractor dedicado do ERP XKEY (MySQL — banco esperado: ``camacho_publico``).

Portado do projeto original preservando as queries e regras de negócio:

- ``eanTributavel``: usa ``NUM_FABRICANTE`` quando é um EAN válido (7-14
  dígitos), diferente do próprio código e sem conflito com o ``CODIGO`` de
  outro produto; nos demais casos, fallback para o ``CODIGO`` interno.
- ``agrupamentoEan`` em 3 partes (UNION ALL): produto sem EAN válido usa o
  código interno como EAN principal; produto com EAN válido leva o
  ``NUM_FABRICANTE`` como principal e o código interno como EAN secundário.
  Registros com descrição corrompida ('#', '?', ',') são filtrados.
- A unidade padrão de saída (``unid_prod``/``cad_unid``) é mesclada ao frame
  de produtos DENTRO do extractor (merge por ``codigoProduto``, how='left') —
  o pipeline novo não conhece o frame separado ``unidades_saida`` do projeto
  antigo.
- Empresa Simples Nacional: PIS/COFINS CST 07 com alíquota 0; ICMS usa CSOSN
  400 como padrão, sobrescrito por regra específica de ``itens_regra_icms_uf``
  para a UF configurada (``estado_id`` do RunConfig).
- O banco não possui tabela de saldo de estoque: ``estoque`` sai 0.
"""
import pandas as pd

from erps.base import Extractor, RawData
from erps.registry import register

#: Banco oficial deste ERP — outro nome gera apenas aviso no log.
BANCO_ESPERADO = "camacho_publico"

_SQL_PRODUTOS = """
    SELECT
        p.CODIGO                                              AS codigoProduto,
        -- Descrições: filtrar registros com apenas ',' (dados corrompidos)
        CASE WHEN p.DESCRICAO REGEXP '^[,. ]+$' THEN '' ELSE p.DESCRICAO END
                                                             AS descricao,
        CASE WHEN p.DESCR_REDUZ REGEXP '^[,. ]+$' THEN '' ELSE p.DESCR_REDUZ END
                                                             AS descricaoResumida,
        CASE WHEN p.ATIVO = 'N' THEN 'true' ELSE 'false' END AS bloqueadoVenda,
        COALESCE(m.DESCRICAO, '')                             AS marca,
        p.peso                                               AS pesoKg,
        COALESCE(p.ORIGEM, '0')                              AS origemNacionalidade,
        COALESCE(p.CEST, '')                                 AS cest,
        REPLACE(REPLACE(COALESCE(cf.NCM, ''), '.', ''), '-', '') AS ncm,
        COALESCE(sg.DESCRICAO, '')                           AS subcategoria,
        COALESCE(pg.NOME, '')                                AS departamento,
        COALESCE(cat.DESCRICAO, '')                          AS categoria,
        COALESCE(anp.CODIGO_ANP, '')                         AS codigoAnp,
        p.CUSTO_MEDIO                                        AS valorCusto,
        -- eanTributavel: alinhado com a lógica de 3 partes da query de EANs
        -- Cenário 1 (fallback CODIGO): sem NUM_FABRICANTE, stripped=próprio código,
        -- ou conflito com CODIGO de outro produto → eanTributavel = CODIGO
        -- Cenário 2 (EAN real): NUM_FABRICANTE válido 7-14 dígitos, sem conflito
        CASE
            -- 1a) Ausente: usar CODIGO
            WHEN p.NUM_FABRICANTE IS NULL OR TRIM(p.NUM_FABRICANTE) = ''
                 THEN p.CODIGO
            -- 1b) NUM_FABRICANTE stripped = próprio CODIGO: usar CODIGO
            WHEN TRIM(LEADING '0' FROM p.NUM_FABRICANTE) = CAST(p.CODIGO AS CHAR)
                 THEN p.CODIGO
            -- 1c) Conflito: NUM_FABRICANTE coincide com CODIGO de outro produto (via LEFT JOIN)
            WHEN conflito.CODIGO IS NOT NULL
                 THEN p.CODIGO
            -- 2) EAN real: NUM_FABRICANTE válido (7-14 dígitos) → usar NUM_FABRICANTE
            WHEN p.NUM_FABRICANTE REGEXP '^[0-9]{7,14}$' THEN p.NUM_FABRICANTE
            -- Inválido (letras, comprimento errado) → fallback para CODIGO interno
            ELSE p.CODIGO
        END                                                  AS eanTributavel,
        -- PIS/COFINS: Simples Nacional → CST 07, alíquota 0
        '07'                                                 AS pisCstSaida,
        '0'                                                  AS pisAliquota,
        '07'                                                 AS cofinsCst,
        '0'                                                  AS cofinsAliquota
    FROM cad_prod p
    LEFT JOIN class_fiscal cf  ON cf.CODIGO  = p.CLASS_FISCAL
    LEFT JOIN subgrupos    sg  ON sg.ID       = p.SUBGRUPO
    LEFT JOIN cad_pgru     pg  ON pg.CODIGO  = sg.COD_GRUPO
    LEFT JOIN cad_categ    cat ON cat.CODIGO  = p.CATEGORIA
    LEFT JOIN cad_anp      anp ON anp.ID      = p.CODIGO_ANP
    LEFT JOIN cad_marc     m   ON m.CODIGO    = p.MARCA
    -- 1c) Detectar conflito: NUM_FABRICANTE stripped bate com CODIGO de outro produto
    LEFT JOIN cad_prod conflito
           ON p.NUM_FABRICANTE IS NOT NULL
          AND TRIM(p.NUM_FABRICANTE) <> ''
          AND conflito.CODIGO <> p.CODIGO
          AND CAST(conflito.CODIGO AS CHAR) = TRIM(LEADING '0' FROM p.NUM_FABRICANTE)
    WHERE p.GRADE = 0
    ORDER BY p.CODIGO
"""

_SQL_UNIDADES_SAIDA = """
    SELECT
        up.PRODUTO                                               AS codigoProduto,
        COALESCE(cu.SIGLA, up.SIGLA)                            AS unidadeVenda,
        COALESCE(
            NULLIF(TRIM(cu.SIGLA_UNIDADE_TRIBUTARIA), ''),
            NULLIF(TRIM(up.SIGLA_UNIDADE_TRIBUTARIA), ''),
            COALESCE(cu.SIGLA, up.SIGLA)
        )                                                        AS unidadeTributavel,
        up.FRACIONAVEL                                           AS fracionavel,
        COALESCE(CAST(up.FATOR_VAL  AS UNSIGNED), 1)            AS fatorConversao,
        COALESCE(
            (SELECT CAST(up_ent.FATOR_QTDE AS DECIMAL(10,4))
             FROM unid_prod up_ent
             WHERE up_ent.PRODUTO = up.PRODUTO
               AND up_ent.PADR_ENT = 'S'
             LIMIT 1),
            1
        )                                                        AS fatorConversaoEntrada,
        COALESCE(cu.UTILIZA_BALANCA, 'N')                       AS utilizaBalanca
    FROM unid_prod up
    LEFT JOIN cad_unid cu ON cu.CODIGO = up.CODUNID
    WHERE up.PADR_SAI = 'S'
    ORDER BY up.PRODUTO, up.ITEM
"""

_SQL_EANS = """
    -- 1) SEM EAN VÁLIDO: usa codigoProduto como EAN principal
    SELECT
        cp.CODIGO AS codigoProduto,
        cp.CODIGO AS ean,
        'S'       AS principal,
        1         AS fator,
        NULL      AS precoVenda
    FROM cad_prod cp
    WHERE cp.GRADE = 0
      AND (
          cp.NUM_FABRICANTE IS NULL
          OR TRIM(cp.NUM_FABRICANTE) = ''
          OR TRIM(LEADING '0' FROM cp.NUM_FABRICANTE) = CAST(cp.CODIGO AS CHAR)
          -- NUM_FABRICANTE inválido (letras ou comprimento fora de 7-14): usa CODIGO
          OR cp.NUM_FABRICANTE NOT REGEXP '^[0-9]{7,14}$'
          OR EXISTS (
              SELECT 1
              FROM cad_prod cp2
              WHERE cp2.CODIGO <> cp.CODIGO
                AND CAST(cp2.CODIGO AS CHAR) = TRIM(LEADING '0' FROM cp.NUM_FABRICANTE)
          )
      )
      AND cp.DESCRICAO IS NOT NULL
      AND TRIM(cp.DESCRICAO) <> ''
      AND TRIM(cp.DESCRICAO) <> '#'
      AND TRIM(cp.DESCRICAO) <> '##'
      AND TRIM(cp.DESCRICAO) <> '####'
      AND cp.DESCRICAO NOT LIKE '%?%'
      AND cp.DESCRICAO NOT LIKE '%,%'

    UNION ALL

    -- 2) COM EAN VÁLIDO: usa NUM_FABRICANTE como EAN principal
    SELECT
        cp.CODIGO                                  AS codigoProduto,
        TRIM(LEADING '0' FROM cp.NUM_FABRICANTE)   AS ean,
        'S'                                        AS principal,
        1                                          AS fator,
        NULL                                       AS precoVenda
    FROM cad_prod cp
    WHERE cp.GRADE = 0
      AND cp.NUM_FABRICANTE IS NOT NULL
      AND TRIM(cp.NUM_FABRICANTE) <> ''
      AND TRIM(LEADING '0' FROM cp.NUM_FABRICANTE) <> CAST(cp.CODIGO AS CHAR)
      AND cp.NUM_FABRICANTE REGEXP '^[0-9]{7,14}$'
      AND NOT EXISTS (
          SELECT 1
          FROM cad_prod cp2
          WHERE cp2.CODIGO <> cp.CODIGO
            AND CAST(cp2.CODIGO AS CHAR) = TRIM(LEADING '0' FROM cp.NUM_FABRICANTE)
      )
      AND cp.DESCRICAO IS NOT NULL
      AND TRIM(cp.DESCRICAO) <> ''
      AND TRIM(cp.DESCRICAO) <> '#'
      AND TRIM(cp.DESCRICAO) <> '##'
      AND TRIM(cp.DESCRICAO) <> '####'
      AND cp.DESCRICAO NOT LIKE '%?%'

    UNION ALL

    -- 3) COM EAN VÁLIDO: adiciona codigoProduto como EAN secundário
    SELECT
        cp.CODIGO AS codigoProduto,
        cp.CODIGO AS ean,
        'N'       AS principal,
        1         AS fator,
        NULL      AS precoVenda
    FROM cad_prod cp
    WHERE cp.GRADE = 0
      AND cp.NUM_FABRICANTE IS NOT NULL
      AND TRIM(cp.NUM_FABRICANTE) <> ''
      AND TRIM(LEADING '0' FROM cp.NUM_FABRICANTE) <> CAST(cp.CODIGO AS CHAR)
      AND cp.NUM_FABRICANTE REGEXP '^[0-9]{7,14}$'
      AND NOT EXISTS (
          SELECT 1
          FROM cad_prod cp2
          WHERE cp2.CODIGO <> cp.CODIGO
            AND CAST(cp2.CODIGO AS CHAR) = TRIM(LEADING '0' FROM cp.NUM_FABRICANTE)
      )
      AND cp.DESCRICAO IS NOT NULL
      AND TRIM(cp.DESCRICAO) <> ''
      AND TRIM(cp.DESCRICAO) <> '#'
      AND TRIM(cp.DESCRICAO) <> '##'
      AND TRIM(cp.DESCRICAO) <> '####'
      AND cp.DESCRICAO NOT LIKE '%?%'
"""

_SQL_PRECOS = """
    SELECT
        pt.PRODUTO                       AS codigoProduto,
        COALESCE(pt.PRECO,           0)  AS valorVendaVarejo,
        COALESCE(p.CUSTO_MEDIO,      0)  AS valorCusto,
        COALESCE(pt.PONTO_EQUILIBRIO, 0) AS valorPmz,
        0                                AS estoque
    FROM prod_tabprecos pt
    INNER JOIN cad_prod p ON p.CODIGO = pt.PRODUTO AND p.GRADE = 0
    WHERE pt.TABELA = 1
    ORDER BY pt.PRODUTO
"""

_SQL_FISCAIS = """
    SELECT
        p.CODIGO                            AS codigoProduto,
        COALESCE(ri.TRAT_TRIBUT, '400')     AS cstIcms,
        '0,00'                              AS aliquotaOriginal,
        '0,00'                              AS aliquotaEfetiva,
        ''                                  AS reducao,
        ''                                  AS tributacao,
        ''                                  AS aliquotaIBPTFederal,
        ''                                  AS aliquotaIBPTEstadual,
        ''                                  AS codigoBeneficioFiscal,
        ''                                  AS aliquotaFCPICMS,
        ''                                  AS aliquotaADRem,
        COALESCE(anp.CODIGO_ANP, '')        AS codigoAnp,
        p.peso                              AS pesoKg,
        ''                                  AS codigoMotivoDesoneracao,
        ''                                  AS aliquotaDesoneracao
    FROM cad_prod p
    LEFT JOIN cad_anp anp ON anp.ID = p.CODIGO_ANP
    LEFT JOIN (
        SELECT iru.COD_ITEM, MIN(ri2.TRAT_TRIBUT) AS TRAT_TRIBUT
        FROM itens_regra_icms_uf iru
        INNER JOIN regras_icms ri2 ON ri2.CODIGO = iru.REGRA
        WHERE iru.UF_DEST IN (:estado, '*')
        GROUP BY iru.COD_ITEM
    ) ri ON ri.COD_ITEM = p.CODIGO
    WHERE p.GRADE = 0
    ORDER BY p.CODIGO
"""


@register
class XKeyExtractor(Extractor):
    """Queries ao banco XKEY (``cad_prod`` e tabelas satélites)."""

    name = "xkey"
    label = "XKEY (MySQL)"
    dbtypes = ("mysql",)
    capabilities = frozenset({"produtos"})

    def extract_produtos(self) -> RawData:
        """Extrai as 5 abas de produtos do banco XKEY."""
        banco = (self.config.connection or {}).get("database") or ""
        if banco and banco != BANCO_ESPERADO:
            self.log.warning(
                "Banco informado ('%s') não é o esperado para o ERP XKEY: %s",
                banco, BANCO_ESPERADO)

        produtos = self.q(_SQL_PRODUTOS)
        self.log.info("extract_produtos: %d produto(s) extraído(s).",
                      len(produtos))

        unidades = self.q(_SQL_UNIDADES_SAIDA).drop_duplicates(
            subset=["codigoProduto"], keep="first")
        self.log.info("extract_unidades_saida: %d unidade(s) de saída.",
                      len(unidades))
        produtos = self._merge_unidades(produtos, unidades)

        eans = self.q(_SQL_EANS)
        self.log.info("extract_eans: %d registro(s) EAN.", len(eans))

        precos = self.q(_SQL_PRECOS)
        self.log.info("extract_precos: %d preço(s).", len(precos))

        fiscais = self.q(_SQL_FISCAIS, {"estado": self.config.estado_id})
        self.log.info("extract_fiscais_estaduais: %d registro(s) fiscais.",
                      len(fiscais))

        return RawData(
            produtos=produtos,
            eans=eans,
            precos=precos,
            classificacao=self._montar_classificacao(produtos),
            fiscais=fiscais,
        )

    # ---- helpers ----------------------------------------------------------- #
    def _merge_unidades(self, produtos: pd.DataFrame,
                        unidades: pd.DataFrame) -> pd.DataFrame:
        """Une a unidade padrão de saída aos produtos (merge por
        ``codigoProduto``) e converte os campos auxiliares S/N para os nomes
        de destino, com defaults para produtos sem unidade cadastrada."""
        df = produtos.merge(unidades, on="codigoProduto", how="left")
        df["vendaFracionada"] = df.pop("fracionavel").fillna("N")
        df["tipoPesoVariavel"] = df.pop("utilizaBalanca").fillna("N")
        for colname in ("unidadeVenda", "unidadeTributavel"):
            df[colname] = df[colname].fillna("UN")
        for colname in ("fatorConversao", "fatorConversaoEntrada"):
            df[colname] = df[colname].fillna(1)
        return df

    def _montar_classificacao(self, produtos: pd.DataFrame) -> pd.DataFrame:
        """Monta a aba ``classificacaoMercadologica`` a partir da hierarquia
        já resolvida na query de produtos (cad_pgru/cad_categ/subgrupos)."""
        df = produtos[["codigoProduto", "departamento", "categoria",
                       "subcategoria"]].copy()
        df["segmento"] = "GERAL"
        df["subsegmento"] = "GERAL"
        return df
