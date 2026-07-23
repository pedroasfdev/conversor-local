# -*- coding: utf-8 -*-
"""
Extractor dedicado do ERP Linear (MySQL).

Porte fiel do extractor legado (Conversor-Avanco/extractors/linear_extractor.py)
para o contrato novo (erps.base.Extractor + RawData/ClientesData), preservando
as regras de negócio:

- CTE `balanca_codigos`: mapeia códigos de barras curtos (< 6 dígitos) usados
  por produtos de balança (pesável, balança ou descrição iniciada em 'FLV').
- Resolução de codigoProduto: balança usa `es1_codbarra` (inteiro) como código;
  produto normal cujo `es1_cod` colide com um código de balança é renumerado
  para o próximo código livre acima do MAX (cod_map em Python) e registrado
  na aba `codigosAlterados`.
- `_extract_todos_codigos`: só produtos ativos em pelo menos uma loja, sem
  filtro de loja — inativos em todas as lojas não geram conflito fantasma.
- Propagação do cod_map para as abas precos/classificacao/fiscais via
  `es1_cod` (resolução centralizada em Python, nunca duplicada no SQL).
- BUG-005: `codigoProduto != es1_cod` acontece em DOIS casos (balança e
  renumerado por conflito). Balança em Python exige também
  `codigoProduto == int(es1_codbarra)` — senão renumerados perdem os EANs
  da `es1a`.
- BUG-006: produto não-balança sem linha aproveitável na `es1a` mas com
  `eanTributavel` válido (> 6 dígitos) na `es1p` ganha a linha do EAN a
  partir da `es1p` (cobre cadastro sujo com código interno zero-padded).
- `_is_balanca` com `bool(int(str(v)))`: drivers MySQL devolvem TINYINT como
  string ("0"/"1") e `bool("0")` é True — a conversão explícita evita falsa
  detecção de balança.
- filtro_ativo multi-loja: loja_selecionada | pelo_menos_uma_loja |
  todas_as_lojas | todos (a flag `todos_produtos` equivale a "todos").
- Exclusões fixas do Linear: es1_cod 31562 e 35710.
- Clientes: cg1 (+ fallback de cidade/IBGE via `empresa`), detecção automática
  da convenção de `cg1_ativo` (alguns bancos usam 0=ativo), CPF (`cg1_cpf`)
  para PF e CNPJ (`cg1_cgc`) para PJ. Autorizados: cg1_tel, excluindo o
  auto-cadastro do próprio cliente como contato.

Adaptação: o legado corrigia CST vazio de tributação "Outras" com UPDATE na
tabela `icms` (fallback '090'). O pipeline novo é somente-leitura — o mesmo
fallback é aplicado direto no CASE da query de fiscais, e a ocorrência é
apenas logada como aviso.
"""
import pandas as pd

from erps.base import ClientesData, Extractor, RawData
from erps.registry import register

# Produtos excluídos fixos no Linear (confirmar por cliente).
PRODUTOS_EXCLUIDOS = (31562, 35710)
_EXCLUIDOS = ", ".join(str(c) for c in PRODUTOS_EXCLUIDOS)

# CTE base de produtos de balança. Sempre usa es1_ativo = 1 (independente do
# filtro_ativo): apenas produtos ativos em pelo menos uma loja participam do
# mapa de conflitos de código.
_CTE_BALANCA = """
WITH balanca_codigos AS (
    SELECT CAST(p2.es1_codbarra AS UNSIGNED) AS cod_balanca
    FROM es1p p2
    INNER JOIN es1 ps2 ON p2.es1_cod = ps2.es1_cod
    WHERE ps2.es1_empresa = :numero_loja
      AND ps2.es1_ativo   = 1
      AND (ps2.es1_pesavel = 1 OR ps2.es1_balanca = 1 OR LEFT(p2.es1_desc, 3) = 'FLV')
      AND LENGTH(CAST(p2.es1_codbarra AS UNSIGNED)) < 6
)
"""

_COLS_EANS = ["codigoProduto", "ean", "principal", "fator", "precoVenda"]

_COLS_CLIENTES = [
    "codigoCliente", "tipoPessoa", "cpfCnpj", "regime", "im", "ie",
    "nomeRazaoSocial", "nome", "bloqueado", "situacao", "limiteCompra",
    "email", "telefoneCelular", "telefoneComercial", "telefoneFixo",
    "identificadorSexo", "ramoAtividade", "dataNascimento", "dataInclusao",
    "dataUltimaCompra", "observacao", "cep", "logradouro", "numero",
    "complemento", "bairro", "cidade", "cidadeIbge", "estado", "pais",
]

_COLS_AUTORIZADOS = ["codigoCliente", "nome", "cpfCnpj", "senha"]


def _safe(value) -> str:
    """String limpa ('' para None/nan)."""
    if value is None:
        return ""
    s = str(value).strip()
    return "" if s.lower() in ("none", "nan", "nat", "null") else s


