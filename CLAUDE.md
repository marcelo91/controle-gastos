# Controle de gastos

Aplicação pessoal e local para controlar entradas, contas a pagar e gastos extras a partir do extrato bancário.
Usuário único: Marcelo, engenheiro de dados sênior, ex-DBA. Converse em português do Brasil.

## Objetivo

- Subir o extrato por um botão e classificar os lançamentos automaticamente.
- Ver em uma tela o que entrou, o que saiu, quanto sobrou e quais contas do mês ainda não foram pagas.
- Fechar o mês por um botão: guardar o histórico e abrir o mês seguinte com as contas zeradas.
- Estratégia do usuário: concentrar os gastos em um único cartão de débito e usar o crédito só para parcelas.

## Stack

- Python 3, Streamlit na tela, SQLite no banco, pytest nos testes.
- Roda no WSL, em `~/projetos/controle-gastos`, aberto no navegador do Windows em `localhost:8501`.
- Banco em `dados/gastos.db`. Não usar `/mnt/c` para o banco: acesso lento e risco de trava.
- Abrir a tela: `.venv/bin/streamlit run app.py`. Testes: `.venv/bin/pytest`.
- Tudo local: nenhum dado financeiro sai da máquina.

## Estrutura sugerida

```
iniciar.sh             abre a tela; é o que o atalho do Windows chama
criar_atalho.sh        cria o atalho na área de trabalho do Windows
app.py                 tela (Streamlit), sem regra de negócio
src/gastos/db.py       conexão, schema e migrações
src/gastos/carga.py    carga inicial a partir de dados/dados_iniciais.json
src/gastos/extrato.py  leitura de PDF e CSV
src/gastos/assinaturas.py  incluir, alterar e cancelar assinaturas e parcelas
src/gastos/regras.py   classificação
src/gastos/mes.py      status das contas, fechamento e reabertura
tests/                 pytest, com extratos fictícios em tests/fixtures/
```

## Modelo de dados

Dinheiro em centavos (INTEGER). Mês no formato `AAAA-MM`. Saída é negativa e entrada é positiva.

- `contas`: id, nome, tipo (`conta`, `dia_a_dia`, `entrada`), categoria, dia_vencimento (pode ser nulo), valor_padrao, valor_varia, ativa, calculado (`fatura_prevista`, `assinaturas_debito` ou nulo; só conta calculada tem valor_padrao nulo)
- `parcelas`: id, item, valor, primeira_cobranca, total_parcelas (nulo = assinatura), debito_a_partir_de, cancelada_a_partir_de (nulo = ativa; cancelar nunca apaga)
- `meses`: mes, status (`aberto`, `fechado`), fechado_em
- `contas_mes`: mes, conta_id, previsto (sempre positivo; nulo em conta calculada, que é somada na leitura até o fechamento gravar o valor), previsto_manual (valor real informado, vale no lugar do previsto), pago_manual (centavos; quita a conta, mas não entra em Sobrou, que confere com o banco); ao fechar, também pago e status finais
- `lancamentos`: id, hash (único), data, mes_referencia, descricao, valor, conta_id, classificado_por (`regra`, `manual`), arquivo_origem, documento (número do extrato), detalhe (estabelecimento ou favorecido, só no PDF). Documento e detalhe não entram no hash. Sem conta e sem classificado_por = a classificar; sem conta e com classificado_por = ignorado
- `regras`: id, palavra, sinal (`saida`, `entrada`), conta_id ou ignorar, prioridade (maior vence), origem (`inicial`, `usuario`)

## Regras de negócio

1. **Importação sem duplicar.** O hash usa data, valor, descrição normalizada e a ordem de ocorrência entre linhas idênticas do mesmo arquivo. Assim, dois gastos iguais no mesmo dia são mantidos, e reimportar o arquivo não cria nada.
2. **Classificação.** Normalizar maiúsculas e acentos. Ordem: ajuste manual, regras do usuário, regras iniciais. Saída sem regra fica "A classificar"; entrada sem regra vira "Outras entradas".
3. **O sinal importa.** ALUGUEL na saída é conta paga; na entrada é aluguel recebido.
4. **Aprendizado.** Ao corrigir uma classificação, oferecer a criação de uma regra. Ela vale para meses abertos e nunca altera mês fechado.
5. **Ignorar** linhas de saldo e de aplicação ou resgate automáticos.
6. **Status da conta:** Sem cobrança (previsto e pago zerados), Paga (pago >= previsto, ou qualquer pagamento se `valor_varia`), Atrasada (venceu sem quitar), Parcial, Pendente. Sem dia de vencimento, só atrasa depois do fim do mês.
7. **Falta pagar** = previsto menos pago nas contas não quitadas, nunca o valor cheio de uma conta paga em parte.
8. **Sobrou** = entradas menos saídas reais. **Sobra prevista** = entradas previstas menos contas e gastos planejados.
9. **Gastos extras** = o que passou do planejado em cada gasto do dia a dia, mais o que está sem classificação.
10. **Cartão.** Só a fatura aparece no extrato. A fatura prevista é a soma das parcelas ativas e das assinaturas ainda no crédito. Assinaturas já migradas somam em "ASSINATURAS NO DEBITO". A fatura paga no início do mês pertence ao mês anterior: o lançamento muda de mes_referencia, nunca de data.
11. **Fechar mês.** Em uma única transação: gravar valores e status finais, marcar como fechado e criar o mês seguinte com os valores padrão. Contas em aberto não somem: avisar antes de fechar e mostrar as pendências no mês seguinte, até que o pago além do previsto as cubra. Só fecha se não houver mês anterior aberto.
12. **Reabrir mês** é permitido e não pode apagar lançamentos.

## Etapas

Uma por vez, cada uma funcionando, testada e com commit próprio.

- [x] 1. Banco, migração e carga inicial
- [x] 2. Importação do extrato (PDF; CSV também é aceito)
- [x] 3. Classificação e regras que aprendem com as correções
- [x] 4. Painel do mês
- [x] 5. Fechar e reabrir o mês
- [x] 6. Atalho no Windows (backup no OneDrive dispensado pelo Marcelo)

**Critério da etapa 1:** com a carga inicial, os totais previstos de dezembro/2026 e janeiro/2027 devem bater com `dados/criterio_etapa1.json` (fora do git, por ter valores reais). O teste `tests/test_criterio_real.py` confere.

## Pendências a confirmar com o Marcelo

- Dia de vencimento de cada conta (carregadas sem dia por enquanto).
- Itens com `confirmar` em `dados/dados_iniciais.json`.

## Cuidados

- `dados/` guarda informação financeira pessoal: nunca versionar, nem copiar valores ou nomes reais para testes ou commits.
- O repositório no GitHub é público. Antes de cada commit, conferir que não há nada do extrato: nomes, estabelecimentos, valores, documentos, banco. Regras aprendidas ficam só no banco.
- O PDF é o formato principal: o CSV do banco não traz estabelecimento nem favorecido. Testes geram um PDF fictício; nunca usar o real.
- Não pedir nem guardar número de conta, cartão ou senha.
- Antes de qualquer migração que altere dados, copiar o banco.
