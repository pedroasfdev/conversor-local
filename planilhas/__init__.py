# -*- coding: utf-8 -*-
"""
Módulo de manipulação em massa de planilhas.

Segunda página do conversor (/planilhas), independente do fluxo de
geração ERP → NovoAvanço. Pensado para uso recorrente em migração de
dados: subir planilhas, inspecionar e aplicar operações em lote.

Camadas:
    loader.py       leitura/detecção (xlsx, xls, csv, ods) com pandas
    store.py        datasets em memória, com TTL
    operations/     registro plugável de operações (v1: substituição por ID)
    history.py      log de auditoria em SQLite
    routes.py       blueprint Flask (JSON in/out + SSE, igual ao app principal)
"""
