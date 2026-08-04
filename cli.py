# -*- coding: utf-8 -*-
"""
CLI do Conversor Avançado.

Exemplos:
  python cli.py --erp linear --dbtype mysql --host localhost --database cliente \
      --user root --password super --numero-loja 1 --estado MG
  python cli.py --erp linear ... --clientes
  python cli.py --erp generic ... --queries-json perfil.json --fornecedores
  python cli.py --erp generic --dbtype sqlite --database demo.db \
      --queries-json perfil_queries.json --remap-pesaveis
"""
import argparse
import json
import logging
import sys

from core.config import RunConfig
from core.errors import ConversionError


def main():
    p = argparse.ArgumentParser(description="Conversor ERP -> NovoAvanço")
    p.add_argument("--erp", default="generic")
    p.add_argument("--dbtype", required=True)
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", default=None)
    p.add_argument("--database", required=True)
    p.add_argument("--database-fiscal", default=None, help="GEDOOR: .FDB fiscal")
    p.add_argument("--user", default="")
    p.add_argument("--password", default="")
    p.add_argument("--numero-loja", type=int, default=1)
    p.add_argument("--estado", default="MG")
    p.add_argument("--filtro-ativo", default="loja_selecionada")
    p.add_argument("--queries-json", default=None,
                   help="JSON {aba: sql} p/ modo genérico "
                        "(+ chaves clientes e fornecedores)")
    p.add_argument("--clientes", action="store_true",
                   help="gera a planilha SEPARADA de clientes")
    p.add_argument("--fornecedores", action="store_true",
                   help="gera a planilha SEPARADA de fornecedores "
                        "(mesmo layout de clientes)")
    p.add_argument("--remap-pesaveis", action="store_true")
    p.add_argument("--todos-produtos", action="store_true")
    p.add_argument("--todos-estoques", action="store_true")
    p.add_argument("--todos-clientes", action="store_true")
    p.add_argument("--no-strict", action="store_true",
                   help="não bloquear geração em erro crítico")
    p.add_argument("--output-dir", default="saida")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    queries, clientes_query, fornecedores_query = {}, "", ""
    if args.queries_json:
        with open(args.queries_json, encoding="utf-8") as f:
            data = json.load(f)
        clientes_query = data.pop("clientes", "")
        fornecedores_query = data.pop("fornecedores", "")
        queries = data

    connection = {"dbtype": args.dbtype, "host": args.host, "port": args.port,
                  "database": args.database, "user": args.user,
                  "password": args.password}
    if args.database_fiscal:
        connection["database_fiscal"] = args.database_fiscal

    config = RunConfig(
        connection=connection, erp=args.erp, queries=queries,
        clientes_query=clientes_query, fornecedores_query=fornecedores_query,
        numero_loja=args.numero_loja,
        estado_id=args.estado.upper()[:2], filtro_ativo=args.filtro_ativo,
        todos_produtos=args.todos_produtos, todos_estoques=args.todos_estoques,
        todos_clientes=args.todos_clientes, remap_pesaveis=args.remap_pesaveis,
        strict=not args.no_strict, output_dir=args.output_dir,
    )

    from core import pipeline
    try:
        if args.clientes and args.fornecedores:
            print("\nERRO: use --clientes OU --fornecedores, não os dois "
                  "(cada um gera um arquivo).", file=sys.stderr)
            sys.exit(1)
        if args.clientes:
            summary = pipeline.run_clientes(config)
        elif args.fornecedores:
            summary = pipeline.run_fornecedores(config)
        else:
            summary = pipeline.run_produtos(config)
    except ConversionError as e:
        print(f"\nERRO: {e}", file=sys.stderr)
        sys.exit(1)

    print("\nRESUMO:", json.dumps(summary.to_dict(), ensure_ascii=False,
                                  indent=2))
    sys.exit(0 if summary.ok else 2)


if __name__ == "__main__":
    main()
