# -*- coding: utf-8 -*-
"""
Extractor dedicado do ERP GWPDV04 (PDV Gerencial — SQL Server).

Portado do projeto original preservando as regras de negócio:

- **Balança:** produto com ``UNIDADE='KG'`` e EAN numérico com menos de 6
  dígitos usa o EAN como ``codigoProduto``. Conflito com o código interno de
  outro produto → o produto normal recebe um código sequencial livre.
  EAN de balança duplicado entre produtos → o menor ``CODPROD`` fica com o
  código; os demais recebem código sequencial livre. Toda renumeração é
  registrada em ``codigos_alterados``.
- **Hierarquia mercadológica:** via tabela ``GRUPO`` —
  ``PRODUTOS.CODCRECEITA`` → departamento, ``PRODUTOS.CODGRUPO`` → categoria;
  subcategoria fixa 'GERAL' (tabelas ``CATEGORIA``/``CRECEITA`` vazias no
  banco piloto).
- **Tributação ICMS:** ``TRIBUTACAO`` + ``ALIQUOTA_ICMS``: ISENTO='S' ou
  CODALIQ='I' → CST 040/I; SUBTRIB='S' → 060/A; ICMS='N' → 041/N; alíquota
  7 → E, 12 → A, 18 → B, 25 → C, 8.4 → G.
- **PIS/COFINS:** alíquotas padrão da tabela ``PARAM``, aplicadas somente
  quando o CST de saída é '01'; caso contrário, alíquota 0.
- **Filtro de ativos:** ``ATIVO = 'S'`` aplicado na query — desativado
  quando ``todos_produtos`` estiver ligado no RunConfig.

AUTENTICAÇÃO: esta stack conecta ao SQL Server com usuário/senha SQL
(driver pymssql via SQLAlchemy). O Windows Authentication usado no projeto
antigo (pyodbc com ``Trusted_Connection=yes``) NÃO é suportado — é preciso
criar um login SQL no servidor para a extração.
"""
import re
import unicodedata

import pandas as pd

from erps.base import Extractor, RawData
from erps.registry import register

_COLS_ALTERADOS = ["codigoOriginal", "novoCodigoProduto", "descricao"]
_COLS_EANS = ["codigoProduto", "ean", "principal", "fator", "precoVenda"]
_COLS_FISCAIS = [
    "loja", "codigoProduto", "estadoId", "tributacao", "aliquotaOriginal",
    "aliquotaEfetiva", "reducao", "cstIcms", "codigoBeneficioFiscal",
    "aliquotaFCPICMS", "aliquotaADRem", "codigoAnp", "pesoKg",
    "codigoMotivoDesoneracao",
]

_EAN_RE = re.compile(r"^\d{7,14}$")

