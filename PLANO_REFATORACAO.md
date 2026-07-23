# Conversor Avançado — Análise, Arquitetura Final e Plano de Refatoração

> **Etapas 1–5 do processo.** Nenhum código foi escrito. Aguardando aprovação para a Etapa 6 (implementação).
>
> - **Projeto A** = `Conversor-Avanco` (pipeline por ERP: extractors → transformers → validators → excel_writer)
> - **Projeto B** = `conversor` (ferramenta genérica: SQL por aba + SQLAlchemy + schema declarativo + perfis)

---

## Etapa 1 — Entendimento

### Projeto A — `Conversor-Avanco` (~8.500 linhas de Python + 1.676 de HTML)

**Arquitetura:** pipeline batch orientado a ERP. `main.py` (549 l.) orquestra: conexão (`config/database_*.py`, um módulo por banco) → extractor dedicado por ERP (`extractors/`, 364–845 l. cada) → transformers por aba (`transformers/`, funções sobre DataFrames pandas) → validação pré-geração (`validators/rules.py`, 224 l.) → geração (`output/excel_writer.py`, 332 l.) → validação pós-geração (`output/xlsx_validator.py`, 807 l.). Interface web (`app.py`, 222 l.) roda o `main.py` via **subprocess** e transmite o log por **SSE**.

**Fluxo:** `.env` → conexão → `extract_all()` → resolução de códigos (balança/conflitos) → transformações → validação de conteúdo → `.xlsx` (com abas condicionais `itensInvalidos`, `codigosAlterados`, `clientesInvalidos`) → validador oficial → resumo.

**Pontos fortes**
- Pipeline completo com **validação de conteúdo em duas camadas** (DataFrames + xlsx final) refletindo as regras reais do NovoAvanço.
- **Conhecimento de negócio acumulado e testado em produção**: lógica de balança do Linear (código ← EAN curto, conflitos → `MAX+N`), dual-base GEDOOR com merge por GTIN-14, detecção automática de regime tributário, mojibake fix, `_clean_illegal` no writer, CST 10/70→60, PIS/COFINS por regime.
- Registros inválidos **não são descartados silenciosamente** — vão para abas próprias com motivo.
- Modo descoberta automática (`discovery/`) para bancos desconhecidos.
- SSE com progresso em tempo real na interface.

**Pontos fracos**
- **Sem classe base/contrato entre extractors** — duck typing com `hasattr()`; `extract_all()` retorna chaves diferentes por ERP (clientes/composição só funcionam no Linear; nos demais viram no-op silencioso com `returncode 0`, e a web reporta sucesso).
- **Validador xlsx duplicado**: `xlsx_validator.py` na raiz (1.299 l., órfão) vs `output/xlsx_validator.py` (807 l., usado) — **já divergiram em regra fiscal**.
- **Helpers duplicados com defaults inconsistentes**: `_format_decimal` em `precos.py` e `fiscais.py` (`'0,00'` vs `''`), `_normalize_bool` copiado, regex de limpeza alinhado "na mão" em 3+ lugares com o validador.
- **Estado global via `os.environ`** para passar opções ao transformer (`main.py:436` seta `TODOS_ESTOQUES` que `precos.py:32` lê).
- Adicionar ERP exige editar `main.py` em 2 pontos (viola open/closed); 5 módulos `config/database_*.py` quase idênticos.
- `app.py`: subprocess + parsing de log por texto (`EXCLUIDOS_JSON:`), `log_queues` global sem GC, "resultado = xlsx mais recente da pasta" (quebra com jobs concorrentes), `debug=True`, `SECRET_KEY` fixa.
- Higiene: ~15 scripts `diag_*/scan_*` soltos na raiz, planilhas e `.txt` versionados, `[DEBUG]` logado sempre, `if False:` morto, `index.html` monolítico.
- Zero testes automatizados.

### Projeto B — `conversor` (~1.870 linhas)

