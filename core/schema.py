# -*- coding: utf-8 -*-
"""
FONTE ÚNICA DE VERDADE do layout de importação do NovoAvanço.

Define, por aba: ordem das colunas, obrigatórias, tipo de formatação
(texto / decimal com vírgula / booleano / inteiro "General"), defaults,
aliases aceitos na origem e regras de conteúdo usadas por transforms,
validação e writer. Nenhuma lógica aqui — apenas dados.
"""

# --------------------------------------------------------------------------- #
# Planilha de PRODUTOS — 5 abas fixas + abas condicionais
# --------------------------------------------------------------------------- #
SHEETS = {
    "dados": [
        "codigoProduto", "eanTributavel", "codigoAlternativo", "descricao",
        "descricaoResumida", "descricaoExpandida", "bloqueadoVenda",
        "unidadeVenda", "marca", "tipoPesoVariavel", "vendaFracionada",
        "composto", "quantidadeMaxima", "quantidadeMinima", "idConcentrador",
        "etiquetaGondola", "etiquetaSeguranca", "fatorConversao",
        "fatorConversaoEntrada", "consultaRapida", "unidadeMedidaTributavel",
        "codigoAnp", "pesoKg", "origemNacionalidade", "cest", "ncm",
        "incidePisCofins", "pisCstSaida", "pisAliquota", "cofinsCstSaida",
        "cofinsAliquota", "cofinsAliquotaReais",
    ],
    "agrupamentoEan": [
        "codigoProduto", "ean", "principal", "fator", "precoVenda",
    ],
    "precos": [
        "numeroDaLoja", "codigoProduto", "valorVendaVarejo",
        "valorCusto", "valorPmz", "estoque",
    ],
    "classificacaoMercadologica": [
        "codigoProduto", "departamento", "categoria", "subcategoria",
        "segmento", "subsegmento",
    ],
    "dadosFiscaisEstaduais": [
        "loja", "codigoProduto", "estadoId", "tributacao",
        "aliquotaOriginal", "aliquotaEfetiva", "reducao",
        "aliquotaIBPTFederal", "aliquotaIBPTEstadual", "cstIcms",
        "codigoBeneficioFiscal", "aliquotaFCPICMS", "aliquotaADRem",
        "codigoAnp", "pesoKg", "codigoMotivoDesoneracao", "aliquotaDesoneracao",
    ],
}

REQUIRED = {
    "dados": [
        "codigoProduto", "eanTributavel", "descricao", "descricaoResumida",
        "descricaoExpandida", "bloqueadoVenda", "unidadeVenda",
        "tipoPesoVariavel", "vendaFracionada", "quantidadeMaxima",
        "quantidadeMinima", "fatorConversao", "fatorConversaoEntrada",
        "consultaRapida", "unidadeMedidaTributavel", "origemNacionalidade",
        "cest", "ncm", "pisCstSaida", "pisAliquota", "cofinsCstSaida",
        "cofinsAliquota",
    ],
    "agrupamentoEan": ["codigoProduto", "ean", "principal"],
    "precos": ["numeroDaLoja", "codigoProduto", "valorVendaVarejo"],
    "classificacaoMercadologica": [
        "codigoProduto", "departamento", "categoria", "subcategoria",
        "segmento", "subsegmento",
    ],
    "dadosFiscaisEstaduais": ["loja", "codigoProduto", "estadoId", "cstIcms"],
}

# Nomes alternativos aceitos na origem -> nome canônico.
# Cobre as variações históricas entre o manual e os extractors antigos.
ALIASES = {
    "unidadeTributavel": "unidadeMedidaTributavel",
    "cofinsCst": "cofinsCstSaida",
    "valorPMZ": "valorPmz",
    "cstICMS": "cstIcms",
    "aliquotaFCPIcms": "aliquotaFCPICMS",
}

# Colunas gravadas como TEXTO no Excel (preserva zeros à esquerda,
# evita notação científica em códigos longos).
TEXT_COLUMNS = {
    "codigoProduto", "eanTributavel", "codigoAlternativo", "idConcentrador",
    "codigoAnp", "cest", "ncm", "ean", "cstIcms", "estadoId",
    "codigoBeneficioFiscal", "codigoMotivoDesoneracao",
    "numeroDaLoja", "loja", "origemNacionalidade",
}

