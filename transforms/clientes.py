# -*- coding: utf-8 -*-
"""
Planilha de CLIENTES/FORNECEDORES (separada da de produtos).

Opera sobre colunas já no nome de DESTINO (o extractor faz o mapeamento).
Normaliza campos, valida CPF/CNPJ com dígitos verificadores e separa
inválidos com motivo.
"""
import re

import pandas as pd

from core import schema
from transforms import common as c


# ---------------------------------------------------------------------------
# Validação de CPF / CNPJ (dígitos verificadores)
# ---------------------------------------------------------------------------
def validar_cpf(cpf: str) -> bool:
    d = c.only_digits(cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    soma = sum(int(d[i]) * (10 - i) for i in range(9))
    r = (soma * 10) % 11
    if r == 10:
        r = 0
    if r != int(d[9]):
        return False
    soma = sum(int(d[i]) * (11 - i) for i in range(10))
    r = (soma * 10) % 11
    if r == 10:
        r = 0
    return r == int(d[10])


def validar_cnpj(cnpj: str) -> bool:
    d = c.only_digits(cnpj)
    if len(d) != 14 or d == d[0] * 14:
        return False
    pesos = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma = sum(int(d[i]) * pesos[i] for i in range(12))
    r = soma % 11
    if (0 if r < 2 else 11 - r) != int(d[12]):
        return False
    pesos = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma = sum(int(d[i]) * pesos[i] for i in range(13))
    r = soma % 11
    return (0 if r < 2 else 11 - r) == int(d[13])


def _validar_cpf_cnpj(cpf_cnpj: str, tipo_pessoa: str) -> tuple[bool, str]:
    d = c.only_digits(cpf_cnpj)
    if not d:
        return False, "cpfCnpj ausente"
    if tipo_pessoa == "1":
        if len(d) != 11:
            return False, f"CPF deve ter 11 dígitos (encontrado: {len(d)})"
        if not validar_cpf(d):
            return False, "CPF inválido (dígitos verificadores incorretos)"
    else:
        if len(d) != 14:
            return False, f"CNPJ deve ter 14 dígitos (encontrado: {len(d)})"
        if not validar_cnpj(d):
            return False, "CNPJ inválido (dígitos verificadores incorretos)"
    return True, ""


# ---------------------------------------------------------------------------
# Normalizadores de campo
# ---------------------------------------------------------------------------
def _tipo_pessoa(value, cpf_cnpj="") -> str:
    s = c.safe_str(value).upper()
    if s in ("F", "PF", "1"):
        return "1"
    if s in ("J", "PJ", "2"):
        return "2"
    # deriva do tamanho do documento quando não há flag
    d = c.only_digits(cpf_cnpj)
    return "2" if len(d) > 11 else "1"


def _normalizar_cpfcnpj(value) -> str:
    """Zero-padding automático: <=10 dígitos -> CPF(11); 12-13 -> CNPJ(14)."""
    d = c.only_digits(value)
    if not d:
        return ""
    if len(d) <= 10:
        return d.zfill(11)
    if 12 <= len(d) <= 13:
        return d.zfill(14)
    return d


def _ie(value) -> str:
    s = c.safe_str(value)
    if not s:
        return ""
    if "ISENT" in re.sub(r"[\s.\-/]", "", s).upper():
        return "ISENTO"
    return c.only_digits(s)


def _cep(value) -> str:
    d = c.only_digits(value)
    return d[:8].zfill(8) if d else "00000000"


def _telefone(value) -> str:
    d = c.only_digits(value)
    return d[:12] if d else schema.TELEFONE_FALLBACK


def _sexo(value) -> str:
    try:
        v = int(float(c.safe_str(value)))
        return str(v) if v in (1, 2) else "0"
    except (ValueError, TypeError):
        return "0"


def _email_valido(value) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", c.safe_str(value)))


_ESTADOS_EXTENSO = {
    "MINAS GERAIS": "MG", "SAO PAULO": "SP", "RIO DE JANEIRO": "RJ",
    "ESPIRITO SANTO": "ES", "BAHIA": "BA", "PARANA": "PR",
    "SANTA CATARINA": "SC", "RIO GRANDE DO SUL": "RS", "GOIAS": "GO",
    "DISTRITO FEDERAL": "DF", "MATO GROSSO": "MT", "MATO GROSSO DO SUL": "MS",
    "PERNAMBUCO": "PE", "CEARA": "CE", "MARANHAO": "MA", "PARA": "PA",
    "AMAZONAS": "AM", "ACRE": "AC", "AMAPA": "AP", "RORAIMA": "RR",
    "RONDONIA": "RO", "TOCANTINS": "TO", "PIAUI": "PI",
    "RIO GRANDE DO NORTE": "RN", "PARAIBA": "PB", "ALAGOAS": "AL",
    "SERGIPE": "SE",
}


def _estado(value, fallback: str) -> str:
    from unidecode import unidecode
    s = unidecode(c.safe_str(value)).upper().strip()
    if s in schema.UFS_BR:
        return s
    return _ESTADOS_EXTENSO.get(s, fallback)


def _ibge(value) -> str:
    d = c.only_digits(value)
    return d if d else ""


# Códigos de país (padrão BACEN/SISCOMEX usado por vários ERPs) -> nome
_PAISES = {"1058": "Brasil", "1": "Brasil"}


def _pais(value) -> str:
    s = c.safe_str(value)
    if not s:
        return "Brasil"
    if not s.isdigit():
        return s
    return _PAISES.get(s, "Brasil")


def _regime(value) -> str:
    s = c.safe_str(value)
    return s if s in ("1", "2", "3", "4") else "1"


def _validar_linha(row: pd.Series) -> list[str]:
    erros = []
    if not c.safe_str(row.get("nomeRazaoSocial")):
        erros.append("nomeRazaoSocial ausente")
    if row.get("tipoPessoa") not in ("1", "2"):
        erros.append("tipoPessoa inválido")
    ok, motivo = _validar_cpf_cnpj(
        c.safe_str(row.get("cpfCnpj", "")), c.safe_str(row.get("tipoPessoa", "1")))
    if not ok:
        erros.append(motivo)
    try:
        if float(c.safe_str(row.get("limiteCompra", "0")).replace(",", ".")) < 0:
            erros.append(f"limiteCompra negativo ({row.get('limiteCompra')})")
    except (ValueError, TypeError):
        pass
    return erros


# ---------------------------------------------------------------------------
# Transform principal
# ---------------------------------------------------------------------------
def transform_clientes(df: pd.DataFrame,
                       estado_fallback: str = "MG"
                       ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Retorna (df_validos, df_invalidos). Inválidos ganham `motivoRejeicao`."""
    df = df.copy()
    n = len(df)

    def col(name, default=""):
        return df[name] if name in df.columns else pd.Series(
            [default] * n, index=df.index)

    out = pd.DataFrame(index=df.index)
    out["codigoCliente"] = pd.to_numeric(col("codigoCliente"),
                                         errors="coerce").astype("Int64")
    out["cpfCnpj"] = col("cpfCnpj").apply(_normalizar_cpfcnpj)
    out["tipoPessoa"] = [
        _tipo_pessoa(t, d) for t, d in zip(col("tipoPessoa"), out["cpfCnpj"])]
    out["regime"] = col("regime").apply(_regime)
    out["im"] = col("im").apply(c.safe_str)
    out["ie"] = col("ie").apply(_ie)
    out["nomeRazaoSocial"] = col("nomeRazaoSocial").apply(
        lambda x: c.safe_str(x)[:150])
    nome = col("nome").apply(lambda x: c.safe_str(x)[:60])
    out["nome"] = nome.where(nome != "", out["nomeRazaoSocial"].str[:60])
    out["bloqueado"] = col("bloqueado", "N").apply(
        lambda x: "S" if c.normalize_bool(x, "false") == "true" else "N")
    out["situacao"] = col("situacao", "1").apply(
        lambda x: "1" if c.safe_str(x) in ("", "1", "true", "S") else "0")
    out["limiteCompra"] = col("limiteCompra", "0").apply(
        lambda v: c.format_decimal(v, "0,00"))

    emails = col("email").apply(c.safe_str)
    out["email"] = emails.apply(
        lambda x: x if _email_valido(x) else schema.EMAIL_FALLBACK)

    out["telefoneCelular"] = col("telefoneCelular").apply(_telefone)
    out["telefoneComercial"] = col("telefoneComercial").apply(_telefone)
    out["telefoneFixo"] = col("telefoneFixo").apply(_telefone)
    out["identificadorSexo"] = col("identificadorSexo").apply(_sexo)
    out["ramoAtividade"] = col("ramoAtividade").apply(
        lambda x: str(max(int(float(c.safe_str(x))), 0))
        if c.safe_str(x) else "0")
    for d in ("dataNascimento", "dataInclusao", "dataPrimeiraCompra",
              "dataUltimaCompra"):
        out[d] = col(d).apply(c.format_date)

    # e-mail inválido vai para a observação (rastreabilidade)
    obs = col("observacao").apply(c.safe_str)
    out["observacao"] = [
        (f"{o} | EMAIL_INVALIDO: {e}".strip(" |") if e and not _email_valido(e)
         else o)[:500]
        for o, e in zip(obs, emails)]

    out["perfilClienteId"] = col("perfilClienteId").apply(c.safe_str)
    out["perfilClienteDescricao"] = col("perfilClienteDescricao").apply(c.safe_str)
    out["clubeDescontoId"] = col("clubeDescontoId").apply(c.safe_str)
    out["cep"] = col("cep").apply(_cep)
    out["logradouro"] = col("logradouro").apply(lambda x: c.safe_str(x)[:100])
    out["numero"] = col("numero").apply(
        lambda x: c.safe_str(x)[:10]
        if c.safe_str(x) not in ("", "0", "NULL") else "SN")
    out["complemento"] = col("complemento").apply(lambda x: c.safe_str(x)[:50])
    out["bairro"] = col("bairro").apply(lambda x: c.safe_str(x)[:60])
    out["cidade"] = col("cidade").apply(lambda x: c.safe_str(x)[:60])
    out["cidadeIbge"] = col("cidadeIbge").apply(_ibge)
    out["estado"] = col("estado").apply(lambda x: _estado(x, estado_fallback))
    out["pais"] = col("pais").apply(_pais)

    erros = out.apply(_validar_linha, axis=1)
    mask_invalido = erros.apply(len) > 0

    df_validos = out[~mask_invalido].reset_index(drop=True)
    df_invalidos = out[mask_invalido].copy().reset_index(drop=True)
    df_invalidos["motivoRejeicao"] = (
        erros[mask_invalido].apply(" | ".join).reset_index(drop=True))

    return df_validos[schema.CLIENTES_COLUMNS], df_invalidos


def transform_autorizados(df: pd.DataFrame,
                          codigos_validos: set | None = None) -> pd.DataFrame:
    """Aba `autorizados`: exige CPF e cliente presente na aba clientes."""
    if df is None or df.empty:
        return pd.DataFrame(columns=schema.COLS_AUTORIZADOS)

    out = pd.DataFrame(index=df.index)

    def col(name, default=""):
        return df[name] if name in df.columns else pd.Series(
            [default] * len(df), index=df.index)

    out["codigoCliente"] = pd.to_numeric(col("codigoCliente"),
                                         errors="coerce").astype("Int64")
    out["nome"] = col("nome").apply(c.safe_str)
    out["cpfCnpj"] = col("cpfCnpj").apply(c.only_digits)
    out["parentesco"] = col("parentesco").apply(c.safe_str)
    out["bloqueado"] = col("bloqueado", "N").apply(
        lambda x: "S" if c.normalize_bool(x, "false") == "true" else "N")
    out["identidade"] = col("identidade").apply(c.safe_str)
    out["senha"] = col("senha").apply(c.safe_str)

    out = out[out["cpfCnpj"].str.strip().ne("")]
    if codigos_validos is not None:
        valid = {str(v) for v in codigos_validos}
        out = out[out["codigoCliente"].astype(str).isin(valid)]
    return out[schema.COLS_AUTORIZADOS].reset_index(drop=True)