**Arquitetura:** ferramenta web genérica. `app.py` (283 l., rotas finas JSON) → `converter.py` (671 l., núcleo: conexão SQLAlchemy multi-banco, execução de SQL, formatação dirigida por schema, geração xlsx, introspecção, remap de pesáveis) → `schema.py` (315 l., **100% declarativo**: colunas, obrigatórias, tipos, defaults por aba). O usuário escreve um `SELECT ... AS colunaDestino` por aba; perfis por cliente em JSON.

**Fluxo:** conexão (ou perfil) → explorar banco / gerar SELECT rascunho → ajustar SQL por aba → preview com validação de colunas + total → gerar planilha (+ remap pesáveis opcional) → download.

**Pontos fortes**
- **Camada de banco exemplar**: SQLAlchemy único para 5 dialetos, fallback de driver (`psycopg2`→`pg8000`, `firebird-driver`→`fdb`), `URL.create` para path `.FDB` com espaços, timeouts por dialeto, `pool_pre_ping`, probe específico do Firebird. Substitui os 5 módulos `config/` do Projeto A com menos código e mais robustez.
- **`schema.py` como fonte única declarativa** — formatação, defaults, obrigatórias e template derivam dele; adicionar aba é trivial.
- **Perfis por cliente** (conexão + queries em JSON) — reuso imediato entre implantações.
- **Introspecção leve** (metadados + contagem aproximada por catálogo, flag de tabela de log), **gerador de SELECT** por heurística de sinônimos e **sandbox SQL** — excelentes para mapear ERP novo.
- Rotas finas, uniformes, JSON; front separado do backend.
- Remap de pesáveis genérico como **pós-processamento** (independe do ERP), com resolução de conflitos e aba `alterados`.

**Pontos fracos**
- **Zero validação de conteúdo** — só nomes de coluna. CPF inválido, EAN de 5 dígitos, `codigoProduto` duplicado: tudo passa para a planilha.
- Sem abas de rejeitados/inválidos — não há trilha do que ficou de fora.
- **Memória O(n)**: `run_query` materializa tudo em `list[dict]`; sem `yield_per`/streaming; writer com estilos célula-a-célula (sem `write_only`).
- **Senha em texto puro** nos perfis JSON (confirmado em `profiles/sup_maza.json`); SQL livre sem guarda (aceita `DROP`).
- Sinônimos do auto-map hardcoded no núcleo (`_SYNONYMS` em `converter.py`), não plugáveis.
- Nenhum conhecimento de ERP embutido — cada implantação re-descobre as regras (balança, regime, CST) manualmente no SQL.
- Zero testes; `debug=True`.

---

## Etapa 2 — Comparação