# Colunas decimais: o importador espera VÍRGULA como separador ("0000,00").
DECIMAL_COMMA_COLUMNS = {
    "pesoKg", "pisAliquota", "cofinsAliquota", "cofinsAliquotaReais",
    "valorVendaVarejo", "valorCusto", "valorPmz", "estoque",
    "aliquotaOriginal", "aliquotaEfetiva", "reducao", "aliquotaIBPTFederal",
    "aliquotaIBPTEstadual", "aliquotaFCPICMS", "aliquotaADRem",
    "aliquotaDesoneracao", "precoVenda",
}

# Colunas booleanas (aceitam true/false/S/N/1/0 na origem; saem true/false).
BOOLEAN_COLUMNS = {
    "bloqueadoVenda", "tipoPesoVariavel", "vendaFracionada", "composto",
    "etiquetaGondola", "etiquetaSeguranca", "consultaRapida",
    "incidePisCofins", "principal",
}

# Colunas de CST que saem como inteiro (formato General, sem zero à esquerda).
GENERAL_INT_COLUMNS = {"pisCstSaida", "cofinsCstSaida"}

# Defaults aplicados quando a origem não traz a coluna / traz vazio.
DEFAULTS = {
    "bloqueadoVenda": "false",
    "quantidadeMaxima": 9999,
    "quantidadeMinima": 0,
    "etiquetaGondola": "true",
    "etiquetaSeguranca": "false",
    "fatorConversao": 1,
    "consultaRapida": "true",
    "origemNacionalidade": 0,
    "fator": 1,
    "marca": "Local",
    "unidadeVenda": "UN",
    "unidadeMedidaTributavel": "UN",
}

# Colunas que pedem CAIXA ALTA (usado pelo gerador de SELECT e transforms).
UPPER_COLUMNS = {
    "descricao", "descricaoResumida", "descricaoExpandida", "unidadeVenda",
    "unidadeMedidaTributavel", "departamento", "categoria", "subcategoria",
    "segmento", "subsegmento",
}

# ------------------------- Regras de conteúdo ------------------------------ #
# Regex de caracteres permitidos em descrições (após unidecode + upper).
DESC_ALLOWED_RE = r"[^A-Z0-9 \|?~=:!.\-\(\)\/\+\*\_\%\$\@]"
DESC_MAX = 140
DESC_RESUMIDA_MAX = 40
NCM_LEN = 8
CEST_LEN = 7
ANP_LEN = 9
FATOR_MAX = 999
VALID_ORIGEM = {"0", "1", "2", "3", "4", "5", "6", "7", "8"}
CST_ZERA_ALIQUOTA = ("40", "41", "60")     # ICMS: alíquota deve sair 0,00
CST_EXIGE_ALIQUOTA = ("00", "20")          # ICMS: alíquota obrigatória
CST_ST_PARA_60 = ("10", "70")              # ICMS: converter para 60 (ST)
EAN_CURTO_MAX = 6                          # < 6 dígitos = código interno/balança

# Abas condicionais da planilha de produtos
SHEET_ALTERADOS = "codigosAlterados"
COLS_ALTERADOS = ["codigoOriginal", "novoCodigoProduto", "descricao"]
SHEET_ITENS_INVALIDOS = "itensInvalidos"
COLS_ITENS_INVALIDOS = [
    "codigoProduto", "descricao", "descricaoResumida", "eanTributavel", "motivo",
]

# --------------------------------------------------------------------------- #
# Planilha de CLIENTES / FORNECEDORES — planilha SEPARADA (1 aba + condicionais)
# --------------------------------------------------------------------------- #
CLIENTES_SHEET_NAME = "clientes"

