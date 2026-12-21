# Sendix

Plataforma de uso interno para emitir, consultar e cancelar NFS-e da Algorix pela API oficial do
Sistema Nacional NFS-e (Sefin Nacional), com certificado digital A1.

**Responsável pelo projeto:** Sendila Pinheiro Conceição

## O que faz

| Comando | Para quê |
|---|---|
| `python emitir_nfse.py NFS-e_Emissor_Nacional_Algorix.xlsx` | Emite as notas "A emitir" da planilha de controle |
| `python eventos_nfse.py consultar <chave>` | Mostra a nota e se ela foi cancelada |
| `python eventos_nfse.py cancelar <chave> ...` | Cancela a nota (definitivo) |
| `python parametros_municipio.py` | Confere alíquota de ISS e retenções no município |

Todos têm o modo de simulação (sem envio) ou de Produção Restrita (ambiente de teste do governo) antes da
produção. O passo a passo completo está em [`emissor_nfse_algorix/LEIA-ME.txt`](emissor_nfse_algorix/LEIA-ME.txt).

## Instalação

**Para testar no Windows sem usar terminal, siga [`TESTAR-NO-SEU-PC.md`](TESTAR-NO-SEU-PC.md)** (`instalar.bat`, `simular.bat`, `testar_homologacao.bat`).

Pelo terminal:

```
cd emissor_nfse_algorix
pip install -r requirements.txt
python -m unittest discover -s tests
```

Os testes não usam internet nem o certificado real.

## Segurança

- O certificado (`.pfx`), a senha, as planilhas e a pasta `saida/` **nunca** entram no repositório (ver `.gitignore`).
- A senha do certificado é pedida a cada execução e não é gravada.

## O que falta

Testes a fazer, ajustes esperados e decisões pendentes: [`PENDENCIAS.md`](PENDENCIAS.md).

## Planejamento

Escopo, riscos e andamento: [`.ai/planejamento/01-visao-geral.md`](.ai/planejamento/01-visao-geral.md).

Regras de trabalho para agentes de IA (planejar → testar → PR): [`AGENTS.md`](AGENTS.md).