_SQL_PRODUTOS = """
    SELECT
        p.CODPROD                                               AS codigoProduto,
        -- EAN: BARRA válido ou fallback para CODPROD
        CASE
            WHEN p.BARRA IS NULL OR LTRIM(RTRIM(p.BARRA)) = ''
                THEN CAST(p.CODPROD AS VARCHAR(20))
            WHEN p.BARRA NOT LIKE '%[^0-9]%'
                AND LEN(LTRIM(RTRIM(p.BARRA))) BETWEEN 7 AND 14
                THEN LTRIM(RTRIM(p.BARRA))
            ELSE CAST(p.CODPROD AS VARCHAR(20))
        END                                                     AS eanTributavel,
        -- Código da balança (EAN numérico sem zeros, < 6 dígitos)
        CASE
            WHEN p.UNIDADE = 'KG'
                AND p.BARRA IS NOT NULL
                AND p.BARRA NOT LIKE '%[^0-9]%'
                AND LEN(CAST(CAST(p.BARRA AS BIGINT) AS VARCHAR)) < 6
                THEN CAST(CAST(p.BARRA AS BIGINT) AS VARCHAR)
            ELSE NULL
        END                                                     AS _cod_balanca,
        p.DESCRICAO                                             AS descricao,
        COALESCE(NULLIF(LTRIM(RTRIM(p.DESC_PDV)), ''), p.DESCRICAO) AS descricaoResumida,
        CASE WHEN p.ATIVO = 'S' THEN 'false' ELSE 'true' END  AS bloqueadoVenda,
        COALESCE(NULLIF(LTRIM(RTRIM(p.UNIDADE)), ''), 'UN')   AS unidadeVenda,
        COALESCE(NULLIF(LTRIM(RTRIM(p.UNIDADE)), ''), 'UN')   AS unidadeTributavel,
        p.PRECO_UNIT                                            AS valorVendaVarejo,
        p.PRECO_MED                                             AS valorCusto,
        p.PRECO_CUST                                            AS valorPmz,
        CASE WHEN p.ESTOQUE < 0 THEN 0 ELSE p.ESTOQUE END     AS estoque,
        COALESCE(p.PESO_BRUTO, 0)                              AS pesoKg,
        REPLACE(REPLACE(COALESCE(p.CODNCM, ''), '.', ''), '-', '') AS ncm,
        CASE
            WHEN p.CODCEST IS NULL OR p.CODCEST = '0' OR LTRIM(RTRIM(p.CODCEST)) = ''
                THEN ''
            ELSE LTRIM(RTRIM(p.CODCEST))
        END                                                     AS cest,
        COALESCE(LTRIM(RTRIM(p.CODTRIB)), '')                  AS cstIcms,
        CAST(CAST(COALESCE(NULLIF(LTRIM(RTRIM(p.CST_PISSAIDA)), ''), '07') AS INT) AS VARCHAR(5)) AS pisCstSaida,
        CASE WHEN LTRIM(RTRIM(p.CST_PISSAIDA)) = '01'
             THEN CAST(pr.PIS AS VARCHAR(20)) ELSE '0' END    AS pisAliquota,
        CAST(CAST(COALESCE(NULLIF(LTRIM(RTRIM(p.CST_COFINSSAIDA)), ''), '07') AS INT) AS VARCHAR(5)) AS cofinsCst,
        CASE WHEN LTRIM(RTRIM(p.CST_COFINSSAIDA)) = '01'
             THEN CAST(pr.COFINS AS VARCHAR(20)) ELSE '0' END AS cofinsAliquota,
        COALESCE(LTRIM(RTRIM(p.CODANP)), '')                   AS codigoAnp,
        CASE WHEN LTRIM(RTRIM(p.UNIDADE)) = 'KG' THEN 'true' ELSE 'false' END AS tipoPesoVariavel,
        CASE WHEN p.CODSETOR IS NOT NULL THEN 'true' ELSE 'false' END AS vendaFracionada,
        COALESCE(p.CODTIPOMERCADORIA, 0)                       AS origemNacionalidade,
        COALESCE(LTRIM(RTRIM(gd.DESCRICAO)), 'GERAL')          AS departamento,
        COALESCE(LTRIM(RTRIM(gc.DESCRICAO)), 'GERAL')          AS categoria,
        'GERAL'                                                AS subcategoria,
        'Local'                                                 AS marca
    FROM PRODUTOS p
    LEFT JOIN GRUPO gd ON gd.CODGRUPO = p.CODCRECEITA
    LEFT JOIN GRUPO gc ON gc.CODGRUPO = p.CODGRUPO
    CROSS JOIN (SELECT TOP 1 PIS, COFINS FROM PARAM) pr
    {filtro_ativo}
    ORDER BY p.CODPROD
"""

_SQL_ALTERNATIVOS = """
    SELECT CODPROD, BARRA
    FROM ALTERNATIVO
    WHERE BARRA IS NOT NULL AND LTRIM(RTRIM(BARRA)) <> ''
"""

