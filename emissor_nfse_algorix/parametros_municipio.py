#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Consulta os parâmetros do município na API do Sistema Nacional NFS-e, para conferir antes de emitir:

  1. convênio do município com o Sistema Nacional;
  2. alíquota de ISS, regimes especiais e deduções do código de serviço da Algorix;
  3. retenções que a Algorix tem o dever de recolher no município.

Só lê informações: não emite, não cancela, não altera nada.
Os caminhos seguem o Manual dos Contribuintes v1.0 (17/03/2025) e ficam no config.ini, seção
[parametros], para poderem ser corrigidos sem mexer no programa se o Swagger mostrar outro formato.

Uso:
  python parametros_municipio.py --modo producao
  python parametros_municipio.py --modo homologacao --servico 010101
"""
import argparse
import datetime as dt
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

import emitir_nfse as base
from eventos_nfse import carregar_config, abrir_certificado

CAMINHOS_PADRAO = {
    "caminho_convenio": "/parametros_municipais/{municipio}/convenio",
    "caminho_servico": "/parametros_municipais/{municipio}/{servico}",
    "caminho_contribuinte": "/parametros_municipais/{municipio}/{cnpj}",
}


def consultas(cfg, servico=None):
    """Lista (título, caminho) das consultas a fazer, montadas a partir do config.ini."""
    par = cfg["parametros"] if cfg.has_section("parametros") else {}
    dados = dict(municipio=cfg["prestador"]["codigo_municipio_ibge"].strip(),
                 cnpj=base.so_digitos(cfg["prestador"]["cnpj"]),
                 servico=base.so_digitos(servico or par.get("codigo_servico", "010101")))
    titulos = {"caminho_convenio": "Convênio do município",
               "caminho_servico": f"Alíquota e regras do serviço {dados['servico']}",
               "caminho_contribuinte": "Retenções e benefícios da Algorix no município"}
    return [(titulos[k], (par.get(k) or padrao).format(**dados)) for k, padrao in CAMINHOS_PADRAO.items()]


def aliquotas(j, caminho=""):
    """Procura no JSON qualquer campo cujo nome contenha 'aliq' e tenha valor numérico.
    Devolve lista de (caminho do campo, valor). Não depende do formato exato da resposta."""
    achados = []
    if isinstance(j, dict):
        for k, v in j.items():
            sub = f"{caminho}.{k}" if caminho else str(k)
            if "aliq" in str(k).lower() and not isinstance(v, (dict, list, bool)):
                try:
                    achados.append((sub, Decimal(str(v).replace(",", "."))))
                    continue
                except InvalidOperation:
                    pass
            achados += aliquotas(v, sub)
    elif isinstance(j, list):
        for i, v in enumerate(j):
            achados += aliquotas(v, f"{caminho}[{i}]")
    return achados


def conferir_aliquota(achadas, esperada):
    """Compara as alíquotas encontradas com a esperada (em %, ex.: 5). Aceita 5 ou 0.05 na resposta."""
    if not achadas:
        return "AUSENTE"
    esperada = Decimal(str(esperada))
    for _, v in achadas:
        if v == esperada or v * 100 == esperada:
            return "CONFERE"
    return "DIFERENTE"


def executar(cfg, api, pasta, servico=None, saida=print):
    """Faz as consultas, grava cada resposta em JSON e mostra um resumo. Devolve a situação da alíquota."""
    par = cfg["parametros"] if cfg.has_section("parametros") else {}
    esperada = par.get("aliquota_iss_esperada", "5")
    situacao = "AUSENTE"
    for i, (titulo, caminho) in enumerate(consultas(cfg, servico), 1):
        try:
            st, j = api.get(caminho)
        except Exception as ex:
            saida(f"\n{i}. {titulo}\n   Sem resposta da API ({type(ex).__name__}).")
            continue
        (pasta / f"{i}_{caminho.strip('/').replace('/', '_')}.json").write_text(
            json.dumps(j, ensure_ascii=False, indent=1), "utf-8")
        saida(f"\n{i}. {titulo}  (GET {caminho} → HTTP {st})")
        if st != 200:
            saida(f"   Não disponível: {base.erros_api(j)}")
            continue
        texto = json.dumps(j, ensure_ascii=False, indent=1)
        saida("   " + texto[:1500].replace("\n", "\n   ") + ("\n   ... (resposta completa no arquivo)" if len(texto) > 1500 else ""))
        if i == 2:  # consulta do código de serviço: é onde vem a alíquota de ISS
            achadas = aliquotas(j)
            situacao = conferir_aliquota(achadas, esperada)
            if situacao == "CONFERE":
                saida(f"   ✓ Alíquota de ISS confere com a esperada ({esperada}%).")
            elif situacao == "DIFERENTE":
                lista = ", ".join(f"{c} = {v}" for c, v in achadas)
                saida(f"   ⚠ ATENÇÃO: alíquota diferente da esperada ({esperada}%): {lista}. Confira antes de emitir.")
            else:
                saida("   ⚠ Nenhum campo de alíquota encontrado na resposta. Confira o arquivo salvo.")
    return situacao


def main(argv=None):
    ap = argparse.ArgumentParser(description="Consulta os parâmetros do município no Sistema Nacional NFS-e.")
    ap.add_argument("--modo", choices=["homologacao", "producao"], default="homologacao")
    ap.add_argument("--servico", help="código de tributação nacional (padrão: config.ini, ex.: 010101)")
    ap.add_argument("--config", default=str(base.AQUI / "config.ini"))
    a = ap.parse_args(argv)

    cfg = carregar_config(a.config)
    print(f"\nPARÂMETROS DO MUNICÍPIO  |  Modo: {a.modo.upper()}  |  Município: {cfg['prestador']['codigo_municipio_ibge']}")
    cert = abrir_certificado(cfg, obrigatorio=True)
    try:
        url = cfg["api"]["url_producao"] if a.modo == "producao" else cfg["api"]["url_homologacao"]
        api = base.Api(url, cert, cfg["api"].getint("timeout_segundos", 60))
        hoje = dt.datetime.now(base.FUSO)
        pasta = Path(cfg["saida"].get("pasta", str(base.AQUI / "saida"))) / f"parametros_{a.modo}_{hoje:%Y%m%d_%H%M%S}"
        pasta.mkdir(parents=True, exist_ok=True)
        executar(cfg, api, pasta, a.servico)
        print(f"\nArquivos em: {pasta}")
    finally:
        cert.apagar()


if __name__ == "__main__":
    sys.exit(main())
