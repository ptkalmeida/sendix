# 01 — Visão geral: Emissor de NFS-e da Algorix

> Status: **APROVADO pela solicitante em 18/12/2026** — Fase 1 em execução.
> Elaborado em 18/12/2026 a partir das respostas da solicitante e da leitura do código existente.

## 1. Objetivo

Ferramenta de uso interno para emitir, consultar e cancelar as NFS-e de serviço da Algorix
pela API oficial do Sistema Nacional NFS-e (Sefin Nacional), sem depender do site do
Emissor Nacional para as tarefas do dia a dia.

## 2. Contexto

| Item | Valor |
|---|---|
| Emitente das notas | Algorix — CNPJ 05.903.733/0001-50 |
| Regime tributário | Lucro Presumido (não optante do Simples Nacional) |
| Município | Rio de Janeiro/RJ — IBGE 3304557 |
| Certificado | e-CNPJ A1 (.pfx) da Algorix — disponível |
| Responsável pelo projeto | Sendila Pinheiro Conceição (operação e manutenção) |
| Referência da API | Manual dos Contribuintes – Guia das APIs do Emissor Público Nacional, v1.0 (17/03/2025) |

### Ponto de partida (já existe e funciona em modo simulação)

`emissor_nfse_algorix/emitir_nfse.py` (Python 3.10+, openpyxl, lxml, cryptography, requests):

- lê a planilha mensal `Faturamento_NFSe_<mês>.xlsx` (abas "Notas do mês", "Parâmetros", "Tomadores");
- calcula e confere retenções (IRRF 1,5%; PIS/COFINS/CSLL 4,65%; PIS/COFINS próprios);
- monta a DPS, valida no XSD oficial v1.01 e assina (XMLDSig) com o certificado A1;
- `POST /nfse` (emissão), `GET /dps/{id}` (evita duplicidade), `GET /nfse/{chave}` (consulta);
- três modos: `simular` / `homologacao` (Produção Restrita) / `producao` (com confirmação digitada).

Não existe nenhum teste automatizado hoje.

## 3. Escopo da Fase 1 — NFS-e completa

| # | Entrega | Endpoint do manual |
|---|---|---|
| 1.1 | **Testes automatizados** do que já existe (rede de segurança antes de mexer) | — |
| 1.2 | **Cancelar NFS-e** (evento de cancelamento, com motivo e confirmação digitada) | `POST /nfse/{chave}/eventos` |
| 1.3 | **Consultar situação de uma nota** (dados + eventos vinculados, ex.: se já foi cancelada) | `GET /nfse/{chave}`, `GET /nfse/{chave}/eventos` |
| 1.4 | **Conferir parâmetros do município** antes de emitir (alíquota de ISS do código 01.01.01 no Rio e retenções exigidas da Algorix) | `GET /parametros_municipais/...` |
| 1.5 | **Validação na Produção Restrita** com o certificado real (checkpoint humano) | todos acima |
| 1.6 | Atualizar o `LEIA-ME.txt` com os novos comandos | — |

Arquivos previstos (sem reescrever o emissor atual):

- `emissor_nfse_algorix/eventos_nfse.py` — cancelar e consultar (reusa certificado, assinatura e cliente da API de `emitir_nfse.py`);
- `emissor_nfse_algorix/parametros_municipio.py` — consulta e compara com a aba "Parâmetros";
- `emissor_nfse_algorix/tests/` — testes com `unittest` (biblioteca padrão, sem dependência nova);
- ajustes pequenos em `emitir_nfse.py` só se necessários para reuso (ex.: novos métodos na classe `Api`).

## 4. Fora do escopo (decidido por ora)

- **NF-e, NFC-e, SPED, eSocial, "contax"** — cada um é um sistema à parte. Só entram em fase
  própria, com plano próprio, se houver necessidade real. A Algorix presta serviço; NF-e/NFC-e
  só se passar a vender mercadoria. SPED e eSocial de empresa no Lucro Presumido normalmente
  ficam com a contabilidade — confirmar com o contador antes de qualquer fase.
- `HEAD /dps/{id}` — redundante com o `GET` já usado.
- Substituição de NFS-e — pode ser avaliada numa fase posterior.
- Interface gráfica — a operação continua por linha de comando / `.bat`.
- Reorganizar o código em módulos genéricos (preparação para NF-e) — só se uma fase futura exigir.

## 5. Riscos e ambiguidades

1. **Nomes de campos JSON não confirmados.** O manual não traz o corpo das requisições. O envio de
   evento provavelmente usa um campo tipo `pedidoRegistroEventoXmlGZipB64`; precisa ser confirmado no
   Swagger da Produção Restrita antes do uso real (mesma pendência já registrada para a emissão).
2. **Cancelamento é irreversível.** Exigir digitação da chave/confirmação, testar primeiro na
   Produção Restrita e registrar tudo em log.
3. **Prazo e regras de cancelamento dependem do município** — a API pode recusar; o programa deve
   mostrar o erro da Sefin em português claro, sem tentar contornar.
4. **Assinatura SHA-1 vs SHA-256** — pendência já existente (erro E0714); vale também para eventos.
5. **Certificado real e dados de produção** — qualquer teste com o .pfx real é feito pela equipe,
   não pela IA; a senha nunca é gravada.
6. **Autoria do código.** O código existente pertence à Algorix. Registrar a Sendila como
   *responsável/mantenedora* é imediato; constar como **autora/dona** do código precisa de
   confirmação de quem responde pela Algorix.