_SQL_FISCAIS = """
    SELECT
        p.CODPROD                                       AS codigoProduto,
        CASE
            WHEN t.ISENTO  = 'S' OR a.CODALIQ = 'I' THEN '040'
            WHEN t.SUBTRIB = 'S'                     THEN '060'
            WHEN t.ICMS    = 'N' OR a.CODALIQ = 'N' THEN '041'
            ELSE '000'
        END                                             AS cstIcms,
        CASE
            WHEN t.ISENTO  = 'S' OR a.CODALIQ = 'I' THEN 'I'
            WHEN t.SUBTRIB = 'S'                     THEN 'A'
            WHEN t.ICMS    = 'N' OR a.CODALIQ = 'N' THEN 'N'
            WHEN COALESCE(a.VALORTRIB, 0) = 7        THEN 'E'
            WHEN COALESCE(a.VALORTRIB, 0) = 18       THEN 'B'
            WHEN COALESCE(a.VALORTRIB, 0) = 12       THEN 'A'
            WHEN COALESCE(a.VALORTRIB, 0) = 25       THEN 'C'
            WHEN COALESCE(a.VALORTRIB, 0) = 8.4      THEN 'G'
            ELSE 'T'
        END                                             AS tributacao,
        COALESCE(a.VALORTRIB, 0)                        AS aliquotaOriginal,
        COALESCE(p.CODBENEF, '')                        AS codigoBeneficioFiscal,
        COALESCE(LTRIM(RTRIM(p.CODANP)), '')            AS codigoAnp,
        COALESCE(p.PESO_BRUTO, 0)                       AS pesoKg
    FROM PRODUTOS p
    LEFT JOIN TRIBUTACAO    t ON t.CODTRIB = p.CODTRIB
    LEFT JOIN ALIQUOTA_ICMS a ON a.CODALIQ = p.CODALIQ
    ORDER BY p.CODPROD
"""


