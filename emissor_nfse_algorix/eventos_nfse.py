#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Consulta e cancelamento de NFS-e da Algorix pela API do Sistema Nacional NFS-e (Sefin Nacional).

Comandos:
  consultar  mostra os dados da nota e os eventos vinculados (ex.: se já foi cancelada).
  cancelar   monta o pedido de cancelamento (evento 101101), valida no esquema oficial,
             assina com o certificado A1 e envia. Cancelamento NÃO pode ser desfeito.

Modos (igual ao emissor):
  simular      (padrão do cancelar) só monta, valida e salva o XML. Não envia nada.
  homologacao  Produção Restrita (notas de teste, sem validade fiscal).
  producao     notas reais. O cancelamento pede confirmação digitada.

Uso:
  python eventos_nfse.py consultar <chave de 50 dígitos> --modo producao
  python eventos_nfse.py cancelar <chave> --motivo 1 --justificativa "Valor do serviço informado errado"
  python eventos_nfse.py cancelar <chave> --motivo 1 --justificativa "..." --modo producao
"""
import argparse
import base64
import binascii
import configparser
import datetime as dt
import gzip
import json
import os
import getpass
import sys
from pathlib import Path

import emitir_nfse as base
from lxml import etree

TIPO_CANCELAMENTO = "101101"
MOTIVOS = {"1": "Erro na emissão", "2": "Serviço não prestado", "9": "Outros"}
# Eventos que deixam a nota cancelada (tag no XML do evento -> descrição)
EVENTOS_CANCELAMENTO = {
    "e101101": "Cancelada pelo emitente",
    "e105102": "Cancelada por substituição",
    "e105104": "Cancelada por análise fiscal (deferido)",
    "e305101": "Cancelada de ofício pelo município",
}
CAMPO_EVENTO_PADRAO = "pedidoRegistroEventoXmlGZipB64"


class ErroPedido(ValueError):
    """Dado inválido para montar o pedido de evento."""


# ----------------------------------------------------------------- pedido de cancelamento
def validar_chave(chave):
    texto = str(chave or "").strip()
    c = base.so_digitos(texto)
    # aceita a chave colada com espaços ou pontos, mas não com letras ou números a mais
    if len(c) != 50 or any(ch.isalpha() for ch in texto):
        raise ErroPedido("A chave de acesso deve ter exatamente 50 números.")
    return c


def montar_cancelamento(chave, cnpj_autor, motivo, justificativa, tp_amb, agora=None):
    """Monta o pedRegEvento de cancelamento (ainda sem assinatura). Devolve (elemento, id)."""
    chave = validar_chave(chave)
    motivo = str(motivo).strip()
    if motivo not in MOTIVOS:
        raise ErroPedido("Motivo deve ser 1 (Erro na emissão), 2 (Serviço não prestado) ou 9 (Outros).")
    texto = base.limpa_texto(justificativa, 255)
    if len(texto) < 15:
        raise ErroPedido("A justificativa precisa ter pelo menos 15 caracteres.")
    cnpj = base.so_digitos(cnpj_autor)
    if not base.cnpj_valido(cnpj):
        raise ErroPedido("CNPJ do prestador inválido no config.ini.")
    agora = agora or dt.datetime.now(base.FUSO)
    dh = (agora - dt.timedelta(minutes=1)).replace(microsecond=0)
    # Id = "PRE" + chave de acesso (50) + código do evento (6)  — esquema TSIdPedRegEvt
    id_ped = f"PRE{chave}{TIPO_CANCELAMENTO}"

    ped = etree.Element(f"{{{base.NS}}}pedRegEvento", nsmap={None: base.NS})
    ped.set("versao", base.VERSAO_DPS)
    inf = base.E(ped, "infPedReg")
    inf.set("Id", id_ped)
    base.E(inf, "tpAmb", tp_amb)
    base.E(inf, "verAplic", base.VER_APLIC)
    base.E(inf, "dhEvento", dh.isoformat())
    base.E(inf, "CNPJAutor", cnpj)
    base.E(inf, "chNFSe", chave)
    ev = base.E(inf, "e" + TIPO_CANCELAMENTO)
    base.E(ev, "xDesc", "Cancelamento de NFS-e")
    base.E(ev, "cMotivo", motivo)
    base.E(ev, "xMotivo", texto)
    return ped, id_ped


def esquema_evento():
    return etree.XMLSchema(etree.parse(str(base.AQUI / "schemas" / "pedRegEvento_v1.01.xsd")))


# ----------------------------------------------------------------- leitura das respostas
def xmls_na_resposta(j):
    """Procura, em qualquer ponto do JSON, textos em GZip+Base64 que sejam XML e devolve os XML.
    Assim o programa não depende do nome exato dos campos da resposta."""
    achados = []

    def visita(v):
        if isinstance(v, dict):
            for x in v.values():
                visita(x)
        elif isinstance(v, list):
            for x in v:
                visita(x)
        elif isinstance(v, str) and len(v) > 20:
            try:
                dados = gzip.decompress(base64.b64decode(v, validate=True))
            except (binascii.Error, OSError, EOFError, ValueError):
                return
            if dados.lstrip().startswith(b"<"):
                achados.append(dados)

    visita(j)
    return achados


def resumo_nfse(xml):
    """Número, data, tomador e valores de uma NFS-e (XML)."""
    try:
        r = etree.fromstring(xml)
    except etree.XMLSyntaxError:
        return {}
    ns = {"n": base.NS}

    def t(caminho):
        return r.findtext(caminho, namespaces=ns) or ""

    return dict(numero=t(".//n:nNFSe"), emissao=t(".//n:dhProc"), tomador=t(".//n:toma/n:xNome"),
                cnpj_tomador=t(".//n:toma/n:CNPJ") or t(".//n:toma/n:CPF"), valor=t(".//n:vServ"),
                liquido=t(".//n:vLiq"), competencia=t(".//n:dCompet"))


def cancelamentos(xmls_eventos):
    """Lista a descrição dos eventos de cancelamento encontrados nos XML de eventos."""
    achados = []
    for x in xmls_eventos:
        try:
            r = etree.fromstring(x)
        except etree.XMLSyntaxError:
            continue
        for tag, desc in EVENTOS_CANCELAMENTO.items():
            if r.find(f".//{{{base.NS}}}{tag}") is not None and desc not in achados:
                achados.append(desc)
    return achados


def situacao_da_nota(api, chave):
    """Consulta a nota e seus eventos. Devolve dict com status HTTP, resumo, cancelamentos e respostas brutas."""
    st, j = api.consultar_nfse(chave)
    out = dict(status=st, resposta=j, resumo={}, xml_nfse=b"", cancelamentos=[], eventos=None)
    if st != 200:
        return out
    b64 = base.pega(j, "nfseXmlGZipB64")
    xmls = [base.decodifica_nfse(b64)] if b64 else xmls_na_resposta(j)
    if xmls:
        out["xml_nfse"] = xmls[0]
        out["resumo"] = resumo_nfse(xmls[0])
    st_ev, j_ev = api.consultar_eventos(chave)
    out["eventos"] = j_ev
    if st_ev == 200:
        out["cancelamentos"] = cancelamentos(xmls_na_resposta(j_ev))
    return out


# ----------------------------------------------------------------- fluxos
def brl(v):
    try:
        return f"R$ {float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except (TypeError, ValueError):
        return str(v or "-")


def mostrar_situacao(s, saida=print):
    r = s["resumo"]
    saida(f"  NFS-e nº {r.get('numero') or '?'}  |  emitida em {r.get('emissao') or '?'}  |  competência {r.get('competencia') or '?'}")
    saida(f"  Tomador: {r.get('tomador') or '?'} ({r.get('cnpj_tomador') or '?'})")
    saida(f"  Valor do serviço: {brl(r.get('valor'))}  |  Líquido: {brl(r.get('liquido'))}")
    saida("  Situação: " + ("; ".join(s["cancelamentos"]).upper() if s["cancelamentos"] else "ativa (nenhum cancelamento encontrado)"))


def pasta_saida(cfg, amb):
    hoje = dt.datetime.now(base.FUSO)
    p = Path(cfg["saida"].get("pasta", str(base.AQUI / "saida"))) / f"eventos_{amb}_{hoje:%Y%m%d_%H%M%S}"
    p.mkdir(parents=True, exist_ok=True)
    return p


def grava_json(caminho, j):
    Path(caminho).write_text(json.dumps(j, ensure_ascii=False, indent=1), "utf-8")


def consultar(chave, api, pasta, saida=print):
    s = situacao_da_nota(api, chave)
    grava_json(pasta / "consulta_nfse.json", s["resposta"])
    if s["eventos"] is not None:
        grava_json(pasta / "consulta_eventos.json", s["eventos"])
    if s["status"] != 200:
        saida(f"  Nota não encontrada (HTTP {s['status']}): {base.erros_api(s['resposta'])}")
        return s
    if s["xml_nfse"]:
        (pasta / f"NFSe_{s['resumo'].get('numero') or chave}.xml").write_bytes(s["xml_nfse"])
    mostrar_situacao(s, saida)
    return s


def cancelar(chave, motivo, justificativa, modo, cfg, cert, api, pasta, entrada=input, saida=print):
    """Fluxo completo de cancelamento. Devolve 'SIMULADO', 'CANCELADA', 'DESISTIU', 'JA_CANCELADA',
    'NAO_ENCONTRADA', 'REJEITADA' ou 'SEM_RESPOSTA'. Só envia ao Sefin se modo != simular."""
    tp_amb = "1" if modo == "producao" else "2"
    ped, id_ped = montar_cancelamento(chave, cfg["prestador"]["cnpj"], motivo, justificativa, tp_amb)
    alg = cfg["emissao"].get("algoritmo_assinatura", "sha1").lower()

    if modo != "simular":
        s = situacao_da_nota(api, chave)
        if s["status"] != 200:
            saida(f"  Nota não encontrada neste ambiente (HTTP {s['status']}). Nada foi enviado.")
            return "NAO_ENCONTRADA"
        mostrar_situacao(s, saida)
        if s["cancelamentos"]:
            saida("  Esta nota já está cancelada. Nada foi enviado.")
            return "JA_CANCELADA"

    if cert:
        base.assinar(ped, cert, alg, "infPedReg")
    erros = base.validar_xsd(ped, esquema_evento())
    if erros:
        raise ErroPedido("Pedido fora do esquema oficial: " + " | ".join(erros))
    xml = base.xml_bytes(ped)
    (pasta / f"pedido_cancelamento_{chave}.xml").write_bytes(xml)

    if modo == "simular":
        saida(f"  Pedido de cancelamento válido ({'assinado' if cert else 'sem assinatura'}). Não foi enviado.")
        return "SIMULADO"

    if modo == "producao":
        numero = s["resumo"].get("numero") or chave[-6:]
        saida("\n  ATENÇÃO: o cancelamento é definitivo e não pode ser desfeito.")
        if entrada(f"  Para cancelar, digite CANCELAR {numero}: ").strip() != f"CANCELAR {numero}":
            saida("  Desistência. Nenhum pedido foi enviado.")
            return "DESISTIU"

    campo = cfg["api"].get("campo_envio_evento", CAMPO_EVENTO_PADRAO)
    try:
        st, j = api.registrar_evento(chave, xml, campo)
    except Exception as ex:
        saida(f"  Sem resposta da API ({type(ex).__name__}). Rode 'consultar' para ver se a nota foi cancelada "
              "antes de tentar de novo.")
        return "SEM_RESPOSTA"
    grava_json(pasta / "resposta_cancelamento.json", j)
    if st in (200, 201) and not base.pega(j, "erros", "erro"):
        for i, x in enumerate(xmls_na_resposta(j), 1):
            (pasta / f"evento_cancelamento_{chave}_{i}.xml").write_bytes(x)
        saida("  ✓ Nota cancelada.")
        return "CANCELADA"
    saida(f"  ✗ Cancelamento rejeitado (HTTP {st}): {base.erros_api(j)}")
    return "REJEITADA"


# ----------------------------------------------------------------- execução
def carregar_config(caminho):
    cfg = configparser.ConfigParser()
    if not cfg.read(caminho, encoding="utf-8"):
        sys.exit(f"Arquivo de configuração não encontrado: {caminho}")
    return cfg


def abrir_certificado(cfg, obrigatorio):
    pfx = cfg["certificado"].get("arquivo_pfx", "").strip()
    if not pfx:
        if obrigatorio:
            sys.exit("Informe em config.ini o caminho do certificado A1 (.pfx) em [certificado] arquivo_pfx.")
        return None
    if not Path(pfx).exists():
        sys.exit(f"Certificado não encontrado: {pfx}")
    senha = os.environ.get("NFSE_SENHA_CERTIFICADO") or getpass.getpass("Senha do certificado (não aparece na tela): ")
    cert = base.Certificado(pfx, senha)
    print(f"Certificado carregado. Válido até {cert.vencimento:%d/%m/%Y}.")
    return cert


def main(argv=None):
    ap = argparse.ArgumentParser(description="Consulta e cancelamento de NFS-e pela API do Sistema Nacional.")
    sub = ap.add_subparsers(dest="comando", required=True)
    c = sub.add_parser("consultar", help="mostra a nota e se ela foi cancelada")
    c.add_argument("chave", help="chave de acesso da NFS-e (50 números)")
    c.add_argument("--modo", choices=["homologacao", "producao"], default="homologacao")
    k = sub.add_parser("cancelar", help="cancela a nota (definitivo)")
    k.add_argument("chave", help="chave de acesso da NFS-e (50 números)")
    k.add_argument("--motivo", required=True, choices=list(MOTIVOS),
                   help="1 = Erro na emissão, 2 = Serviço não prestado, 9 = Outros")
    k.add_argument("--justificativa", required=True, help="texto de 15 a 255 caracteres")
    k.add_argument("--modo", choices=["simular", "homologacao", "producao"], default="simular")
    for p in (c, k):
        p.add_argument("--config", default=str(base.AQUI / "config.ini"))
    a = ap.parse_args(argv)

    cfg = carregar_config(a.config)
    try:
        chave = validar_chave(a.chave)
    except ErroPedido as e:
        sys.exit(str(e))
    amb = {"simular": "simulacao", "homologacao": "homologacao", "producao": "producao"}[a.modo]
    print(f"\n{a.comando.upper()}  |  Modo: {a.modo.upper()}  |  Chave: {chave}")

    cert = abrir_certificado(cfg, obrigatorio=a.modo != "simular")
    try:
        api = None
        if a.modo != "simular":
            url = cfg["api"]["url_producao"] if a.modo == "producao" else cfg["api"]["url_homologacao"]
            api = base.Api(url, cert, cfg["api"].getint("timeout_segundos", 60))
        pasta = pasta_saida(cfg, amb)
        if a.comando == "consultar":
            consultar(chave, api, pasta)
        else:
            try:
                cancelar(chave, a.motivo, a.justificativa, a.modo, cfg, cert, api, pasta)
            except ErroPedido as e:
                sys.exit(str(e))
        print(f"Arquivos em: {pasta}")
    finally:
        if cert:
            cert.apagar()


if __name__ == "__main__":
    main()