| Aspecto | Projeto A (Conversor-Avanco) | Projeto B (conversor) | Melhor abordagem | Justificativa |
|---|---|---|---|---|
| Arquitetura | Pipeline em camadas por ERP | Núcleo genérico + schema declarativo | **Híbrida (nova)** | Pipeline do A com contrato formal + genericidade do B como "extractor genérico" |
| Organização de pastas | Boa nas camadas, raiz poluída (~15 scripts soltos) | Enxuta (5 arquivos) | **B**, com camadas do A | Menos é mais; camadas só onde há responsabilidade real |
| Separação de responsabilidades | Camadas claras, mas regras vazam (SQL duplica transformer; env global) | Rotas finas / núcleo / schema — mas núcleo acumula 6 papéis | **A** (camadas) | Extração, transformação, validação e escrita são preocupações distintas; corrigir os vazamentos |
| Conexão a banco | 5 módulos quase idênticos, drivers diretos | SQLAlchemy único, fallback de drivers, timeouts | **B** | Menos código, mais bancos, mais robusto no Windows |
| Desempenho | pandas vetorizado; queries pesadas no banco | fetchall em list[dict] + writer com estilos | **A** (pandas) + corrigir | Vetorização ganha; adicionar `yield_per` e `write_only` opcional |
| Consumo de memória | DataFrames (razoável) | Tudo em RAM duplicado (rows + workbook estilizado) | **Nenhum — novo** | Streaming do B corrigido + writer `write_only` para volume alto |
| Legibilidade | Transformers legíveis; extractors longos com SQL gigante | Núcleo denso porém curto | **B** para o núcleo, **A** para transformers | Funções pequenas dirigidas por schema |
| Reutilização | Helpers duplicados entre transformers | Formatação centralizada dirigida por schema | **B** | `format_value` + schema elimina as cópias divergentes do A |
| Tratamento de erros | try/except tipado, mas no-ops silenciosos e returncode 0 em falha | Uniforme nas rotas (`{ok, message}`), vaza str(e) | **B** (padrão) + exceções de domínio | Respostas uniformes; erros de negócio como exceções próprias, nunca silenciosos |
| Validação | 2 camadas de conteúdo + abas de inválidos | Só nomes de coluna | **A** | É o coração do produto — a planilha precisa importar no NovoAvanço |
| Escalabilidade (novos ERPs) | Extractor novo + editar main.py em 2 pontos | Genérico: só escrever SQL (perfil) | **B como base, A como especialização** | ERP novo começa genérico (perfil); vira extractor dedicado quando as regras estabilizam |
| Facilidade de manutenção | Duplicações e contrato implícito custam caro | Pequeno e coeso | **B** | Fonte única de verdade (schema) + contrato explícito |
| Qualidade de código | Bom nos transformers; ruim na higiene | Consistente | **B** | Sem código morto, sem debug residual |
| Modularização | Alta (por camada e por ERP) | Baixa (converter.py faz 6 coisas) | **A** | Módulos por responsabilidade, não um "deus-módulo" |
| Desacoplamento | Env global, transformer com mapa de país do Linear | Sinônimos de ERP dentro do núcleo | **Nenhum — novo** | Config explícita (dataclass) injetada; conhecimento de ERP só em `erps/` |
| Extensibilidade | if/elif fixo | Schema declarativo extensível | **B** + registry | Auto-registro de extractors elimina o if/elif |
| Testabilidade | Funções puras testáveis, zero testes | Idem, zero testes | **Nenhum — novo** | Contrato formal + funções puras + pytest desde o início |
| Interface web | SSE tempo real, cards, modais — rica | Preview, perfis, explorar banco, sandbox — produtiva | **Fusão** | SSE do A + preview/perfis/introspecção do B |
| Conhecimento de negócio | Enorme (Linear, GEDOOR, SIG, GWPDV04, XKEY) | Nenhum | **A** | Ativo mais valioso do projeto; foi pago em horas de implantação |

---

## Etapa 3 — Melhor solução por componente

| Componente | Origem | Decisão |
|---|---|---|
| Camada de conexão | **B** | `core/db.py` com SQLAlchemy, fallback de drivers, timeouts. Elimina os 5 `config/database_*.py` do A |
| Schema (fonte única de verdade) | **B**, ampliado | Declarativo, mas ampliado com regras de **conteúdo** (regex de descrição, dígitos de NCM/CEST, faixas) que hoje estão espalhadas em 3+ lugares no A |
| Extractors por ERP (regras de negócio) | **A** | Migrar Linear, XKEY, GWPDV04, SIG, GEDOOR **reescritos sobre classe base formal** |
| Extractor genérico (SQL por aba + perfis) | **B** | Vira um extractor como os demais (`erps/generic.py`) — mesmo pipeline, mesma validação |
| Transformers | **A**, deduplicados | Funções puras; helpers unificados em `transforms/common.py` dirigidos pelo schema |
| Validação de conteúdo (pré) | **A** (`validators/rules.py`) | Reescrita lendo regras do schema |
| Validador xlsx (pós) | **A** (`output/xlsx_validator.py`, versão viva) | **Uma** cópia; a da raiz (1.299 l.) é descartada |
| Excel writer | **A** (`_clean_illegal`, abas condicionais) + **B** (estilos, freeze panes) | Novo, com `write_only` opcional para volume alto |
| Remap de pesáveis | **B** (pós-processamento genérico) + regras do **A** (detecção FLV, códigos ativos) | Hoje implementado 2× (dentro do SQL do Linear no A; em Python no B). Vira **um** módulo pós-processamento usado por todos |
| Interface web — backend | **B** (rotas finas JSON) + **A** (SSE) | Pipeline roda em thread com logging→queue. **Sem subprocess, sem parsing de log por texto** |
| Interface web — recursos | **B** (perfis, preview, explorar banco, gerar SELECT, sandbox) + **A** (progresso, cards de resumo, download) | Fusão |
| Perfis por cliente | **B** | Com senha **fora** do JSON (env/keyring) |
| Introspecção + auto-map | **B** | Sinônimos movidos para dado declarativo, não código do núcleo |
| Descoberta automática | **A** (`discovery/`) | Simplificada: gera **perfil genérico** (queries prontas) em vez de gerar SKILL_*.md |
| Restauração de backups | **A** (`restore_manager.py`) | Mantido como módulo utilitário independente |
| Config de execução | **Nova** | Dataclass `RunConfig` injetada — fim do `os.environ` como canal de comunicação |
| Testes | **Nova** | pytest: transformers, remap, validadores, schema (nenhum dos dois tem testes) |

