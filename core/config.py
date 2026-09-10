# -*- coding: utf-8 -*-
"""
RunConfig: toda a configuração de uma execução, explícita e injetada.
Substitui o uso de os.environ como canal de comunicação entre camadas.
"""
from dataclasses import dataclass, field


@dataclass
class RunConfig:
    # Conexão: dbtype (postgresql|mysql|sqlserver|firebird|oracle|sqlite),
    # host, port, database, user, password (+ database_fiscal p/ GEDOOR)
    connection: dict = field(default_factory=dict)

    # ERP: "generic" (SQL por aba) ou um dos registrados (linear, xkey, ...)
    erp: str = "generic"

    # Modo genérico: SQL por aba de produtos, SQL de clientes e SQL de
    # fornecedores (mesmo layout de planilha, arquivos separados)
    queries: dict = field(default_factory=dict)          # {aba: sql}
    clientes_query: str = ""
    fornecedores_query: str = ""

    # Parâmetros de negócio
    numero_loja: int = 1
    estado_id: str = "MG"
    filtro_ativo: str = "loja_selecionada"   # Linear multi-loja

    # Flags de execução
    todos_produtos: bool = False    # incluir inativos
    todos_estoques: bool = False    # manter estoque negativo
    todos_clientes: bool = False    # incluir clientes inativos
    remap_pesaveis: bool = False    # pós-processamento código -> EAN (balança)
    strict: bool = True             # erros críticos de validação bloqueiam

    # Saída (não usar "output" — é o nome do pacote do writer)
    output_dir: str = "saida"

    @classmethod
    def from_dict(cls, d: dict) -> "RunConfig":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})