CLIENTES_COLUMNS = [
    "codigoCliente", "tipoPessoa", "cpfCnpj", "regime", "im", "ie",
    "nomeRazaoSocial", "nome", "bloqueado", "situacao", "limiteCompra",
    "email", "telefoneCelular", "telefoneComercial", "telefoneFixo",
    "identificadorSexo", "ramoAtividade", "dataNascimento", "dataInclusao",
    "dataPrimeiraCompra", "dataUltimaCompra", "observacao", "perfilClienteId",
    "perfilClienteDescricao", "clubeDescontoId", "cep", "logradouro", "numero",
    "complemento", "bairro", "cidade", "cidadeIbge", "estado", "pais",
]

CLIENTES_REQUIRED = ["codigoCliente", "tipoPessoa", "nomeRazaoSocial"]
CLIENTES_DECIMAL_COMMA_COLUMNS = {"limiteCompra"}
CLIENTES_TEXT_COLUMNS = {
    c for c in CLIENTES_COLUMNS if c not in CLIENTES_DECIMAL_COMMA_COLUMNS
}

SHEET_AUTORIZADOS = "autorizados"
COLS_AUTORIZADOS = [
    "codigoCliente", "nome", "cpfCnpj", "parentesco",
    "bloqueado", "identidade", "senha",
]

SHEET_CLIENTES_INVALIDOS = "clientesInvalidos"
# Mesmas colunas da aba `clientes`, com o motivo no fim: assim a linha pode ser
# corrigida e colada de volta na aba principal sem remontar nada.
COLS_CLIENTES_INVALIDOS = CLIENTES_COLUMNS + ["motivoRejeicao"]

EMAIL_FALLBACK = "naotemcadastrado@gmail.com"
TELEFONE_FALLBACK = "31999999999"

UFS_BR = {
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
}

# --------------------------------------------------------------------------- #
# SQL de exemplo por aba (modo genérico)
# --------------------------------------------------------------------------- #
SAMPLE_SQL = {
    "dados": (
        "-- Uma linha por produto. Use AS para casar os nomes das colunas.\n"
        "SELECT\n"
        "    p.codigo            AS codigoProduto,\n"
        "    p.ean               AS eanTributavel,\n"
        "    ''                  AS codigoAlternativo,\n"
        "    UPPER(p.descricao)  AS descricao,\n"
        "    UPPER(p.descricao)  AS descricaoResumida,\n"
        "    UPPER(p.descricao)  AS descricaoExpandida,\n"
        "    'false'             AS bloqueadoVenda,\n"
        "    p.unidade           AS unidadeVenda,\n"
        "    p.marca             AS marca,\n"
        "    'false'             AS tipoPesoVariavel,\n"
        "    'false'             AS vendaFracionada,\n"
        "    'false'             AS composto,\n"
        "    9999                AS quantidadeMaxima,\n"
        "    0                   AS quantidadeMinima,\n"
        "    p.codigo            AS idConcentrador,\n"
        "    'true'              AS etiquetaGondola,\n"
        "    'false'             AS etiquetaSeguranca,\n"
        "    1                   AS fatorConversao,\n"
        "    1                   AS fatorConversaoEntrada,\n"
        "    'true'              AS consultaRapida,\n"
        "    p.unidade           AS unidadeMedidaTributavel,\n"
        "    ''                  AS codigoAnp,\n"
        "    p.peso              AS pesoKg,\n"
        "    0                   AS origemNacionalidade,\n"
        "    p.cest              AS cest,\n"
        "    p.ncm               AS ncm,\n"
        "    'true'              AS incidePisCofins,\n"
        "    p.pis_cst           AS pisCstSaida,\n"
        "    p.pis_aliq          AS pisAliquota,\n"
        "    p.cofins_cst        AS cofinsCstSaida,\n"
        "    p.cofins_aliq       AS cofinsAliquota,\n"
        "    ''                  AS cofinsAliquotaReais\n"
        "FROM produtos p"
    ),
    "agrupamentoEan": (
        "SELECT\n"
        "    e.codigo_produto AS codigoProduto,\n"
        "    e.ean            AS ean,\n"
        "    e.principal      AS principal,\n"
        "    1                AS fator,\n"
        "    NULL             AS precoVenda\n"
        "FROM produto_eans e"
    ),
    "precos": (
        "SELECT\n"
        "    1            AS numeroDaLoja,\n"
        "    pr.codigo    AS codigoProduto,\n"
        "    pr.venda     AS valorVendaVarejo,\n"
        "    pr.custo     AS valorCusto,\n"
        "    pr.pmz       AS valorPmz,\n"
        "    pr.estoque   AS estoque\n"
        "FROM precos pr"
    ),
    "classificacaoMercadologica": (
        "SELECT\n"
        "    c.codigo        AS codigoProduto,\n"
        "    UPPER(c.depto)  AS departamento,\n"
        "    UPPER(c.categoria)    AS categoria,\n"
        "    UPPER(c.subcategoria) AS subcategoria,\n"
        "    'GERAL'         AS segmento,\n"
        "    'GERAL'         AS subsegmento\n"
        "FROM classificacao c"
    ),
    "dadosFiscaisEstaduais": (
        "SELECT\n"
        "    1          AS loja,\n"
        "    f.codigo   AS codigoProduto,\n"
        "    f.uf       AS estadoId,\n"
        "    ''         AS tributacao,\n"
        "    f.aliq     AS aliquotaOriginal,\n"
        "    f.aliq     AS aliquotaEfetiva,\n"
        "    NULL       AS reducao,\n"
        "    NULL       AS aliquotaIBPTFederal,\n"
        "    NULL       AS aliquotaIBPTEstadual,\n"
        "    f.cst      AS cstIcms,\n"
        "    ''         AS codigoBeneficioFiscal,\n"
        "    NULL       AS aliquotaFCPICMS,\n"
        "    NULL       AS aliquotaADRem,\n"
        "    ''         AS codigoAnp,\n"
        "    f.peso     AS pesoKg,\n"
        "    ''         AS codigoMotivoDesoneracao,\n"
        "    NULL       AS aliquotaDesoneracao\n"
        "FROM fiscal_estadual f"
    ),
}