**Existe solução melhor que as duas?** Sim, em três pontos, e ela está na arquitetura final:
1. **Contrato formal de dados** (`RawData` tipado + classe base `Extractor`) — nenhum dos dois tem; é a causa raiz dos no-ops silenciosos do A.
2. **Schema como fonte única também para conteúdo** — o A tem as regras certas, mas copiadas em SQL, transformer e 2 validadores; o B tem o mecanismo certo, mas só para colunas. Unir os dois elimina a classe inteira de bugs "regex divergente".
3. **Genérico e dedicado no mesmo pipeline** — no A, ERP novo custa um extractor inteiro; no B, ERP conhecido re-paga o custo a cada implantação. No novo projeto, ERP novo começa como **perfil genérico** (produtivo no dia 1, já com validação completa) e é **promovido** a extractor dedicado quando as regras estabilizam.

---

## Etapa 4 — Arquitetura Final

### Estrutura de pastas

```
conversor-avancado/
├── app.py                     # Flask fino: rotas JSON + SSE (sem lógica de negócio)
├── cli.py                     # CLI (substitui main.py): argumentos → RunConfig → pipeline
├── core/
│   ├── schema.py              # FONTE ÚNICA: abas, colunas, tipos, obrigatórias,
│   │                          #   defaults, regex de limpeza, regras de conteúdo
│   ├── db.py                  # SQLAlchemy: build_url, make_engine, fallbacks,
│   │                          #   run_query (com yield_per), test_connection, introspecção
│   ├── config.py              # RunConfig (dataclass): loja, estado, filtros, flags
│   ├── pipeline.py            # Orquestra: extract → transform → validate → write → post-validate
│   └── errors.py              # Exceções de domínio (ExtractionError, ValidationError...)
├── erps/
│   ├── base.py                # Extractor (ABC): extract() -> RawData; capacidades declaradas
│   ├── registry.py            # Auto-registro por nome (fim do if/elif do main.py)
│   ├── generic.py             # Extractor genérico: SQL por aba vindo do perfil (do Projeto B)
│   ├── linear.py              # Regras do A reescritas sobre a base
│   ├── xkey.py / gwpdv04.py / sig.py / gedoor.py
│   └── synonyms.py            # Dicionário de sinônimos p/ auto-map (dado, não código)
├── transforms/
│   ├── common.py              # format_decimal, norm_bool, clean_text — ÚNICOS, via schema
│   ├── dados.py / eans.py / precos.py / classificacao.py / fiscais.py / clientes.py
│   └── remap_pesaveis.py      # Pós-processamento único (fusão A+B)
├── validation/
│   ├── rules.py               # Pré-geração: conteúdo dos DataFrames (regras do schema)
│   └── xlsx_validator.py      # Pós-geração: valida o arquivo final (única cópia)
├── output/
│   └── writer.py              # openpyxl; estilos do B; _clean_illegal do A;
│                              #   abas condicionais; modo write_only p/ volume alto
├── web/
│   ├── templates/index.html   # Estrutura apenas
│   └── static/app.js|css      # JS/CSS separados (fim do monólito de 1.676 linhas)
├── tools/
│   ├── restore_manager.py     # Restauração de backups .sql (do A)
│   └── discovery.py           # Varredura + geração de PERFIL genérico (A simplificado)
├── profiles/                  # Perfis por cliente (JSON, SEM senha)
├── tests/
│   ├── test_transforms.py / test_remap.py / test_rules.py / test_schema.py
│   └── fixtures/              # mini-bancos SQLite de exemplo
└── requirements.txt
```

