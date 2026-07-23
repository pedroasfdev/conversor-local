# PENDÊNCIAS — Conversor Avançado

O que ficou para fazer (pode ser executado por outro modelo/sessão).

O sistema está **usável**: interface web, modo genérico ponta a ponta testado
(preview → gerar → SSE → download), planilha de clientes testada, 6 extractors
registrados (`generic`, `linear`, `xkey`, `gwpdv04`, `sig`, `gedoor`).

**Estado verificado (2026-07-13):** o pipeline genérico foi re-executado contra
um SQLite de demonstração — extração das 5 abas, remap de pesáveis, validação de
conteúdo, geração do `.xlsx` e validador oficial pós-geração — com resultado
`ok=True`, 6 abas (5 fixas + `codigosAlterados`), `totalErrors=0` e estoque
negativo zerado. O script está na seção 5 e pode ser rodado a qualquer momento.
Falta o principal: **validação dos 5 extractors dedicados contra banco real**
(item 2 abaixo). A suíte pytest do item 1 já existe e passa.

## 1. Testes automatizados — CONCLUÍDO (2026-07-13)

Suíte em `tests/` com **80 testes, todos passando** (`python -m pytest`).
Config em `pytest.ini` + `conftest.py` (ajusta o `sys.path`); `pytest` adicionado
ao `requirements.txt`.

- [x] `tests/test_pipeline_generic.py` — ponta a ponta com SQLite (fixture
  `tmp_path`): banco com 1 produto normal, 1 pesável de EAN curto, 1 com estoque
  negativo e 1 com código que colide com o EAN do pesável. Confere abas geradas,
  `codigosAlterados` com 2 linhas (`2→123`, `123→124`), `post_validation.ok`,
  `totalErrors=0` e estoque negativo `"0,00"`; + caso sem remap (0 alterados,
  sem aba `codigosAlterados`).
- [x] `tests/test_remap.py` — `compute_remap` (sem pesáveis; pesável EAN curto;
  dois pesáveis no mesmo EAN → 1º ganha; conflito de código → MAX+N pulando
  colisões) e `_rebuild_agrupamento` (EAN sintético acompanha o código novo,
  dedup, principal = maior EAN numérico) + `apply_remap` integrado.
- [x] `tests/test_transforms.py` — `clean_text`, `fmt_ncm`/`fmt_cest`,
  `normalize_bool`, `format_decimal`, `transform_eans`, `transform_fiscais`
  (CST 10/70→60; 40/41/60 zeram alíquotas; estado do config) e `transform_dados`
  (descrição inválida / código ausente → itensInvalidos; incidePisCofins).
  OBS: descoberto no teste — em `clean_text`, a vírgula é removida pelo regex
  de caracteres permitidos ANTES do `replace(",", ".")`, então esse replace é
  no-op (ver item 4).
- [x] `tests/test_clientes.py` — CPF/CNPJ (dígitos verificadores), zero-padding
  ≤10→11 e 12-13→14, tipoPessoa derivado do tamanho do documento, e-mail
  inválido → fallback + `EMAIL_INVALIDO:` na observação, limiteCompra negativo
  → clientesInvalidos.
- [x] `tests/test_rules.py` — baseline limpo + cada regra de `validate_frames`
  disparada individualmente (duplicidade de código/EAN, obrigatórias vazias/
  ausentes, unidade, origem, CEST/NCM, fator, cstIcms, CST×alíquota, órfãos e
  os avisos de principal/PIS-COFINS/CEST-CST60/CST20).
- [x] `tests/test_schema_consistency.py` — invariantes: `REQUIRED ⊆ SHEETS`;
  tipos (TEXT/DECIMAL/BOOLEAN/GENERAL_INT) não se sobrepõem; `ALIASES` e
  `DEFAULTS` apontam para colunas existentes; `SAMPLE_SQL` cobre todas as abas;
  `canonicalize_columns` renomeia aliases.
- [x] `tests/test_db_guard.py` — `ensure_select` rejeita
  `DROP/DELETE/UPDATE/INSERT/TRUNCATE`, vazio e múltiplos statements; aceita
  `SELECT`, `WITH ... SELECT`, comentário inicial e um único `SELECT ...;`.

Como rodar: `pip install -r requirements.txt` e `python -m pytest` na raiz.

## 2. Extractors dedicados — validar em banco real (prioridade alta)

Os 5 foram portados por agentes a partir dos originais e passam no import, mas
NÃO foram executados contra banco real (não há como no ambiente de
desenvolvimento). Antes de usar em produção:

