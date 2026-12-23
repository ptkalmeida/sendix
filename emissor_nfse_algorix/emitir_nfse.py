#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Emissor de NFS-e da Algorix pela API do Sistema Nacional NFS-e (Sefin Nacional).

Lê a planilha de controle NFS-e_Emissor_Nacional_Algorix.xlsx (abas "Notas a Emitir",
"Tomadores" e "Serviços"), monta uma DPS por linha com status "A emitir", valida contra o
esquema oficial (XSD v1.01), assina com o certificado A1 da empresa e envia
uma a uma para a API. Grava o XML de cada NFS-e gerada, um relatório da
execução e uma cópia da planilha com número e chave preenchidos.

Modos:
  simular      (padrão) monta, valida e salva os XML. Não envia nada.
  homologacao  envia para a Produção Restrita (notas sem validade fiscal).
  producao     envia para a Produção (notas reais). Pede confirmação digitada.

Uso:
  python emitir_nfse.py NFS-e_Emissor_Nacional_Algorix.xlsx
  python emitir_nfse.py NFS-e_Emissor_Nacional_Algorix.xlsx --modo homologacao --limite 1
  python emitir_nfse.py NFS-e_Emissor_Nacional_Algorix.xlsx --modo producao
"""
import argparse
import base64
import configparser
import csv
import datetime as dt
import getpass
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

try:
    import openpyxl
    from lxml import etree
except ImportError:
    sys.exit("Faltam bibliotecas. Rode: pip install -r requirements.txt")

AQUI = Path(__file__).resolve().parent
NS = "http://www.sped.fazenda.gov.br/nfse"
DSIG = "http://www.w3.org/2000/09/xmldsig#"
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
ALG = {
    "sha1": ("http://www.w3.org/2000/09/xmldsig#rsa-sha1", "http://www.w3.org/2000/09/xmldsig#sha1"),
    "sha256": ("http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", "http://www.w3.org/2001/04/xmlenc#sha256"),
}
VERSAO_DPS = "1.01"
VER_APLIC = "AlgorixNFSe-1.0"
FUSO = dt.timezone(dt.timedelta(hours=-3))  # America/Sao_Paulo (sem horário de verão)


# ----------------------------------------------------------------- utilidades
def so_digitos(v):
    return re.sub(r"\D", "", str(v or ""))


def dec(v):
    if v is None or v == "":
        return Decimal("0")
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def arred(v):
    return Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def fmt(v):
    """Valor no formato do esquema (TSDec15V2): '0' ou '123.45'."""
    v = arred(v)
    return "0" if v == 0 else f"{v:.2f}"


def fmt_pct(v):
    v = arred(v)
    return "0" if v == 0 else f"{v:.2f}"


def cnpj_valido(c):
    c = so_digitos(c)
    if len(c) != 14 or c == c[0] * 14:
        return False
    for n in (12, 13):
        pesos = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2] if n == 12 else [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        s = sum(int(c[i]) * pesos[i] for i in range(n))
        d = 0 if s % 11 < 2 else 11 - s % 11
        if int(c[n]) != d:
            return False
    return True


def email_valido(e):
    return bool(re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", e or "")) and len(e) <= 80


def limpa_texto(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s[:n]


def codigo(valor, digitos):
    """Extrai o código numérico de textos como '100301 - Execução...' ou '01.01.01.001 - ...'."""
    m = re.match(r"\s*([\d.]+)", str(valor or ""))
    d = so_digitos(m.group(1)) if m else ""
    return d[-digitos:] if digitos == 3 else d[:digitos]


def nome_arquivo(s):
    return re.sub(r"[^\w\- ]", "", str(s))[:50].strip().replace(" ", "_")


# ----------------------------------------------------------------- planilha
ABA_NOTAS = "Notas a Emitir"
# Colunas da aba "Notas a Emitir" (cabeçalho na linha 4) -> nome usado dentro do programa
COLUNAS_NOTAS = {
    "Nº": "Nº",
    "Status": "Status",
    "Data de competência": "Data de competência",
    "Tomador": "Razão social do tomador",
    "CNPJ/CPF do tomador": "CNPJ do tomador",
    "E-mail do tomador": "E-mail p/ envio da NF",
    "Serviço": "Serviço",
    "Descrição do serviço (texto da nota)": "Descrição do serviço (texto da nota)",
    "Nº contrato": "Nº contrato",
    "Valor do serviço (R$)": "Valor do serviço (R$)",
    "Desconto incondicionado (R$)": "Desconto incondicionado (R$)",
    "ISS retido pelo tomador?": "ISS retido?",
    "IRRF retido (R$)": "IRRF retido (R$)",
    "PIS/COFINS/CSLL retidos (R$)": "Total PIS/COFINS/CSLL retido (R$)",
    "INSS retido (R$)": "INSS retido (R$)",
    "Valor líquido (R$)": "Valor líquido (R$)",
}
# config.ini [tributos] -> nome do parâmetro usado no cálculo e na DPS
TRIBUTOS = {
    "aliquota_pis": "Alíquota PIS (débito próprio e retenção)",
    "aliquota_cofins": "Alíquota COFINS (débito próprio e retenção)",
    "aliquota_csll_retida": "Alíquota CSLL retida",
    "aliquota_irrf": "Alíquota IRRF retido",
    "limite_dispensa_retencao": "Limite de dispensa de retenção (R$)",
    "situacao_pis_cofins": "Situação PIS/COFINS",
    "indicador_operacao_ibscbs": "Indicador da operação (IBS/CBS)",
    "cst_ibscbs": "CST IBS/CBS",
    "classificacao_ibscbs": "Classificação tributária IBS/CBS",
}


def _cabecalho(ws, linha=4):
    return {str(c.value).strip(): c.column - 1 for c in ws[linha] if c.value not in (None, "")}


def parametros_tributos(cfg):
    if not cfg.has_section("tributos"):
        sys.exit("Falta a seção [tributos] no config.ini.")
    falta = [k for k in TRIBUTOS if not cfg["tributos"].get(k, "").strip()]
    if falta:
        sys.exit("Faltam no config.ini, seção [tributos]: " + ", ".join(falta))
    return {nome: cfg["tributos"][k].strip() for k, nome in TRIBUTOS.items()}


def ler_planilha(caminho, cfg):
    """Lê a planilha de controle NFS-e_Emissor_Nacional_Algorix.xlsx.
    Devolve (tomadores_com_endereço, notas). Cada nota leva em '_par' os parâmetros do seu serviço
    e em '_erros_planilha' os problemas de cadastro encontrados."""
    wb = openpyxl.load_workbook(caminho, data_only=True)
    for aba in (ABA_NOTAS, "Tomadores", "Serviços"):
        if aba not in wb.sheetnames:
            sys.exit(f"A planilha não tem a aba '{aba}'. Use a planilha NFS-e_Emissor_Nacional_Algorix.xlsx.")
    trib = parametros_tributos(cfg)

    # Serviços: nome curto -> códigos
    ws = wb["Serviços"]
    c = _cabecalho(ws)
    precisa = ["Serviço (nome curto)", "Cód. Tributação Nacional", "Cód. Tributação Municipal (Rio)", "Código NBS"]
    falta = [p for p in precisa if p not in c]
    if falta:
        sys.exit("Colunas não encontradas na aba Serviços: " + ", ".join(falta))
    servicos = {}
    for r in ws.iter_rows(min_row=5, values_only=True):
        nome = r[c["Serviço (nome curto)"]]
        if nome:
            servicos[str(nome).strip()] = {
                "Código de Tributação Nacional": str(r[c["Cód. Tributação Nacional"]] or "").strip(),
                "Código Complementar Municipal": str(r[c["Cód. Tributação Municipal (Rio)"]] or "").strip(),
                "Código NBS": str(r[c["Código NBS"]] or "").strip(),
            }

    # Tomadores: nome -> retém PIS/COFINS/CSLL?
    ws = wb["Tomadores"]
    c = _cabecalho(ws)
    col_ret = next((j for n, j in c.items() if n.startswith("Retém PIS/COFINS/CSLL")), None)
    if "Nome (razão social)" not in c or col_ret is None:
        sys.exit("A aba Tomadores precisa das colunas 'Nome (razão social)' e 'Retém PIS/COFINS/CSLL?'.")
    retem = {}
    for r in ws.iter_rows(min_row=5, values_only=True):
        nome = r[c["Nome (razão social)"]]
        if nome:
            retem[str(nome).strip()] = r[col_ret]

    # Notas
    ws = wb[ABA_NOTAS]
    c = _cabecalho(ws)
    falta = [p for p in COLUNAS_NOTAS if p not in c]
    if falta:
        sys.exit(f"Colunas não encontradas na aba {ABA_NOTAS}: " + ", ".join(falta))
    notas = []
    for i, r in enumerate(ws.iter_rows(min_row=5, values_only=True), start=5):
        if not r[c["Status"]] or not r[c["Tomador"]]:
            continue
        d = {interno: r[c[col]] for col, interno in COLUNAS_NOTAS.items()}
        d["_linha"] = i
        erros = []
        nome = str(d["Razão social do tomador"]).strip()
        if d["CNPJ do tomador"] in (None, ""):
            sys.exit(f"Linha {i}: CNPJ do tomador sem valor calculado. Abra a planilha no Excel, salve e rode de novo.")
        if str(d["CNPJ do tomador"]).strip() == "não cadastrado":
            erros.append("tomador não cadastrado na aba Tomadores")
        ret = retem.get(nome)
        if str(ret or "").strip() not in ("Sim", "Não"):
            erros.append("aba Tomadores sem 'Sim' ou 'Não' em Retém PIS/COFINS/CSLL")
        d["Retém PIS/COFINS/CSLL?"] = ret
        serv = servicos.get(str(d["Serviço"] or "").strip())
        if not serv:
            erros.append(f"serviço '{d['Serviço']}' não encontrado na aba Serviços")
        d["_par"] = {**trib, **(serv or {})}
        d["_erros_planilha"] = erros
        notas.append(d)
    return {}, notas


# ----------------------------------------------------------------- cálculo e checagens
def calcular(nota, par):
    v = dec(nota["Valor do serviço (R$)"])
    a_pis = Decimal(str(par["Alíquota PIS (débito próprio e retenção)"]))
    a_cof = Decimal(str(par["Alíquota COFINS (débito próprio e retenção)"]))
    a_csll = Decimal(str(par["Alíquota CSLL retida"]))
    a_ir = Decimal(str(par["Alíquota IRRF retido"]))
    lim = Decimal(str(par["Limite de dispensa de retenção (R$)"]))
    ret = str(nota["Retém PIS/COFINS/CSLL?"]).strip().lower() == "sim"
    ir = arred(v * a_ir)
    ir = Decimal("0") if ir <= lim else ir
    pcc = arred(v * a_pis) + arred(v * a_cof) + arred(v * a_csll) if ret else Decimal("0")
    pcc = Decimal("0") if pcc <= lim else pcc
    return dict(valor=v, pis=arred(v * a_pis), cofins=arred(v * a_cof), irrf=ir, pcc=pcc,
                liquido=v - ir - pcc, p_pis=a_pis * 100, p_cof=a_cof * 100, retem=ret and pcc > 0)


def checar(nota, calc, toma):
    erros = list(nota.get("_erros_planilha") or [])
    if abs(dec(nota.get("Conferência com itens"))) > Decimal("0.01"):
        erros.append("valor não bate com a soma dos itens")
    if dec(nota.get("Desconto incondicionado (R$)")) != 0:
        erros.append("desconto incondicionado não é tratado por este programa")
    if dec(nota.get("INSS retido (R$)")) != 0:
        erros.append("INSS retido não é tratado por este programa")
    if calc["valor"] <= 0:
        erros.append("valor do serviço zerado ou negativo")
    if not cnpj_valido(nota["CNPJ do tomador"]):
        erros.append("CNPJ do tomador inválido")
    if str(nota["ISS retido?"]).strip().lower() == "sim":
        erros.append("ISS retido = Sim não é tratado por este programa")
    for campo, k in (("IRRF retido (R$)", "irrf"), ("Total PIS/COFINS/CSLL retido (R$)", "pcc"),
                     ("PIS próprio (R$)", "pis"), ("COFINS próprio (R$)", "cofins")):
        if campo not in nota:  # a planilha de controle não tem PIS/COFINS próprios: só calcula
            continue
        if abs(dec(nota[campo]) - calc[k]) > Decimal("0.01"):
            erros.append(f"{campo} da planilha ({nota[campo]}) difere do cálculo ({calc[k]})")
    if len(str(nota["Descrição do serviço (texto da nota)"] or "")) > 2000:
        erros.append("descrição com mais de 2000 caracteres")
    if not isinstance(nota["Data de competência"], (dt.date, dt.datetime)):
        erros.append("data de competência inválida")
    return erros


# ----------------------------------------------------------------- DPS
def E(pai, tag, texto=None):
    el = etree.SubElement(pai, f"{{{NS}}}{tag}")
    if texto is not None:
        el.text = str(texto)
    return el


def montar_dps(nota, calc, par, toma, cfg, tp_amb, serie, numero):
    cnpj_prest = so_digitos(cfg["prestador"]["cnpj"])
    cmun = cfg["prestador"]["codigo_municipio_ibge"]
    serie5 = str(serie).zfill(5)
    id_dps = f"DPS{cmun}2{cnpj_prest.zfill(14)}{serie5}{str(numero).zfill(15)}"
    comp = nota["Data de competência"]
    comp = comp.date() if isinstance(comp, dt.datetime) else comp
    dh = (dt.datetime.now(FUSO) - dt.timedelta(minutes=2)).replace(microsecond=0)

    dps = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS})
    dps.set("versao", VERSAO_DPS)
    inf = E(dps, "infDPS")
    inf.set("Id", id_dps)
    E(inf, "tpAmb", tp_amb)
    E(inf, "dhEmi", dh.isoformat())
    E(inf, "verAplic", VER_APLIC)
    E(inf, "serie", str(int(serie)))
    E(inf, "nDPS", str(numero))
    E(inf, "dCompet", comp.isoformat())
    E(inf, "tpEmit", "1")
    E(inf, "cLocEmi", cmun)

    prest = E(inf, "prest")
    E(prest, "CNPJ", cnpj_prest)
    if cfg["prestador"].get("inscricao_municipal", "").strip():
        E(prest, "IM", cfg["prestador"]["inscricao_municipal"].strip())
    fone = so_digitos(cfg["prestador"].get("telefone", ""))
    if 6 <= len(fone) <= 20:
        E(prest, "fone", fone)
    if email_valido(cfg["prestador"].get("email", "")):
        E(prest, "email", cfg["prestador"]["email"])
    reg = E(prest, "regTrib")
    E(reg, "opSimpNac", cfg["prestador"].get("opcao_simples_nacional", "1"))
    E(reg, "regEspTrib", cfg["prestador"].get("regime_especial", "0"))

    cnpj_t = so_digitos(nota["CNPJ do tomador"])
    t = E(inf, "toma")
    E(t, "CNPJ", cnpj_t)
    E(t, "xNome", limpa_texto(nota["Razão social do tomador"], 150))
    end = toma.get(cnpj_t)
    if end and len(end["ibge"]) == 7 and len(end["cep"]) == 8 and end.get("lgr") and end.get("bairro"):
        en = E(t, "end")
        nac = E(en, "endNac")
        E(nac, "cMun", end["ibge"])
        E(nac, "CEP", end["cep"])
        E(en, "xLgr", limpa_texto(end["lgr"], 255))
        E(en, "nro", limpa_texto(end.get("nro") or "S/N", 60))
        if end.get("cpl"):
            E(en, "xCpl", limpa_texto(end["cpl"], 156))
        E(en, "xBairro", limpa_texto(end["bairro"], 60))
    if end and 6 <= len(end.get("tel") or "") <= 20:
        E(t, "fone", end["tel"])
    email = str(nota["E-mail p/ envio da NF"] or "").split(",")[0].strip()
    if email_valido(email):
        E(t, "email", email)

    serv = E(inf, "serv")
    loc = E(serv, "locPrest")
    E(loc, "cLocPrestacao", cmun)
    cs = E(serv, "cServ")
    E(cs, "cTribNac", codigo(par["Código de Tributação Nacional"], 6))
    ctm = codigo(par["Código Complementar Municipal"], 3)
    if ctm and ctm != "000":
        E(cs, "cTribMun", ctm)
    E(cs, "xDescServ", limpa_texto(nota["Descrição do serviço (texto da nota)"], 2000))
    E(cs, "cNBS", codigo(par["Código NBS"], 9))

    val = E(inf, "valores")
    vsp = E(val, "vServPrest")
    E(vsp, "vServ", fmt(calc["valor"]))
    trib = E(val, "trib")
    tm = E(trib, "tribMun")
    E(tm, "tribISSQN", "1")
    E(tm, "tpRetISSQN", "1")
    tf = E(trib, "tribFed")
    pc = E(tf, "piscofins")
    E(pc, "CST", codigo(par["Situação PIS/COFINS"], 2))
    E(pc, "vBCPisCofins", fmt(calc["valor"]))
    E(pc, "pAliqPis", fmt_pct(calc["p_pis"]))
    E(pc, "pAliqCofins", fmt_pct(calc["p_cof"]))
    E(pc, "vPis", fmt(calc["pis"]))
    E(pc, "vCofins", fmt(calc["cofins"]))
    E(pc, "tpRetPisCofins", "3" if calc["retem"] else "0")
    if calc["irrf"] > 0:
        E(tf, "vRetIRRF", fmt(calc["irrf"]))
    if calc["retem"]:
        # Mesmo campo que o Emissor Nacional web usa para "Contribuições Sociais - Retidas"
        E(tf, "vRetCSLL", fmt(calc["pcc"]))
    tt = E(trib, "totTrib")
    pt = E(tt, "pTotTrib")
    E(pt, "pTotTribFed", "0")
    E(pt, "pTotTribEst", "0")
    E(pt, "pTotTribMun", "0")

    ib = E(inf, "IBSCBS")
    E(ib, "finNFSe", "0")
    E(ib, "cIndOp", codigo(par["Indicador da operação (IBS/CBS)"], 6))
    E(ib, "indDest", "0")
    iv = E(ib, "valores")
    it = E(iv, "trib")
    g = E(it, "gIBSCBS")
    E(g, "CST", codigo(par["CST IBS/CBS"], 3))
    E(g, "cClassTrib", codigo(par["Classificação tributária IBS/CBS"], 6))
    return dps, id_dps


def validar_xsd(dps, schema):
    if not schema.validate(dps):
        return [f"linha {e.line}: {e.message}" for e in schema.error_log][:5]
    return []


# ----------------------------------------------------------------- certificado e assinatura
class Certificado:
    def __init__(self, caminho_pfx, senha):
        from cryptography.hazmat.primitives.serialization import pkcs12, Encoding, PrivateFormat, NoEncryption
        dados = Path(caminho_pfx).read_bytes()
        try:
            self.chave, self.cert, extras = pkcs12.load_key_and_certificates(dados, senha.encode())
        except Exception:
            sys.exit("Não foi possível abrir o certificado. Confira o arquivo .pfx e a senha.")
        if self.chave is None or self.cert is None:
            sys.exit("O arquivo .pfx não contém chave e certificado.")
        agora = dt.datetime.now(dt.timezone.utc)
        venc = getattr(self.cert, "not_valid_after_utc", None) or self.cert.not_valid_after.replace(tzinfo=dt.timezone.utc)
        if venc < agora:
            sys.exit(f"Certificado vencido em {venc:%d/%m/%Y}.")
        self.vencimento = venc
        self.der = self.cert.public_bytes(Encoding.DER)
        # PEM temporários para a conexão TLS (apagados no fim da execução)
        self.pasta = tempfile.mkdtemp(prefix="nfse_")
        self.pem_cert = os.path.join(self.pasta, "c.pem")
        self.pem_chave = os.path.join(self.pasta, "k.pem")
        with open(self.pem_cert, "wb") as f:
            f.write(self.cert.public_bytes(Encoding.PEM))
            for ex in extras or []:
                f.write(ex.public_bytes(Encoding.PEM))
        with open(self.pem_chave, "wb") as f:
            f.write(self.chave.private_bytes(Encoding.PEM, PrivateFormat.TraditionalOpenSSL, NoEncryption()))
        os.chmod(self.pem_chave, 0o600)

    def apagar(self):
        shutil.rmtree(self.pasta, ignore_errors=True)


def c14n_isolado(el):
    """C14N inclusiva do elemento como documento próprio. Equivale à C14N do subconjunto
    (o documento só usa o namespace padrão) e evita um defeito do lxml que insere xmlns=""."""
    import copy
    return etree.tostring(etree.fromstring(etree.tostring(copy.deepcopy(el))), method="c14n")


def assinar(dps, cert, algoritmo, elemento_inf="infDPS"):
    """Assina (XMLDSig envelopada) o elemento filho `elemento_inf` do documento `dps`.
    Serve para a DPS (infDPS) e para o pedido de registro de evento (infPedReg)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    sig_alg, dig_alg = ALG[algoritmo]
    h = hashlib.sha1 if algoritmo == "sha1" else hashlib.sha256
    inf = dps.find(f"{{{NS}}}{elemento_inf}")
    digest = base64.b64encode(h(c14n_isolado(inf)).digest()).decode()

    sig = etree.SubElement(dps, f"{{{DSIG}}}Signature", nsmap={None: DSIG})
    si = etree.SubElement(sig, f"{{{DSIG}}}SignedInfo")
    etree.SubElement(si, f"{{{DSIG}}}CanonicalizationMethod").set("Algorithm", C14N)
    etree.SubElement(si, f"{{{DSIG}}}SignatureMethod").set("Algorithm", sig_alg)
    ref = etree.SubElement(si, f"{{{DSIG}}}Reference")
    ref.set("URI", "#" + inf.get("Id"))
    trs = etree.SubElement(ref, f"{{{DSIG}}}Transforms")
    etree.SubElement(trs, f"{{{DSIG}}}Transform").set("Algorithm", "http://www.w3.org/2000/09/xmldsig#enveloped-signature")
    etree.SubElement(trs, f"{{{DSIG}}}Transform").set("Algorithm", C14N)
    etree.SubElement(ref, f"{{{DSIG}}}DigestMethod").set("Algorithm", dig_alg)
    etree.SubElement(ref, f"{{{DSIG}}}DigestValue").text = digest
    hashalg = hashes.SHA1() if algoritmo == "sha1" else hashes.SHA256()
    valor = cert.chave.sign(c14n_isolado(si), padding.PKCS1v15(), hashalg)
    etree.SubElement(sig, f"{{{DSIG}}}SignatureValue").text = base64.b64encode(valor).decode()
    ki = etree.SubElement(sig, f"{{{DSIG}}}KeyInfo")
    xd = etree.SubElement(ki, f"{{{DSIG}}}X509Data")
    etree.SubElement(xd, f"{{{DSIG}}}X509Certificate").text = base64.b64encode(cert.der).decode()