### Fluxo de dados

```mermaid
flowchart TD
    UI[Interface web / CLI] -->|RunConfig| P[core/pipeline.py]
    PR[profiles/*.json] --> UI
    P --> DB[core/db.py<br/>SQLAlchemy engine]
    DB --> EX{erps/registry}
    EX -->|ERP conhecido| ED[Extractor dedicado<br/>linear, gedoor, sig...]
    EX -->|ERP novo| EG[Extractor genérico<br/>SQL por aba do perfil]
    ED --> RD[RawData<br/>contrato tipado]
    EG --> RD
    RD --> T[transforms/*<br/>funções puras + schema]
    T --> RM[remap_pesaveis<br/>opcional]
    RM --> V1[validation/rules.py<br/>pré-geração]
    V1 -->|válidos| W[output/writer.py]
    V1 -->|inválidos + motivo| W
    W --> X[.xlsx<br/>abas + itensInvalidos + alterados]
    X --> V2[validation/xlsx_validator.py<br/>pós-geração]
    V2 --> R[Resumo estruturado<br/>JSON → SSE / stdout]
    S[core/schema.py] -.dirige.-> T
    S -.dirige.-> V1
    S -.dirige.-> V2
    S -.dirige.-> W
```

### Responsabilidades e interfaces

| Módulo | Responsabilidade | Interface |
|---|---|---|
| `core/schema.py` | Definir **o que** é uma planilha válida | Constantes declarativas; zero lógica |
| `core/db.py` | Conectar e executar SQL em qualquer dialeto | `make_engine(cfg)`, `run_query(engine, sql, chunk=None)`, `inspect_*` |
| `erps/base.py` | Contrato de extração | `class Extractor(ABC): capabilities: set[str]; def extract(self) -> RawData` |
| `RawData` | Transporte tipado entre extração e transformação | dataclass: `produtos, eans, precos, classificacao, fiscais, clientes?...` (DataFrames) |
| `transforms/*` | Normalizar RawData → DataFrames finais por aba | Funções puras `(df, cfg, schema) -> (validos, invalidos)` |
| `validation/*` | Garantir importabilidade no NovoAvanço | `validate_frames(frames) -> Report`, `validate_workbook(path) -> Report` |
| `core/pipeline.py` | Ordem, logging, resumo | `run(config, progress_cb) -> Summary` |
| `app.py` | HTTP apenas | rotas finas; pipeline em thread; logging handler → queue → SSE |

**Decisões-chave (e o que elas eliminam):**

1. `Extractor` ABC com `capabilities` declaradas (`{"produtos", "clientes", "composicao"}`) — a UI/CLI sabe **antes** de rodar o que cada ERP suporta. Elimina os no-ops silenciosos do A.
2. `RawData` dataclass — chaves erradas quebram na hora, não 3 camadas depois. Elimina o contrato implícito divergente do A.
3. Schema dirige transformação, validação e escrita — regex e formatos declarados **uma vez**. Elimina os helpers duplicados do A e a ausência de validação do B.
4. `RunConfig` injetado — elimina `os.environ` como canal de comunicação.
5. Pipeline importado direto pelo Flask (thread + logging handler) — elimina subprocess, parsing de log por texto e "xlsx mais recente da pasta".
6. Registry de extractors — adicionar ERP = criar 1 arquivo em `erps/`. Elimina a edição do `main.py` em 2 pontos.