def _tipo_pf(value) -> bool:
    """True quando o flag cg1_tipopessoa indica pessoa física (default PF)."""
    s = _safe(value).upper()
    return s not in ("J", "PJ", "2")


def _digits(value) -> str:
    return "".join(ch for ch in _safe(value) if ch.isdigit())


def _ibge_com_fallback(ibge_val, fallback_val) -> str:
    """cidadeIbge com exatamente 7 dígitos, ou fallback da empresa, ou ''."""
    d = _digits(ibge_val)
    if d and len(d) == 7:
        return d
    d_fb = _digits(fallback_val)
    if d_fb and len(d_fb) == 7:
        return d_fb
    return d or d_fb or ""


@register
class LinearExtractor(Extractor):
    """Extrai produtos e clientes do banco Linear (MySQL)."""

    name = "linear"
    label = "Linear (MySQL)"
    dbtypes = ("mysql",)
    capabilities = frozenset({"produtos", "clientes"})

    # Valores aceitos para filtro_ativo (multi-loja)
    FILTRO_LOJA_SELECIONADA = "loja_selecionada"
    FILTRO_PELO_MENOS_UMA = "pelo_menos_uma_loja"
    FILTRO_TODAS_AS_LOJAS = "todas_as_lojas"
    FILTRO_TODOS = "todos"

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @property
    def _params(self) -> dict:
        return {"numero_loja": int(self.config.numero_loja)}

    @property
    def _filtro(self) -> str:
        """filtro_ativo efetivo — a flag todos_produtos equivale a 'todos'."""
        if self.config.todos_produtos:
            return self.FILTRO_TODOS
        return self.config.filtro_ativo or self.FILTRO_LOJA_SELECIONADA

    def _where_ativo(self, alias_es1: str = "ps") -> str:
        """Fragmento WHERE do filtro de ativos conforme o filtro_ativo.

        loja_selecionada    -> ativo na loja selecionada (padrão)
        pelo_menos_uma_loja -> ativo em pelo menos uma loja (EXISTS)
        todas_as_lojas      -> ativo em todas as lojas (NOT EXISTS de inativos)
        todos               -> sem filtro
        """
        filtro = self._filtro
        if filtro == self.FILTRO_TODOS:
            return ""
        if filtro == self.FILTRO_LOJA_SELECIONADA:
            return f"AND {alias_es1}.es1_ativo = 1"
        if filtro == self.FILTRO_PELO_MENOS_UMA:
            return (
                f"AND EXISTS ("
                f"  SELECT 1 FROM es1 _es1_any"
                f"  WHERE _es1_any.es1_cod = {alias_es1}.es1_cod"
                f"  AND _es1_any.es1_ativo = 1"
                f")"
            )
        if filtro == self.FILTRO_TODAS_AS_LOJAS:
            return (
                f"AND NOT EXISTS ("
                f"  SELECT 1 FROM es1 _es1_inativo"
                f"  WHERE _es1_inativo.es1_cod = {alias_es1}.es1_cod"
                f"  AND _es1_inativo.es1_ativo = 0"
                f")"
            )
        self.log.warning(
            "filtro_ativo desconhecido '%s' — usando loja_selecionada", filtro)
        return f"AND {alias_es1}.es1_ativo = 1"

    @staticmethod
    def _is_balanca(row: pd.Series) -> bool:
        """True para produto de balança (pesável/balança/FLV com EAN curto).

        `bool(int(str(v)))` evita que flags TINYINT devolvidas como string
        ("0") sejam avaliadas como True.
        """
        try:
            pesavel = bool(int(str(row.get("es1_pesavel", 0))))
        except (ValueError, TypeError):
            pesavel = False
        try:
            balanca = bool(int(str(row.get("es1_balanca", 0))))
        except (ValueError, TypeError):
            balanca = False
        flv = str(row.get("es1_desc", ""))[:3].upper() == "FLV"
        try:
            ean_len = len(str(int(float(str(row.get("es1_codbarra", "0"))))))
        except (ValueError, TypeError):
            ean_len = 999
        return (pesavel or balanca or flv) and ean_len < 6

    def _verificar_cst_icms(self) -> None:
        """Loga aviso quando há tributação 'Outras' com CST vazio na `icms`.

        No legado o registro era corrigido com UPDATE (cst = '090'); aqui o
        pipeline é somente-leitura e o fallback '90' é aplicado direto no
        CASE de cstIcms da query de fiscais — este método apenas avisa.
        """
        sql = """
            SELECT codigo
            FROM icms
            WHERE (
                UPPER(TRIM(codpdv)) IN ('OU', 'O', 'OUTROS', 'OUTRAS', 'OUT')
                OR UPPER(TRIM(descricao)) LIKE '%OUTR%'
            )
            AND (cst IS NULL OR TRIM(cst) = '')
        """
        try:
            df = self.q(sql)
        except Exception as exc:
            self.log.warning("Verificação de CST 'Outras' falhou: %s", exc)
            return
        if df.empty:
            self.log.info(
                "Tabela icms: nenhuma tributação 'Outras' com CST vazio.")
            return
        self.log.warning(
            "Tabela icms: %d registro(s) 'Outras' com CST vazio — fallback "
            "'90' aplicado na extração. Código(s): %s",
            len(df), df["codigo"].tolist())

    # ------------------------------------------------------------------ #
    # Resolução de codigoProduto
    # ------------------------------------------------------------------ #
    def _extract_todos_codigos(self) -> set[int]:
        """es1_cod de produtos ativos em pelo menos uma loja (sem filtro de
        loja). Inativos em TODAS as lojas não entram — não geram conflito."""
        sql = """
            SELECT DISTINCT es1_cod
            FROM es1
            WHERE es1_ativo = 1
        """
        df = self.q(sql)
        return set(df["es1_cod"].astype(int).tolist())

    def _resolve_codigos(
            self, df: pd.DataFrame,
            todos_codigos_banco: set[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Resolve o codigoProduto de cada linha e separa os renumerados.

        Regras (em ordem):
          1. balança                -> codigoProduto = es1_codbarra (inteiro)
          2. normal sem conflito    -> codigoProduto = es1_cod
          3. normal em conflito com código de balança -> próximo código livre
             acima do MAX (registrado na aba codigosAlterados)
        """
        balanca_set: set[int] = set()
        for _, row in df.iterrows():
            if self._is_balanca(row):
                try:
                    balanca_set.add(int(float(str(row["es1_codbarra"]))))
                except (ValueError, TypeError):
                    pass

        todos_codigos = todos_codigos_banco | balanca_set
        max_cod = max(todos_codigos) if todos_codigos else int(
            df["es1_cod"].max())
        proximo_livre = max_cod

        codigos_alterados = []
        codigos_produto = []

        for _, row in df.iterrows():
            cod = int(row["es1_cod"])

            if self._is_balanca(row):
                try:
                    novo = int(float(str(row["es1_codbarra"])))
                except (ValueError, TypeError):
                    novo = cod
                codigos_produto.append(novo)

            elif cod in balanca_set:
                # Conflito: es1_cod coincide com codbarra de produto de balança
                proximo_livre += 1
                while proximo_livre in todos_codigos:
                    proximo_livre += 1
                todos_codigos.add(proximo_livre)

                codigos_produto.append(proximo_livre)
                codigos_alterados.append({
                    "codigoOriginal": cod,
                    "novoCodigoProduto": proximo_livre,
                    "descricao": str(row.get("es1_desc", "")).strip().upper(),
                })
                self.log.warning(
                    "Conflito de código: produto %s (%s) renumerado para %s",
                    cod, row.get("es1_desc", ""), proximo_livre)

            else:
                codigos_produto.append(cod)

        df = df.copy()
        df["codigoProduto"] = codigos_produto
        df_alterados = pd.DataFrame(
            codigos_alterados,
            columns=["codigoOriginal", "novoCodigoProduto", "descricao"])
        if not df_alterados.empty:
            self.log.info("Códigos alterados por conflito: %d produto(s)",
                          len(df_alterados))
        return df, df_alterados

    # ------------------------------------------------------------------ #
    # Queries de produtos
    # ------------------------------------------------------------------ #
    def _extract_produtos_raw(self) -> pd.DataFrame:
        """Produtos da loja selecionada (aba `dados` + colunas auxiliares
        es1_* usadas na resolução de código, BUG-006 e linha do EAN principal).
        A CTE balanca_codigos é mantida por paridade com o extractor legado."""
        sql = f"""
        {_CTE_BALANCA}
        SELECT
            p.es1_cod                                                                  AS es1_cod,
            p.es1_codbarra                                                             AS es1_codbarra,
            p.es1_desc                                                                 AS es1_desc,
            ps.es1_pesavel                                                             AS es1_pesavel,
            ps.es1_balanca                                                             AS es1_balanca,
            p.es1_codbarra                                                             AS eanTributavel,
            ''                                                                         AS codigoAlternativo,
            TRIM(SUBSTRING(REGEXP_REPLACE(UPPER(p.es1_desc),
                '[^A-Z0-9./()*+_&%$@ -]', ''), 1, 140))                                AS descricao,
            TRIM(SUBSTRING(REGEXP_REPLACE(UPPER(COALESCE(p.es1_compl, '')),
                '[^A-Z0-9./()*+_&%$@ -]', ''), 1, 40))                                 AS descricaoResumida,
            'false'                                                                    AS bloqueadoVenda,
            CASE
                WHEN LENGTH(REGEXP_REPLACE(COALESCE(ps.es1_um, 'UN'), '[^A-Z]', '')) <> 2
                THEN 'UN'
                ELSE UPPER(ps.es1_um)
            END                                                                        AS unidadeVenda,
            ''                                                                         AS marca,
            CASE WHEN ps.es1_balanca  <> 0 THEN 'true' ELSE 'false' END                AS tipoPesoVariavel,
            CASE WHEN ps.es1_pesavel  <> 0 THEN 'true' ELSE 'false' END                AS vendaFracionada,
            CASE WHEN ps.es1_composto      THEN 'true' ELSE 'false' END                AS composto,
            9999                                                                       AS quantidadeMaxima,
            1                                                                          AS quantidadeMinima,
            'true'                                                                     AS etiquetaGondola,
            'false'                                                                    AS etiquetaSeguranca,
            CASE
                WHEN COALESCE(a.es1_qtvenda, 1) > 9999 THEN 1
                ELSE COALESCE(a.es1_qtvenda, 1)
            END                                                                        AS fatorConversao,
            COALESCE(FLOOR(ps.es1_qembc), 1)                                           AS fatorConversaoEntrada,
            'true'                                                                     AS consultaRapida,
            CASE
                WHEN LENGTH(REGEXP_REPLACE(COALESCE(ps.es1_um, 'UN'), '[^A-Z]', '')) <> 2
                THEN 'UN'
                ELSE UPPER(ps.es1_um)
            END                                                                        AS unidadeMedidaTributavel,
            p.cod_anp                                                                  AS codigoAnp,
            0                                                                          AS pesoKg,
            0                                                                          AS origemNacionalidade,
            REGEXP_REPLACE(UPPER(COALESCE(ps.es1_cest, '')), '[^0-9]', '')             AS cest,
            COALESCE(ps.es1_ncm, '00000000')                                           AS ncm,
            ''                                                                         AS incidePisCofins,
            CAST(COALESCE(pc.tab_cstpis, '001')    AS UNSIGNED)                        AS pisCstSaida,
            CASE
                WHEN CAST(COALESCE(pc.tab_cstpis, '001') AS UNSIGNED) = 1
                THEN REPLACE(FORMAT(CAST(COALESCE(pc.tab_valor, 1.65) AS DECIMAL(10,2)), 2), '.', ',')
                ELSE ''
            END                                                                        AS pisAliquota,
            CAST(COALESCE(pc.tab_cstcofins, '001') AS UNSIGNED)                        AS cofinsCstSaida,
            CASE
                WHEN CAST(COALESCE(pc.tab_cstcofins, '001') AS UNSIGNED) = 1
                THEN REPLACE(FORMAT(CAST(COALESCE(pc.tab_cofins, 7.60) AS DECIMAL(10,2)), 2), '.', ',')
                ELSE ''
            END                                                                        AS cofinsAliquota,
            0                                                                          AS cofinsAliquotaReais,
            ps.es1_ativo                                                               AS _ativo,
            ps.es1_prvarejo                                                            AS es1_prvarejo,
            ps.es1_qembv                                                               AS es1_qembv
        FROM es1p p
        INNER JOIN es1 ps ON p.es1_cod = ps.es1_cod
        LEFT  JOIN es1a a  ON p.es1_cod = a.es1_cod
                          AND p.es1_codbarra = a.es1_codbarra
        LEFT  JOIN st_piscofins pc ON pc.tab_cod = ps.es1_pisconfins
        WHERE ps.es1_empresa = :numero_loja
          {self._where_ativo("ps")}
          AND p.es1_cod NOT IN ({_EXCLUIDOS})
        ORDER BY TRIM(p.es1_desc)
        """
        df = self.q(sql, self._params)
        self.log.info("Produtos: %d retornado(s) [filtro: %s]",
                      len(df), self._filtro)
        return df

    def _extract_eans(self, df_produtos: pd.DataFrame) -> pd.DataFrame:
        """EANs (aba `agrupamentoEan`) a partir dos produtos já resolvidos.

        - Balança: usa o codigoProduto como único EAN principal (ignora es1a).
        - Normal com EAN válido na es1a: EANs da es1a + codigoProduto principal.
        - Normal sem EAN válido: só codigoProduto como EAN principal
          (com fallback do eanTributavel da es1p — BUG-006).
        """
        cod_map = dict(zip(df_produtos["es1_cod"].astype(int),
                           df_produtos["codigoProduto"].astype(int)))

        # BUG-005: codigoProduto != es1_cod em DOIS casos distintos:
        #   1. balança    -> codigoProduto == es1_codbarra (código curto)
        #   2. renumerado -> codigoProduto == MAX+N (conflito de código)
        # Só o caso 1 sai dos EANs da es1a; renumerados mantêm seus EANs.
        def _codbarra_int(v):
            try:
                return int(str(v).strip() or 0)
            except (ValueError, TypeError):
                return 0

        balanca_cods = set(
            int(row["es1_cod"]) for _, row in df_produtos.iterrows()
            if int(row["codigoProduto"]) != int(row["es1_cod"])
            and int(row["codigoProduto"]) == _codbarra_int(
                row.get("es1_codbarra"))
        )

        sql_eans = f"""
            SELECT DISTINCT p.es1_cod, a.es1_codbarra AS ean,
                CASE WHEN ps.es1_qembv > 9999 THEN 1
                     ELSE COALESCE(ps.es1_qembv, 1) END AS fator,
                ps.es1_prvarejo AS precoVenda
            FROM es1a a
            INNER JOIN es1p p ON a.es1_cod = p.es1_cod
            INNER JOIN es1 ps ON ps.es1_cod = p.es1_cod
            WHERE ps.es1_empresa = :numero_loja
              {self._where_ativo("ps")}
              AND LENGTH(CAST(a.es1_codbarra AS UNSIGNED)) > 6
              AND p.es1_cod NOT IN ({_EXCLUIDOS})
            ORDER BY p.es1_cod
        """
        df_eans_raw = self.q(sql_eans, self._params)

        rows = []
        es1_cods_com_linha_es1a = set()

        # EANs da es1a apenas para produtos não-balança
        for _, r in df_eans_raw.iterrows():
            es1_cod = int(r["es1_cod"])
            if es1_cod in balanca_cods:
                continue  # balança nunca usa EAN da es1a
            es1_cods_com_linha_es1a.add(es1_cod)
            cod = cod_map.get(es1_cod, es1_cod)
            rows.append({
                "codigoProduto": cod,
                "ean": str(r["ean"]),
                "principal": "false",
                "fator": int(r["fator"]) if r["fator"] else 1,
                "precoVenda": r["precoVenda"],
            })

        # BUG-006: produto não-balança com eanTributavel válido na es1p mas
        # sem nenhuma linha aproveitável na es1a (EAN ausente ou preenchido
        # com o código interno zero-padded, descartado pelo LENGTH > 6).
        fallback_count = 0
        for _, row in df_produtos.iterrows():
            es1_cod = int(row["es1_cod"])
            if es1_cod in balanca_cods or es1_cod in es1_cods_com_linha_es1a:
                continue
            ean = str(row.get("eanTributavel") or "").strip()
            if not ean.isdigit() or len(str(int(ean))) <= 6:
                continue  # sem EAN real (vazio, curto ou zero-padded)
            fator = row.get("es1_qembv", 1)
            try:
                fator = 1 if (pd.isna(fator) or int(fator) > 9999) else int(fator)
            except (ValueError, TypeError):
                fator = 1
            rows.append({
                "codigoProduto": int(row["codigoProduto"]),
                "ean": ean,
                "principal": "false",
                "fator": fator,
                "precoVenda": row.get("es1_prvarejo", ""),
            })
            fallback_count += 1
        if fallback_count:
            self.log.info("EANs: %d recuperado(s) da es1p (fallback es1a — "
                          "BUG-006)", fallback_count)

        # Linha do código interno como EAN principal para TODOS os produtos
        for _, row in df_produtos.iterrows():
            fator = row.get("es1_qembv", 1)
            try:
                fator = 1 if (pd.isna(fator) or int(fator) > 9999) else int(fator)
            except (ValueError, TypeError):
                fator = 1
            rows.append({
                "codigoProduto": int(row["codigoProduto"]),
                "ean": str(int(row["codigoProduto"])),
                "principal": "true",
                "fator": fator,
                "precoVenda": row.get("es1_prvarejo", ""),
            })

        df_final = pd.DataFrame(rows, columns=_COLS_EANS)
        self.log.info("EANs: %d linha(s) retornada(s)", len(df_final))
        return df_final

    def _extract_precos(self) -> pd.DataFrame:
        """Preços por produto para TODAS as lojas (aba `precos`).

        Retorna es1_cod original; o codigoProduto definitivo é aplicado pelo
        cod_map em `extract_produtos` (resolução centralizada em Python).
        """
        sql = f"""
        SELECT
            ps.es1_empresa                                              AS numeroDaLoja,
            p.es1_cod                                                   AS es1_cod,
            CASE
                WHEN (ps.es1_pesavel = 1 OR ps.es1_balanca = 1 OR LEFT(p.es1_desc, 3) = 'FLV')
                     AND LENGTH(CAST(p.es1_codbarra AS UNSIGNED)) < 6
                THEN CAST(p.es1_codbarra AS UNSIGNED)
                ELSE p.es1_cod
            END                                                         AS codigoProduto,
            ps.es1_prvarejo                                             AS valorVendaVarejo,
            ROUND(CAST(ps.es1_prcusto AS DECIMAL(10,2)), 2)             AS valorCusto,
            ps.es1_pmz                                                  AS valorPmz,
            ps.es2_qatu                                                 AS estoque
        FROM es1p p
        INNER JOIN es1 ps ON p.es1_cod = ps.es1_cod
        WHERE p.es1_cod NOT IN ({_EXCLUIDOS})
        ORDER BY ps.es1_empresa, TRIM(p.es1_desc)
        """
        df = self.q(sql)
        self.log.info(
            "Preços: %d linha(s) retornada(s) (%d loja(s))", len(df),
            df["numeroDaLoja"].nunique() if not df.empty else 0)
        return df

    def _extract_classificacao(self) -> pd.DataFrame:
        """Classificação mercadológica (aba `classificacaoMercadologica`).

        Hierarquia Linear: st_familia -> departamento,
        st_departamento -> categoria, st_secao -> subcategoria.
        """
        sql = f"""
        SELECT
            p.es1_cod                                                                    AS es1_cod,
            CASE
                WHEN (ps.es1_pesavel = 1 OR ps.es1_balanca = 1 OR LEFT(p.es1_desc, 3) = 'FLV')
                     AND LENGTH(CAST(p.es1_codbarra AS UNSIGNED)) < 6
                THEN CAST(p.es1_codbarra AS UNSIGNED)
                ELSE p.es1_cod
            END                                                                          AS codigoProduto,
            TRIM(SUBSTRING(REGEXP_REPLACE(REGEXP_REPLACE(
                UPPER(COALESCE(sf.tab_desc, 'GERAL')),
                '[^A-Z0-9()*+_&%$@ -]', ' '), ' +', ' '), 1, 140))                       AS departamento,
            TRIM(SUBSTRING(REGEXP_REPLACE(REGEXP_REPLACE(
                UPPER(COALESCE(sd.tab_desc, 'GERAL')),
                '[^A-Z0-9()*+_&%$@ -]', ' '), ' +', ' '), 1, 140))                       AS categoria,
            TRIM(SUBSTRING(REGEXP_REPLACE(REGEXP_REPLACE(
                UPPER(COALESCE(ss.tab_desc, 'GERAL')),
                '[^A-Z0-9()*+_&%$@ -]', ' '), ' +', ' '), 1, 140))                       AS subcategoria,
            'GERAL'                                                                      AS segmento,
            'GERAL'                                                                      AS subsegmento
        FROM es1p p
        INNER JOIN es1 ps              ON p.es1_cod  = ps.es1_cod
        LEFT  JOIN st_familia sf       ON sf.tab_cod = p.es1_familia
        LEFT  JOIN st_departamento sd  ON sd.tab_cod = p.es1_departamento
        LEFT  JOIN st_secao ss         ON ss.tab_cod = p.es1_secao
        WHERE ps.es1_empresa = :numero_loja
          {self._where_ativo("ps")}
          AND p.es1_cod NOT IN ({_EXCLUIDOS})
        """
        df = self.q(sql, self._params)
        self.log.info("Classificação: %d linha(s) retornada(s)", len(df))
        return df

    def _extract_fiscais(self) -> pd.DataFrame:
        """Tributação estadual para TODAS as lojas (aba `dadosFiscaisEstaduais`).

        Mantém colunas extras do legado (pisAliquota/cstPis/cofinsAliquota/
        cstCofins/empRegime) para regras por regime tributário. O CASE de
        cstIcms aplica o fallback '90' para tributação 'Outras' com CST vazio
        (adaptação read-only do UPDATE do legado).
        """
        sql = f"""
        SELECT
            ps.es1_empresa                                                               AS loja,
            p.es1_cod                                                                    AS es1_cod,
            CASE
                WHEN (ps.es1_pesavel = 1 OR ps.es1_balanca = 1 OR LEFT(p.es1_desc, 3) = 'FLV')
                     AND LENGTH(CAST(p.es1_codbarra AS UNSIGNED)) < 6
                THEN CAST(p.es1_codbarra AS UNSIGNED)
                ELSE p.es1_cod
            END                                                                          AS codigoProduto,
            CASE icms.codpdv
                WHEN 'T01' THEN 'E'  WHEN 'T02' THEN 'A'  WHEN 'T03' THEN 'B'
                WHEN 'T04' THEN 'C'  WHEN 'T12' THEN 'A'  WHEN 'T18' THEN 'B'
                WHEN 'T25' THEN 'C'  WHEN 'T07' THEN 'E'  WHEN 'T84' THEN 'G'
                WHEN 'OU'  THEN 'O'
                WHEN 'F'   THEN 'F'  WHEN 'I'   THEN 'I'  WHEN 'N'   THEN 'N'
                ELSE ''
            END                                                                          AS tributacao,
            CASE
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 1 THEN 7
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 2 THEN 12
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 3 THEN 18
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 4 THEN 25
                WHEN icms.codpdv IN ('F','N','I')              THEN 0
                ELSE icms.valor
            END                                                                          AS aliquotaOriginal,
            CASE
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 1 THEN 7
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 2 THEN 12
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 3 THEN 18
                WHEN icms.codpdv = 'F' AND ps.es1_icmsent = 4 THEN 25
                WHEN icms.codpdv IN ('F','N','I')              THEN 0
                ELSE icms.valor
            END                                                                          AS aliquotaEfetiva,
            0                                                                            AS reducao,
            ''                                                                           AS aliquotaIBPTFederal,
            ''                                                                           AS aliquotaIBPTEstadual,
            CASE
                WHEN (icms.cst IS NULL OR TRIM(icms.cst) = '')
                     AND (UPPER(TRIM(icms.codpdv)) IN ('OU','O','OUTROS','OUTRAS','OUT')
                          OR UPPER(TRIM(icms.descricao)) LIKE '%OUTR%')
                THEN '90'
                ELSE RIGHT(icms.cst, 2)
            END                                                                          AS cstIcms,
            ''                                                                           AS codigoBeneficioFiscal,
            0                                                                            AS aliquotaFCPICMS,
            ''                                                                           AS aliquotaADRem,
            p.cod_anp                                                                    AS codigoAnp,
            ps.es1_pesob                                                                 AS pesoKg,
            ''                                                                           AS codigoMotivoDesoneracao,
            CASE WHEN ps.es1_cstpis = '001' THEN pc.tab_valor    ELSE 0 END              AS pisAliquota,
            ps.es1_cstpis                                                                AS cstPis,
            CASE WHEN ps.es1_cstcofins = '001' THEN pc.tab_cofins ELSE 0 END             AS cofinsAliquota,
            ps.es1_cstcofins                                                             AS cstCofins,
            emp.emp_regime                                                               AS empRegime
        FROM es1p p
        INNER JOIN es1    ps   ON p.es1_cod        = ps.es1_cod
        LEFT  JOIN empresa emp ON emp.emp_codigo    = ps.es1_empresa
        LEFT  JOIN icms        ON ps.es1_tributacao = icms.codigo
        LEFT  JOIN st_piscofins pc ON ps.es1_pisconfins = pc.tab_cod
        WHERE p.es1_cod NOT IN ({_EXCLUIDOS})
        ORDER BY ps.es1_empresa, p.es1_cod
        """
        df = self.q(sql)
        self.log.info(
            "Fiscais: %d linha(s) retornada(s) (%d loja(s))", len(df),
            df["loja"].nunique() if not df.empty else 0)
        return df

    # ------------------------------------------------------------------ #
    # Contrato: produtos
    # ------------------------------------------------------------------ #
    def extract_produtos(self) -> RawData:
        """Extrai as 5 abas de produtos com codigoProduto resolvido."""
        self.log.info("Linear: iniciando extração de produtos...")

        self._verificar_cst_icms()
        todos_codigos_banco = self._extract_todos_codigos()
        df_produtos_raw = self._extract_produtos_raw()
        df_produtos, df_alterados = self._resolve_codigos(
            df_produtos_raw, todos_codigos_banco)

        cod_map = dict(zip(df_produtos["es1_cod"].astype(int),
                           df_produtos["codigoProduto"].astype(int)))

        df_eans = self._extract_eans(df_produtos)
        df_precos = self._extract_precos()
        df_classificacao = self._extract_classificacao()
        df_fiscais = self._extract_fiscais()

        # Propagar o cod_map (balança + conflitos) para as demais abas usando
        # es1_cod como chave — resolução única, nunca duplicada no SQL.
        if cod_map:
            self.log.info(
                "Propagando codigoProduto resolvido para as demais abas...")
            for df in (df_precos, df_classificacao, df_fiscais):
                if "es1_cod" in df.columns and "codigoProduto" in df.columns:
                    df["codigoProduto"] = df["es1_cod"].astype(int).map(
                        lambda c: cod_map.get(c, c))
                    df.drop(columns=["es1_cod"], inplace=True)

        self.log.info(
            "Linear: extração concluída — %d produto(s), %d código(s) "
            "alterado(s).", len(df_produtos), len(df_alterados))

        return RawData(
            produtos=df_produtos,
            eans=df_eans,
            precos=df_precos,
            classificacao=df_classificacao,
            fiscais=df_fiscais,
            codigos_alterados=df_alterados,
        )

    # ------------------------------------------------------------------ #
    # Contrato: clientes
    # ------------------------------------------------------------------ #
    def _extract_clientes_raw(self) -> pd.DataFrame:
        """Cadastro cg1 + cidade/IBGE da empresa (fallback de endereço)."""
        sql = """
        SELECT
            c.cg1_cod,
            c.cg1_dtcad,
            c.cg1_nome,
            c.cg1_fantasia,
            c.cg1_tipopessoa,
            c.cg1_ativo,
            c.cg1_cgc,
            c.cg1_cpf,
            c.cg1_inscestadual,
            c.cg1_inscmunicipal,
            c.cg1_email,
            c.cg1_celular,
            c.cg1_fone,
            c.cg1_fax,
            c.cg1_limite,
            c.cg1_data,
            c.cg1_ultcompra,
            c.cg1_observacao,
            c.cg1_sexo,
            c.cg1_atividade,
            c.cg1_cep,
            c.cg1_end,
            c.cg1_numero,
            c.cg1_compl,
            c.cg1_bairro,
            c.cg1_cidade,
            c.cg1_uf,
            c.cg1_ibge,
            c.cg1_pais,
            e.emp_cidade      AS emp_cidade,
            e.emp_cidadeibge  AS emp_cidadeibge
        FROM cg1 c
        LEFT JOIN empresa e ON e.emp_codigo = :numero_loja
        WHERE c.cg1_ativo IN (0, 1)
        ORDER BY c.cg1_cod
        """
        df = self.q(sql, self._params)
        self.log.info("Clientes: %d registro(s) retornado(s)", len(df))
        return df

    def _extract_autorizados_raw(self) -> pd.DataFrame:
        """Autorizados (cg1_tel), excluindo o auto-cadastro do cliente:
        CPF do autorizado == CPF do cliente (PF) ou nome do contato ==
        nome do cliente (PJ)."""
        sql = """
        SELECT
            t.cg1_cod,
            t.cg1_contato,
            t.cg1_cpf,
            t.cg1_senha
        FROM cg1_tel t
        INNER JOIN cg1 c ON c.cg1_cod = t.cg1_cod
        WHERE t.cg1_contato IS NOT NULL
          AND TRIM(t.cg1_contato) <> ''
          AND NOT (
              (t.cg1_cpf IS NOT NULL AND TRIM(t.cg1_cpf) <> ''
               AND TRIM(t.cg1_cpf) = TRIM(c.cg1_cpf))
              OR
              (TRIM(t.cg1_contato) = TRIM(c.cg1_nome))
          )
        ORDER BY t.cg1_cod
        """
        df = self.q(sql)
        self.log.info("Autorizados: %d registro(s) retornado(s)", len(df))
        return df

    def extract_clientes(self) -> ClientesData:
        """Extrai clientes/autorizados já com colunas no nome de destino.

        Regras específicas do Linear aplicadas aqui (o transform genérico
        cuida de normalização e validação de CPF/CNPJ):
          - documento: cg1_cpf para PF, cg1_cgc para PJ;
          - convenção de cg1_ativo detectada pela maioria dos registros
            (alguns bancos Linear usam 0=ativo) -> situacao '1'/'0' e
            bloqueado 'N'/'S';
          - cidade/cidadeIbge com fallback emp_cidade/emp_cidadeibge.
        """
        df = self._extract_clientes_raw()

        # Convenção de cg1_ativo: se a maioria tem 0, então 0=ativo.
        valores_ativo = df["cg1_ativo"].apply(lambda x: str(x).strip())
        invertida = (valores_ativo == "0").sum() > (valores_ativo == "1").sum()
        if invertida:
            self.log.info(
                "Convenção de cg1_ativo detectada: invertida (0 = ativo).")

        def _ativo(val) -> bool:
            v = str(val).strip()
            return (v == "0") if invertida else (v == "1")

        out = pd.DataFrame(index=df.index)
        out["codigoCliente"] = df["cg1_cod"]
        out["tipoPessoa"] = df["cg1_tipopessoa"]
        out["cpfCnpj"] = df.apply(
            lambda r: r["cg1_cpf"] if _tipo_pf(r["cg1_tipopessoa"])
            else r["cg1_cgc"], axis=1)
        out["regime"] = "1"
        out["im"] = df["cg1_inscmunicipal"]
        out["ie"] = df["cg1_inscestadual"]
        out["nomeRazaoSocial"] = df["cg1_nome"]
        out["nome"] = df["cg1_fantasia"]
        out["bloqueado"] = df["cg1_ativo"].apply(
            lambda v: "N" if _ativo(v) else "S")
        out["situacao"] = df["cg1_ativo"].apply(
            lambda v: "1" if _ativo(v) else "0")
        out["limiteCompra"] = df["cg1_limite"]
        out["email"] = df["cg1_email"]
        out["telefoneCelular"] = df["cg1_celular"]
        out["telefoneComercial"] = df["cg1_fone"]
        out["telefoneFixo"] = df["cg1_fax"]
        out["identificadorSexo"] = df["cg1_sexo"]
        out["ramoAtividade"] = df["cg1_atividade"]
        out["dataNascimento"] = df["cg1_data"]
        out["dataInclusao"] = df["cg1_dtcad"]
        out["dataUltimaCompra"] = df["cg1_ultcompra"]
        out["observacao"] = df["cg1_observacao"]
        out["cep"] = df["cg1_cep"]
        out["logradouro"] = df["cg1_end"]
        out["numero"] = df["cg1_numero"]
        out["complemento"] = df["cg1_compl"]
        out["bairro"] = df["cg1_bairro"]
        out["cidade"] = df.apply(
            lambda r: _safe(r["cg1_cidade"]) or _safe(r["emp_cidade"]), axis=1)
        out["cidadeIbge"] = df.apply(
            lambda r: _ibge_com_fallback(r["cg1_ibge"], r["emp_cidadeibge"]),
            axis=1)
        out["estado"] = df["cg1_uf"]
        out["pais"] = df["cg1_pais"]

        df_aut = self._extract_autorizados_raw()
        autorizados = pd.DataFrame(index=df_aut.index)
        autorizados["codigoCliente"] = df_aut["cg1_cod"]
        autorizados["nome"] = df_aut["cg1_contato"]
        autorizados["cpfCnpj"] = df_aut["cg1_cpf"]
        autorizados["senha"] = df_aut["cg1_senha"]

        return ClientesData(clientes=out[_COLS_CLIENTES],
                            autorizados=autorizados[_COLS_AUTORIZADOS])