- [ ] **Linear**: rodar contra um banco de cliente e comparar a planilha gerada
  com a do projeto antigo (mesma contagem por aba, mesmos codigosAlterados —
  atenção a BUG-005/BUG-006). Conferir clientes/autorizados (convenção
  invertida de `cg1_ativo`).
- [ ] **XKEY**: validar contra `camacho_publico` (merge de `unidades_saida`
  agora é feito dentro do extractor).
- [ ] **GWPDV04**: ATENÇÃO — o projeto antigo usava Windows Authentication
  (pyodbc); a stack nova usa pymssql (usuário/senha SQL). Criar um login SQL
  no servidor do cliente OU adicionar suporte a pyodbc no `core/db.py`
  (`mssql+pyodbc` com `Trusted_Connection=yes`).
- [ ] **SIG**: validar contra `comercialaquino` (estadoId agora vem do config,
  não mais fixo 'MG').
- [ ] **GEDOOR**: exige `sqlalchemy-firebird` + `firebird-driver`/`fdb`
  instalados. Validar dual-base (campo "Banco FISCAL" na interface), mojibake
  e reparo de descrições contra o LOGO ALI.
- [ ] Comparação automatizada: script que gera a planilha nos dois projetos e
  faz diff célula a célula (openpyxl) — recomendado para o Linear.

## 3. Funcionalidades não portadas (decisão consciente, fazer se precisar)

- [ ] **Preços Iguais (Linear)** — `st_semelhante`/`es1_semelhante`, layout
  `Modelo_Importacao_Precos_Iguais.xlsx`. Portar de
  `Conversor-Avanco/transformers/precos_iguais.py` +
  `output/excel_writer_precos_iguais.py` como nova capability `"precos_iguais"`
  no `LinearExtractor` + botão na interface.
- [ ] **Composição de produtos (Linear)** — capability `"composicao"`, portar
  `write_excel_composicao` do writer antigo.
- [ ] **Apollo (Firebird)** — aguardando `.fbk`/`.fdb` do cliente; criar
  `erps/apollo.py` quando chegar.
- [ ] **Restauração de backups na interface** — `tools/restore_manager.py` foi
  copiado e funciona por CLI; a integração web (preview de arquivos, progresso
  SSE, preenchimento automático do campo banco) não foi refeita. Modelo:
  `Conversor-Avanco/SKILL_RESTAURACAO.md`.
- [ ] **Discovery automático** — o modo genérico + "Explorar banco" +
  "Gerar SELECT" cobrem o caso; se quiser o scanner com score de confiança,
  portar de `Conversor-Avanco/discovery/`.

## 4. Melhorias menores

- [ ] `output/writer.py`: modo `write_only` para catálogos muito grandes
  (>200k linhas) — hoje usa o modo normal com estilos.
- [ ] `validation/xlsx_validator.py` e `xlsx_validator_clientes.py` foram
  copiados do projeto antigo (cópia única, funcionais). Refatorar depois para
  ler limites/regex do `core/schema.py` (hoje duplicam algumas constantes).
- [ ] Interface: modal com detalhes dos itens inválidos/alterados (hoje só
  cards de contagem + abas na própria planilha).
- [ ] `app.py`: se for expor fora de 127.0.0.1, adicionar autenticação e
  remover `str(e)` cru das respostas de erro.
- [ ] Empacotar `iniciar.bat` (subir servidor + abrir navegador) se o time
  usar assim no Windows.
- [ ] `transforms/common.py::clean_text`: a docstring diz que `,` vira `.`, mas
  o regex `DESC_ALLOWED_RE` remove a vírgula ANTES do `replace(",", ".")` — o
  replace nunca tem efeito (ex.: "1,5L" → "15L"). Decidir se a vírgula deve
  virar ponto (mover o replace para antes do regex) ou ajustar a docstring.
  Coberto pelo teste `test_clean_text_virgula_e_removida_pelo_filtro`, que hoje
  documenta o comportamento real.

## 5. Como testar rápido (smoke test — verificado)

Cria um SQLite de demonstração e roda o pipeline genérico ponta a ponta, sem
interface. Rode da raiz do projeto (`python smoke_test.py`). Não depende de
banco externo — só de `pandas`, `sqlalchemy`, `openpyxl` e `unidecode`
(já em `requirements.txt`).