---

## Etapa 5 — Plano de Refatoração

### 5.1 Reaproveitado do Projeto A (Conversor-Avanco)

| Item | Destino | Motivo |
|---|---|---|
| Regras de negócio dos extractors (Linear: balança/CTE/conflitos; GEDOOR: dual-base+GTIN-14+mojibake+léxico fiscal; SIG; GWPDV04; XKEY) | `erps/*.py` (reescritos sobre a base) | Conhecimento pago em horas de implantação real; é o ativo mais valioso |
| Lógica dos transformers (PIS/COFINS por regime, CST 10/70→60, deduplicação de EAN com promoção de principal, validação CPF/CNPJ, fallbacks de clientes) | `transforms/*` | Correta e testada em produção; só deduplicar helpers |
| `output/xlsx_validator.py` (versão de 807 l.) | `validation/xlsx_validator.py` | Reflete as regras do importador oficial; regras movidas para o schema onde possível |
| `validators/rules.py` (16 regras pré-geração) | `validation/rules.py` | Segunda linha de defesa; reescrito para ler o schema |
| Abas condicionais `itensInvalidos` / `codigosAlterados` / `clientesInvalidos` com motivo | `output/writer.py` | Rastreabilidade do que ficou de fora — o B não tem nada disso |
| `_clean_illegal` (caracteres de controle) e cuidados de encoding Windows | `output/writer.py`, `core/` | Bugs reais já corrigidos; não reaprender |
| SSE / progresso em tempo real + cards de resumo | `app.py` + `web/` | Melhor UX das duas interfaces |
| `restore_manager.py` | `tools/` | Utilitário independente que funciona |
| `discovery/` (conceito) | `tools/discovery.py` | Simplificado: passa a gerar **perfil genérico** executável |

### 5.2 Reaproveitado do Projeto B (conversor)

| Item | Destino | Motivo |
|---|---|---|
| Camada SQLAlchemy completa (build_url, fallbacks psycopg2→pg8000 e firebird→fdb, timeouts, probe Firebird, `URL.create`) | `core/db.py` | Substitui 5 módulos do A com menos código e mais robustez |
| `schema.py` declarativo (SHEETS, REQUIRED, TEXT/DECIMAL/BOOLEAN, DEFAULTS, SAMPLE_SQL) | `core/schema.py` (ampliado com regras de conteúdo) | Mecanismo certo de fonte única |
| Modo genérico "SQL por aba" | `erps/generic.py` | Onboarding de ERP novo no dia 1, agora com validação completa |
| Perfis por cliente (JSON) | `profiles/` + rotas | Reuso entre implantações; senha sai do JSON |
| Introspecção leve (tabelas/colunas/amostra/contagem aproximada) + gerador de SELECT + sandbox | `core/db.py` + rotas | Acelera o mapeamento manual; sinônimos viram dado em `erps/synonyms.py` |
| Padrão de rotas finas `{ok, message}` | `app.py` | Uniforme e testável |
| Remap de pesáveis como pós-processamento (`compute_pesavel_remap`, `_rebuild_agrupamento`) | `transforms/remap_pesaveis.py` | Genérico (roda para qualquer ERP); enriquecido com regras do A (FLV, só ativos) |
| Estilos do writer (header, destaque de obrigatórias, freeze panes) | `output/writer.py` | Melhor UX da planilha |

### 5.3 Descartado

