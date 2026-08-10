# -*- coding: utf-8 -*-
"""
Orquestração: extract -> transform -> validate -> write -> pós-validação.

Importado diretamente pela interface web e pela CLI (sem subprocess).
O progresso sai por logging; o resumo volta como objeto estruturado.
"""
import logging
import os
import time
from dataclasses import dataclass, field

from core import db
from core.config import RunConfig
from core.errors import ValidationFailed
from erps import registry
from output import writer
from transforms.classificacao import transform_classificacao
from transforms.clientes import transform_autorizados, transform_clientes
from transforms.dados import transform_dados
from transforms.eans import transform_eans
from transforms.fiscais import transform_fiscais
from transforms.precos import transform_precos
from transforms.remap_pesaveis import apply_remap
from validation.rules import validate_frames

log = logging.getLogger("pipeline")


@dataclass
class Summary:
    ok: bool = True
    output_path: str = ""
    counts: dict = field(default_factory=dict)       # linhas por aba
    invalidos: int = 0
    alterados: int = 0
    errors: list = field(default_factory=list)       # validação de conteúdo
    warnings: list = field(default_factory=list)
    post_validation: dict = field(default_factory=dict)  # validador oficial
    elapsed: float = 0.0

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "output_path": self.output_path,
            "filename": os.path.basename(self.output_path),
            "counts": self.counts,
            "invalidos": self.invalidos,
            "alterados": self.alterados,
            "errors": self.errors,
            "warnings": self.warnings,
            "post_validation": self.post_validation,
            "elapsed": round(self.elapsed, 1),
        }


def _build_extractor(config: RunConfig):
    cls = registry.get(config.erp)
    engine = db.make_engine(config.connection)
    return cls(engine, config)