def xml_bytes(dps):
    return etree.tostring(dps, xml_declaration=True, encoding="UTF-8")


# ----------------------------------------------------------------- API
class Api:
    def __init__(self, base, cert, timeout):
        import requests
        self.req = requests
        self.base = base.rstrip("/")
        self.cert = (cert.pem_cert, cert.pem_chave)
        self.timeout = timeout

    def enviar(self, xml):
        corpo = {"dpsXmlGZipB64": base64.b64encode(gzip.compress(xml)).decode()}
        r = self.req.post(f"{self.base}/nfse", json=corpo, cert=self.cert, timeout=self.timeout,
                          headers={"Accept": "application/json"})
        return r.status_code, _json(r)

    def consultar_dps(self, id_dps):
        return self.get(f"/dps/{id_dps}")

    def consultar_nfse(self, chave):
        return self.get(f"/nfse/{chave}")

    def registrar_evento(self, chave, xml, campo="pedidoRegistroEventoXmlGZipB64"):
        """POST /nfse/{chave}/eventos. O nome do campo vem do config.ini (confirmar no Swagger)."""
        corpo = {campo: base64.b64encode(gzip.compress(xml)).decode()}
        r = self.req.post(f"{self.base}/nfse/{chave}/eventos", json=corpo, cert=self.cert, timeout=self.timeout,
                          headers={"Accept": "application/json"})
        return r.status_code, _json(r)

    def consultar_eventos(self, chave, tipo=None):
        return self.get(f"/nfse/{chave}/eventos" + (f"/{tipo}" if tipo else ""))

    def get(self, caminho):
        r = self.req.get(f"{self.base}{caminho}", cert=self.cert, timeout=self.timeout,
                         headers={"Accept": "application/json"})
        return r.status_code, _json(r)