| Item | Origem | Motivo |
|---|---|---|
| `xlsx_validator.py` da raiz (1.299 l.) | A | Duplicata órfã já divergente da versão viva |
| Scripts `diag_*.py`, `scan_*.py`, `check_fdb.py`, `inspect_gedoor.py`, `validate_gedoor*.py` (~15 arquivos) | A | Código de investigação pontual; aprendizados já registrados nos SKILL_*.md |
| `config/database_*.py` (5 módulos) | A | Substituídos por `core/db.py` |
| Subprocess + parsing de log (`EXCLUIDOS_JSON:`) | A | Pipeline importado direto; resumo vira JSON estruturado |
| Comunicação via `os.environ` (`TODOS_ESTOQUES` etc.) | A | Substituída por `RunConfig` |
| `main.py` (if/elif de ERP/banco) | A | Substituído por `cli.py` + registry |
| Blocos mortos (`if False:`), logs `[DEBUG]` fixos, `CLAUDE - Copia.md`, planilhas/txt versionados | A | Higiene |
| `_SYNONYMS` hardcoded no núcleo | B | Vira dado declarativo |
| Senha em texto puro no perfil | B | Risco real confirmado; senha via env/keyring |
| SQL livre sem guarda nas rotas de geração | B | Guarda "somente SELECT/WITH" no modo genérico e sandbox |
| `.last_output.xlsx` único sobrescrito | B | Saída por job com nome determinístico (concorrência segura) |
| Apollo extractor | A | Ainda "em mapeamento", sem banco do cliente; re-adicionar via registry quando o `.fdb` chegar |

### 5.4 Reescrito do zero

| Item | Motivo |
|---|---|
| `erps/base.py` + `RawData` + `registry.py` | Não existe em nenhum dos dois; resolve a causa raiz dos no-ops silenciosos e do contrato divergente |
| `core/pipeline.py` | Orquestração limpa com callbacks de progresso, exceções de domínio e resumo estruturado (substitui os 549 l. do `main.py`) |
| `core/config.py` (`RunConfig`) | Fim do estado global |
| `transforms/common.py` | Helpers únicos dirigidos pelo schema (hoje: 3+ cópias com defaults divergentes) |
| `run_query` com `yield_per` + writer `write_only` opcional | Corrige o consumo de memória O(n)×2 do B para catálogos grandes |
| `tests/` (pytest) | Nenhum dos dois tem testes; remap e validadores são as lógicas mais delicadas e ficam sem rede hoje |
| Front (`web/`) | HTML/JS/CSS separados; funcionalidade = fusão A+B, código novo e enxuto |

### 5.5 Autocrítica (checklist obrigatório)

- **Código duplicado?** Eliminado por construção: 1 validador, 1 conjunto de helpers, 1 camada de banco, 1 remap — todos dirigidos pelo schema.
- **Responsabilidade mal definida?** Cada módulo tem 1 papel; o "deus-módulo" `converter.py` do B foi fatiado; o `main.py` do A virou pipeline + config + registry.
- **Abstração desnecessária?** Só 1 ABC (`Extractor`) e 2 dataclasses (`RawData`, `RunConfig`) — o mínimo para tornar o contrato explícito. Sem camadas de indireção extras, sem plugin system genérico.
- **Gargalo de performance?** Os dois conhecidos (fetchall do B, estilos célula-a-célula) têm mitigação planejada (`yield_per`, `write_only` opcional). Queries pesadas continuam no banco (A).
- **Solução mais simples?** O modo genérico do B **é** a solução simples e permanece o caminho padrão para ERP novo; extractors dedicados só existem onde as regras justificam.
- **Herdando problema de algum projeto?** Riscos herdados conscientemente: dependência de pandas (A) — justificada pela vetorização; heurística "EAN curto < 6" do remap — mantida, mas agora com testes unitários e constante nomeada.
- **Copiando ou melhorando?** Nenhum arquivo é copiado; regras de negócio migram para cima de contratos novos, e cada regra passa a ter fonte única.

---

## Próximo passo

**Aguardando aprovação** para iniciar a Etapa 6 (implementação incremental), na ordem proposta:

1. `core/schema.py` + `core/db.py` + `core/config.py` + testes
2. `erps/base.py` + `registry.py` + `erps/generic.py` (fluxo genérico ponta a ponta funcionando)
3. `transforms/` + `validation/` + `output/writer.py` + remap (pipeline completo com validação)
4. Extractors dedicados: `linear.py` → `sig.py` → `gwpdv04.py` → `xkey.py` → `gedoor.py`
5. `app.py` + `web/` (interface: fusão A+B com SSE)
6. `tools/` (restore, discovery) + polimento final
