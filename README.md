# Conversor Avançado — ERP → NovoAvanço

Ferramenta interna da Avanço Informática que lê o banco de dados de um ERP
qualquer e gera as **planilhas Excel padronizadas** para importação no
NovoAvanço.

Terceira implementação do conversor: fusão dos dois projetos anteriores
(`Conversor-Avanco`, pipeline por ERP; e `conversor`, ferramenta genérica com SQL
por aba), aproveitando os pontos fortes de cada um. A análise que originou esta
arquitetura está em [PLANO_REFATORACAO.md](PLANO_REFATORACAO.md); o que ainda
falta está em [PENDENCIAS.md](PENDENCIAS.md); a documentação técnica completa
(para fazer ajustes com segurança) está em [DOCUMENTACAO.md](DOCUMENTACAO.md).

---

## O que o sistema entrega

Duas planilhas **separadas**, cada uma baixável pela interface:

| Planilha | Abas fixas | Abas condicionais (só saem se houver conteúdo) |
|---|---|---|
| **Produtos** (principal) | `dados`, `agrupamentoEan`, `precos`, `classificacaoMercadologica`, `dadosFiscaisEstaduais` | `codigosAlterados`, `itensInvalidos` |
| **Clientes/Fornecedores** | `clientes` | `autorizados`, `clientesInvalidos` |

Toda planilha de produtos gerada passa por um **validador oficial pós-geração**
(as regras do importador do NovoAvanço) e o resultado aparece nos cards de resumo
da interface.

---

## Como executar

```bash
pip install -r requirements.txt
```

Interface web (recomendado) em <http://127.0.0.1:5000>:

```bash
python app.py
```

No Windows há o atalho `iniciar.bat` (ativa a `venv`, abre o navegador e sobe o
servidor).

Linha de comando:

```bash
python cli.py --help
```

Verificação rápida de que o pipeline está saudável (SQLite de demonstração, sem
banco externo):

```bash
python smoke_test.py
```

Suíte de testes (80 testes):

```bash
python -m pytest
```

---

## Modos de operação

### 1. Genérico (SQL por aba) — qualquer ERP, produtivo no dia 1

Você escreve um `SELECT ... AS <colunaDestino>` por aba. O sistema ajuda:
**Explorar banco** lista tabelas/colunas/amostra e **Gerar SELECT** monta o
rascunho automaticamente, casando os nomes de coluna por sinônimos. O modo
genérico passa pelo **mesmo** pipeline de transformação e validação dos ERPs
dedicados.

### 2. ERPs dedicados — regras embutidas, basta conectar

| ERP | Banco | Capacidades | Observação |
|---|---|---|---|
| Linear | MySQL | produtos + clientes | balança/conflito de código, multi-loja, autorizados |
| XKEY | MySQL | produtos | banco esperado `camacho_publico`, Simples Nacional |
| GWPDV04 | SQL Server | produtos | exige login SQL (não há Windows Authentication) |
| SIG | PostgreSQL | produtos | produto = grade (`estoque_produto_grade`) |
| GEDOOR | Firebird 2.5 | produtos | **duas bases** (gerencial + fiscal), vínculo por EAN |

---

## Funcionalidades

**Conexão e exploração do banco de origem**

- Uma única camada SQLAlchemy para PostgreSQL, MySQL, SQL Server, Firebird e SQLite.
- Fallback automático de driver: `psycopg2` → `pg8000`, `firebird-driver` → `fdb`.
- Timeouts por dialeto, `pool_pre_ping`, probe específico do Firebird.
- **Testar conexão** com a mensagem de erro real do banco.
- **Explorar banco**: lista tabelas com contagem aproximada vinda do catálogo
  (instantânea), marca tabelas com cara de log/histórico, mostra colunas
  (tipo/PK/nullable) e amostra de 20 linhas.
- **Gerar SELECT**: rascunho de `SELECT ... AS colunaDestino` por heurística de
  sinônimos, com `UPPER()` onde o layout exige e marcação
  `-- AJUSTAR (obrigatória)` no que não casou.
- **Sandbox SQL**: executa um SELECT livre (até 1000 linhas) para investigar o banco.
- **Guarda de segurança**: só `SELECT`/`WITH` e um único comando por consulta —
  `DROP`/`DELETE`/`UPDATE`/`INSERT`/`TRUNCATE` são rejeitados.

**Geração das planilhas**

