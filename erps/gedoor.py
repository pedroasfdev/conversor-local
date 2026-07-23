# -*- coding: utf-8 -*-
"""
Extractor dedicado do ERP GEDOOR (Gdoor — Firebird 2.5, arquivos .FDB).

Portado do projeto original (extractors/gedoor_extractor.py v2) para o
contrato formal Extractor/RawData. ARQUITETURA DE DUAS BASES (SKILL_GEDOOR.md):

- GERENCIAL (engine principal): cadastro, EANs, preços, estoque, classificação.
- FISCAL (`connection["database_fiscal"]`): tributação real de venda — CST e
  origem ICMS, alíquotas via ELO→TRIICMS, PIS/COFINS com alíquotas, NCM/CEST.

GEDOOR-PROB-006 (crítico): as numerações de produto são INDEPENDENTES entre
as bases (mesmo CODIGO = produtos diferentes). O vínculo gerencial↔fiscal é
por EAN (BARRAS), na forma canônica GTIN-14 (`_gtin_canon`, zfill 14) para
casar formatos UPC-12/EAN-13/14. O merge é feito em pandas — Firebird NÃO
suporta JOIN entre bancos. `codigoProduto` é sempre o da base GERENCIAL.

Convenções Firebird preservadas: `SELECT FIRST n` (não LIMIT), TRIM() em toda
coluna CHAR, aliases SEMPRE aspados ("codigoProduto") porque identificadores
não-aspados voltam em MAIÚSCULA (GEDOOR-PROB-009).
"""
import itertools
import re
import unicodedata

import pandas as pd

from core import db
from erps.base import Extractor, RawData
from erps.registry import register

# CSTs ICMS que exigem alíquota preenchida; os demais saem vazios
_CST_COM_ALIQUOTA = {"00", "10", "20", "70"}

UNIDADES_KG = ("KG",)

_MAPA_UNIDADES = {
    "UN": "UN", "UND": "UN", "UNI": "UN", "UN1": "UN", "UNID": "UN",
    "PC": "PC", "PCT": "PC", "PEC": "PC", "PÇ": "PC", "PEÇ": "PC",
    "CX": "CX", "CXA": "CX",
    "KG": "KG", "GR": "GR", "G": "GR",
    "LT": "LT", "L": "LT", "ML": "ML",
    "FD": "FD", "PT": "PT", "SC": "SC", "SAC": "SC",
    "DZ": "DZ", "DY": "DZ",
    "PAR": "PAR", "PR": "PAR",
    "CJ": "CJ", "KT": "KT", "GL": "GL", "FR": "FR",
    "BD": "BD", "RL": "RL", "VD": "VD", "GF": "GF",
}


def _normalizar_unidade(und):
    """'cx012' -> CX; 'UN1' -> UN; vazio -> UN (fallback obrigatório)."""
    if not und:
        return "UN"
    u = str(und).strip().upper()
    if not u:
        return "UN"
    base = re.sub(r"[/\.\-_]?\d+$", "", u).strip("/.-_ ")
    return _MAPA_UNIDADES.get(base, _MAPA_UNIDADES.get(u, "UN"))


def _fix_mojibake(texto):
    """GEDOOR-PROB-001: descrições gravadas em UTF-8 num banco charset NONE
    lido como WIN1252 ('MAÇO' vira mojibake). Tenta re-decodificar; mantém o
    original se não reduzir os artefatos. GEDOOR-PROB-014: qualquer leitura
    das bases GEDOOR deve passar por aqui (fonte única)."""
    if not isinstance(texto, str) or ("Ã" not in texto and "Â" not in texto):
        return texto
    try:
        corrigido = texto.encode("cp1252").decode("utf-8")
        if corrigido.count("Ã") + corrigido.count("Â") < texto.count("Ã") + texto.count("Â"):
            return corrigido
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return texto


def _ean_valido(barras):
    """EAN válido no projeto: 8, 12, 13 ou 14 dígitos numéricos
    (UPC-12/EAN-8/EAN-13/GTIN-14)."""
    b = (barras or "").strip()
    return b.isdigit() and len(b) in (8, 12, 13, 14)


