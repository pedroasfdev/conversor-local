# Conversor Avançado — ERP → NovoAvanço

Terceira implementação do conversor, unindo o melhor dos dois projetos anteriores
(`Conversor-Avanco` e `conversor`). Veja `PLANO_REFATORACAO.md` para a análise completa.

Gera duas planilhas **separadas**, com download pela interface:

1. **Produtos** (principal) — abas `dados`, `agrupamentoEan`, `precos`,
   `classificacaoMercadologica`, `dadosFiscaisEstaduais` + condicionais
   `codigosAlterados` e `itensInvalidos`.
2. **Clientes/Fornecedores** — aba `clientes` + condicionais `autorizados` e
   `clientesInvalidos`.

## Como executar

```
pip install -r requirements.txt
python app.py            # interface em http://127.0.0.1:5000
```

Ou por linha de comando: `python cli.py --help`.

## Modos de operação

- **Genérico (SQL por aba)** — para qualquer ERP: escreva um
  `SELECT ... AS <colunaDestino>` por aba (há gerador de rascunho no
  "Explorar banco"). Passa pelo MESMO pipeline de validação dos ERPs dedicados.
- **ERPs dedicados** — Linear (MySQL), XKEY (MySQL), GWPDV04 (SQL Server),
  SIG (PostgreSQL), GEDOOR (Firebird dual-base). Consultas e regras embutidas;
  basta conectar e gerar.

## Arquitetura (resumo)

```
core/       schema.py (fonte única do layout e das regras) · db.py (SQLAlchemy
            multi-banco, fallback de drivers, só-SELECT) · config.py (RunConfig)
            pipeline.py (extract → transform → validate → write → pós-validação)
erps/       base.py (contrato: Extractor ABC + RawData) · registry.py (auto-registro)
            generic.py · linear.py · xkey.py · gwpdv04.py · sig.py · gedoor.py
transforms/ normalização por aba (helpers únicos em common.py) + remap_pesaveis.py
validation/ rules.py (pré-geração) · xlsx_validator*.py (validador oficial, pós)
output/     writer.py (xlsx dirigido pelo schema, abas condicionais)
web/        interface (Bootstrap 5, SSE de progresso, download por job)
tools/      restore_manager.py (restauração de backups .sql)
profiles/   perfis por cliente (senha só é salva se você marcar a opção)
saida/      planilhas geradas
```

Regras principais:

- **Adicionar um ERP** = criar 1 arquivo em `erps/` com `@register`. Nada mais.
- **Mudar regra de layout/formato** = editar apenas `core/schema.py`.
- Registros inválidos nunca somem: vão para abas próprias com o motivo.
- Erros críticos de validação bloqueiam a geração (desmarcável na interface).
- Toda planilha gerada passa pelo validador oficial pós-geração; o resultado
  aparece nos cards de resumo.

## Fluxo de uso (interface)

1. Escolha o ERP (ou Genérico) e preencha a conexão → **Testar conexão**.
2. (Genérico) Ajuste o SQL de cada aba; use **Explorar banco** → **Gerar SELECT**
   para começar; **Preview** valida colunas e mostra o total.
3. **Gerar planilha de PRODUTOS** (ou de CLIENTES) → acompanhe o log em tempo
   real → **Baixar planilha gerada**.
4. Salve tudo como **perfil** para reuso.

## Pendências

Ver `PENDENCIAS.md` — inclui os testes automatizados a criar e itens de
validação em banco real.
