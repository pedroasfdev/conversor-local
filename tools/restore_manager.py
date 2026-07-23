# -*- coding: utf-8 -*-
"""
restore_manager.py v2 — Restauração de backups .sql (ERP Linear) para MySQL.

Uso standalone:
    python restore_manager.py "D:\\idealplus" idealplus --drop
    python restore_manager.py "D:\\idealplus\\arquivo.sql" idealplus
    Flags: --drop (dropa o banco antes) | --latin1 (charset latin1)

Uso via Flask:
    from restore_manager import restaurar_backup
    restaurar_backup(origem, banco, drop=True, log=meu_logger)

v2 (03/07/26):
- Arquivo com ERROR no stderr conta como FALHA no resumo (o --force do mysql
  retorna código 0 mesmo com INSERTs rejeitados — v1 marcava ✓ indevido)
- --max-allowed-packet=1024M no cliente + SET GLOBAL best-effort no servidor
  (dumps Linear com BLOB >64MB, ex: versao_pdvlinear.sql, estouravam o padrão)
"""

import os
import sys
import glob
import time
import shutil
import subprocess

# ---------------------------------------------------------------- config
MYSQL_BIN = (
    shutil.which("mysql")
    or r"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe"
)
MYSQL_USER = "root"
MYSQL_PASS = "super"
MYSQL_HOST = "127.0.0.1"
MYSQL_PORT = "3306"

MAX_PACKET = "1073741824"  # 1 GB — dumps Linear têm BLOBs grandes

# Desliga verificações na sessão: acelera e tolera ordem "errada" das tabelas
INIT_CMD = "SET SESSION foreign_key_checks=0, unique_checks=0"

# Avisos do mysql que não interessam no log nem contam como erro
_IGNORAR_STDERR = (
    "Using a password on the command line",
)


# ---------------------------------------------------------------- helpers
def _args_base(charset="utf8mb4"):
    return [
        MYSQL_BIN,
        f"-u{MYSQL_USER}",
        f"-p{MYSQL_PASS}",
        f"-h{MYSQL_HOST}",
        f"-P{MYSQL_PORT}",
        f"--default-character-set={charset}",
        f"--max-allowed-packet={MAX_PACKET}",
        f"--init-command={INIT_CMD}",
    ]


def _filtrar_stderr(stderr_texto, log):
    """Loga linhas relevantes do stderr e retorna quantas são ERROR de verdade."""
    erros = 0
    for linha in (stderr_texto or "").splitlines():
        linha = linha.strip()
        if not linha or any(x in linha for x in _IGNORAR_STDERR):
            continue
        log(f"  [mysql] {linha}")
        if linha.upper().startswith("ERROR"):
            erros += 1
    return erros


def _exec_sql(sql, log=print, charset="utf8mb4"):
    """Executa um comando SQL avulso (sem banco selecionado)."""
    proc = subprocess.run(
        _args_base(charset) + ["-e", sql],
        capture_output=True, text=True,
    )
    _filtrar_stderr(proc.stderr, log)
    if proc.returncode != 0:
        raise RuntimeError(f"Falha ao executar SQL: {sql[:80]}...")


def _fmt_tamanho(bytes_):
    for unidade in ("B", "KB", "MB", "GB"):
        if bytes_ < 1024 or unidade == "GB":
            return f"{bytes_:.1f} {unidade}" if unidade != "B" else f"{int(bytes_)} B"
        bytes_ /= 1024


def _ajustar_max_packet_servidor(log=print):
    """
    Best-effort: garante max_allowed_packet=1GB no servidor para esta restauração.
    (SET GLOBAL se perde no restart do MySQL — para tornar permanente, adicionar
    max_allowed_packet=1024M na seção [mysqld] do my.ini e reiniciar o serviço.)
    """
    try:
        _exec_sql(f"SET GLOBAL max_allowed_packet={MAX_PACKET};", log=log)
        log("max_allowed_packet do servidor ajustado para 1 GB (até o próximo restart)")
    except Exception:
        log("⚠ Não foi possível ajustar max_allowed_packet no servidor — "
            "arquivos com INSERTs muito grandes podem falhar")


# ---------------------------------------------------------------- API
def listar_arquivos(origem):
    """Aceita uma pasta (pega todos os .sql em ordem alfabética) ou um arquivo único."""
    if os.path.isdir(origem):
        arquivos = sorted(glob.glob(os.path.join(origem, "*.sql")))
    elif os.path.isfile(origem) and origem.lower().endswith(".sql"):
        arquivos = [origem]
    else:
        arquivos = []
    return arquivos