- **Preview por aba**: executa a consulta, mostra 20 linhas, o total de linhas e
  valida as colunas (obrigatórias faltando / colunas fora do layout).
- Pipeline único: extração → transformação → validação de conteúdo → `.xlsx` →
  validação do arquivo gerado → resumo estruturado.
- **Progresso em tempo real** por SSE, com o log completo na tela.
- **Download por job** (nada de "arquivo mais recente da pasta"), nome de arquivo
  com timestamp em `saida/`.
- **Template vazio** de produtos para download.

**Regras de negócio aplicadas automaticamente**

- Normalização de descrições (sem acento, CAIXA ALTA, só os caracteres aceitos,
  truncagem 140/40), unidades (2 letras, fallback `UN`), NCM (8 dígitos), CEST
  (7 dígitos ou vazio), ANP (9 dígitos), booleanos (`true`/`false`) e decimais no
  padrão `0000,00` (vírgula).
- **Remap de pesáveis → EAN** (opcional, funciona em qualquer ERP): produto de
  balança com EAN curto assume o EAN como código; quem tinha aquele código é
  renumerado para `MAX+N`; a aba `agrupamentoEan` é reconstruída e tudo é
  registrado na aba `codigosAlterados`.
- **PIS/COFINS**: alíquota só quando CST = 1; `incidePisCofins` derivado do CST.
- **ICMS**: CST `10`/`70` → `60` (ST); CST `40`/`41`/`60` → alíquotas zeradas.
- **Estoque negativo** zerado por padrão (desmarcável).
- **Deduplicação global de EAN** com eleição de um único principal por produto.
- **Coerência entre abas**: linhas cujo `codigoProduto` não existe na aba `dados`
  são removidas das outras abas (e o log diz quantas).
- **Clientes**: CPF/CNPJ com dígitos verificadores, zero-padding automático,
  `tipoPessoa` derivado do documento, IE `ISENTO`, CEP/telefone/UF/país com
  fallback, e-mail inválido substituído e registrado na observação.

**Validação em duas camadas**

- **Pré-geração** (`validation/rules.py`): 16 grupos de regras sobre os
  DataFrames — duplicidade de código/EAN, obrigatórios vazios, unidade, origem,
  NCM/CEST, fatores, `cstIcms`, alíquota × CST, órfãos entre abas, mais avisos
  (EAN principal ausente, CEST para CST 60, CST 20 etc.).
- **Pós-geração** (`validation/xlsx_validator*.py`): relê o `.xlsx` gerado com as
  regras do importador oficial e devolve erro por aba/linha/coluna, com código.
- Erros críticos **bloqueiam** a geração por padrão (desmarcável na interface).
- Registros inválidos **nunca desaparecem**: vão para `itensInvalidos` /
  `clientesInvalidos` com o motivo preenchido.

**Perfis por cliente**

- Salva ERP + conexão + SQL de cada aba + opções em JSON dentro de `profiles/`.
- A senha só é gravada se você marcar "Salvar senha no perfil".
- Carregar / salvar / excluir pela própria interface.

**Utilitário**

- `tools/restore_manager.py`: restaura backups `.sql` do Linear no MySQL
  (streaming por `stdin`, `max_allowed_packet` de 1 GB, contagem de tabelas no
  final, arquivo com `ERROR` conta como falha). Hoje só por CLI.

---

## Estrutura do projeto

```
core/        schema.py  → FONTE ÚNICA do layout e das regras de conteúdo
             db.py      → SQLAlchemy multi-banco, guarda só-SELECT, introspecção
             config.py  → RunConfig (dataclass injetada; sem estado global)
             pipeline.py→ extract → transform → validate → write → pós-validação
             suggest.py → gerador de rascunho de SELECT
             errors.py  → exceções de domínio
erps/        base.py    → contrato (Extractor ABC + RawData/ClientesData)
             registry.py→ auto-registro via @register
             generic.py · linear.py · xkey.py · gwpdv04.py · sig.py · gedoor.py
             synonyms.py→ sinônimos de coluna (dado, não código)
transforms/  common.py (helpers únicos) · dados · eans · precos ·
             classificacao · fiscais · clientes · remap_pesaveis
validation/  rules.py (pré-geração) · xlsx_validator.py ·
             xlsx_validator_clientes.py (validadores oficiais, pós-geração)
output/      writer.py  → .xlsx dirigido pelo schema, abas condicionais
planilhas/   loader.py  → leitura/detecção (xlsx, xls, csv, ods) com pandas
             store.py   → datasets em memória, com TTL
             operations/→ registro plugável de operações em massa
             history.py → auditoria em SQLite
             routes.py  → blueprint /planilhas
web/         templates/index.html (interface Bootstrap 5 + SSE)
             templates/planilhas.html + static/planilhas.js (2ª página)
tools/       restore_manager.py
profiles/    perfis por cliente (.json, fora do git)
saida/       planilhas geradas (fora do git)
data/        planilhas.db — histórico do módulo /planilhas (fora do git)
tests/       110 testes pytest
app.py       Flask (rotas finas JSON + SSE)   ·   cli.py  CLI
smoke_test.py  pipeline genérico contra SQLite de demonstração
```