def _gtin_canon(barras):
    """GEDOOR-PROB-006: forma canônica GTIN-14 (zfill 14) do código de barras,
    usada como CHAVE do merge gerencial×fiscal — casa UPC-12/EAN-13/GTIN-14
    gravados com/sem zeros à esquerda. '' quando não é EAN válido."""
    b = (barras or "").strip()
    return b.zfill(14) if _ean_valido(b) else ""


# GEDOOR-PROB-015: a base GERENCIAL grava caracteres acentuados truncados
# (byte perdido) — 'CACHAÇA' vira 'CACHAÃA' (U+00C3 órfão). Corrupção na
# origem, irrecuperável por decode. A base FISCAL é limpa, então usamos as
# descrições fiscais como LÉXICO validado para reparar por palavra. Só o
# reparo confirmado pelo léxico (dado real) é aplicado na saída; o que o
# léxico não resolve fica no estado original (relatorio_reparo_descricao()).
_ORFAO = "Ã"  # Ã órfão
_CAND_ACENTO = ["Ç", "Ã", "Á", "À", "Â", "É", "Ê", "Í", "Ó", "Ô", "Õ", "Ú"]
_MAX_ORFAOS = 3    # acima disso não tenta (evita explosão combinatória)


def _norm_lex(palavra):
    """Forma comparável: sem acento/diacrítico, MAIÚSCULA."""
    s = unicodedata.normalize("NFKD", palavra)
    return "".join(c for c in s if not unicodedata.combining(c)).upper()


def _reparar_palavra(w, lex):
    """Repara UMA palavra com Ã órfão usando o léxico fiscal {norm: correta}.
    Retorna (palavra, origem) — origem em {'ok','fiscal','ambiguo','sem_lexico'}.
    NÃO aplica heurística: se o léxico não resolve, devolve a palavra original."""
    pos = [i for i, ch in enumerate(w) if ch == _ORFAO]
    if not pos:
        return w, "ok"
    if len(pos) > _MAX_ORFAOS:
        return w, "sem_lexico"
    achados = set()
    for combo in itertools.product(_CAND_ACENTO, repeat=len(pos)):
        chars = list(w)
        for i, c in zip(pos, combo):
            chars[i] = c
        key = _norm_lex("".join(chars))
        if key in lex:
            achados.add(lex[key])
    if len(achados) == 1:
        return next(iter(achados)), "fiscal"
    if len(achados) > 1:
        return w, "ambiguo"     # léxico ambíguo -> não arrisca, mantém original
    return w, "sem_lexico"


