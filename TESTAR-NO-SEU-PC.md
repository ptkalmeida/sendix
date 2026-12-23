# Como testar o Sendix no seu PC

Passo a passo para baixar do GitHub e testar no Windows. Leva uns 15 minutos.

## O que você precisa ter em mãos

- O **certificado digital e-CNPJ A1 da Algorix** (arquivo `.pfx` ou `.p12`) e a **senha** dele.
- A planilha **NFS-e_Emissor_Nacional_Algorix.xlsx**. Ela não está no GitHub; copie do seu computador.
- Internet.

## 1. Instalar o Python (só na primeira vez)

1. Acesse https://www.python.org/downloads/ e baixe o Python 3.12 ou mais novo.
2. Na primeira tela do instalador, **marque "Add python.exe to PATH"**. Depois clique em *Install Now*.

## 2. Baixar o Sendix

1. Acesse https://github.com/ptkalmeida/sendix
2. No botão de branch (canto superior esquerdo, onde está escrito `main`), escolha
   **`feat/planilha-emissor-nacional`**. Enquanto o PR #1 não for aprovado, a versão que lê a planilha
   está nessa branch. Depois do merge, use `main`.
3. Clique em **Code → Download ZIP** e extraia o ZIP, por exemplo em `C:\Sendix`.

Quem usa git pode clonar direto:

```
git clone -b feat/planilha-emissor-nacional https://github.com/ptkalmeida/sendix.git C:\Sendix
```

## 3. Instalar

Abra a pasta `emissor_nfse_algorix` e dê dois cliques em **`instalar.bat`**.
Ele instala as bibliotecas e roda os testes automáticos. O final deve mostrar **"Tudo pronto"**.

## 4. Simular (não envia nada, não precisa de certificado)

1. Na planilha, na aba **Notas a Emitir**, deixe uma ou mais notas com status **"A emitir"**.
2. **Salve no Excel.** Isso é obrigatório: o programa lê os valores calculados pelas fórmulas.
3. Dê dois cliques em **`simular.bat`**, arraste a planilha para a janela e tecle Enter.
4. Cada nota deve aparecer com ✓ e "XML válido". Os arquivos gerados ficam na pasta `saida`.

Se o `arquivo_pfx` já estiver preenchido, a simulação também pede a senha e assina o XML. Mesmo assim, nada é enviado.

## 5. Testar na Produção Restrita (ambiente de teste do governo)

Aqui a nota vai de verdade para o governo, mas **sem valor fiscal**. Ela não chega ao cliente e não
gera imposto.

1. Copie o certificado para uma pasta do PC, por exemplo `C:\Certificados\algorix_a1.pfx`.
   **Não** coloque o certificado dentro da pasta do Sendix nem mande por e-mail ou WhatsApp.
2. Abra `emissor_nfse_algorix\config.ini` no Bloco de Notas e preencha:
   ```
   arquivo_pfx = C:\Certificados\algorix_a1.pfx
   ```
3. Na planilha, deixe **só 1 nota** com "A emitir" e salve no Excel.
4. Dê dois cliques em **`testar_homologacao.bat`**, arraste a planilha e tecle Enter.
5. Digite a senha do certificado quando pedir. Ela não aparece na tela e não é gravada.
6. **Copie tudo o que apareceu na janela e envie para o desenvolvedor**, dando certo ou não.
   É a primeira conversa com a API real, então algum nome de campo pode precisar de ajuste.

Se der certo, aparece o número da nota e a chave de acesso. Na pasta `saida` fica uma cópia da
planilha com esses dados preenchidos; a planilha original não é alterada.

## Não faça ainda

- **Não rode em produção** (`--modo producao`). Antes disso faltam:
  - preencher `proximo_numero_dps` no `config.ini`: o número da última DPS da série 99, mais 1,
    que está no PDF ou no XML da última nota de novembro;
  - a contabilidade confirmar o CST do PIS/COFINS (`01`).
- Não suba para o GitHub o certificado, a planilha, a pasta `saida` ou o `controle_numeracao.json`.

## Se der erro

| Mensagem | O que fazer |
|---|---|
| `'python' não é reconhecido` | Reinstale o Python marcando "Add python.exe to PATH" |
| `Abra a planilha no Excel, salve e rode de novo` | Abra a planilha, salve (Ctrl+B) e rode de novo |
| `Não foi possível abrir o certificado` | Confira a senha e se o arquivo é o `.pfx` certo |
| `Informe em config.ini o caminho do certificado` | Confira o caminho em `arquivo_pfx` (o arquivo precisa existir) |
| Qualquer outra | Copie a janela inteira e envie para o desenvolvedor |