```python
# smoke_test.py — pipeline genérico contra SQLite de demonstração
import os, sqlite3, tempfile, logging
logging.basicConfig(level=logging.INFO, format="%(message)s")
from core.config import RunConfig
from core import pipeline, schema

# 1) Banco de demonstração: 1 normal | 1 pesável (KG) com EAN curto '123' |
#    1 com estoque negativo | 1 cujo código (123) colide com o EAN do pesável
db_path = os.path.join(tempfile.gettempdir(), "smoke_demo.sqlite")
if os.path.exists(db_path):
    os.remove(db_path)
con = sqlite3.connect(db_path); cur = con.cursor()
cur.executescript("""
CREATE TABLE produtos (codigo TEXT, ean TEXT, descricao TEXT, unidade TEXT,
    marca TEXT, peso REAL, cest TEXT, ncm TEXT, pis_cst TEXT, pis_aliq REAL,
    cofins_cst TEXT, cofins_aliq REAL);
CREATE TABLE produto_eans (codigo_produto TEXT, ean TEXT, principal TEXT);
CREATE TABLE precos (codigo TEXT, venda REAL, custo REAL, pmz REAL, estoque REAL);
CREATE TABLE classificacao (codigo TEXT, depto TEXT, categoria TEXT, subcategoria TEXT);
CREATE TABLE fiscal_estadual (codigo TEXT, uf TEXT, aliq REAL, cst TEXT, peso REAL);
INSERT INTO produtos VALUES
 ('1','7891000100103','ARROZ TIPO 1 5KG','UN','Local',5.0,'','19059090','01',1.65,'02',7.6),
 ('2','123','BANANA PRATA KG','KG','Local',0.0,'','08039000','01',1.65,'02',7.6),
 ('3','7890000000031','LEITE INTEGRAL 1L','UN','Local',1.0,'','04012010','01',1.65,'02',7.6),
 ('123','7899999999994','OLEO DE SOJA 900ML','UN','Local',0.9,'','15079011','01',1.65,'02',7.6);
INSERT INTO produto_eans VALUES
 ('1','7891000100103','true'),('2','123','true'),
 ('3','7890000000031','true'),('123','7899999999994','true');
INSERT INTO precos VALUES
 ('1',25.90,20.0,21.0,10.0),('2',5.99,3.0,3.5,50.0),
 ('3',4.50,3.2,3.4,-8.0),('123',7.80,6.0,6.2,30.0);
INSERT INTO classificacao VALUES
 ('1','MERCEARIA','GRAOS','ARROZ'),('2','HORTIFRUTI','FRUTAS','BANANA'),
 ('3','LATICINIOS','LEITES','INTEGRAL'),('123','MERCEARIA','OLEOS','SOJA');
INSERT INTO fiscal_estadual VALUES
 ('1','MG',18.0,'00',5.0),('2','MG',18.0,'00',0.0),
 ('3','MG',18.0,'00',1.0),('123','MG',18.0,'00',0.9);
""")
con.commit(); con.close()

# 2) Modo genérico: o SAMPLE_SQL do schema serve direto; só derivamos
#    tipoPesoVariavel da unidade 'KG' para marcar o pesável.
queries = dict(schema.SAMPLE_SQL)
queries["dados"] = queries["dados"].replace(
    "    'false'             AS tipoPesoVariavel,",
    "    CASE WHEN p.unidade='KG' THEN 'true' ELSE 'false' END AS tipoPesoVariavel,")

cfg = RunConfig(
    connection={"dbtype": "sqlite", "database": db_path},
    erp="generic", queries=queries, remap_pesaveis=True,
    output_dir=tempfile.gettempdir(), strict=False,
)

# 3) Roda e confere
s = pipeline.run_produtos(cfg)
assert s.ok is True, s.errors
assert s.alterados == 2, s.alterados
assert s.post_validation.get("ok") is True
assert s.post_validation["summary"]["totalErrors"] == 0
print("OK:", s.counts, "| alterados:", s.alterados,
      "| totalErrors:", s.post_validation["summary"]["totalErrors"])
```

Resultado esperado (confirmado em 2026-07-13):

- `ok=True`; 6 abas: `dados`, `agrupamentoEan`, `precos`,
  `classificacaoMercadologica`, `dadosFiscaisEstaduais` + `codigosAlterados`.
- `codigosAlterados` com 2 linhas: `2 → 123` (pesável assume o EAN curto) e
  `123 → 124` (produto cujo código colidiu recebe `MAX+1`).
- Validador oficial pós-geração: `totalErrors=0`, `totalProdutosDados=4`.
- Aba `precos`: estoque negativo do produto 3 sai como `"0,00"`
  (com `todos_estoques=False`).

Para clientes, o teste equivalente usa `pipeline.run_clientes` com uma
`clientes_query` (base em `schema.CLIENTES_SAMPLE_SQL`): um CPF inválido deve
sair na aba `clientesInvalidos` com o motivo preenchido.