## 6. Testes necessários

Todos rodam **sem internet e sem o certificado real** (certificado de teste gerado na hora):

- cálculo de retenções e arredondamentos (casos com e sem retenção, limite de dispensa de R$ 10);
- validação de CNPJ e das checagens que pulam linhas;
- DPS montada passa no XSD oficial; assinatura confere com a chave pública;
- pedido de cancelamento passa no XSD `pedRegEvento_v1.01.xsd` e tem assinatura válida;
- cliente da API com respostas simuladas: sucesso, rejeição, timeout, nota já cancelada;
- trava de produção: sem a confirmação digitada, nada é enviado.

Depois: 1 emissão + 1 cancelamento na Produção Restrita com o certificado real (checkpoint humano).

## 7. Checkpoints humanos

1. Aprovar este documento (escopo, arquivos, riscos).
2. Confirmar os nomes de campos no Swagger da Produção Restrita.
3. Rodar o teste na Produção Restrita com o certificado real e conferir o resultado.
4. Revisar o código (PR) antes de usar em produção.
5. Confirmar a questão de autoria (item 5.6).

## 8. Andamento da Fase 1 (18/12/2026)

| # | Situação |
|---|---|
| 1.1 | Feito — `tests/test_emissao.py` (21 testes) |
| 1.2 / 1.3 | Feito — `eventos_nfse.py` (`consultar`, `cancelar`) + `tests/test_eventos.py` (22 testes) |
| 1.4 | Feito — `parametros_municipio.py` + `tests/test_parametros.py` (8 testes) |
| 1.5 | **Pendente — equipe**, com o certificado real (checkpoints 2 e 3) |
| 1.6 | Feito — `LEIA-ME.txt` e `config.ini` |

Alterações no código existente (`emitir_nfse.py`), compatíveis com o uso atual:
`assinar()` ganhou o parâmetro opcional `elemento_inf`; a classe `Api` ganhou `get()`,
`registrar_evento()` e `consultar_eventos()`.

Não confirmado (não foi possível abrir o Swagger sem certificado): o nome do campo do envio de
evento e os caminhos de parâmetros municipais. Os dois ficam no `config.ini`, sem precisar mexer no código.

Regra de negócio mantida sem mudança (precisa de decisão humana se for alterada): uma nota
cancelada continua registrada como emitida no `controle_numeracao.json`, então o emissor não a
reemite sozinho para o mesmo contrato e mês.

## 9. Item 1.7 — Ler a planilha real de controle (aprovado em 21/12/2026)

A planilha de entrada passa a ser a que a Algorix já usa: `NFS-e_Emissor_Nacional_Algorix.xlsx`
(abas "Notas a Emitir", "Tomadores", "Serviços", "Prestador"). O formato antigo
(`Faturamento_NFSe_<mês>.xlsx`, abas "Notas do mês"/"Parâmetros") não existia na prática e deixa de ser lido.

- Códigos do serviço (01.01.01 / 001 / NBS) vêm da aba "Serviços", pela coluna "Serviço" de cada nota.
- "Retém PIS/COFINS/CSLL?" vem da aba "Tomadores" (coluna J), pelo nome do tomador.
- Alíquotas federais, limite de dispensa e códigos IBS/CBS vão para o `config.ini`, seção `[tributos]`.
- O emissor devolve o nº e a chave nas colunas "Nº NFS-e emitida" e "Chave de acesso" (numa cópia da planilha).
- Notas com desconto ou INSS diferentes de zero são puladas (o programa não calcula esses casos).
- Endereço do tomador não vai na DPS (a planilha não tem o código IBGE do município).
- Conferência feita antes da mudança: o cálculo do programa bate com as 70 NFS-e de nov/2026 (IRRF e PIS/COFINS/CSLL).

A confirmar antes da emissão real:
- **Situação PIS/COFINS (CST)**: usado `01`; confirmar com a contabilidade.
- ~~Série da DPS~~ — decidido pela solicitante em 21/12/2026: o Sendix continua a **série 99**,
  a mesma das notas de nov/2026. Para não repetir número, o `config.ini` ganhou
  `[emissao] proximo_numero_dps` (número da última DPS emitida + 1), obrigatório para emitir
  em produção. Homologação/simulação seguem com numeração própria a partir de 1.
- **Último número de DPS da série 99**: descobrir no DANFSe ("Número da DPS") ou no XML (`<nDPS>`)
  da última nota emitida e preencher `proximo_numero_dps` antes da primeira emissão real.

## 10. Pendências de informação

Lista operacional atualizada (testes, ajustes e decisões): [`PENDENCIAS.md`](../../PENDENCIAS.md).


- ~~Planilha mensal de exemplo~~ — resolvido: planilha de controle recebida em 21/12/2026 (item 1.7).
  Simulação com as 70 notas de nov/2026: 70 DPS válidas no esquema oficial.
- Telefone do prestador: `config.ini` tem (21) 3139-4056; as NFS-e de nov/2026 têm (21) 2224-7279.
  Adiado pela solicitante em 21/12/2026 (não tratar no momento).
- Pasta `.ai/skills/` e `.ai/guidelines/` citadas no `AGENTS.md` não existem neste computador.
- `AGENTS.md` e `CLAUDE.md` copiados para a raiz do repositório em 21/12/2026 (antes ficavam só na Área de Trabalho),
  para valerem em qualquer PC. A seção "Comandos do projeto" foi preenchida.