@register
class Gwpdv04Extractor(Extractor):
    """Queries ao banco GWPDV04 (``PRODUTOS`` e tabelas satélites)."""

    name = "gwpdv04"
    label = "GWPDV04 (SQL Server)"
    dbtypes = ("sqlserver",)
    capabilities = frozenset({"produtos"})

    def extract_produtos(self) -> RawData:
        """Extrai as 5 abas de produtos + códigos alterados por balança."""
        self.log.info("[GWPDV04] Iniciando extração...")
        # mapa CODPROD original -> codigoProduto resolvido (balança/conflito)
        self._mapa_codigos: dict[int, int] = {}

        produtos, codigos_alterados = self._extract_produtos()
        return RawData(
            produtos=produtos,
            eans=self._extract_eans(produtos),
            precos=self._extract_precos(produtos),
            classificacao=self._extract_classificacao(produtos),
            fiscais=self._extract_fiscais(produtos),
            codigos_alterados=codigos_alterados,
        )

    # ---- extração principal ------------------------------------------------ #
    def _extract_produtos(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        filtro = "" if self.config.todos_produtos else "WHERE p.ATIVO = 'S'"
        df = self.q(_SQL_PRODUTOS.format(filtro_ativo=filtro))
        if df.empty:
            self.log.warning("[GWPDV04] Nenhum produto encontrado!")
            return df, pd.DataFrame(columns=_COLS_ALTERADOS)

        df = self._clean_text_columns(df)
        df, codigos_alterados = self._resolver_codigos_balanca(df)
        self.log.info("[GWPDV04] %d produto(s) extraído(s).", len(df))
        return df, codigos_alterados

    def _resolver_codigos_balanca(
            self, df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Produtos de balança (UNIDADE='KG' com EAN curto < 6 dígitos) usam
        o EAN como codigoProduto. Conflito com o código interno de outro
        produto → o produto normal recebe um código sequencial livre.
        Duplicata de EAN entre balanças → o menor CODPROD tem prioridade."""
        df = df.copy()
        alterados = []

        mask_balanca = df["_cod_balanca"].notna()
        df_balanca = df[mask_balanca]
        df_normal = df[~mask_balanca]

        if df_balanca.empty:
            df = df.drop(columns=["_cod_balanca"], errors="ignore")
            return df, pd.DataFrame(columns=_COLS_ALTERADOS)

        codigos_balanca = set(df_balanca["_cod_balanca"].astype(str))
        todos_codigos = set(df["codigoProduto"].astype(str))
        max_cod = max((int(c) for c in todos_codigos if c.isdigit()), default=0)

        # Produtos normais em conflito com código de balança → sequencial livre
        for idx, row in df_normal.iterrows():
            cod_str = str(row["codigoProduto"])
            if cod_str in codigos_balanca:
                max_cod += 1
                alterados.append({
                    "codigoOriginal": int(cod_str),
                    "novoCodigoProduto": max_cod,
                    "descricao": row.get("descricao", ""),
                })
                df.loc[idx, "codigoProduto"] = max_cod
                self._mapa_codigos[int(cod_str)] = max_cod
                self.log.info(
                    "[GWPDV04] Código alterado por conflito balança: %s → %d "
                    "(%s)", cod_str, max_cod, row.get("descricao", ""))

        # Produtos de balança: menor CODPROD tem prioridade sobre o código
        cod_balanca_usado: set[int] = set()
        for idx, row in df_balanca.sort_values("codigoProduto").iterrows():
            cod_original = int(row["codigoProduto"])
            cod_balanca = int(row["_cod_balanca"])

            if cod_balanca not in cod_balanca_usado:
                cod_novo = cod_balanca
                cod_balanca_usado.add(cod_balanca)
            else:
                max_cod += 1
                cod_novo = max_cod
                alterados.append({
                    "codigoOriginal": cod_original,
                    "novoCodigoProduto": cod_novo,
                    "descricao": df.loc[idx, "descricao"],
                })
                self.log.info(
                    "[GWPDV04] Código balança duplicado: %d (balança %d) → %d",
                    cod_original, cod_balanca, cod_novo)

            df.loc[idx, "codigoProduto"] = cod_novo
            self._mapa_codigos[cod_original] = cod_novo

        df = df.drop(columns=["_cod_balanca"], errors="ignore")
        df_alt = (pd.DataFrame(alterados) if alterados
                  else pd.DataFrame(columns=_COLS_ALTERADOS))
        if alterados:
            self.log.info(
                "[GWPDV04] %d código(s) alterado(s) por conflito de balança.",
                len(alterados))
        return df, df_alt

    # ---- abas derivadas ---------------------------------------------------- #
    def _extract_eans(self, df_produtos: pd.DataFrame) -> pd.DataFrame:
        """EAN principal + código interno + EANs alternativos (ALTERNATIVO)."""
        if df_produtos.empty:
            return pd.DataFrame(columns=_COLS_EANS)

        df_alt = self.q(_SQL_ALTERNATIVOS)
        # codigoProduto resolvido -> lista de EANs alternativos válidos
        alt_eans: dict[str, list[str]] = {}
        for _, r in df_alt.iterrows():
            if r["CODPROD"] is None or r["BARRA"] is None:
                continue
            cod_original = int(r["CODPROD"])
            cod = str(self._mapa_codigos.get(cod_original, cod_original))
            barra = str(r["BARRA"]).strip()
            if barra and _EAN_RE.match(barra):
                alt_eans.setdefault(cod, []).append(barra)

        rows = []
        seen_eans = set()
        for _, row in df_produtos.iterrows():
            codigo = str(row.get("codigoProduto", "")).strip()
            ean = str(row.get("eanTributavel", codigo)).strip()

            ean_valido = bool(_EAN_RE.match(ean)) and ean != codigo
            if ean_valido:
                if ean not in seen_eans:
                    rows.append({"codigoProduto": codigo, "ean": ean,
                                 "principal": "true", "fator": 1,
                                 "precoVenda": ""})
                    seen_eans.add(ean)
                rows.append({"codigoProduto": codigo, "ean": codigo,
                             "principal": "false", "fator": 1,
                             "precoVenda": ""})
            else:
                rows.append({"codigoProduto": codigo, "ean": codigo,
                             "principal": "true", "fator": 1,
                             "precoVenda": ""})

            for ean_alt in alt_eans.get(codigo, []):
                if ean_alt not in seen_eans and ean_alt != ean:
                    rows.append({"codigoProduto": codigo, "ean": ean_alt,
                                 "principal": "false", "fator": 1,
                                 "precoVenda": ""})
                    seen_eans.add(ean_alt)

        return pd.DataFrame(rows, columns=_COLS_EANS)

    def _extract_precos(self, df_produtos: pd.DataFrame) -> pd.DataFrame:
        """Aba `precos` a partir do frame de produtos (valores numéricos crus;
        a formatação 0000,00 é feita pelo transform do pipeline)."""
        if df_produtos.empty:
            return pd.DataFrame(columns=[
                "numeroDaLoja", "codigoProduto", "valorVendaVarejo",
                "valorCusto", "valorPmz", "estoque"])
        df = df_produtos[["codigoProduto", "valorVendaVarejo", "valorCusto",
                          "valorPmz", "estoque"]].copy()
        df.insert(0, "numeroDaLoja", self.config.numero_loja)
        return df

    def _extract_classificacao(self, df_produtos: pd.DataFrame) -> pd.DataFrame:
        """Aba `classificacaoMercadologica` (departamento/categoria via GRUPO;
        subcategoria fixa GERAL)."""
        if df_produtos.empty:
            return pd.DataFrame(columns=[
                "codigoProduto", "departamento", "categoria", "subcategoria",
                "segmento", "subsegmento"])
        df = df_produtos[["codigoProduto", "departamento", "categoria",
                          "subcategoria"]].copy()
        df["segmento"] = "GERAL"
        df["subsegmento"] = "GERAL"
        return df

    def _extract_fiscais(self, df_produtos: pd.DataFrame) -> pd.DataFrame:
        """Aba `dadosFiscaisEstaduais` via TRIBUTACAO + ALIQUOTA_ICMS,
        remapeando os códigos resolvidos de balança."""
        if df_produtos.empty:
            return pd.DataFrame(columns=_COLS_FISCAIS)

        df = self.q(_SQL_FISCAIS)
        if df.empty:
            self.log.warning(
                "[GWPDV04] Nenhum dado fiscal encontrado, usando fallback.")
            df = df_produtos[["codigoProduto"]].copy()
            df["cstIcms"] = "000"
            df["tributacao"] = "T"
            df["aliquotaOriginal"] = ""
            df["codigoBeneficioFiscal"] = ""
            df["codigoAnp"] = ""
            df["pesoKg"] = ""
        else:
            # A query fiscal usa o CODPROD original — aplicar o mapa de
            # códigos resolvidos e manter só os produtos extraídos.
            df["codigoProduto"] = df["codigoProduto"].map(
                lambda x: self._mapa_codigos.get(int(x), int(x)))
            validos = set(df_produtos["codigoProduto"].astype(str))
            df = df[df["codigoProduto"].astype(str).isin(validos)]
            df = df.reset_index(drop=True)

        df["loja"] = self.config.numero_loja
        df["estadoId"] = self.config.estado_id
        df["aliquotaEfetiva"] = df["aliquotaOriginal"]
        for colname in ("reducao", "aliquotaFCPICMS", "aliquotaADRem",
                        "codigoMotivoDesoneracao"):
            df[colname] = ""
        return df[_COLS_FISCAIS]

    # ---- helpers ------------------------------------------------------------ #
    def _clean_text_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Limpeza padrão de texto: CAIXA ALTA, sem acentos, ','→'.',
        remove '&' e '#', trunca descrições (140/40)."""
        def clean(v):
            if v is None or str(v).strip() in ("", "None", "nan"):
                return ""
            s = str(v).upper().strip()
            s = unicodedata.normalize("NFKD", s)
            s = "".join(ch for ch in s if not unicodedata.combining(ch))
            s = s.replace(",", ".").replace("&", "").replace("#", "")
            return s[:140]

        for col in ("descricao", "descricaoResumida", "departamento",
                    "categoria", "subcategoria", "marca"):
            if col in df.columns:
                df[col] = df[col].apply(clean)

        if "descricaoResumida" in df.columns:
            df["descricaoResumida"] = df["descricaoResumida"].str[:40]
        return df
