# DOCUMENTAÇÃO TÉCNICA — Conversor Avançado

> Documento de referência para manutenção e ajustes. Junto com o
> [README.md](README.md) deve ser suficiente para entender o projeto inteiro sem
> ler todo o código. Complementos: [PLANO_REFATORACAO.md](PLANO_REFATORACAO.md)
> (o *porquê* de cada decisão arquitetural) e [PENDENCIAS.md](PENDENCIAS.md) (o
> que falta fazer).

**Índice**

1. [Contexto e domínio](#1-contexto-e-domínio)
2. [Arquitetura e fluxo de dados](#2-arquitetura-e-fluxo-de-dados)
3. [`core/schema.py` — a fonte única de verdade](#3-coreschemapy--a-fonte-única-de-verdade)
4. [`core/` — módulos de infraestrutura](#4-core--módulos-de-infraestrutura)
5. [`erps/` — contrato e extractors](#5-erps--contrato-e-extractors)
6. [`transforms/` — normalização por aba](#6-transforms--normalização-por-aba)
7. [Remap de pesáveis (algoritmo detalhado)](#7-remap-de-pesáveis-algoritmo-detalhado)
8. [`validation/` — as duas camadas](#8-validation--as-duas-camadas)
9. [`output/writer.py` — geração do .xlsx](#9-outputwriterpy--geração-do-xlsx)
10. [`app.py` — interface web e API](#10-apppy--interface-web-e-api)
11. [`cli.py` — linha de comando](#11-clipy--linha-de-comando)
12. [Perfis por cliente e o roadmap "perfil por banco + ajuste por cliente"](#12-perfis-por-cliente-e-o-roadmap-perfil-por-banco--ajuste-por-cliente)
13. [Testes](#13-testes)
14. [Armadilhas conhecidas e pontos de atenção](#14-armadilhas-conhecidas-e-pontos-de-atenção)
15. [Receitas de manutenção](#15-receitas-de-manutenção)
16. [Ambiente e dependências](#16-ambiente-e-dependências)

---

## 1. Contexto e domínio

### O problema

Quando um cliente migra para o **NovoAvanço** (ERP da Avanço), o cadastro dele
está no banco do ERP antigo — que pode ser qualquer um: Linear, XKEY, GWPDV04,
SIG, GEDOOR, Apollo… O importador do NovoAvanço aceita **planilhas Excel com
layout fixo**. Este projeto lê o banco de origem e produz essas planilhas já
validadas.

O valor do projeto não está no "ler banco e escrever Excel" — está no
**conhecimento acumulado de cada ERP** (onde fica o preço, como identificar
produto de balança, como derivar CST/alíquota) e nas **regras do importador**
(vírgula como separador decimal, descrição em CAIXA ALTA sem acento, NCM com 8
dígitos, EAN único na planilha…). Errar essas regras significa a planilha não
importar e a implantação atrasar.

### Duas planilhas, arquivos separados

| Arquivo | Prefixo do nome | Abas |
|---|---|---|
| Produtos | `planilha_produtos_<YYYYmmdd_HHMMSS>.xlsx` | 5 fixas + `codigosAlterados` + `itensInvalidos` |
| Clientes | `planilha_clientes_<YYYYmmdd_HHMMSS>.xlsx` | `clientes` + `autorizados` + `clientesInvalidos` |

Ambos vão para `saida/` (configurável por `RunConfig.output_dir`; a pasta se
chama `saida` porque `output` já é o nome do pacote Python do writer).

### Vocabulário do domínio

| Termo | Significado |
|---|---|
| **aba** | uma planilha do arquivo Excel; cada aba tem colunas e obrigatórias próprias |
| **produto pesável / de balança** | vendido por peso; a balança imprime uma etiqueta cujo código de barras é curto (`< 6` dígitos) e funciona como o código do produto no PDV |
| **EAN sintético / interno** | quando o produto não tem código de barras real, usa-se o próprio `codigoProduto` como EAN |
| **EAN principal** | o EAN "oficial" do produto; exatamente um por produto |
| **CST** | Código de Situação Tributária. ICMS: `00`, `20`, `40`, `41`, `60`, `10`/`70` (ST). PIS/COFINS: `01` = tributado com alíquota, `07`/`04`… = sem alíquota |
| **CSOSN** | CST do Simples Nacional (ex.: `400`), sai no mesmo campo `cstIcms` |
| **regime** | 1 Simples, 2 Lucro Presumido, 3 Lucro Real, 4 MEI |
| **remap de pesáveis** | pós-processamento que troca o `codigoProduto` do pesável pelo EAN curto |
| **capability** | capacidade declarada por um extractor: `"produtos"` e/ou `"clientes"` |
| **perfil** | JSON com conexão + SQL + opções de um cliente específico |
| **modo genérico** | o usuário escreve o SQL de cada aba, em vez de usar um extractor dedicado |

---

## 2. Arquitetura e fluxo de dados

### Princípios (herdados do PLANO_REFATORACAO)

1. **Contrato formal de extração** — `Extractor` (ABC) + `RawData` (dataclass).
   Chave errada quebra na hora, não três camadas depois. Extractor declara
   `capabilities`, então a UI sabe **antes de rodar** se aquele ERP suporta
   clientes (fim dos no-ops silenciosos do projeto antigo).
2. **Uma fonte única de verdade** — `core/schema.py` dirige transformação,
   validação e escrita. Regex e formato declarados uma vez só.
3. **Configuração injetada** — `RunConfig` percorre o pipeline; nada de
   `os.environ` como canal entre camadas.
4. **Pipeline importado, não subprocesso** — a web roda `core/pipeline` numa
   thread e captura o log por `logging.Handler` → `queue` → SSE.
5. **Genérico e dedicado no mesmo pipeline** — ERP novo começa genérico
   (produtivo já com validação completa) e é *promovido* a extractor dedicado
   quando as regras estabilizam.
6. **Nada é descartado em silêncio** — registro rejeitado vai para uma aba
   própria com o motivo.

### Fluxo — planilha de produtos (`pipeline.run_produtos`)

```
RunConfig
   │
   ├─ registry.get(config.erp) ──► classe do extractor
   ├─ db.make_engine(config.connection) ──► engine SQLAlchemy
   │
   ▼
extractor.extract_produtos() ──► RawData(produtos, eans, precos,
   │                                     classificacao, fiscais,
   │                                     codigos_alterados)
   │   (RawData.__post_init__ canoniza aliases de coluna)
   ▼
transforms:
   dados          → (df_dados, df_itens_invalidos)   ← inválidos com `motivo`
   agrupamentoEan → transform_eans
   precos         → transform_precos(config)
   classificacao  → transform_classificacao
   fiscais        → transform_fiscais(config)
   │
   ▼
coerência entre abas: remove das 4 abas satélites as linhas cujo
codigoProduto não está na aba `dados` (loga a quantidade)
   │
   ▼
[opcional] remap de pesáveis → concatena em `codigosAlterados`
   │
   ▼
validation.rules.validate_frames(frames) → (errors, warnings)
   │   errors + config.strict=True  →  raise ValidationFailed  (nada é gerado)
   ▼
output.writer.build_produtos_workbook(frames, alterados, invalidos) → .xlsx
   │
   ▼
validation.xlsx_validator.validate_workbook(path)  (validador oficial)
   │
   ▼
Summary(ok, output_path, counts, invalidos, alterados, errors, warnings,
        post_validation, elapsed)
```

### Fluxo — planilha de clientes (`pipeline.run_clientes`)

```
RunConfig → extractor
   │  se "clientes" ∉ capabilities → raise NotSupported
   ▼
extractor.extract_clientes() → ClientesData(clientes, autorizados)
   ▼
transform_clientes(estado_fallback=config.estado_id) → (validos, invalidos)
   ▼
se não config.todos_clientes → mantém apenas situacao == "1"
   ▼
transform_autorizados(autorizados, codigos_validos)
   ▼
writer.build_clientes_workbook → .xlsx
   ▼
tentativa de validação pós-geração (ver §14, item 1)
   ▼
Summary(counts={clientes, autorizados, clientesInvalidos}, ...)
```

### `Summary` (`core/pipeline.py`)

```python
@dataclass
class Summary:
    ok: bool                # False quando houve erro crítico de validação
    output_path: str
    counts: dict            # linhas por aba
    invalidos: int
    alterados: int
    errors: list            # mensagens "[CRÍTICO] ..."
    warnings: list          # mensagens "[AVISO] ..."
    post_validation: dict   # {"ok":bool|None, "summary":..., "errors":[...]}
    elapsed: float
    def to_dict(self) -> dict   # + "filename"; é o payload do SSE/CLI
```

---

## 3. `core/schema.py` — a fonte única de verdade

**Arquivo sem lógica: só dados.** Quem consome: `transforms/*`,
`validation/rules.py`, `output/writer.py`, `core/suggest.py`, `app.py` (para
montar a interface) e os extractors (para constantes como `EAN_CURTO_MAX`).

### Planilha de produtos — colunas por aba (`SHEETS`)

**`dados`** (32 colunas, na ordem):
`codigoProduto`, `eanTributavel`, `codigoAlternativo`, `descricao`,
`descricaoResumida`, `descricaoExpandida`, `bloqueadoVenda`, `unidadeVenda`,
`marca`, `tipoPesoVariavel`, `vendaFracionada`, `composto`, `quantidadeMaxima`,
`quantidadeMinima`, `idConcentrador`, `etiquetaGondola`, `etiquetaSeguranca`,
`fatorConversao`, `fatorConversaoEntrada`, `consultaRapida`,
`unidadeMedidaTributavel`, `codigoAnp`, `pesoKg`, `origemNacionalidade`, `cest`,
`ncm`, `incidePisCofins`, `pisCstSaida`, `pisAliquota`, `cofinsCstSaida`,
`cofinsAliquota`, `cofinsAliquotaReais`.

**`agrupamentoEan`**: `codigoProduto`, `ean`, `principal`, `fator`, `precoVenda`.

**`precos`**: `numeroDaLoja`, `codigoProduto`, `valorVendaVarejo`, `valorCusto`,
`valorPmz`, `estoque`.

**`classificacaoMercadologica`**: `codigoProduto`, `departamento`, `categoria`,
`subcategoria`, `segmento`, `subsegmento`.

**`dadosFiscaisEstaduais`**: `loja`, `codigoProduto`, `estadoId`, `tributacao`,
`aliquotaOriginal`, `aliquotaEfetiva`, `reducao`, `aliquotaIBPTFederal`,
`aliquotaIBPTEstadual`, `cstIcms`, `codigoBeneficioFiscal`, `aliquotaFCPICMS`,
`aliquotaADRem`, `codigoAnp`, `pesoKg`, `codigoMotivoDesoneracao`,
`aliquotaDesoneracao`.

### Obrigatórias (`REQUIRED`)

- `dados` (22): `codigoProduto`, `eanTributavel`, as 3 descrições,
  `bloqueadoVenda`, `unidadeVenda`, `tipoPesoVariavel`, `vendaFracionada`,
  `quantidadeMaxima`, `quantidadeMinima`, `fatorConversao`,
  `fatorConversaoEntrada`, `consultaRapida`, `unidadeMedidaTributavel`,
  `origemNacionalidade`, `cest`, `ncm`, `pisCstSaida`, `pisAliquota`,
  `cofinsCstSaida`, `cofinsAliquota`.
- `agrupamentoEan`: `codigoProduto`, `ean`, `principal`.
- `precos`: `numeroDaLoja`, `codigoProduto`, `valorVendaVarejo`.
- `classificacaoMercadologica`: todas as 6.
- `dadosFiscaisEstaduais`: `loja`, `codigoProduto`, `estadoId`, `cstIcms`.

> "Obrigatória" aqui tem dois efeitos: destaque de cor no cabeçalho do Excel
> (`_REQUIRED_FILL`) e checagem no preview/extractor genérico. A validação de
> conteúdo linha a linha fica em `validation/rules.py`.

### Aliases aceitos (`ALIASES`)

Variações históricas → nome canônico. Aplicados por `canonicalize_columns(df)`
(chamado no `RawData.__post_init__`, em cada `transform_*` e no preview):

`unidadeTributavel`→`unidadeMedidaTributavel` · `cofinsCst`→`cofinsCstSaida` ·
`valorPMZ`→`valorPmz` · `cstICMS`→`cstIcms` · `aliquotaFCPIcms`→`aliquotaFCPICMS`.

### Tipos de coluna (dirigem a formatação no Excel)

| Conjunto | Efeito | Membros |
|---|---|---|
| `TEXT_COLUMNS` | célula com `number_format="@"` — preserva zero à esquerda e evita notação científica | `codigoProduto`, `eanTributavel`, `codigoAlternativo`, `idConcentrador`, `codigoAnp`, `cest`, `ncm`, `ean`, `cstIcms`, `estadoId`, `codigoBeneficioFiscal`, `codigoMotivoDesoneracao`, `numeroDaLoja`, `loja`, `origemNacionalidade` |
| `DECIMAL_COMMA_COLUMNS` | valor formatado `0000,00` (vírgula) pelos transforms | `pesoKg`, `pisAliquota`, `cofinsAliquota`, `cofinsAliquotaReais`, `valorVendaVarejo`, `valorCusto`, `valorPmz`, `estoque`, `aliquotaOriginal`, `aliquotaEfetiva`, `reducao`, `aliquotaIBPTFederal`, `aliquotaIBPTEstadual`, `aliquotaFCPICMS`, `aliquotaADRem`, `aliquotaDesoneracao`, `precoVenda` |
| `BOOLEAN_COLUMNS` | aceitam `true/false/S/N/1/0` na origem, saem `true`/`false` | `bloqueadoVenda`, `tipoPesoVariavel`, `vendaFracionada`, `composto`, `etiquetaGondola`, `etiquetaSeguranca`, `consultaRapida`, `incidePisCofins`, `principal` |
| `GENERAL_INT_COLUMNS` | gravadas como inteiro (formato *General*, sem zero à esquerda) | `pisCstSaida`, `cofinsCstSaida` |
| `UPPER_COLUMNS` | pedem CAIXA ALTA (usado pelo gerador de SELECT e transforms) | descrições, unidades e os 5 níveis mercadológicos |

### Defaults (`DEFAULTS`)

`bloqueadoVenda=false` · `quantidadeMaxima=9999` · `quantidadeMinima=0` ·
`etiquetaGondola=true` · `etiquetaSeguranca=false` · `fatorConversao=1` ·
`consultaRapida=true` · `origemNacionalidade=0` · `fator=1` · `marca=Local` ·
`unidadeVenda=UN` · `unidadeMedidaTributavel=UN`.

### Regras de conteúdo

```python
DESC_ALLOWED_RE = r"[^A-Z0-9 \|?~=:!.\-\(\)\/\+\*\_\%\$\@]"  # o que REMOVER
DESC_MAX = 140          DESC_RESUMIDA_MAX = 40
NCM_LEN = 8             CEST_LEN = 7            ANP_LEN = 9
FATOR_MAX = 999         VALID_ORIGEM = {"0".."8"}
CST_ZERA_ALIQUOTA = ("40", "41", "60")   # alíquota deve sair 0,00
CST_EXIGE_ALIQUOTA = ("00", "20")        # alíquota obrigatória
CST_ST_PARA_60     = ("10", "70")        # convertidos para 60 (ST)
EAN_CURTO_MAX = 6                        # < 6 dígitos = código interno/balança
```

### Abas condicionais

| Constante | Aba | Colunas |
|---|---|---|
| `SHEET_ALTERADOS` | `codigosAlterados` | `codigoOriginal`, `novoCodigoProduto`, `descricao` |
| `SHEET_ITENS_INVALIDOS` | `itensInvalidos` | `codigoProduto`, `descricao`, `descricaoResumida`, `eanTributavel`, `motivo` |
| `SHEET_AUTORIZADOS` | `autorizados` | `codigoCliente`, `nome`, `cpfCnpj`, `parentesco`, `bloqueado`, `identidade`, `senha` |
| `SHEET_CLIENTES_INVALIDOS` | `clientesInvalidos` | `codigoCliente`, `tipoPessoa`, `cpfCnpj`, `nomeRazaoSocial`, `nome`, `motivoRejeicao` |

### Planilha de clientes

`CLIENTES_COLUMNS` (34): `codigoCliente`, `tipoPessoa`, `cpfCnpj`, `regime`,
`im`, `ie`, `nomeRazaoSocial`, `nome`, `bloqueado`, `situacao`, `limiteCompra`,
`email`, `telefoneCelular`, `telefoneComercial`, `telefoneFixo`,
`identificadorSexo`, `ramoAtividade`, `dataNascimento`, `dataInclusao`,
`dataPrimeiraCompra`, `dataUltimaCompra`, `observacao`, `perfilClienteId`,
`perfilClienteDescricao`, `clubeDescontoId`, `cep`, `logradouro`, `numero`,
`complemento`, `bairro`, `cidade`, `cidadeIbge`, `estado`, `pais`.

- `CLIENTES_REQUIRED` = `codigoCliente`, `tipoPessoa`, `nomeRazaoSocial`.
- `CLIENTES_DECIMAL_COMMA_COLUMNS` = `{limiteCompra}`; todo o resto é texto.
- Fallbacks: `EMAIL_FALLBACK = "naotemcadastrado@gmail.com"`,
  `TELEFONE_FALLBACK = "31999999999"`; `UFS_BR` com as 27 siglas.

### SQL de exemplo

`SAMPLE_SQL` (dict aba → SQL) e `CLIENTES_SAMPLE_SQL` alimentam as textareas da
interface e servem de base para o modo genérico. O `smoke_test.py` usa
`SAMPLE_SQL` praticamente sem alteração contra um SQLite de demonstração — ou
seja, os nomes de tabela/coluna do exemplo (`produtos`, `produto_eans`,
`precos`, `classificacao`, `fiscal_estadual`) correspondem a esse banco fake.

---

## 4. `core/` — módulos de infraestrutura

### `core/config.py` — `RunConfig`

Dataclass única de configuração de uma execução:

| Campo | Default | Para que serve |
|---|---|---|
| `connection` | `{}` | `dbtype`, `host`, `port`, `database`, `user`, `password` (+ `database_fiscal` no GEDOOR) |
| `erp` | `"generic"` | nome registrado do extractor |
| `queries` | `{}` | modo genérico: `{aba: sql}` |
| `clientes_query` | `""` | modo genérico: SQL da planilha de clientes |
| `numero_loja` | `1` | preenche `numeroDaLoja`/`loja`; parâmetro `:numero_loja` no Linear |
| `estado_id` | `"MG"` | UF de `dadosFiscaisEstaduais`, fallback de UF de cliente, coluna da TRIICMS no GEDOOR, filtro de regra ICMS no XKEY |
| `filtro_ativo` | `"loja_selecionada"` | só Linear: `loja_selecionada` \| `pelo_menos_uma_loja` \| `todas_as_lojas` \| `todos` |
| `todos_produtos` | `False` | inclui inativos (no Linear equivale a `filtro_ativo="todos"`) |
| `todos_estoques` | `False` | `False` zera estoque negativo |
| `todos_clientes` | `False` | `False` mantém só `situacao == "1"` |
| `remap_pesaveis` | `False` | liga o pós-processamento de balança |
| `strict` | `True` | erro crítico de validação bloqueia a geração |
| `output_dir` | `"saida"` | pasta de saída |

`RunConfig.from_dict(d)` ignora chaves desconhecidas.

### `core/errors.py`

```
ConversionError            (base)
├── ConnectionFailed       tipo de banco não suportado / falha de conexão
├── ExtractionError        ERP desconhecido; consulta sem coluna obrigatória; SQL vazio
├── NotSupported           capability ausente (ex.: clientes num ERP que não tem)
├── SqlNotAllowed          guarda de SQL rejeitou (não-SELECT ou múltiplos comandos)
└── ValidationFailed       tem .errors e .warnings; levantada quando strict=True
```

### `core/db.py` — camada única de banco

**URLs e drivers** (`build_url`, `make_engine`):

| `dbtype` | URL | Porta default | `connect_args` |
|---|---|---|---|
| `postgresql` | `postgresql+psycopg2` ou `+pg8000` (fallback automático) | 5432 | `connect_timeout=5` (psycopg2) / `timeout=5` (pg8000) |
| `mysql` | `mysql+pymysql` com `charset=utf8mb4` | 3306 | `connect_timeout=5` |
| `sqlserver` | `mssql+pymssql` | 1433 | `login_timeout=5`, `timeout=60` |
| `firebird` | `firebird+firebird` ou `+fdb`, via `URL.create` (preserva o caminho do `.FDB` com espaços/contrabarra) | 3050 | — |
| `sqlite` | `sqlite:///<arquivo>` | — | — |

Sempre com `pool_pre_ping=True`. `dbtype` desconhecido → `ConnectionFailed`.

`test_connection(cfg) -> {"ok":bool, "message":str}` — o probe é
`SELECT 1 FROM RDB$DATABASE` no Firebird (que não aceita `SELECT` sem `FROM`) e
`SELECT 1` nos demais.

**Guarda de SQL** — `ensure_select(sql)`:

- exige que a consulta comece com `SELECT` ou `WITH` (comentários `--` iniciais
  são tolerados);
- rejeita mais de um comando (`;` no meio; um `;` final é aceito);
- levanta `SqlNotAllowed`. Aplicada por **todas** as funções de execução, ou
  seja, por preview, sandbox e modo genérico.

**Execução**:

| Função | Retorno | Notas |
|---|---|---|
| `run_query_df(engine, sql, params=None, chunksize=50_000)` | `DataFrame` | usa `execution_options(yield_per=...)` + `result.partitions()` — não materializa o resultado duas vezes |
| `run_query_rows(engine, sql, limit=None)` | `(cols, list[dict])` | usado pelo sandbox |
| `run_query_preview(engine, sql, preview_limit=20)` | `(cols, preview, total)` | uma única execução: conta **todas** as linhas e guarda as primeiras 20 |

**Introspecção** (só metadados de catálogo, nunca varre dados):

- `inspect_tables(engine)` → `{ok, dialect, tables:[{schema, table, approx_rows, likely_log}]}`.
  Contagem aproximada por dialeto: `pg_class.reltuples` (PostgreSQL),
  `information_schema.tables.table_rows` (MySQL), `sys.partitions` (SQL Server);
  outros dialetos ficam sem contagem. Schemas de sistema são filtrados.
  `likely_log=True` quando o nome contém `log`, `audit`, `histor`, `xml`, `nfe`,
  `sefaz`, `evento`, `fila`, `tmp`, `backup`, `movimento`, `lancamento`… — serve
  para o usuário ignorar tabelas gigantes que não interessam.
- `inspect_columns(engine, table, schema_name=None)` → `{ok, columns:[{name, type, nullable, pk}]}`.
- `sample_table(engine, table, schema_name=None, limit=20)` → 20 linhas com
  `TOP` (SQL Server) / `FIRST` (Firebird) / `LIMIT` (resto); identificadores são
  quotados pelo dialeto.
- `norm_ident(s)` → minúsculas, sem acento, só alfanumérico (casamento de nomes
  de coluna acento-insensível).

### `core/suggest.py` — gerador de rascunho de SELECT

`suggest_select(sheet, source_columns, table="t", schema_name=None)` →
`{ok, sql, matched, unmatched}`.

Para cada coluna de **destino** da aba (ou de `CLIENTES_COLUMNS` quando
`sheet == "clientes"`):

1. tenta casar pelo próprio nome, via `norm_ident`;
2. senão tenta os sinônimos de `erps/synonyms.py`;
3. se casou e a coluna está em `UPPER_COLUMNS`, envolve em `UPPER(...)`;
4. se não casou, usa o `DEFAULTS` como placeholder (ou `''`/`NULL`) e anexa o
   comentário `-- AJUSTAR (obrigatória)` ou `-- ajustar/opcional`.

`erps/synonyms.py` é **dado, não código**: para melhorar o auto-map de um ERP
novo, basta acrescentar sinônimos lá (ex.: `"estoque": [..., "qatu"]`).

### `core/pipeline.py`

Além de `run_produtos` / `run_clientes` (§2) e `Summary`:

- `_build_extractor(config)` = `registry.get(config.erp)(db.make_engine(config.connection), config)`.
- `_output_path(config, prefix)` = `<output_dir>/<prefix>_<timestamp>.xlsx` (cria a pasta).
- `_post_validate_produtos(path)` — o validador oficial **nunca derruba** a
  geração: exceção nele vira `{"ok": None, ...}` + aviso no log.
- O progresso sai pelo logger `"pipeline"`; cada extractor loga em
  `"erp.<name>"`. A web adiciona um handler nesses loggers (§10).

---

## 5. `erps/` — contrato e extractors

### `erps/base.py` — o contrato

```python
@dataclass
class RawData:                     # PRODUTOS
    produtos: DataFrame            # → aba dados
    eans: DataFrame                # → aba agrupamentoEan
    precos: DataFrame              # → aba precos
    classificacao: DataFrame       # → aba classificacaoMercadologica
    fiscais: DataFrame             # → aba dadosFiscaisEstaduais
    codigos_alterados: DataFrame = <vazio com COLS_ALTERADOS>
    # __post_init__ aplica schema.canonicalize_columns nos 5 frames

@dataclass
class ClientesData:
    clientes: DataFrame
    autorizados: DataFrame = <vazio com COLS_AUTORIZADOS>

class Extractor(ABC):
    name: str            # identificador (ex.: "linear")
    label: str           # rótulo na interface
    dbtypes: tuple       # tipos de banco aceitos (informativo p/ a UI)
    capabilities: frozenset = frozenset({"produtos"})

    def __init__(self, engine, config: RunConfig, logger=None)
    def q(self, sql, params=None, engine=None) -> DataFrame   # helper de SELECT
    @abstractmethod
    def extract_produtos(self) -> RawData
    def extract_clientes(self) -> ClientesData      # default: NotSupported
    @classmethod
    def info(cls) -> dict     # {name, label, dbtypes, capabilities}
```

**Regra de ouro do extractor: devolver DataFrames com as colunas já no nome de
DESTINO do NovoAvanço.** O mapeamento origem→destino é responsabilidade do
extractor (no SQL ou em pandas); normalização de formato é responsabilidade dos
transforms.

### `erps/registry.py`

- `@register` na classe → indexa por `cls.name` (erro se `name` vazio).
- `get(name)` → classe, ou `ExtractionError` listando os registrados.
- `all_infos()` → lista para a UI, com o genérico primeiro e o resto em ordem
  alfabética de `label`.
- `_load_builtin()` importa **todos** os módulos de `erps/` (via `pkgutil`) uma
  única vez, pulando `base`, `registry` e `synonyms`. É por isso que adicionar um
  ERP = criar um arquivo.

### `erps/generic.py` — `GenericExtractor`

`name="generic"` · aceita os 5 dialetos · `capabilities={"produtos","clientes"}`.

- Mapeia aba → campo do `RawData`
  (`dados→produtos`, `agrupamentoEan→eans`, `precos→precos`,
  `classificacaoMercadologica→classificacao`, `dadosFiscaisEstaduais→fiscais`).
- Para cada aba: SQL vazio → `ExtractionError`; executa, canoniza aliases e
  **exige as colunas obrigatórias daquela aba** — faltando alguma,
  `ExtractionError` com a lista. Loga a contagem por aba.
- `extract_clientes()`: mesma lógica com `config.clientes_query` e
  `CLIENTES_REQUIRED`.

### `erps/linear.py` — `LinearExtractor` (MySQL)

`capabilities={"produtos","clientes"}`. É o extractor com mais regra de negócio.

**Tabelas**: `es1p` (produto/código de barras), `es1` (produto × empresa: ativo,
preços, estoque, tributação), `es1a` (EANs alternativos), `st_piscofins`,
`st_familia`/`st_departamento`/`st_secao` (hierarquia), `icms`, `empresa`, `cg1`
(clientes), `cg1_tel` (autorizados).

**Identificação de balança** (`_is_balanca`): `es1_pesavel=1` **ou**
`es1_balanca=1` **ou** descrição começando com `FLV`, **e** `es1_codbarra` com
menos de 6 dígitos. A conversão é `bool(int(str(v)))` de propósito: drivers MySQL
devolvem TINYINT como string e `bool("0")` seria `True`.

**Resolução de `codigoProduto`** (`_resolve_codigos`), em ordem:

1. balança → `codigoProduto = int(es1_codbarra)`;
2. produto normal sem conflito → `codigoProduto = es1_cod`;
3. produto normal cujo `es1_cod` coincide com um código de balança → recebe o
   próximo código livre acima do `MAX` e entra em `codigos_alterados`.

O universo de códigos para calcular o `MAX` vem de `_extract_todos_codigos()`:
`SELECT DISTINCT es1_cod FROM es1 WHERE es1_ativo = 1` — **sem** filtro de loja,
para que produto inativo em todas as lojas não gere conflito fantasma.

O `cod_map` (`es1_cod → codigoProduto`) é aplicado em Python às abas
`precos`/`classificacao`/`fiscais`, que trazem `es1_cod` junto. **A resolução
nunca é duplicada no SQL.**

**BUG-005** — `codigoProduto != es1_cod` acontece em dois casos (balança e
renumerado por conflito). Ao montar os EANs, só o caso "balança" ignora a `es1a`;
para isso o teste exige também `codigoProduto == int(es1_codbarra)`. Sem isso, os
renumerados perderiam os EANs.

**BUG-006** — produto não-balança sem linha aproveitável na `es1a` (EAN ausente
ou preenchido com o código interno zero-padded, descartado pelo `LENGTH > 6`) mas
com `eanTributavel` válido na `es1p` ganha a linha de EAN a partir da `es1p`.

Além disso, **toda** linha de produto recebe o código interno como EAN
`principal='true'` (o transform depois recalcula o principal e deduplica).

**Filtro de ativos multi-loja** (`_where_ativo`):

| `filtro_ativo` | SQL |
|---|---|
| `loja_selecionada` (padrão) | `AND ps.es1_ativo = 1` |
| `pelo_menos_uma_loja` | `AND EXISTS (SELECT 1 FROM es1 ... es1_ativo = 1)` |
| `todas_as_lojas` | `AND NOT EXISTS (... es1_ativo = 0)` |
| `todos` | sem filtro |

Valor desconhecido → aviso no log e volta para `loja_selecionada`.
`todos_produtos=True` equivale a `todos`.

**Outros pontos**

- `PRODUTOS_EXCLUIDOS = (31562, 35710)` — exclusões fixas herdadas; **confirmar
  por cliente**.
- `precos` e `fiscais` são extraídos para **todas as lojas** (sem filtro de
  ativo); o pipeline depois remove o que não está na aba `dados`.
- Hierarquia: `st_familia`→departamento, `st_departamento`→categoria,
  `st_secao`→subcategoria; segmento/subsegmento = `GERAL`.
- CST ICMS: `RIGHT(icms.cst, 2)`, com fallback `'90'` quando a tributação é
  "Outras" e o CST está vazio. No projeto antigo isso era um `UPDATE` na tabela
  `icms`; aqui o pipeline é **somente leitura** — o fallback está no `CASE` e
  `_verificar_cst_icms()` apenas loga um aviso listando os códigos afetados.
- Alíquota ICMS: quando `codpdv='F'`, deriva de `es1_icmsent` (1→7, 2→12, 3→18,
  4→25); `F`/`N`/`I` → 0; senão `icms.valor`. `tributacao` vem de um mapa de
  `icms.codpdv` (`T01→E`, `T02→A`, `T03→B`, `T04→C`, `T12→A`, `T18→B`, `T25→C`,
  `T07→E`, `T84→G`, `OU→O`, `F/I/N` iguais).
- PIS/COFINS via `st_piscofins`, com defaults CST `001` e alíquotas 1,65 / 7,60;
  alíquota só sai quando o CST é 1.
- **Clientes**: documento = `cg1_cpf` para PF e `cg1_cgc` para PJ; a **convenção
  de `cg1_ativo` é detectada pela maioria** (alguns bancos Linear usam `0=ativo`)
  e vira `situacao` `1`/`0` + `bloqueado` `N`/`S`; cidade e IBGE têm fallback para
  `empresa.emp_cidade`/`emp_cidadeibge` (IBGE só é aceito com 7 dígitos).
  **Autorizados** vêm de `cg1_tel`, excluindo o auto-cadastro do próprio cliente
  (mesmo CPF, ou mesmo nome no caso PJ).

### `erps/xkey.py` — `XKeyExtractor` (MySQL)

`capabilities={"produtos"}`. Banco esperado `camacho_publico` (outro nome só
gera aviso). Tabelas: `cad_prod` (+ `class_fiscal`, `subgrupos`, `cad_pgru`,
`cad_categ`, `cad_anp`, `cad_marc`), `unid_prod`/`cad_unid`, `prod_tabprecos`,
`itens_regra_icms_uf`/`regras_icms`. Filtro base: `p.GRADE = 0`.

- **`eanTributavel`**: usa `NUM_FABRICANTE` quando é EAN de 7–14 dígitos,
  diferente do próprio código e **sem conflito** com o `CODIGO` de outro produto
  (detectado por `LEFT JOIN cad_prod conflito`); caso contrário, cai para o
  `CODIGO` interno.
- **`agrupamentoEan` em 3 partes (UNION ALL)**: (1) sem EAN válido → código como
  EAN principal; (2) com EAN válido → `NUM_FABRICANTE` principal; (3) com EAN
  válido → código interno como EAN secundário. Descrições corrompidas (`#`,
  `##`, `####`, contendo `?` ou `,`) são filtradas.
- **Unidades**: `unid_prod` com `PADR_SAI='S'` é lida separadamente e mesclada ao
  frame de produtos **dentro do extractor** (`merge` por `codigoProduto`,
  `how='left'`, deduplicado, defaults `UN`/`1`/`N`), porque o contrato novo não
  conhece o frame `unidades_saida` do projeto antigo. `FRACIONAVEL` →
  `vendaFracionada`, `UTILIZA_BALANCA` → `tipoPesoVariavel`.
- **Simples Nacional**: PIS/COFINS CST `07` com alíquota `0`; ICMS usa `400`
  (CSOSN) como padrão, sobrescrito por `itens_regra_icms_uf` para a UF do
  `RunConfig` (`MIN(TRAT_TRIBUT)` entre a UF e `'*'`).
- **O banco não tem saldo de estoque**: `estoque` sai `0`.
- `classificacaoMercadologica` é montada em pandas a partir da hierarquia já
  resolvida na query de produtos.

### `erps/gwpdv04.py` — `Gwpdv04Extractor` (SQL Server)

`capabilities={"produtos"}`. Tabelas: `PRODUTOS`, `ALTERNATIVO`, `GRUPO`,
`TRIBUTACAO`, `ALIQUOTA_ICMS`, `PARAM`.

- **Balança**: `UNIDADE='KG'` com `BARRA` numérico de menos de 6 dígitos (após
  `CAST` para `BIGINT`) → o EAN vira `codigoProduto`. Produto normal em conflito
  recebe código sequencial livre; EAN de balança duplicado entre produtos → o
  **menor `CODPROD`** fica com o código e os outros são renumerados. Tudo em
  `codigos_alterados` e no `_mapa_codigos` (aplicado depois na aba fiscal e nos
  EANs alternativos).
- **Hierarquia**: `PRODUTOS.CODCRECEITA`→departamento e `PRODUTOS.CODGRUPO`→
  categoria, ambos via `GRUPO`; subcategoria fixa `GERAL` (as tabelas
  `CATEGORIA`/`CRECEITA` estavam vazias no banco piloto).
- **ICMS**: `ISENTO='S'` ou `CODALIQ='I'` → CST `040`/`I`; `SUBTRIB='S'` →
  `060`/`A`; `ICMS='N'` ou `CODALIQ='N'` → `041`/`N`; senão `000` com
  `tributacao` derivada da alíquota (7→E, 12→A, 18→B, 25→C, 8.4→G, resto `T`).
  Sem dado fiscal, cai para um fallback `000`/`T`.
- **PIS/COFINS**: alíquotas de `PARAM` (via `CROSS JOIN`), aplicadas só quando o
  CST de saída é `01`; senão `0`.
- **Filtro de ativos**: `WHERE p.ATIVO = 'S'`, removido quando `todos_produtos`.
- **EANs**: EAN principal + código interno + EANs de `ALTERNATIVO` (7–14 dígitos,
  deduplicados globalmente por `seen_eans`).
- `_clean_text_columns` faz uma limpeza própria (CAIXA ALTA, sem acento, `,`→`.`,
  remove `&` e `#`, trunca 140/40) antes dos transforms.
- ⚠️ **Autenticação**: esta stack usa `pymssql` (usuário/senha SQL). O Windows
  Authentication do projeto antigo (`pyodbc` + `Trusted_Connection=yes`) **não é
  suportado** — é preciso criar um login SQL no servidor **ou** adicionar suporte
  a `mssql+pyodbc` em `core/db.py`.

### `erps/sig.py` — `SigExtractor` (PostgreSQL)

`capabilities={"produtos"}`. As 5 abas saem prontas de 5 SQLs (aliases já no
nome de destino; `unidadeTributavel`/`cofinsCst`/`valorPMZ` são canonizados pelo
`RawData`).

- **`codigoProduto` = `estoque_produto_grade.id`** — cada grade é um produto.
- **EAN**: `automacao_codigo_barra` tipo `'13'` com `LENGTH` entre 13 e 14, ou
  tipo `'OT'` com mais de 6 dígitos; `LTRIM(..., '0')` remove zeros à esquerda;
  fallback `epg.id::TEXT` quando não há EAN. `agrupamentoEan` é um `UNION ALL`
  entre os EANs reais (o primeiro é `principal='S'`) e o código interno (marcado
  principal só quando não existe EAN real).
- **Unidade**: `epg.grade`; nula, numérica ou com menos de 2 letras → `UN`.
- **PIS/COFINS/ICMS**: `LEFT JOIN LATERAL` em
  `fiscal_tributacao_encargos` × `fiscal_encargo` × `fiscal_cst`
  (+ `fiscal_tributacao` no ICMS), filtrando por `fe.sigla`, excluindo os CSTs
  `50`, `70`, `73`, `75`, `98`, com `LIMIT 1` por produto. CST inteiro com
  fallback 7; alíquota `NULL` quando CST ≠ 1. `aliquotaEfetiva` =
  `aliquota * base / 100`; `reducao` = `100 - base`.
- **Preços**: `automacao_precos` mais recente por `write_date`; custo de
  `estoque_preco_custo`; estoque somado de `estoque_inventario_oficial`.
- **Filtros base**: `ep.active = true AND ep.tipo = 'P' AND epg.active = true`.
- `estadoId` vem do `RunConfig` (o original fixava `'MG'`), passado como
  parâmetro `:estado_id`.

### `erps/gedoor.py` — `GedoorExtractor` (Firebird 2.5, `.FDB`)

`capabilities={"produtos"}`. O extractor mais delicado — arquitetura de **duas
bases**:

- **GERENCIAL** (engine principal): cadastro, EANs, preços, estoque, grupos.
- **FISCAL** (`connection["database_fiscal"]`, engine criada no `__init__`):
  tributação real de venda — CST/origem ICMS, alíquotas via `ELO`→`TRIICMS`,
  PIS/COFINS com alíquotas, NCM/CEST. **Sem ela, os campos fiscais saem vazios**
  (comportamento degradado, com aviso no log).

**GEDOOR-PROB-006 (crítico)**: as numerações de produto são **independentes**
entre as bases (mesmo `CODIGO` = produtos diferentes). O vínculo é feito **por
EAN**, na forma canônica **GTIN-14** (`_gtin_canon` = `zfill(14)`), casando
UPC-12 / EAN-8 / EAN-13 / GTIN-14 gravados com ou sem zeros à esquerda. O merge é
em pandas — Firebird não faz JOIN entre bancos. **`codigoProduto` é sempre o da
base GERENCIAL.**

Outros problemas mapeados e tratados:

| Código | Problema | Tratamento |
|---|---|---|
| PROB-001 / 014 | descrições gravadas em UTF-8 num banco charset NONE, lidas como WIN1252 (mojibake: `MAÇO` corrompido) | `_fix_mojibake` re-decodifica `cp1252`→`utf-8` e só aceita se reduzir os artefatos; aplicado em **toda** leitura via `self._q()` |
| PROB-002 | flag `VENDA_FRACIONADA` não discrimina (95% = 1) | balança = `UND` normalizada em `KG` |
| PROB-009 | identificadores não-aspados voltam em MAIÚSCULA | **todo** alias no SQL é aspado (`AS "codigoProduto"`) |
| PROB-012 | loja única vendendo a consumidor final é operação **interna** | usa a coluna interna `{UF}I` da `TRIICMS` (ex.: `MGI=18`), não a interestadual `{UF}` |
| PROB-015 | a base gerencial grava acentos truncados: `CACHAÇA` → `CACHAÃA` (`Ã` órfão), corrupção irrecuperável por decode | as descrições da base **fiscal** (limpa) formam um **léxico**; cada palavra com `Ã` órfão é reparada por força bruta de candidatos (`Ç Ã Á À Â É Ê Í Ó Ô Õ Ú`, até 3 posições) e **só o reparo confirmado pelo léxico é aplicado**; ambíguo ou não encontrado fica no original e vai para `relatorio_reparo_descricao()` |

Convenções Firebird preservadas: `SELECT FIRST n` (não `LIMIT`), `TRIM()` em
coluna `CHAR`, aliases aspados.

Detalhes por aba:

- `dados`: `ESTOQUE` gerencial + merge fiscal por EAN canônico (origem, NCM,
  CEST, CST/alíquota PIS e COFINS). Unidade normalizada por `_MAPA_UNIDADES`
  (`cx012`→`CX`, `UN1`→`UN`, vazio→`UN`). `eanTributavel` = `BARRAS` quando é EAN
  válido (8/12/13/14 dígitos), senão o próprio `codigoProduto`.
- `agrupamentoEan`: um EAN por produto (o `eanTributavel`), `principal='true'`;
  o transform recalcula. `CODIGO_FABRICANTE` **não** entra (não são EANs).
- `precos`: `PRECO_VENDA`, `CUSTO_MEDIO`, `QTD_SALDO` da gerencial.
- `classificacaoMercadologica`: `GRUPOS.DESCRICAO` → departamento (nível único no
  GEDOOR); categoria e subcategoria = `GERAL`.
- `dadosFiscaisEstaduais`: fonte fiscal, vinculada por EAN. Alíquota apenas
  quando o CST é `00`/`10`/`20`/`70` (`_CST_COM_ALIQUOTA`); nos demais sai vazia.
  A alíquota vem de `ESTOQUE.ELO` → `TRIICMS.ELO` (**não** `TRIICMS.CODIGO`), com
  fallback pelo padrão do nome do ELO (`T18` → 18). Produto **sem par fiscal sai
  com campos vazios** — nunca se inventa tributação; a contagem de casados/sem
  par vai para o log.

### Extractors previstos e não implementados

- **Apollo (Firebird)**: aguardando `.fbk`/`.fdb` do cliente.
- **Preços Iguais** e **Composição de produtos** (ambos do Linear): existem no
  projeto antigo e ainda não foram portados — entrariam como novas capabilities
  (`"precos_iguais"`, `"composicao"`). Ver [PENDENCIAS.md](PENDENCIAS.md) §3.

---

## 6. `transforms/` — normalização por aba

Funções **puras** sobre DataFrames. Todas começam com
`schema.canonicalize_columns(df.copy())` e terminam devolvendo exatamente as
colunas de `schema.SHEETS[<aba>]` na ordem oficial. Colunas ausentes na origem
são criadas com default — por isso um extractor pode omitir campos opcionais.

### `transforms/common.py` — helpers únicos

> No projeto antigo essas funções existiam em 3+ cópias com defaults divergentes.
> Aqui existem **uma vez** e são dirigidas pelo schema.

| Função | Comportamento |
|---|---|
| `is_empty(v)` | vazio para `None`, `""`, `none`, `nan`, `nat`, `<na>`, `null` |
| `safe_str(v)` | string limpa (`""` para os tokens acima) |
| `only_digits(v)` | remove tudo que não é dígito |
| `clean_text(v, max_len=None)` | `unidecode` → CAIXA ALTA → remove o que `DESC_ALLOWED_RE` não permite → remove `&` → trunca |
| `clean_category(v)` | CAIXA ALTA, só letras/espaço/`/`, espaços colapsados; `GERAL` quando vazio (alinhado ao regex do validador `^[A-Z]+(?:[ /][A-Z]+)*$`) |
| `normalize_bool(v, default="false")` | `1/true/t/s/sim/yes/y` → `true`; `0/false/f/n/nao/no` → `false` |
| `format_decimal(v, default="")` | número no padrão `0000,00`; `default` quando não numérico |
| `fmt_ncm(v)` | 8 dígitos com zero-padding, `""` quando não houver |
| `fmt_cest(v)` | 7 dígitos; `0` é inválido → `""` |
| `fmt_anp(v)` | até 9 dígitos ou `""` |
| `fmt_unidade(v)` | 2 letras CAIXA ALTA, fallback `UN` |
| `to_int_capped(serie, default=1, cap=FATOR_MAX)` | inteiro com default e teto |
| `format_date(v)` | `DD/MM/YYYY` como texto; `""` quando inválida |

### `transforms/dados.py` → aba `dados` (+ `itensInvalidos`)

`transform_dados(df) -> (df_validos, df_invalidos)`.

- `codigoProduto` e `eanTributavel` → numéricos `Int64` (EAN passa por
  `only_digits` antes).
- `descricao` = `clean_text(..., 140)`; `descricaoResumida` =
  `clean_text(..., 40)` com fallback nos 40 primeiros caracteres da descrição;
  **`descricaoExpandida` = `descricao`** (o validador oficial exige que sejam
  idênticas).
- Booleanos normalizados; unidades por `fmt_unidade` (`unidadeMedidaTributavel`
  herda `unidadeVenda` quando vazia); `marca` com fallback `Local`.
- **Campos impostos pelo transform**, ignorando a origem: `quantidadeMaxima=9999`,
  `quantidadeMinima=0`, `idConcentrador=codigoProduto`, `etiquetaGondola=true`,
  `etiquetaSeguranca=false`, `consultaRapida=true`.
- `fatorConversao`/`fatorConversaoEntrada` → inteiro com teto 999.
- `cest`/`ncm`/`codigoAnp` formatados; `origemNacionalidade` inteiro
  *clipado* em 0–8; `pesoKg` numérico.
- **PIS/COFINS**: preserva o CST resolvido pelo extractor com fallback `"7"`;
  alíquota só é mantida quando o CST é `1`/`01`, senão `"0"`;
  `incidePisCofins = true` se o CST do PIS é 1; `cofinsAliquotaReais = ""`.
- **Inválidos**: descrição sem nenhuma letra/número → motivo
  `"descrição inválida"`; `codigoProduto` ausente/não numérico → motivo
  `"codigoProduto ausente/não numérico"`. Vão para a aba `itensInvalidos`.

### `transforms/eans.py` → aba `agrupamentoEan`

`transform_eans(df)`:

1. `codigoProduto` e `ean` → `Int64`; linhas sem EAN ou sem código são descartadas.
2. **Dedup global de EAN**: prioridade para a linha com `principal=true`, depois a
   primeira ocorrência (`sort_values(["_prio","codigoProduto"], stable)` +
   `drop_duplicates(["ean"])`).
3. **Eleição do principal por produto** (vetorizada, rank menor ganha):
   `0` = EAN externo já marcado `true`; `1` = EAN externo; `2` = EAN interno
   marcado; `3` = EAN interno. O escolhido fica `true`, todos os outros `false`.
   Consequência: produto **sem** EAN externo tem o interno como principal;
   produto **com** EAN externo tem o interno em `false`.
4. `fator` inteiro (default 1, teto 9999); `precoVenda` sempre vazio.

### `transforms/precos.py` → aba `precos`

`transform_precos(df, config)`:

- `numeroDaLoja`: respeita a coluna da origem **somente se houver mais de um
  valor distinto**; senão usa `config.numero_loja` (ver §14, item 4).
- `valorVendaVarejo`/`valorCusto`/`valorPmz` → `0000,00`, default `0,00`.
- `estoque`: número com vírgula; **negativo vira `0,00`** a menos que
  `config.todos_estoques` esteja ligado.

### `transforms/classificacao.py` → aba `classificacaoMercadologica`

Aplica `clean_category` nos 5 níveis (fallback `GERAL`) e converte
`codigoProduto` para `Int64`.

### `transforms/fiscais.py` → aba `dadosFiscaisEstaduais`

`transform_fiscais(df, config)`:

- `loja`: mesma lógica multi-loja de `precos`.
- `estadoId`: 2 letras CAIXA ALTA da origem; vazio → `config.estado_id`.
- `cstIcms`: normalizado para 2 dígitos (`zfill`), e **`10`/`70` → `60`** (ST).
- `aliquotaOriginal`/`aliquotaEfetiva`: `0000,00`, **forçadas a `0,00`** quando o
  CST está em `40`/`41`/`60`.
- `reducao`, `aliquotaIBPTFederal`, `aliquotaIBPTEstadual`, `aliquotaFCPICMS`,
  `aliquotaDesoneracao`, `aliquotaADRem`: formatadas quando preenchidas, senão
  ficam vazias (não são zeradas à força).
- `codigoBeneficioFiscal` truncado em 10; `codigoMotivoDesoneracao` em 2;
  `codigoAnp` por `fmt_anp`; `pesoKg` com vírgula.

### `transforms/clientes.py` → aba `clientes` (+ `clientesInvalidos`, `autorizados`)

`transform_clientes(df, estado_fallback="MG") -> (validos, invalidos)`:

- **CPF/CNPJ**: `validar_cpf` / `validar_cnpj` com dígitos verificadores
  (rejeitam também os repetidos tipo `111...`). `_normalizar_cpfcnpj` faz
  zero-padding automático: ≤10 dígitos → 11 (CPF); 12–13 → 14 (CNPJ).
- **`tipoPessoa`**: `F/PF/1` → `1`; `J/PJ/2` → `2`; sem flag, **deriva do
  tamanho do documento** (>11 dígitos → jurídica).
- `regime`: `1`–`4`, default `1` (Simples).
- `ie`: `ISENTO` quando o texto contém "ISENT", senão só dígitos.
- `nomeRazaoSocial` truncado em 150; `nome` em 60 com fallback na razão social.
- `bloqueado` → `S`/`N`; `situacao` → `1`/`0`; `limiteCompra` → `0,00`.
- **E-mail**: inválido → `EMAIL_FALLBACK`, e o valor original é registrado na
  `observacao` como `EMAIL_INVALIDO: <original>` (observação truncada em 500).
- Telefones: só dígitos, até 12, fallback `31999999999`. `cep`: 8 dígitos,
  fallback `00000000`. `numero`: `SN` quando vazio/`0`/`NULL`.
- `identificadorSexo` ∈ {0,1,2}; datas em `DD/MM/YYYY`; `cidadeIbge` só dígitos.
- **`estado`**: aceita sigla, converte nome por extenso (`MINAS GERAIS`→`MG`, 27
  entradas) e, sem match, usa o `estado_fallback` (= `config.estado_id`).
- **`pais`**: código `1058`/`1` → `Brasil`; texto passa direto; vazio → `Brasil`.
- **Rejeição** (`motivoRejeicao`, um ou mais motivos separados por ` | `):
  `nomeRazaoSocial` ausente, `tipoPessoa` inválido, CPF/CNPJ ausente/tamanho
  errado/dígito verificador incorreto, `limiteCompra` negativo.

`transform_autorizados(df, codigos_validos)`: exige CPF preenchido e
`codigoCliente` presente na aba `clientes`; normaliza `bloqueado` para `S`/`N`.

---

## 7. Remap de pesáveis (algoritmo detalhado)

`transforms/remap_pesaveis.py` — pós-processamento **opcional**
(`RunConfig.remap_pesaveis`), roda para **qualquer** ERP, depois dos transforms.
Motivo: no PDV, o produto de balança é identificado pelo código de barras curto
impresso na etiqueta, então esse código precisa ser o `codigoProduto`.

### `compute_remap(df_dados) -> {codigo_antigo: codigo_novo}`

1. Coleta todos os `codigoProduto` inteiros; `maxcode = max(...)`.
2. Para cada linha, é **pesável** se `tipoPesoVariavel == "true"` **ou**
   `vendaFracionada == "true"`. Se além disso o `eanTributavel` tem
   `0 < len < EAN_CURTO_MAX (6)` e é diferente do código → `moves[cod] = ean`.
   **Dois pesáveis disputando o mesmo EAN: o primeiro ganha**, o segundo é
   ignorado (mantém o código).
3. Produto que **não** se move mas cujo código foi tomado por um pesável recebe o
   próximo inteiro livre acima do `maxcode`, pulando códigos existentes, alvos de
   pesáveis e já atribuídos.

### `_rebuild_agrupamento(df, remap)`

Reconstrói a aba `agrupamentoEan` **apenas** para os produtos remapeados:

- EAN sintético (`ean == codigo antigo`) passa a ser o **código novo**;
- EANs duplicados no mesmo produto são deduplicados;
- o **principal** é o maior EAN numérico do produto;
- linhas de produtos não afetados são preservadas como estavam.

### `apply_remap(frames) -> DataFrame(codigosAlterados)`

Aplica o remap **in place** no dict de frames: troca `codigoProduto` e
`idConcentrador` em todas as abas e reconstrói a `agrupamentoEan`. Devolve
`codigosAlterados` (`codigoOriginal`, `novoCodigoProduto`, `descricao`) — vazio
quando nada mudou.

### Exemplo (o cenário do `smoke_test.py`)

| Antes | Depois | Por quê |
|---|---|---|
| produto `2`, pesável (KG), EAN `123` | `codigoProduto = 123` | pesável assume o EAN curto |
| produto `123`, normal, EAN `7899999999994` | `codigoProduto = 124` | código tomado pelo pesável → `MAX+1` |

Resultado: aba `codigosAlterados` com 2 linhas (`2→123`, `123→124`).

---

## 8. `validation/` — as duas camadas

### 8.1 Pré-geração — `validation/rules.py`

`validate_frames(frames) -> (errors, warnings)`. `errors` começam com
`[CRÍTICO]` e **bloqueiam** a geração quando `RunConfig.strict=True`
(`ValidationFailed`); `warnings` começam com `[AVISO]` e só aparecem no log.
Listas de códigos nas mensagens são truncadas em 20 itens (`_MAX_LISTA`).

| # | Regra | Severidade |
|---|---|---|
| 1 | `codigoProduto` duplicado na aba `dados` | crítico |
| 2 | `ean` duplicado em `agrupamentoEan` | crítico |
| 3 | obrigatórios de `dados` vazios ou ausentes (`REQUIRED_FIELDS_DADOS`: CSTs e alíquotas PIS/COFINS, 3 descrições, unidades, `ncm`, `origemNacionalidade`) | crítico |
| 4 | `eanTributavel` vazio | crítico |
| 5 | `unidadeVenda` fora de "2 letras CAIXA ALTA" | crítico |
| 6 | `origemNacionalidade` fora de 0–8 | crítico |
| 7 | `cest` diferente de 7 dígitos (vazio é permitido) | crítico |
| 8 | `ncm` diferente de 8 dígitos | crítico |
| 9 | `fatorConversao`/`fatorConversaoEntrada` não inteiro ou com mais de 3 dígitos | crítico |
| 10 | `cstIcms` vazio, com tamanho fora de 1–3 dígitos, ou coluna ausente | crítico |
| 11 | alíquota obrigatória para CST `00`/`20`; alíquota **não** zerada para CST `40`/`41`/`60` | crítico / aviso |
| 12 | `codigoProduto` em `agrupamentoEan` que não existe em `dados` (órfão) | crítico |
| 13 | produto sem nenhum EAN principal | aviso |
| 14 | `pisAliquota`/`cofinsAliquota` não zerada com CST ≠ 1 | aviso |
| 15 | `cest` ausente quando `cstIcms = 60` | aviso |
| 16 | `aliquotaEfetiva >= aliquotaOriginal` com CST `20` | aviso |

### 8.2 Pós-geração — validadores oficiais

Relêem o `.xlsx` gerado com `openpyxl` e devolvem
`{"ok": bool, "summary": {...}, "errors": [{sheet, row, column, code, message}]}`.
São cópia única do projeto antigo — refletem o comportamento do importador real.
Aceitam variações de nome de aba e de coluna (`sheet_any` / `col_any`).

**`validation/xlsx_validator.py` — `validate_workbook(path|bytes|file)`**
(chamado automaticamente pelo pipeline de produtos). Além do que a camada
pré-geração já cobre, checa:

- aba obrigatória ausente (`SHEET_MISSING`) e coluna obrigatória ausente
  (`COLUMN_MISSING`) — se faltar aba, retorna imediatamente;
- **`codigoProduto` com no máximo 6 dígitos** (`CODIGO_TAMANHO`) — ver §14, item 3;
- `eanTributavel` ≤ 14 dígitos; `codigoAlternativo` ≤ 14 e só alfanumérico;
- descrições em CAIXA ALTA, tamanho e caracteres permitidos
  (`ALLOWED_DESC_CHARS`); **`descricaoExpandida` idêntica a `descricao`**;
- booleanos em `{true,false,S,N}`; `etiquetaSeguranca` obrigatoriamente `false`;
- `quantidadeMaxima`/`Minima` inteiros até 4 dígitos; fatores até 3 dígitos;
- **`idConcentrador` igual ao `codigoProduto`**;
- `cest`: não pode ser `0`, exatamente 7 dígitos e **precisa estar como TEXTO no
  Excel** (`data_type == "s"` → `CEST_DEVE_SER_TEXTO`);
- `ncm` obrigatório com 8 dígitos; `origemNacionalidade` em 0–8;
- PIS/COFINS: CST obrigatório numérico ≤2 dígitos; alíquota obrigatória quando
  CST = 1 e zerada quando CST ≠ 1;
- `agrupamentoEan`: código existente em `dados`, EAN numérico ≤14, **EAN único na
  planilha**, `principal` booleano, `fator` inteiro;
- `precos`/`dadosFiscaisEstaduais`: `numeroDaLoja`/`loja` numérico ≤2 dígitos,
  código existente em `dados`, valores no formato `0000,00`;
- `classificacaoMercadologica`: níveis obrigatórios, sem espaço nas pontas,
  CAIXA ALTA e regex `^[A-Z]+(?:[ /][A-Z]+)*$`;
- fiscal: `estadoId` 2 letras, `cstIcms` 1–3 dígitos, alíquota obrigatória para
  CST `00`/`20`, zerada para `40`/`41`/`60`, `aliquotaADRem` numérica ≤2 dígitos
  (espaço em branco é erro), `pesoKg` e `aliquotaDesoneracao` decimais.

Também roda por CLI: `python validation/xlsx_validator.py arquivo.xlsx`
(imprime JSON; sai 0 quando `ok`).

**`validation/xlsx_validator_clientes.py` — `validate_workbook_clientes(...)`**:
`codigoCliente` numérico, `tipoPessoa` 1/2, CPF/CNPJ válido conforme o tipo,
`nomeRazaoSocial` obrigatório, `regime` 1–4, `bloqueado` S/N, `situacao` 0/1,
`numero` obrigatório, `ie` `ISENTO` ou dígitos, `identificadorSexo` 0/1/2; na aba
`autorizados`, `codigoCliente` deve existir em `clientes`, `nome` e CPF/CNPJ
obrigatórios e válidos. ⚠️ Hoje **não é chamado** pelo pipeline — ver §14, item 1.

---

## 9. `output/writer.py` — geração do `.xlsx`

Dirigido pelo schema. API:

| Função | O que faz |
|---|---|
| `build_produtos_workbook(frames, df_alterados=None, df_itens_invalidos=None)` | cria as 5 abas fixas **sempre**, na ordem de `SHEETS`; acrescenta `codigosAlterados` e `itensInvalidos` **apenas se não vazios** |
| `build_clientes_workbook(df_clientes, df_autorizados=None, df_invalidos=None)` | aba `clientes` + condicionais `autorizados` / `clientesInvalidos` |
| `build_empty_template()` | bytes de um workbook de produtos vazio (rota `/api/template`) |
| `save_workbook(wb, path)` | salva e devolve o path |

Comportamento interno relevante:

- `_reorder`: garante a ordem oficial; coluna ausente é criada vazia; **coluna
  extra é descartada** (é assim que colunas auxiliares dos extractors, como
  `es1_cod`, não vazam para a planilha).
- `_clean_illegal`: remove caracteres de controle que o openpyxl rejeita
  (`ILLEGAL_CHARACTERS_RE`) — bug real de ERPs antigos.
- `_cell_value`: `NaN`/`None`/`pd.NA` → célula vazia.
- Formatação: coluna em `TEXT_COLUMNS` (ou `CLIENTES_TEXT_COLUMNS`) recebe
  `number_format="@"`; coluna em `GENERAL_INT_COLUMNS` é convertida para inteiro.
- Estilo: cabeçalho azul (`#206EA7`), obrigatórias em azul mais claro
  (`#2E8BC0`), fonte branca em negrito, bordas finas, largura mínima 14 e
  `freeze_panes="A2"`.
- Modo `write_only` para catálogos gigantes (>200k linhas) **ainda não
  implementado** (PENDENCIAS §4).

---

## 10. `app.py` — interface web e API

Flask com **rotas finas**: JSON entra, JSON sai, nenhuma regra de negócio.
Sobe em `127.0.0.1:5000`, `debug=False`, `threaded=True`. Cria `profiles/` e
`saida/` no import. Template em `web/templates/index.html` (Bootstrap 5 via CDN;
não há `web/static/` — o CSS/JS está inline no template).

### Jobs e SSE

- `JOBS: dict` em memória: `{job_id: {queue, done, summary, path, error, ts}}`,
  com GC de jobs mais velhos que 1h (`_JOB_TTL`) a cada novo job.
- `_run_job` instala um `_QueueHandler` (subclasse de `logging.Handler`) nos
  loggers `pipeline` e `erp.<name>` de todos os extractors registrados, chama
  `pipeline.run_produtos` / `run_clientes` numa thread daemon e, no `finally`,
  remove o handler e empurra a sentinela `None` na fila.
- Tratamento de erro: `ValidationFailed` → mensagem com a lista de erros;
  `ConversionError` → `str(e)`; qualquer outra → mensagem + `traceback` (3 frames).

### Rotas

| Método | Rota | Corpo / parâmetros | Resposta |
|---|---|---|---|
| GET | `/` | — | HTML (recebe `erps`, `sheets`, `sample_sql`, `clientes_sample_sql`) |
| GET | `/api/erps` | — | `{ok, erps:[{name,label,dbtypes,capabilities}]}` |
| POST | `/api/test-connection` | o **dict de conexão direto** | `{ok, message}` |
| POST | `/api/preview` | `{connection, sql, sheet}` | `{ok, columns, rows, total, validation:{missing_required, missing_optional, unknown, ok}}` |
| POST | `/api/run-sql` | `{connection, sql, limit?}` (máx 1000, default 100) | `{ok, columns, rows}` |
| POST | `/api/inspect/tables` | `{connection}` | `{ok, dialect, tables}` |
| POST | `/api/inspect/columns` | `{connection, table, schema?}` | `{ok, columns}` |
| POST | `/api/inspect/sample` | `{connection, table, schema?}` | `{ok, columns, rows}` |
| POST | `/api/suggest-select` | `{sheet, source_columns, table?, schema?}` | `{ok, sql, matched, unmatched}` |
| POST | `/api/generate` | `{connection, erp, options, queries, clientes_query}` | `{ok, job_id}` |
| POST | `/api/generate-clientes` | idem | `{ok, job_id}` |
| GET | `/api/stream/<job_id>` | — | SSE: `data:{line}` por linha de log; `event: ping` a cada 30s de silêncio; `event: done` com `{summary, error, download}` |
| GET | `/api/download/<job_id>` | — | arquivo `.xlsx` (404 se o job não existe ou o arquivo saiu) |
| GET | `/api/template` | — | `template_produtos.xlsx` vazio |
| GET | `/api/profiles` | — | `{ok, profiles:[nomes]}` |
| GET | `/api/profiles/<name>` | — | `{ok, profile}` |
| POST | `/api/profiles` | `{name, erp, connection, queries, clientes_query, options, save_password}` | `{ok}` |
| DELETE | `/api/profiles/<name>` | — | `{ok}` |

`options` é mapeado para o `RunConfig` por `_make_config`: `numero_loja` (int),
`estado_id` (2 letras maiúsculas), `filtro_ativo`, `todos_produtos`,
`todos_estoques`, `todos_clientes`, `remap_pesaveis`, `strict` (default `True`);
`output_dir` é sempre `<raiz>/saida`.

### Comportamento da interface (`web/templates/index.html`)

- Trocar o ERP (`onErpChange`): **esconde as abas de SQL de produto quando o ERP
  é dedicado** (as consultas são embutidas), habilita/desabilita o botão de
  clientes conforme a `capability`, mostra o seletor "Filtro de ativos" só no
  Linear, mostra o campo "Banco FISCAL (.FDB)" só no GEDOOR e pré-seleciona o
  `dbtype` do ERP (com a porta default).
- Preview mostra total de linhas e o resultado da validação de colunas.
- "Explorar banco" → clique numa tabela carrega colunas + amostra; "Gerar SELECT"
  escreve o rascunho direto na textarea da aba escolhida.
- Geração: abre `EventSource`, escreve o log na tela, e no `done` monta os cards
  de resumo (contagem por aba, inválidos, alterados, tempo, status do validador
  oficial) e revela o botão de download.
- Perfis: `Carregar` repovoa todos os campos e reaplica `onErpChange()`.

---

## 11. `cli.py` — linha de comando

```bash
python cli.py --erp <nome> --dbtype <tipo> --database <banco> [opções]
```

| Flag | Default | Observação |
|---|---|---|
| `--erp` | `generic` | nome registrado |
| `--dbtype` | **obrigatório** | `postgresql\|mysql\|sqlserver\|firebird\|sqlite` |
| `--host` / `--port` | `localhost` / default do dialeto | |
| `--database` | **obrigatório** | banco ou caminho do `.FDB` |
| `--database-fiscal` | — | GEDOOR: segundo `.FDB` |
| `--user` / `--password` | `""` | |
| `--numero-loja` | `1` | |
| `--estado` | `MG` | |
| `--filtro-ativo` | `loja_selecionada` | só Linear |
| `--queries-json` | — | JSON `{aba: sql}` para o modo genérico; a chave `clientes` vira `clientes_query` |
| `--clientes` | off | gera a planilha **separada** de clientes |
| `--remap-pesaveis` | off | |
| `--todos-produtos` / `--todos-estoques` / `--todos-clientes` | off | |
| `--no-strict` | off | não bloquear em erro crítico |
| `--output-dir` | `saida` | |

Saída: log em `stdout` + `RESUMO:` com o `Summary` em JSON.
**Códigos de saída**: `0` sucesso, `1` `ConversionError`, `2` gerou mas com erros
de validação (`summary.ok == False`).

Exemplos:

```bash
python cli.py --erp linear --dbtype mysql --host localhost --database cliente \
    --user root --password super --numero-loja 1 --estado MG
```

```bash
python cli.py --erp generic --dbtype sqlite --database demo.db \
    --queries-json perfil_queries.json --remap-pesaveis
```

---

## 12. Perfis por cliente e o roadmap "perfil por banco + ajuste por cliente"

### O que existe hoje

Duas dimensões, já separadas:

| Dimensão | Onde vive | Escopo |
|---|---|---|
| **Conhecimento do banco/ERP** | `erps/<erp>.py` (código) | vale para todos os clientes que usam aquele ERP |
| **Particularidade do cliente** | `profiles/<cliente>.json` | conexão + SQL por aba + opções (loja, UF, filtro, flags) |

Formato do perfil:

```json
{
  "name": "supermercado_x",
  "erp": "generic",
  "connection": {"dbtype": "mysql", "host": "...", "port": "3306",
                 "database": "...", "user": "...", "password": "só se marcar"},
  "queries": {"dados": "SELECT ...", "agrupamentoEan": "...", "precos": "...",
              "classificacaoMercadologica": "...", "dadosFiscaisEstaduais": "..."},
  "clientes_query": "SELECT ...",
  "options": {"numero_loja": "1", "estado_id": "MG",
              "filtro_ativo": "loja_selecionada", "remap_pesaveis": true,
              "todos_produtos": false, "todos_estoques": false,
              "todos_clientes": false, "strict": true}
}
```

`profiles/*.json` está no `.gitignore` (contém dados de cliente).

### Como fazer o ajuste específico de um cliente **hoje**

**Caso A — o ERP é dedicado e o cliente tem uma diferença pontual
(recomendado).** Crie um extractor que herda do existente, num arquivo novo em
`erps/`:

```python
# erps/linear_supermercadox.py
from erps.linear import LinearExtractor
from erps.registry import register

@register
class LinearSupermercadoX(LinearExtractor):
    name = "linear_supermercadox"
    label = "Linear — Supermercado X"
    # exclusões próprias, hierarquia diferente, coluna extra, etc.
    def _extract_classificacao(self):
        df = super()._extract_classificacao()
        ...
        return df
```

O registry importa automaticamente e o ERP aparece na interface. As regras
comuns continuam num só lugar; só o delta fica no arquivo do cliente.

**Caso B — ERP ainda não mapeado, ou diferenças grandes de SQL.** Use o modo
genérico e salve um perfil por cliente. Quando as regras estabilizarem, promova a
um extractor dedicado (foi exatamente esse o caminho previsto no
PLANO_REFATORACAO).

**Caso C — a diferença é só de parâmetro** (loja, UF, filtro de ativos, estoque
negativo, remap): resolve-se pelas `options` do perfil, sem código.

### O que **ainda não existe** (extensão natural)

Não há hoje um canal para o perfil injetar *overrides* num extractor dedicado
(ex.: `{"produtos_excluidos": [123], "hierarquia": "familia"}`). Se isso virar
necessidade recorrente, a extensão de menor atrito é:

1. acrescentar um campo em `RunConfig` (ex.: `overrides: dict`);
2. preenchê-lo em `app.py::_make_config` e no `cli.py` a partir do perfil;
3. ler `self.config.overrides.get(...)` nos pontos variáveis do extractor
   (começando pelo `PRODUTOS_EXCLUIDOS` do Linear, que hoje é constante de
   módulo).

Nada mais no pipeline precisa mudar — é exatamente o motivo de o `RunConfig`
existir.

---

## 13. Testes

`pytest.ini` (`testpaths = tests`, `-q`) + `conftest.py` (insere a raiz no
`sys.path`). **80 testes, todos passando.**

```bash
python -m pytest              # suíte completa
python smoke_test.py          # pipeline genérico ponta a ponta (SQLite)
```

| Arquivo | Cobre |
|---|---|
| `test_pipeline_generic.py` | pipeline completo contra SQLite (`tmp_path`): produto normal, pesável de EAN curto, estoque negativo e código colidindo com o EAN do pesável. Confere abas geradas, `codigosAlterados` (`2→123`, `123→124`), `post_validation.ok`, `totalErrors=0`, estoque negativo `"0,00"` e o caso sem remap |
| `test_remap.py` | `compute_remap` (sem pesáveis; EAN curto; dois pesáveis no mesmo EAN; conflito → `MAX+N` pulando colisões), `_rebuild_agrupamento` (EAN sintético, dedup, principal = maior EAN) e `apply_remap` integrado |
| `test_transforms.py` | `clean_text`, `fmt_ncm`/`fmt_cest`, `normalize_bool`, `format_decimal`, `transform_eans`, `transform_fiscais` (10/70→60, 40/41/60 zeram, UF do config), `transform_dados` (inválidos, `incidePisCofins`) |
| `test_clientes.py` | CPF/CNPJ, zero-padding, `tipoPessoa` derivado, e-mail inválido → fallback + observação, `limiteCompra` negativo → inválidos |
| `test_rules.py` | baseline limpo + **cada** regra de `validate_frames` disparada individualmente |
| `test_schema_consistency.py` | invariantes do schema: `REQUIRED ⊆ SHEETS`, tipos não se sobrepõem, `ALIASES`/`DEFAULTS` apontam para colunas existentes, `SAMPLE_SQL` cobre todas as abas, `canonicalize_columns` funciona |
| `test_db_guard.py` | `ensure_select` aceita `SELECT`, `WITH`, comentário inicial e `;` final; rejeita DDL/DML, vazio e múltiplos comandos |

**Não coberto por teste automatizado**: os 5 extractors dedicados (dependem de
banco real), o writer com volume alto, e as rotas Flask.

---

## 14. Armadilhas conhecidas e pontos de atenção

1. **A validação pós-geração da planilha de clientes não roda.**
   `core/pipeline.py::run_clientes` busca
   `getattr(xlsx_validator_clientes, "validate_workbook", None)`, mas o módulo
   exporta `validate_workbook_clientes`. Resultado: `post_validation = {}` em
   silêncio. Correção de uma linha (usar o nome certo); enquanto isso, valide por
   CLI: `python validation/xlsx_validator_clientes.py planilha.xlsx`.
2. **`clean_text` nunca troca `,` por `.`.** O `DESC_ALLOWED_RE` remove a vírgula
   **antes** do `replace(",", ".")`, então `"1,5L"` sai `"15L"` e não `"1.5L"`. O
   teste `test_clean_text_virgula_e_removida_pelo_filtro` documenta o
   comportamento atual. Decidir: mover o `replace` para antes do regex, ou
   corrigir a docstring (PENDENCIAS §4).
3. **O validador oficial exige `codigoProduto` com no máximo 6 dígitos.** O remap
   de pesáveis e a renumeração do Linear/GWPDV04 atribuem `MAX+N` — num catálogo
   com códigos já próximos de 999999, o novo código pode passar de 6 dígitos e o
   arquivo será reprovado. Vale conferir os `codigosAlterados` em bases grandes.
4. **Multi-loja é detectado por heurística.** `transform_precos` e
   `transform_fiscais` só respeitam a coluna `numeroDaLoja`/`loja` da origem se
   houver **mais de um valor distinto**; com uma única loja, o valor é
   sobrescrito por `config.numero_loja`. Extrair a loja 5 sozinha e deixar
   `numero_loja=1` produz `1` na planilha.
5. **Extractors dedicados nunca rodaram contra banco real** (só importam e
   passam nos testes de import). É a pendência de prioridade alta —
   [PENDENCIAS.md](PENDENCIAS.md) §2 lista o que checar em cada um.
6. **GWPDV04 sem Windows Authentication** (`pymssql`): precisa de login SQL ou de
   suporte a `mssql+pyodbc` em `core/db.py`.
7. **GEDOOR precisa de duas bases e de drivers nativos.** Sem `database_fiscal`,
   toda a parte fiscal sai vazia (só um aviso no log). Exige
   `sqlalchemy-firebird` + `firebird-driver`/`fdb` e a biblioteca `fbclient`
   nativa instalada.
8. **A guarda de SQL rejeita `;` no meio da consulta**, inclusive dentro de
   literal de string. É conservador de propósito.
9. **Dedup global de EAN descarta linhas em silêncio** (`transform_eans` mantém a
   primeira ocorrência). Se dois produtos compartilham EAN no ERP de origem, um
   deles perde aquele EAN — o log não detalha quais.
10. **`transform_dados` sobrescreve alguns campos da origem** (
    `quantidadeMaxima`, `quantidadeMinima`, `idConcentrador`, `etiquetaGondola`,
    `etiquetaSeguranca`, `consultaRapida`, `descricaoExpandida`). Não perca tempo
    ajustando esses valores no SQL do modo genérico — eles serão substituídos.
11. **Segurança da web**: sem autenticação, `str(e)` cru nas respostas de erro,
    jobs e logs em memória. Só use em `127.0.0.1`; para expor na rede, tratar
    isso primeiro (PENDENCIAS §4).
12. **Senha do perfil em texto puro** quando "Salvar senha no perfil" está
    marcado. `profiles/*.json` está no `.gitignore`, mas o arquivo fica em claro
    no disco.
13. **`profiles/` e `saida/` são versionados como pastas vazias** — o
    `.gitignore` ignora `profiles/*.json`, `saida/` e `*.xlsx`.

---

## 15. Receitas de manutenção

### Adicionar um ERP dedicado

1. Crie `erps/<nome>.py` com uma classe que herda de `Extractor` e leva
   `@register`.
2. Defina `name`, `label`, `dbtypes`, `capabilities`.
3. Implemente `extract_produtos()` devolvendo `RawData` com as **colunas no nome
   de destino** (e `extract_clientes()` se declarar a capability).
4. Use `self.q(sql, params)` para consultar e `self.log.info(...)` para o
   progresso (aparece no SSE automaticamente).
5. Pronto — o registry encontra sozinho, a interface lista, o pipeline valida.

### Mudar uma regra de layout ou formato

Edite **só** `core/schema.py`. Se a regra também é verificada pelo validador
oficial, confira `validation/xlsx_validator.py` (hoje ele duplica algumas
constantes — refatoração pendente, PENDENCIAS §4). Rode
`python -m pytest tests/test_schema_consistency.py` depois.

### Adicionar uma coluna a uma aba

1. `core/schema.py`: inclua na `SHEETS[<aba>]` (e em `REQUIRED`, `TEXT_COLUMNS`,
   `DECIMAL_COMMA_COLUMNS`, `BOOLEAN_COLUMNS`, `DEFAULTS` conforme o caso).
2. `transforms/<aba>.py`: normalize a coluna (use `col(nome, default)` para
   tolerar origem sem ela).
3. `core/schema.py::SAMPLE_SQL`: acrescente a coluna no exemplo.
4. Se o importador valida a coluna, acrescente a checagem em
   `validation/rules.py` e/ou no validador oficial.
5. `erps/synonyms.py`: sinônimos para o auto-map pegar a coluna.

### Adicionar uma opção de execução

`core/config.py` (campo no `RunConfig`) → `app.py::_make_config` → `cli.py`
(argumento) → `web/templates/index.html` (checkbox em `options()`) → consumir no
transform/extractor. **Nunca** por variável de ambiente.

### Investigar uma planilha reprovada pelo importador

```bash
python validation/xlsx_validator.py saida/planilha_produtos_....xlsx
```

O JSON traz aba, linha, coluna, código e mensagem de cada erro. Depois procure a
regra correspondente em §8 e a etapa que a produz em §6.

### Debugar o mapeamento de um ERP novo

1. Interface → **Explorar banco** → listar tabelas (ignore as marcadas "log?").
2. Clique na tabela candidata → veja colunas e amostra.
3. **Gerar SELECT** para a aba desejada → ajuste o que ficou marcado
   `-- AJUSTAR`.
4. **Preview** → confira total de linhas e as colunas obrigatórias faltando.
5. **Sandbox SQL** para consultas exploratórias.
6. Gere com `strict` ligado; use as abas `itensInvalidos`/`codigosAlterados` e o
   log para entender o que ficou de fora.

---

## 16. Ambiente e dependências

`requirements.txt`:

```
Flask
SQLAlchemy>=2.0
pandas
openpyxl
unidecode

pytest              # dev

psycopg2-binary     # PostgreSQL (fallback automático p/ pg8000)
pg8000              # PostgreSQL puro-Python (fallback)
PyMySQL             # MySQL
pymssql             # SQL Server
# Firebird: pip install sqlalchemy-firebird firebird-driver  (precisa da fbclient nativa)
```

- Python 3.10+ (o código usa `X | None` e `set[int]` em anotações).
- SQLite não precisa de driver (stdlib) — usado pelos testes e pelo smoke test.
- Windows: `iniciar.bat` ativa a `venv`, abre o navegador e sobe o `app.py`. O
  fallback `psycopg2`→`pg8000` existe porque o Smart App Control do Windows
  bloqueia a DLL nativa em algumas máquinas.
- `.gitignore`: `__pycache__/`, `*.pyc`, `.pytest_cache/`, `venv/`, `.venv/`,
  `saida/`, `profiles/*.json`, `.env`, `*.xlsx`.