def _output_path(config: RunConfig, prefix: str) -> str:
    os.makedirs(config.output_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    return os.path.join(config.output_dir, f"{prefix}_{ts}.xlsx")


def _post_validate_produtos(path: str) -> dict:
    try:
        from validation.xlsx_validator import validate_workbook
        return validate_workbook(path)
    except Exception as e:  # validador não pode derrubar a geração
        log.warning("Não foi possível executar o validador oficial: %s", e)
        return {"ok": None, "errors": [], "summary": f"validador falhou: {e}"}


def run_produtos(config: RunConfig) -> Summary:
    """Gera a planilha PRINCIPAL (produtos, 5 abas + condicionais)."""
    t0 = time.time()
    s = Summary()

    log.info("Conectando ao banco (%s)...", config.connection.get("dbtype"))
    extractor = _build_extractor(config)

    log.info("Extraindo dados do ERP '%s'...", config.erp)
    try:
        raw = extractor.extract_produtos()
    finally:
        extractor.engine.dispose()   # não deixa conexão para o GC fechar

    log.info("Transformando abas...")
    df_dados, df_invalidos = transform_dados(raw.produtos)
    frames = {
        "dados": df_dados,
        "agrupamentoEan": transform_eans(raw.eans),
        "precos": transform_precos(raw.precos, config),
        "classificacaoMercadologica": transform_classificacao(raw.classificacao),
        "dadosFiscaisEstaduais": transform_fiscais(raw.fiscais, config),
    }

    # coerência entre abas: remove das demais os produtos que saíram da `dados`
    codigos = set(df_dados["codigoProduto"].dropna())
    for name in ("agrupamentoEan", "precos", "classificacaoMercadologica",
                 "dadosFiscaisEstaduais"):
        before = len(frames[name])
        frames[name] = frames[name][
            frames[name]["codigoProduto"].isin(codigos)].reset_index(drop=True)
        removed = before - len(frames[name])
        if removed:
            log.info("Aba %s: %d linha(s) removida(s) por não existirem na "
                     "aba dados.", name, removed)

    # remap de pesáveis (opcional) + alterados vindos do próprio extractor
    df_alterados = raw.codigos_alterados
    if config.remap_pesaveis:
        log.info("Aplicando remap de pesáveis -> EAN...")
        novos = apply_remap(frames)
        if not novos.empty:
            import pandas as pd
            df_alterados = pd.concat([df_alterados, novos], ignore_index=True)
            log.info("%d produto(s) com código alterado pelo remap.", len(novos))

    log.info("Validando conteúdo...")
    errors, warnings = validate_frames(frames)
    for w in warnings:
        log.warning(w)
    for e in errors:
        log.error(e)
    s.errors, s.warnings = errors, warnings
    if errors and config.strict:
        raise ValidationFailed(errors, warnings)

    path = _output_path(config, "planilha_produtos")
    log.info("Gerando %s ...", os.path.basename(path))
    wb = writer.build_produtos_workbook(frames, df_alterados, df_invalidos)
    writer.save_workbook(wb, path)

    log.info("Executando validador oficial pós-geração...")
    s.post_validation = _post_validate_produtos(path)

    s.output_path = path
    s.counts = {name: len(df) for name, df in frames.items()}
    s.invalidos = len(df_invalidos)
    s.alterados = len(df_alterados)
    s.ok = not errors
    s.elapsed = time.time() - t0
    log.info("Concluído em %.1fs — %d produto(s), %d inválido(s), "
             "%d código(s) alterado(s).", s.elapsed, len(df_dados),
             s.invalidos, s.alterados)
    return s


def _run_cadastro(config: RunConfig, kind: str) -> Summary:
    """Gera a planilha SEPARADA de clientes OU de fornecedores.

    O layout do arquivo é o mesmo (aba `clientes` + `autorizados` +
    `clientesInvalidos`); mudam a extração (SQL/método do extractor) e o
    nome do arquivo de saída.
    """
    rotulo = "cliente" if kind == "clientes" else "fornecedor"
    t0 = time.time()
    s = Summary()

    extractor = _build_extractor(config)
    caps = type(extractor).capabilities
    if kind not in caps:
        from core.errors import NotSupported
        raise NotSupported(
            f"O ERP '{config.erp}' não suporta extração de {kind}.")

    log.info("Extraindo %s do ERP '%s'...", kind, config.erp)
    try:
        data = (extractor.extract_clientes() if kind == "clientes"
                else extractor.extract_fornecedores())
    finally:
        extractor.engine.dispose()   # não deixa conexão para o GC fechar

    log.info("Transformando e validando %s...", kind)
    df_validos, df_invalidos = transform_clientes(
        data.clientes, estado_fallback=config.estado_id)

    if not config.todos_clientes and "situacao" in df_validos.columns:
        before = len(df_validos)
        df_validos = df_validos[df_validos["situacao"] == "1"].reset_index(
            drop=True)
        removed = before - len(df_validos)
        if removed:
            log.info("%d %s(es) inativo(s) excluído(s) "
                     "(use 'todos os clientes' para incluir).", removed, rotulo)

    df_autorizados = transform_autorizados(
        data.autorizados, set(df_validos["codigoCliente"].astype(str)))

    path = _output_path(config, f"planilha_{kind}")
    log.info("Gerando %s ...", os.path.basename(path))
    wb = writer.build_clientes_workbook(df_validos, df_autorizados,
                                        df_invalidos)
    writer.save_workbook(wb, path)

    try:
        from validation import xlsx_validator_clientes as vc
        fn = getattr(vc, "validate_workbook", None)
        s.post_validation = fn(path) if fn else {}
    except Exception as e:
        log.warning("Validador de %s não executado: %s", kind, e)
        s.post_validation = {"ok": None, "errors": []}

    s.output_path = path
    s.counts = {
        kind: len(df_validos),
        "autorizados": len(df_autorizados),
        f"{kind}Invalidos": len(df_invalidos),
    }
    s.invalidos = len(df_invalidos)
    s.elapsed = time.time() - t0
    log.info("Concluído em %.1fs — %d %s(es) válido(s), %d inválido(s), "
             "%d autorizado(s).", s.elapsed, len(df_validos), rotulo,
             s.invalidos, len(df_autorizados))
    return s


def run_clientes(config: RunConfig) -> Summary:
    """Gera a planilha SEPARADA de clientes."""
    return _run_cadastro(config, "clientes")


def run_fornecedores(config: RunConfig) -> Summary:
    """Gera a planilha SEPARADA de fornecedores (mesmo layout de clientes)."""
    return _run_cadastro(config, "fornecedores")