def _txt(v):
    """Coage valor a texto seguro. Após merge LEFT, colunas sem par ficam NaN
    (float) — 'NaN or ""' devolve NaN e quebra o .strip(). Aqui NaN/None -> ''."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return str(v).strip()


def _num(v):
    """Número utilizável (não None/NaN/0) ou None."""
    if v is None or pd.isna(v):
        return None
    return float(v) if float(v) != 0 else None


@register
class GedoorExtractor(Extractor):
    """Extractor GEDOOR — duas bases Firebird, loja única, Lucro Real."""

    name = "gedoor"
    label = "GEDOOR (Firebird 2.5)"
    dbtypes = ("firebird",)
    capabilities = frozenset({"produtos"})

    _FILTRO_ATIVO = "COALESCE(p.SITUACAO, 'Ativo') <> 'Inativo'"

    def __init__(self, engine, config, logger=None):
        super().__init__(engine, config, logger)
        self._base_cache = None   # cadastro gerencial (usado por 3 abas)
        self._fisc_cache = None   # cache do _fiscal_por_ean (usado por 2 abas)
        self._lex_cache = None    # cache do léxico fiscal (GEDOOR-PROB-015)
        self._desc_pendentes = []  # descrições não reparadas pelo léxico

        database_fiscal = (self.config.connection or {}).get("database_fiscal")
        if database_fiscal:
            self._engine_fiscal = db.make_engine(
                {**self.config.connection, "database": database_fiscal})
        else:
            self._engine_fiscal = None
            self.log.warning(
                "[GEDOOR] Base fiscal não configurada (database_fiscal) — "
                "campos fiscais sairão vazios. Configure para dados de "
                "Lucro Real.")

    # ------------------------------------------------------------------ util
    def _q(self, sql, engine=None):
        """self.q + saneamento GEDOOR: nomes de coluna TRIMados e
        _fix_mojibake em toda coluna de texto (GEDOOR-PROB-001/014)."""
        df = self.q(sql, engine=engine)
        df.columns = [str(c).strip() for c in df.columns]
        for col in df.columns:
            if df[col].dtype == object:
                df[col] = df[col].map(
                    lambda v: _fix_mojibake(v).strip() if isinstance(v, str)
                    else v)
        return df

    @property
    def _uf(self):
        """UF de 2 letras vinda do RunConfig (sanitizada — vai em f-string
        de nome de coluna da TRIICMS)."""
        uf = re.sub(r"[^A-Z]", "", str(self.config.estado_id).upper())[:2]
        return uf or "MG"

    def _base_gerencial(self):
        """Cadastro base do gerencial com o EAN de vínculo entre as bases
        (GEDOOR-PROB-006). Cacheado — consumido por produtos, eans e fiscais;
        devolve cópia para nenhuma aba poluir a outra."""
        if self._base_cache is None:
            sql = f"""
                SELECT
                    CAST(p.CODIGO AS INTEGER)         AS "codigoProduto",
                    TRIM(COALESCE(p.BARRAS, ''))      AS "ean_bruto",
                    p.DESCRICAO                       AS "descricao",
                    TRIM(COALESCE(p.UND, ''))         AS "unidade_bruta",
                    COALESCE(p.FAT_CONV, 1)           AS "fatorConversao",
                    COALESCE(p.QTD_SALDO, 0)          AS "saldo",
                    COALESCE(p.ID_GRUPO, 0)           AS "id_grupo"
                FROM ESTOQUE p
                WHERE {self._FILTRO_ATIVO}
                ORDER BY 1
            """
            df = self._q(sql)
            df["ean_valido"] = df["ean_bruto"].map(_ean_valido)
            df["ean_canon"] = df["ean_bruto"].map(_gtin_canon)
            # fallback obrigatório: EAN inválido/vazio -> codigoProduto
            df["eanTributavel"] = df.apply(
                lambda r: int(r["ean_bruto"]) if r["ean_valido"]
                else int(r["codigoProduto"]),
                axis=1,
            )
            self._base_cache = df
        return self._base_cache.copy()

    def _fiscal_por_ean(self):
        """Base FISCAL deduplicada por EAN canônico (GEDOOR-PROB-006).
        Cacheada — consumida por DUAS abas: `dados` (federal: NCM/CEST/origem/
        PIS/COFINS) e `dadosFiscaisEstaduais` (ICMS). Sem base fiscal, devolve
        DataFrame vazio com as colunas esperadas (comportamento degradado)."""
        if self._fisc_cache is not None:
            return self._fisc_cache
        cols = ["ean_canon", "cstIcms", "origem", "ncm", "cest", "cstPis",
                "cstCofins", "aliquotaPis", "aliquotaCofins", "elo"]
        if self._engine_fiscal is None:
            self._fisc_cache = pd.DataFrame(columns=cols)
            return self._fisc_cache
        fisc = self._q(
            """
            SELECT
                TRIM(COALESCE(p.BARRAS, ''))        AS "ean",
                TRIM(COALESCE(p.ST, ''))            AS "cstIcms",
                COALESCE(p.OST, '0')                AS "origem",
                TRIM(COALESCE(p.COD_NCM, ''))       AS "ncm",
                COALESCE(p.COD_CEST, 0)             AS "cest",
                TRIM(COALESCE(p.PIS_CODIGO, ''))    AS "cstPis",
                TRIM(COALESCE(p.COFINS_CODIGO, '')) AS "cstCofins",
                COALESCE(p.PIS_ALIQ_NOR, 0)         AS "aliquotaPis",
                COALESCE(p.COFINS_ALIQ_NOR, 0)      AS "aliquotaCofins",
                TRIM(COALESCE(p.ELO, ''))           AS "elo"
            FROM ESTOQUE p
            WHERE COALESCE(p.SITUACAO, 'Ativo') <> 'Inativo'
            """,
            engine=self._engine_fiscal,
        )
        fisc["ean_canon"] = fisc["ean"].map(_gtin_canon)
        fisc = fisc[fisc["ean_canon"] != ""]
        fisc = fisc.drop_duplicates(subset=["ean_canon"], keep="first")
        self._fisc_cache = fisc[cols]
        return self._fisc_cache

    # -------------------------------------------------- reparo de descrição
    def _lexico_fiscal(self):
        """GEDOOR-PROB-015: léxico {forma_normalizada -> palavra_correta}
        montado das descrições da base FISCAL (limpa). Cacheado. Sem base
        fiscal, dict vazio (nenhum reparo por dado real será possível)."""
        if self._lex_cache is not None:
            return self._lex_cache
        lex = {}
        if self._engine_fiscal is not None:
            desc_fisc = self._q(
                "SELECT TRIM(COALESCE(p.DESCRICAO,'')) AS \"d\" FROM ESTOQUE p "
                "WHERE COALESCE(p.SITUACAO,'Ativo') <> 'Inativo'",
                engine=self._engine_fiscal,
            )
            for d in desc_fisc["d"]:
                for w in re.split(r"\s+", str(d)):
                    w = w.strip()
                    if (len(w) >= 2 and any(ch.isalpha() for ch in w)
                            and _ORFAO not in w):
                        lex.setdefault(_norm_lex(w), w)  # 1ª ocorrência
        self._lex_cache = lex
        return lex

    def _reparar_descricao(self, desc):
        """Repara a descrição gerencial palavra a palavra usando o léxico
        fiscal. Aplica SÓ o reparo confirmado (dado real); o que o léxico não
        resolve fica no estado original e vai para self._desc_pendentes."""
        if _ORFAO not in str(desc):
            return desc
        lex = self._lexico_fiscal()
        partes = re.split(r"(\s+)", str(desc))
        nova, houve_pendente = [], False
        for w in partes:
            if _ORFAO not in w:
                nova.append(w)
                continue
            rep, origem = _reparar_palavra(w, lex)
            nova.append(rep)
            if origem in ("ambiguo", "sem_lexico"):
                houve_pendente = True
        reparada = "".join(nova)
        if houve_pendente or _ORFAO in reparada:
            self._desc_pendentes.append({"original": desc, "parcial": reparada})
        return reparada

    def relatorio_reparo_descricao(self):
        """DataFrame com as descrições que o léxico fiscal NÃO reparou
        (revisão manual — GEDOOR-PROB-015). Vazio se tudo foi resolvido ou se
        a extração ainda não rodou."""
        return pd.DataFrame(self._desc_pendentes or [],
                            columns=["original", "parcial"])

    # --------------------------------------------------------------- abas
    def _extract_dados(self):
        """Aba `dados`: cadastro gerencial + campos federais (NCM, CEST,
        origem, PIS/COFINS) da base FISCAL por EAN canônico. Sem par fiscal
        -> vazios/defaults (o transformer aplica fallback CST 7)."""
        df = self._base_gerencial()
        und = df["unidade_bruta"].map(_normalizar_unidade)
        df["unidadeVenda"] = und
        # GEDOOR-PROB-015: repara descrição (Ã órfão) pelo léxico fiscal ANTES
        # de montar as descrições de saída.
        self._desc_pendentes = []
        desc_reparada = df["descricao"].map(self._reparar_descricao)
        n_corrompidas = int(df["descricao"].map(
            lambda v: _ORFAO in str(v)).sum())
        if n_corrompidas:
            n_pend = len(self._desc_pendentes)
            self.log.info(
                "[GEDOOR] Reparo de descrição (PROB-015): %d com Ã órfão, "
                "%d reparadas pelo léxico fiscal, %d pendentes de revisão.",
                n_corrompidas, n_corrompidas - n_pend, n_pend,
            )
        desc = desc_reparada.map(_txt)
        df["descricao"] = desc
        df["descricaoResumida"] = desc.map(lambda v: v[:40])
        df["descricaoExpandida"] = desc
        # Balança = UND KG (GEDOOR-PROB-002: flag VENDA_FRACIONADA não
        # discrimina — 95% dos produtos = 1)
        pesavel = und.isin(UNIDADES_KG)
        df["tipoPesoVariavel"] = pesavel.map({True: "true", False: "false"})
        df["vendaFracionada"] = df["tipoPesoVariavel"]
        df["marca"] = "Local"

        fisc = self._fiscal_por_ean()[
            ["ean_canon", "origem", "ncm", "cest", "cstPis", "cstCofins",
             "aliquotaPis", "aliquotaCofins"]
        ]
        df = df.merge(fisc, how="left", on="ean_canon")
        df["origemNacionalidade"] = df["origem"]   # transformer coage p/ 0-8
        # ncm já vem com o nome certo; transformer aplica fmt_ncm
        df["cest"] = df["cest"].map(               # evitar '.0' do float pós-merge
            lambda v: "" if pd.isna(v) or int(v) == 0 else str(int(v)).zfill(7)
        )
        df["pisCstSaida"] = df["cstPis"]
        df["cofinsCstSaida"] = df["cstCofins"]
        df["pisAliquota"] = df["aliquotaPis"]
        df["cofinsAliquota"] = df["aliquotaCofins"]
        # Campos não rastreados no GEDOOR (defaults do layout)
        df["bloqueadoVenda"] = "false"
        df["codigoAnp"] = ""
        df["pesoKg"] = ""

        return df.drop(columns=[
            "unidade_bruta", "saldo", "id_grupo", "ean_bruto", "ean_valido",
            "ean_canon", "origem", "cstPis", "cstCofins", "aliquotaPis",
            "aliquotaCofins",
        ])

    def _extract_eans(self):
        """Aba `agrupamentoEan`: um EAN por produto — o `eanTributavel`
        (BARRAS válido ou fallback para o código). `principal='true'`; o
        transformer recalcula o principal e faz dedup global.
        CODIGO_FABRICANTE não entra aqui (não são EANs)."""
        base = self._base_gerencial()
        return pd.DataFrame({
            "codigoProduto": base["codigoProduto"].values,
            "ean": base["eanTributavel"].values,
            "principal": "true",
            "fator": 1,
        })

    def _extract_precos(self):
        """Aba `precos` (base GERENCIAL). O transformer formata 0000,00,
        preenche numeroDaLoja do RunConfig e zera estoque negativo."""
        sql = f"""
            SELECT
                CAST(p.CODIGO AS INTEGER)                                     AS "codigoProduto",
                ROUND(CAST(COALESCE(p.PRECO_VENDA, 0)   AS DECIMAL(10,2)), 2) AS "valorVendaVarejo",
                ROUND(CAST(COALESCE(p.CUSTO_MEDIO, 0)   AS DECIMAL(10,2)), 2) AS "valorCusto",
                COALESCE(p.QTD_SALDO, 0)                                      AS "estoque"
            FROM ESTOQUE p
            WHERE {self._FILTRO_ATIVO}
        """
        return self._q(sql)

    def _extract_classificacao(self):
        """Aba `classificacaoMercadologica`: GRUPOS como departamento
        (nível único no GEDOOR); demais níveis = GERAL."""
        sql = f"""
            SELECT
                CAST(p.CODIGO AS INTEGER)      AS "codigoProduto",
                COALESCE(g.DESCRICAO, 'GERAL') AS "departamento"
            FROM ESTOQUE p
            LEFT JOIN GRUPOS g ON g.ID = p.ID_GRUPO AND g.DELETED_AT IS NULL
            WHERE {self._FILTRO_ATIVO}
        """
        df = self._q(sql)
        df["departamento"] = (
            df["departamento"].str.rstrip(": ").replace("", "GERAL")
            .fillna("GERAL")
        )
        df["categoria"] = "GERAL"
        df["subcategoria"] = "GERAL"
        return df

    def _triicms_fiscal(self):
        """Carrega a TRIICMS do fiscal e monta o mapa ELO -> alíquota da UF.
        O vínculo real é ESTOQUE.ELO -> TRIICMS.ELO (não TRIICMS.CODIGO).
        GEDOOR-PROB-012: loja única vendendo p/ consumidor final = operação
        INTERNA — usar a coluna interna {UF}I (ex. MGI=18), NÃO a
        interestadual (coluna {UF}, ex. MG=12)."""
        uf = self._uf
        df = self._q(
            f'SELECT TRIM(CODIGO) AS "codigo", TRIM(COALESCE(ELO,\'\')) AS "elo", '
            f'{uf}I AS "aliq_interna", {uf} AS "aliq_inter" FROM TRIICMS',
            engine=self._engine_fiscal,
        )
        mapa = {}
        for _, r in df.iterrows():
            aliq = _num(r["aliq_interna"]) or _num(r["aliq_inter"])
            if r["elo"]:
                mapa.setdefault(r["elo"], aliq)
            mapa.setdefault(r["codigo"], aliq)
        return mapa

    @staticmethod
    def _aliq_por_nome(elo):
        """Fallback: alíquota derivada do padrão de nome do ELO ('T18' -> 18)."""
        m = re.match(r"^[A-Z]*?(\d{1,2})$", (elo or "").strip().upper())
        return float(m.group(1)) if m else None

    def _extract_fiscais_estaduais(self):
        """Aba `dadosFiscaisEstaduais` — fonte: base FISCAL, vinculada por EAN
        canônico (GEDOOR-PROB-006). Regime Lucro Real: alíquota ICMS quando
        CST 00/10/20/70; vazia nos demais (40/41/60 etc.). Produtos sem par
        fiscal saem com campos vazios (não inventar tributação)."""
        base = self._base_gerencial()[["codigoProduto", "ean_canon"]]
        fisc = self._fiscal_por_ean()[["ean_canon", "cstIcms", "elo"]]
        df = base.merge(fisc, how="left", on="ean_canon")

        casados = int(df["cstIcms"].notna().sum())
        self.log.info(
            "[GEDOOR] Fiscal por EAN: %s de %s produtos casados; %s sem par "
            "(saem com fiscal vazio).", casados, len(df), len(df) - casados)

        # alíquota ICMS: ELO -> TRIICMS({UF}I); fallback nome (T18 -> 18)
        mapa_elo = (self._triicms_fiscal()
                    if self._engine_fiscal is not None else {})

        def _aliquota(row):
            cst = _txt(row.get("cstIcms"))
            if cst not in _CST_COM_ALIQUOTA:
                return ""  # 40/41/60 etc. -> vazia (regra do projeto)
            elo = _txt(row.get("elo"))
            aliq = mapa_elo.get(elo) or self._aliq_por_nome(elo)
            return aliq if aliq else ""

        df["aliquotaOriginal"] = df.apply(_aliquota, axis=1)
        df["aliquotaEfetiva"] = df["aliquotaOriginal"]
        df["cstIcms"] = df["cstIcms"].fillna("")
        df["loja"] = self.config.numero_loja
        df["estadoId"] = self._uf
        # não rastreados no GEDOOR — vazios (o transformer preserva)
        df["pesoKg"] = ""
        df["codigoAnp"] = ""

        return df.drop(columns=["ean_canon", "elo"])

    # ---------------------------------------------------------------- contrato
    def extract_produtos(self) -> RawData:
        self.log.info("GEDOOR: extraindo dados (gerencial + fiscal por EAN)...")
        produtos = self._extract_dados()
        self.log.info("GEDOOR: %d produtos extraídos (dados)", len(produtos))

        eans = self._extract_eans()
        self.log.info("GEDOOR: %d linhas (agrupamentoEan)", len(eans))

        precos = self._extract_precos()
        self.log.info("GEDOOR: %d linhas (precos)", len(precos))

        classificacao = self._extract_classificacao()
        self.log.info("GEDOOR: %d linhas (classificacaoMercadologica)",
                      len(classificacao))

        fiscais = self._extract_fiscais_estaduais()
        self.log.info("GEDOOR: %d linhas (dadosFiscaisEstaduais)", len(fiscais))

        return RawData(produtos=produtos, eans=eans, precos=precos,
                       classificacao=classificacao, fiscais=fiscais)