## Segunda página: manipulação em massa de planilhas (`/planilhas`)

Independente do fluxo ERP → NovoAvanço. Para trabalho recorrente de migração
em cima de planilhas prontas:

- **Upload** por drag-and-drop de `.xlsx`, `.xlsm`, `.xls`, `.csv`, `.txt`,
  `.ods`. Abas do Excel são listadas para escolha; separador e encoding de CSV
  são detectados automaticamente, com override manual quando a detecção erra.
- **Preview**: nome, tipo inferido (texto/número/data), vazios e distintos por
  coluna, total de linhas, e amostra paginada **sob demanda** — o arquivo
  inteiro nunca trafega para o browser.
- **Substituição em massa por ID**: planilha A é atualizada com valores da
  planilha B casando pelo ID, por N regras "coluna X em A ← coluna Y em B".
  Normalização opcional do ID (trim / caixa). Linha sem correspondência
  **mantém o valor original** e entra no relatório de não encontrados.
  Saída: `.xlsx` atualizado + `.csv` dos IDs órfãos.
- **A planilha baixada é o arquivo original**: para `.xlsx`/`.xlsm` o workbook
  é aberto e só as células alteradas são reescritas, então as **outras abas**,
  a formatação e as fórmulas do resto continuam lá. Em `.xls`/`.ods` todas as
  abas são regravadas em `.xlsx` (a formatação se perde, as abas não).
- **Histórico** em SQLite (`data/planilhas.db`) para auditoria simples.

Código não é número: uma célula de texto com zeros à esquerda (`0099991`,
CNPJ, EAN) é preservada como texto na leitura — do contrário o merge por ID
quebraria silenciosamente.

### Adicionar uma operação nova

O tipo de operação é plugável. Crie `planilhas/operations/<nome>.py`,
subclasse `Operation` declarando `inputs` (planilhas exigidas) e `fields`
(campos do formulário: `column`, `bool`, `text`, `select`, `rules`),
implemente `run(ctx) -> OperationResult` e chame `register()` no fim do
arquivo — depois importe o módulo em `planilhas/operations/__init__.py`.
Rota, template e JavaScript se adaptam sozinhos: o formulário é montado a
partir da declaração.

---

## Regras de ouro para manutenção

- **Adicionar um ERP** = criar **um** arquivo em `erps/` com `@register`. Nenhum
  outro arquivo precisa ser editado (o registry varre o pacote).
- **Adicionar uma operação em massa** = criar **um** arquivo em
  `planilhas/operations/` e registrá-lo. Sem tocar em rota nem em frontend.
- **Mudar layout, formato ou regra de conteúdo** = editar **apenas**
  `core/schema.py`. Ele dirige transforms, validação e writer.
- **Nunca** passar informação entre camadas por variável de ambiente — tudo vai
  no `RunConfig`.
- Erro de negócio é exceção de domínio (`core/errors.py`), nunca no-op silencioso.

## Fluxo de uso (interface)

1. Escolha o ERP (ou Genérico) e preencha a conexão → **Testar conexão**.
2. (Genérico) Ajuste o SQL de cada aba; use **Explorar banco** → **Gerar SELECT**
   para começar; **Preview** valida as colunas e mostra o total.
3. **Gerar planilha de PRODUTOS** (ou de CLIENTES) → acompanhe o log em tempo
   real → **Baixar planilha gerada**.
4. Salve tudo como **perfil** para reutilizar na próxima implantação.

## Estado atual

- Modo genérico: testado ponta a ponta (`smoke_test.py` e `tests/`).
- Planilha de clientes: testada.
- **5 extractors dedicados: portados e importáveis, mas ainda não validados
  contra banco real** — é a pendência de prioridade alta. Ver
  [PENDENCIAS.md](PENDENCIAS.md).