def criar_banco(banco, drop=False, log=print, charset="utf8mb4"):
    if drop:
        log(f"Dropando banco `{banco}` (se existir)...")
        _exec_sql(f"DROP DATABASE IF EXISTS `{banco}`;", log=log)
    log(f"Criando banco `{banco}` (se não existir)...")
    _exec_sql(
        f"CREATE DATABASE IF NOT EXISTS `{banco}` "
        f"CHARACTER SET {charset};",
        log=log,
    )


def restaurar_arquivo(banco, caminho, log=print, charset="utf8mb4"):
    """
    Restaura um único .sql fazendo streaming do arquivo para o mysql (stdin).
    Retorna a quantidade de ERROs detectados (0 = sucesso pleno).
    Obs: com --force o mysql retorna código 0 mesmo rejeitando INSERTs —
    por isso o critério de falha é ERROR no stderr, não o returncode.
    """
    tamanho = os.path.getsize(caminho)
    nome = os.path.basename(caminho)
    log(f"→ {nome} ({_fmt_tamanho(tamanho)})...")
    inicio = time.time()

    args = _args_base(charset) + ["--force", "--binary-mode", banco]
    with open(caminho, "rb") as f:
        proc = subprocess.Popen(
            args, stdin=f,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        _, stderr = proc.communicate()

    erros = _filtrar_stderr(
        (stderr or b"").decode("utf-8", errors="replace"), log
    )
    dur = time.time() - inicio

    if proc.returncode != 0:
        log(f"  ✗ {nome} terminou com código {proc.returncode} em {dur:.1f}s")
        return max(erros, 1)
    if erros:
        log(f"  ✗ {nome} concluiu em {dur:.1f}s porém com {erros} ERRO(s) — "
            f"dados possivelmente incompletos")
        return erros
    log(f"  ✓ {nome} concluído em {dur:.1f}s")
    return 0


def restaurar_backup(origem, banco, drop=False, charset="utf8mb4", log=print):
    """
    Fluxo completo: valida origem → ajusta max_packet → cria banco →
    restaura cada .sql → resumo. Retorna dict com o resumo.
    """
    if not os.path.exists(MYSQL_BIN):
        raise RuntimeError(
            f"mysql.exe não encontrado ({MYSQL_BIN}). "
            "Ajuste MYSQL_BIN no restore_manager.py."
        )

    arquivos = listar_arquivos(origem)
    if not arquivos:
        raise RuntimeError(f"Nenhum arquivo .sql encontrado em: {origem}")

    total_bytes = sum(os.path.getsize(a) for a in arquivos)
    log("=" * 60)
    log(f"Restauração Linear → banco `{banco}`")
    log(f"Origem: {origem}")
    log(f"{len(arquivos)} arquivo(s), total {_fmt_tamanho(total_bytes)}")
    log("=" * 60)

    _ajustar_max_packet_servidor(log=log)
    criar_banco(banco, drop=drop, log=log, charset=charset)

    inicio = time.time()
    ok = 0
    falhas = []  # lista de (nome, qtd_erros)
    for arq in arquivos:
        erros = restaurar_arquivo(banco, arq, log=log, charset=charset)
        if erros == 0:
            ok += 1
        else:
            falhas.append((os.path.basename(arq), erros))

    dur = time.time() - inicio

    # Contagem final de tabelas — confirmação rápida de que deu certo
    proc = subprocess.run(
        _args_base(charset) + [
            "-N", "-e",
            f"SELECT COUNT(*) FROM information_schema.tables "
            f"WHERE table_schema='{banco}';",
        ],
        capture_output=True, text=True,
    )
    qtd_tabelas = (proc.stdout or "0").strip()

    log("=" * 60)
    log(f"Concluído em {dur:.1f}s — {ok}/{len(arquivos)} arquivo(s) OK, "
        f"{qtd_tabelas} tabela(s) no banco `{banco}`")
    if falhas:
        log(f"⚠ {len(falhas)} ARQUIVO(S) COM ERRO — verificar antes de usar o banco:")
        for nome, erros in falhas:
            log(f"    ✗ {nome} ({erros} erro(s))")
        log("  Para re-restaurar um arquivo específico (SEM --drop!):")
        log(f'    python restore_manager.py "<pasta>\\<arquivo>.sql" {banco}')
    log("=" * 60)

    return {
        "banco": banco,
        "arquivos_total": len(arquivos),
        "arquivos_ok": ok,
        "falhas": [{"arquivo": n, "erros": e} for n, e in falhas],
        "tabelas": qtd_tabelas,
        "duracao_seg": round(dur, 1),
    }


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    origem_cli = sys.argv[1]
    banco_cli = sys.argv[2]
    drop_cli = "--drop" in sys.argv
    charset_cli = "latin1" if "--latin1" in sys.argv else "utf8mb4"
    resumo = restaurar_backup(origem_cli, banco_cli, drop=drop_cli, charset=charset_cli)
    sys.exit(1 if resumo["falhas"] else 0)