def _json(r):
    try:
        return r.json()
    except Exception:
        return {"_texto": r.text[:2000]}


def pega(d, *nomes):
    """Lê um campo do JSON sem depender de maiúsculas/minúsculas."""
    if not isinstance(d, dict):
        return None
    low = {k.lower(): v for k, v in d.items()}
    for n in nomes:
        if n.lower() in low:
            return low[n.lower()]
    return None


def erros_api(j):
    lst = pega(j, "erros", "erro", "errors") or []
    if isinstance(lst, dict):
        lst = [lst]
    out = []
    for e in lst:
        out.append(" ".join(str(x) for x in (pega(e, "codigo", "code"), pega(e, "descricao", "message"),
                                              pega(e, "complemento")) if x))
    if not out and isinstance(j, dict):
        out.append(json.dumps(j, ensure_ascii=False)[:500])
    return "; ".join(out)


def decodifica_nfse(b64):
    return gzip.decompress(base64.b64decode(b64))


def numero_nfse(xml):
    try:
        el = etree.fromstring(xml).find(f".//{{{NS}}}nNFSe")
        return el.text if el is not None else ""
    except Exception:
        return ""


# ----------------------------------------------------------------- controle de numeração
class Controle:
    def __init__(self, caminho, ambiente, inicio=1):
        self.caminho = caminho
        self.dados = json.loads(Path(caminho).read_text("utf-8")) if Path(caminho).exists() else {}
        self.amb = self.dados.setdefault(ambiente, {"proximo_numero": 1, "emitidas": {}, "pendentes": {}})
        # Continua a numeração de quem já usou a série antes (ex.: Emissor Nacional web);
        # nunca volta para trás.
        self.amb["proximo_numero"] = max(self.amb["proximo_numero"], inicio)

    def salvar(self):
        tmp = str(self.caminho) + ".tmp"
        Path(tmp).write_text(json.dumps(self.dados, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, self.caminho)


def chave_nota(n):
    comp = n["Data de competência"]
    comp = comp.date() if isinstance(comp, dt.datetime) else comp
    return f'{n["Nº contrato"]}|{so_digitos(n["CNPJ do tomador"])}|{comp:%Y-%m}'


# ----------------------------------------------------------------- execução
def main():
    ap = argparse.ArgumentParser(description="Emite as NFS-e do mês pela API do Sistema Nacional.")
    ap.add_argument("planilha")
    ap.add_argument("--modo", choices=["simular", "homologacao", "producao"], default="simular")
    ap.add_argument("--limite", type=int, default=0, help="emitir no máximo N notas nesta execução")
    ap.add_argument("--contrato", help="emitir só o contrato indicado (ex.: 2023/00072)")
    ap.add_argument("--config", default=str(AQUI / "config.ini"))
    a = ap.parse_args()

    cfg = configparser.ConfigParser()
    if not cfg.read(a.config, encoding="utf-8"):
        sys.exit(f"Arquivo de configuração não encontrado: {a.config}")
    toma, notas = ler_planilha(a.planilha, cfg)
    schema = etree.XMLSchema(etree.parse(str(AQUI / "schemas" / "DPS_v1.01.xsd")))

    amb = {"simular": "simulacao", "homologacao": "homologacao", "producao": "producao"}[a.modo]
    tp_amb = "1" if a.modo == "producao" else "2"
    serie = cfg["emissao"].get("serie", "1")
    if not (1 <= int(serie) <= 49999):
        sys.exit("A série deve estar entre 1 e 49999 (faixa de aplicativo próprio).")
    inicio = cfg["emissao"].get("proximo_numero_dps", "").strip()
    if inicio and not (inicio.isdigit() and int(inicio) >= 1):
        sys.exit("[emissao] proximo_numero_dps deve ser um número inteiro (ex.: 245).")
    if a.modo == "producao" and not inicio:
        sys.exit("Preencha [emissao] proximo_numero_dps no config.ini antes de emitir em produção:\n"
                 "é o número da última DPS já emitida na mesma série, mais 1 (veja \"Número da DPS\"\n"
                 "no DANFSe ou no XML da última nota emitida). Sem isso o governo recusa por duplicidade.")
    # Produção Restrita e simulação têm numeração própria: o número inicial só vale em produção.
    controle = Controle(AQUI / "controle_numeracao.json", amb,
                        int(inicio) if (inicio and a.modo == "producao") else 1)

    comp_txt = None
    fila, puladas = [], []
    for n in notas:
        if a.contrato and str(n["Nº contrato"]) != a.contrato:
            continue
        status = str(n["Status"] or "").strip()
        if status != "A emitir":
            continue
        calc = calcular(n, n["_par"])
        erros = checar(n, calc, toma)
        k = chave_nota(n)
        if k in controle.amb["emitidas"]:
            erros.append(f'já emitida neste ambiente (NFS-e {controle.amb["emitidas"][k].get("numero")})')
        if erros:
            puladas.append((n, erros))
        else:
            fila.append((n, calc))
        comp_txt = comp_txt or f'{n["Data de competência"]:%m/%Y}'
    if a.limite:
        fila = fila[:a.limite]

    total = sum((c["valor"] for _, c in fila), Decimal("0"))
    print(f"\nModo: {a.modo.upper()}  |  Competência: {comp_txt}  |  Série DPS: {serie}")
    print(f"Notas a processar: {len(fila)}  |  Valor bruto: R$ {total:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
    for n, e in puladas:
        print(f'  PULADA linha {n["_linha"]} ({n["Nº contrato"]} - {n["Razão social do tomador"]}): {"; ".join(e)}')
    if not fila:
        print("Nada a emitir.")
        return

    cert = None
    if a.modo != "simular" or cfg["certificado"].get("arquivo_pfx", "").strip():
        pfx = cfg["certificado"].get("arquivo_pfx", "").strip()
        if not pfx or not Path(pfx).exists():
            sys.exit("Informe em config.ini o caminho do certificado A1 (.pfx) em [certificado] arquivo_pfx.")
        senha = os.environ.get("NFSE_SENHA_CERTIFICADO") or getpass.getpass("Senha do certificado (não aparece na tela): ")
        cert = Certificado(pfx, senha)
        print(f"Certificado carregado. Válido até {cert.vencimento:%d/%m/%Y}.")

    if a.modo == "producao":
        print("\nATENÇÃO: as notas serão emitidas de verdade, com validade fiscal.")
        if input(f'Para continuar, digite EMITIR {len(fila)}: ').strip() != f"EMITIR {len(fila)}":
            print("Cancelado. Nenhuma nota foi enviada.")
            if cert:
                cert.apagar()
            return

    hoje = dt.datetime.now(FUSO)
    pasta = Path(cfg["saida"].get("pasta", str(AQUI / "saida"))) / f"{amb}_{hoje:%Y%m%d_%H%M%S}"
    (pasta / "dps").mkdir(parents=True, exist_ok=True)
    (pasta / "nfse").mkdir(parents=True, exist_ok=True)
    (pasta / "respostas").mkdir(parents=True, exist_ok=True)
    api = None
    if a.modo != "simular":
        url = cfg["api"]["url_producao"] if a.modo == "producao" else cfg["api"]["url_homologacao"]
        api = Api(url, cert, cfg["api"].getint("timeout_segundos", 60))
    alg = cfg["emissao"].get("algoritmo_assinatura", "sha1").lower()

    resultados = []
    try:
        for n, calc in fila:
            k = chave_nota(n)
            nome = n["Razão social do tomador"]
            pend = controle.amb["pendentes"].get(k)
            numero = pend["numero"] if pend else controle.amb["proximo_numero"]
            if a.modo == "simular":
                numero = controle.amb["proximo_numero"] + len(resultados)
            res = dict(linha=n["_linha"], contrato=n["Nº contrato"], tomador=nome, cnpj=n["CNPJ do tomador"],
                       valor=f'{calc["valor"]:.2f}', liquido=f'{calc["liquido"]:.2f}', numero_dps=numero,
                       situacao="", nfse="", chave="", mensagem="")
            dps, id_dps = montar_dps(n, calc, n["_par"], toma, cfg, tp_amb, serie, numero)
            if cert:
                assinar(dps, cert, alg)
            erros = validar_xsd(dps, schema)
            if erros:
                res.update(situacao="ERRO NO XML", mensagem=" | ".join(erros))
                resultados.append(res)
                print(f"  ✗ {n['Nº contrato']} {nome}: XML fora do esquema: {erros[0]}")
                continue
            xml = xml_bytes(dps)
            arq = pasta / "dps" / f"DPS_{numero}_{nome_arquivo(nome)}.xml"
            arq.write_bytes(xml)

            if a.modo == "simular":
                res.update(situacao="SIMULADA (não enviada)")
                resultados.append(res)
                print(f"  ✓ {n['Nº contrato']} {nome}: XML válido ({'assinado' if cert else 'sem assinatura'})")
                continue

            # Se uma tentativa anterior ficou sem resposta, confere antes de reenviar
            if pend:
                st, j = api.consultar_dps(pend["id"])
                (pasta / "respostas" / f"consulta_{numero}.json").write_text(json.dumps(j, ensure_ascii=False, indent=1), "utf-8")
                chave = pega(j, "chaveAcesso") if st == 200 else None
                if chave:
                    st2, j2 = api.consultar_nfse(chave)
                    xml_n = decodifica_nfse(pega(j2, "nfseXmlGZipB64")) if pega(j2, "nfseXmlGZipB64") else b""
                    registrar_ok(controle, k, numero, chave, xml_n, res, pasta, nome)
                    controle.amb["pendentes"].pop(k, None)
                    controle.salvar()
                    resultados.append(res)
                    print(f"  ✓ {n['Nº contrato']} {nome}: já tinha sido emitida (NFS-e {res['nfse']})")
                    continue

            controle.amb["pendentes"][k] = {"id": id_dps, "numero": numero}
            if not pend:
                controle.amb["proximo_numero"] = numero + 1
            controle.salvar()
            try:
                st, j = api.enviar(xml)
            except Exception as ex:
                res.update(situacao="SEM RESPOSTA", mensagem=f"{type(ex).__name__}: {ex}. Rode de novo: o programa confere antes de reenviar.")
                resultados.append(res)
                print(f"  ? {n['Nº contrato']} {nome}: sem resposta da API. Parando por segurança.")
                break
            (pasta / "respostas" / f"resposta_{numero}.json").write_text(json.dumps(j, ensure_ascii=False, indent=1), "utf-8")
            chave = pega(j, "chaveAcesso")
            b64 = pega(j, "nfseXmlGZipB64")
            if st in (200, 201) and chave:
                xml_n = decodifica_nfse(b64) if b64 else b""
                registrar_ok(controle, k, numero, chave, xml_n, res, pasta, nome)
                controle.amb["pendentes"].pop(k, None)
                alerta = pega(j, "alertas")
                if alerta:
                    res["mensagem"] = "Alertas: " + json.dumps(alerta, ensure_ascii=False)[:300]
                print(f"  ✓ {n['Nº contrato']} {nome}: NFS-e {res['nfse']} emitida")
            else:
                msg = erros_api(j)
                res.update(situacao=f"REJEITADA (HTTP {st})", mensagem=msg)
                # rejeitada: nenhuma NFS-e foi gerada, o número pode ser reaproveitado
                controle.amb["pendentes"].pop(k, None)
                if controle.amb["proximo_numero"] == numero + 1:
                    controle.amb["proximo_numero"] = numero
                print(f"  ✗ {n['Nº contrato']} {nome}: rejeitada: {msg}")
            controle.salvar()
            resultados.append(res)
    except KeyboardInterrupt:
        print("\nInterrompido pelo usuário.")
    finally:
        if cert:
            cert.apagar()

    # relatório
    rel = pasta / "relatorio.csv"
    with open(rel, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(resultados[0].keys()) if resultados else ["linha"], delimiter=";")
        w.writeheader()
        w.writerows(resultados)
    if a.modo != "simular":
        atualizar_planilha(a.planilha, resultados, pasta, amb)
    ok = sum(1 for r in resultados if r["situacao"].startswith("EMITIDA"))
    print(f"\nFim. Emitidas: {ok}  |  Com problema: {sum(1 for r in resultados if not r['situacao'].startswith(('EMITIDA', 'SIMULADA')))}")
    print(f"Arquivos em: {pasta}")


def registrar_ok(controle, k, numero, chave, xml_n, res, pasta, nome):
    num = numero_nfse(xml_n) if xml_n else ""
    if xml_n:
        (pasta / "nfse" / f"NFSe_{num or numero}_{nome_arquivo(nome)}.xml").write_bytes(xml_n)
    controle.amb["emitidas"][k] = {"numero": num, "chave": chave, "numero_dps": numero,
                                   "em": dt.datetime.now(FUSO).isoformat()}
    res.update(situacao="EMITIDA", nfse=num, chave=chave)


def atualizar_planilha(caminho, resultados, pasta, amb):
    wb = openpyxl.load_workbook(caminho)  # mantém as fórmulas
    ws = wb[ABA_NOTAS]
    cab = {str(c.value).strip(): c.column for c in ws[4] if c.value}
    for r in resultados:
        if r["situacao"] == "EMITIDA" and amb == "producao":
            ws.cell(r["linha"], cab["Status"], "Emitida")
        if r["situacao"] == "EMITIDA":
            ws.cell(r["linha"], cab["Nº NFS-e emitida"], r["nfse"])
            ws.cell(r["linha"], cab["Chave de acesso"], r["chave"])
        ws.cell(r["linha"], cab["Observações"], f'{amb}: {r["situacao"]} {r["mensagem"]}'.strip()[:500])
    destino = pasta / (Path(caminho).stem + f"_{amb}.xlsx")
    wb.save(destino)
    print(f"Planilha atualizada salva como: {destino}")


if __name__ == "__main__":
    main()
