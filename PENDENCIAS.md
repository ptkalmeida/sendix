# Sendix — o que falta testar e ajustar

Última atualização: 21/12/2026. Detalhes e histórico das decisões estão em
[`.ai/planejamento/01-visao-geral.md`](.ai/planejamento/01-visao-geral.md).

**Situação:** o programa emite, consulta e cancela, e lê a planilha `NFS-e_Emissor_Nacional_Algorix.xlsx`.
Os 60 testes automáticos passam, e a simulação com as 70 notas de nov/2026 confere 70/70.
**Ainda não falou com a API real do governo:** essa é a próxima etapa.

---

## 1. Testes a fazer (em ordem)

Cada etapa só começa quando a anterior der certo. Guia de instalação: [`TESTAR-NO-SEU-PC.md`](TESTAR-NO-SEU-PC.md).
Os comandos rodam dentro da pasta `emissor_nfse_algorix` (no VS Code: Terminal → `cd emissor_nfse_algorix`).

| # | Teste | Precisa de | Como | Situação |
|---|---|---|---|---|
| T1 | Instalar e rodar os testes automáticos | Nada | `instalar.bat` | ⬜ |
| T2 | Simular com a planilha real (não envia) | Planilha | `simular.bat` | ✅ feito em 21/12 (3 notas de nov/2026) |
| T3 | Emitir **1 nota** na Produção Restrita (sem valor fiscal) | Planilha + certificado + senha | `testar_homologacao.bat` | ⬜ |
| T4 | Consultar a nota emitida no T3 | Certificado | `python eventos_nfse.py consultar <chave>` | ⬜ |
| T5 | Cancelar a nota do T3 na Produção Restrita | Certificado | `python eventos_nfse.py cancelar <chave> --motivo 9 --justificativa "Teste de cancelamento na homologacao" --modo homologacao` | ⬜ |
| T6 | Conferir os parâmetros do município do Rio | Certificado | `python parametros_municipio.py` | ⬜ |
| T7 | Emitir **1 nota real** em produção e conferir no portal | Tudo da seção 3 resolvido | `python emitir_nfse.py <planilha> --modo producao --limite 1` | ⬜ |
| T8 | Emitir o restante do mês | T7 conferido | `python emitir_nfse.py <planilha> --modo producao` | ⬜ |

O que conferir no T3:
- a nota foi aceita, e aparecem o número e a chave de acesso;
- os valores (ISS, IRRF, PIS/COFINS/CSLL, líquido) batem com a planilha;
- a cópia da planilha na pasta `saida` tem o número e a chave preenchidos.

**Se der erro em qualquer teste:** copie a janela inteira e registre na seção 2, ou cole na conversa com o Claude.

---

## 2. Ajustes que podem aparecer no primeiro contato com a API

Não foi possível confirmar estes nomes sem o certificado, porque a documentação oficial (Swagger) só abre com ele.
A maioria se ajusta no `config.ini`, sem mexer no código.

| O quê | Valor usado hoje | Onde ajustar | Como saber se está errado |
|---|---|---|---|
| Campo do envio da DPS | `dpsXmlGZipB64` | `emitir_nfse.py` | T3 recusado por campo/JSON inválido |
| Campos da resposta | `chaveAcesso`, `nfseXmlGZipB64`, `erros` | `emitir_nfse.py` | T3 aceito, mas sem número/chave na tela |
| Algoritmo da assinatura | `sha1` | `config.ini` → `algoritmo_assinatura` | Erro **E0714** → trocar para `sha256` |
| Campo do envio do cancelamento | `pedidoRegistroEventoXmlGZipB64` | `config.ini` → `campo_envio_evento` | T5 recusado por campo inválido |
| Caminhos dos parâmetros municipais | `/parametros_municipais/...` | `config.ini` → `[parametros]` | T6 devolve 404 |

Registro dos erros encontrados nos testes:

| Data | Teste | Mensagem | Ajuste feito |
|---|---|---|---|
| | | | |

---

## 3. Decisões e informações pendentes (antes da produção)

| # | Pendência | Quem resolve | Situação |
|---|---|---|---|
| D1 | **Número da última DPS da série 99**: ver "Número da DPS" no PDF (DANFSe) ou `<nDPS>` no XML da última nota de nov/2026 e preencher `proximo_numero_dps` = esse número + 1 no `config.ini`. Sem isso, a produção não roda. | Algorix | ⬜ |
| D2 | **CST do PIS/COFINS**: o programa usa `01` (apuração própria). | Contabilidade | ⬜ |
| D3 | **Certificado e-CNPJ A1** (`.pfx`) e senha disponíveis para o teste. | Algorix | ⬜ |
| D4 | Autorização para a primeira emissão real (T7). | Sendila / Algorix | ⬜ |
| D5 | Telefone do prestador: `config.ini` (21) 3139-4056 × notas de nov (21) 2224-7279. | Algorix | ⏸ adiado |
| D6 | Nota cancelada deve ser reemitida automaticamente? Hoje **não**: ela continua contando como emitida. | Sendila | ⬜ |
| D7 | Autoria: Sendila como responsável pelo projeto (feito) × dona/autora do código da Algorix. | Algorix | ⬜ |

Decidido:
- **Série da DPS 99**, a mesma das notas de nov/2026 (21/12/2026).

---

## 4. Limitações conhecidas (o programa pula a nota com aviso)

- Notas com **desconto incondicionado** ou **INSS retido**: o programa não calcula esses casos.
- Tomador ou serviço que não está cadastrado nas abas Tomadores ou Serviços.
- A planilha precisa ser **salva no Excel** antes de rodar, porque o programa lê os valores das fórmulas.
- O endereço do tomador não vai na nota: a Sefin completa pelo CNPJ, como no site.

Se algum desses casos passar a ser comum, vira um ajuste novo, e precisa de aprovação no plano.

---

## 5. Próximas fases (ainda não aprovadas)

- **Fase 2:** janela simples + instalador `.exe`, para a Sendila usar sem terminal.
- Fora do escopo por enquanto: NF-e, NFC-e, SPED, eSocial, substituição de NFS-e.

---

## 6. Cuidados permanentes

- **Produção só de um PC.** O `controle_numeracao.json` guarda o próximo número da DPS e fica só
  no PC onde o programa roda, fora do GitHub. Dois PCs emitindo em produção = números repetidos = notas recusadas.
- Nunca subir para o GitHub: certificado, senha, planilhas, pasta `saida`, `controle_numeracao.json`.
  O `.gitignore` já bloqueia, mas confira antes de cada commit.
- Mudanças passam por PR com revisão antes do merge (ver [`AGENTS.md`](AGENTS.md)).