CLIENTES_SAMPLE_SQL = (
    "-- Uma linha por cadastro (clientes e fornecedores usam este MESMO\n"
    "-- layout, cada um na sua aba e gerando um arquivo separado). Regras:\n"
    "-- tipoPessoa: 1=fisica, 2=juridica | regime: 1 simples (padrao), 2 LP, 3 LR, 4 MEI\n"
    "SELECT\n"
    "    id            AS codigoCliente,\n"
    "    1             AS tipoPessoa,\n"
    "    cpfcnpj       AS cpfCnpj,\n"
    "    1             AS regime,\n"
    "    ''            AS im,\n"
    "    ie            AS ie,\n"
    "    razaosocial   AS nomeRazaoSocial,\n"
    "    fantasia      AS nome,\n"
    "    'N'           AS bloqueado,\n"
    "    1             AS situacao,\n"
    "    0             AS limiteCompra,\n"
    "    email         AS email,\n"
    "    celular       AS telefoneCelular,\n"
    "    fone          AS telefoneComercial,\n"
    "    ''            AS telefoneFixo,\n"
    "    0             AS identificadorSexo,\n"
    "    0             AS ramoAtividade,\n"
    "    nascimento    AS dataNascimento,\n"
    "    cadastro      AS dataInclusao,\n"
    "    ''            AS dataPrimeiraCompra,\n"
    "    ''            AS dataUltimaCompra,\n"
    "    ''            AS observacao,\n"
    "    ''            AS perfilClienteId,\n"
    "    ''            AS perfilClienteDescricao,\n"
    "    ''            AS clubeDescontoId,\n"
    "    cep           AS cep,\n"
    "    endereco      AS logradouro,\n"
    "    numero        AS numero,\n"
    "    complemento   AS complemento,\n"
    "    bairro        AS bairro,\n"
    "    cidade        AS cidade,\n"
    "    ibge          AS cidadeIbge,\n"
    "    uf            AS estado,\n"
    "    'Brasil'      AS pais\n"
    "FROM clientes"
)


def canonicalize_columns(df):
    """Renomeia colunas com nomes alternativos para o nome canônico."""
    renames = {c: ALIASES[c] for c in df.columns if c in ALIASES}
    return df.rename(columns=renames) if renames else df
