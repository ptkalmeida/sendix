"""Dados e certificado de teste compartilhados pelos testes. Nada aqui usa dados ou certificado reais."""
import base64
import configparser
import datetime as dt
import hashlib
import sys
import tempfile
from pathlib import Path

PASTA_APP = Path(__file__).resolve().parent.parent
if str(PASTA_APP) not in sys.path:
    sys.path.insert(0, str(PASTA_APP))

import emitir_nfse as base  # noqa: E402

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa, padding  # noqa: E402
from cryptography.hazmat.primitives.serialization import pkcs12  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

CNPJ_PRESTADOR = "05.903.733/0001-50"
CNPJ_TOMADOR = "11.222.333/0001-81"  # CNPJ fictício com dígitos válidos
SENHA_TESTE = "senha-de-teste"
CHAVE_TESTE = "3304557" + "2" + "05903733000150" + "0" * 28  # 50 dígitos, só para teste


def config():
    cfg = configparser.ConfigParser()
    cfg.read_string(f"""
[prestador]
cnpj = {CNPJ_PRESTADOR}
codigo_municipio_ibge = 3304557
inscricao_municipal =
telefone = 2131394056
email = financeiro@algorix.com
opcao_simples_nacional = 1
regime_especial = 0
[certificado]
arquivo_pfx =
[emissao]
serie = 1
algoritmo_assinatura = sha1
[api]
url_homologacao = https://exemplo.invalido/hom
url_producao = https://exemplo.invalido/prod
timeout_segundos = 5
campo_envio_evento = pedidoRegistroEventoXmlGZipB64
[parametros]
codigo_servico = 010101
aliquota_iss_esperada = 5
[saida]
pasta = saida
""")
    return cfg


def parametros():
    return {
        "Código de Tributação Nacional": "01.01.01 - Análise e desenvolvimento de sistemas",
        "Código Complementar Municipal": "001",
        "Código NBS": "115029000",
        "Indicador da operação (IBS/CBS)": "100301 - Execução no município",
        "Situação PIS/COFINS": "01 - Operação tributável",
        "Alíquota PIS (débito próprio e retenção)": 0.0065,
        "Alíquota COFINS (débito próprio e retenção)": 0.03,
        "Alíquota CSLL retida": 0.01,
        "Alíquota IRRF retido": 0.015,
        "Limite de dispensa de retenção (R$)": 10,
        "CST IBS/CBS": "000",
        "Classificação tributária IBS/CBS": "000001",
    }


def nota(valor=1000, retem="Sim", **outros):
    n = {
        "Nº": 1, "Status": "A emitir", "Data de competência": dt.datetime(2026, 12, 1),
        "CNPJ do tomador": CNPJ_TOMADOR, "Razão social do tomador": "CLIENTE DE TESTE LTDA",
        "E-mail p/ envio da NF": "nf@cliente-teste.com.br", "Nº contrato": "2026/00001",
        "Descrição do serviço (texto da nota)": "Serviço de teste de desenvolvimento de sistemas",
        "Valor do serviço (R$)": valor, "Conferência com itens": 0, "ISS retido?": "Não",
        "Retém PIS/COFINS/CSLL?": retem, "_linha": 5,
    }
    calc = base.calcular(n, parametros())
    n.update({
        "IRRF retido (R$)": calc["irrf"], "Total PIS/COFINS/CSLL retido (R$)": calc["pcc"],
        "PIS próprio (R$)": calc["pis"], "COFINS próprio (R$)": calc["cofins"],
        "Valor líquido (R$)": calc["liquido"],
    })
    n.update(outros)
    return n


def tomadores():
    return {base.so_digitos(CNPJ_TOMADOR): dict(ibge="3304557", cep="20040020", lgr="Rua de Teste", nro="100",
                                                 cpl=None, bairro="Centro", tel="2199999999",
                                                 email="nf@cliente-teste.com.br")}


def certificado_teste():
    """Gera um certificado autoassinado num .pfx temporário e o carrega com a classe do programa."""
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TESTE ALGORIX:05903733000150")])
    agora = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(agora - dt.timedelta(days=1))
            .not_valid_after(agora + dt.timedelta(days=30)).sign(chave, hashes.SHA256()))
    pfx = pkcs12.serialize_key_and_certificates(b"teste", chave, cert, None,
                                                serialization.BestAvailableEncryption(SENHA_TESTE.encode()))
    pasta = tempfile.mkdtemp(prefix="nfse_teste_")
    caminho = Path(pasta) / "teste.pfx"
    caminho.write_bytes(pfx)
    return base.Certificado(str(caminho), SENHA_TESTE)


def verificar_assinatura(raiz, nome_inf):
    """Confere digest e assinatura XMLDSig de um documento assinado pelo programa. Devolve True/False."""
    ns = {"n": base.NS, "ds": base.DSIG}
    inf = raiz.find(f"n:{nome_inf}", ns)
    sig = raiz.find("ds:Signature", ns)
    si = sig.find("ds:SignedInfo", ns)
    metodo = si.find("ds:SignatureMethod", ns).get("Algorithm")
    sha1 = metodo.endswith("rsa-sha1")
    h = hashlib.sha1 if sha1 else hashlib.sha256
    digest = base64.b64encode(h(base.c14n_isolado(inf)).digest()).decode()
    if digest != si.find("ds:Reference/ds:DigestValue", ns).text:
        return False
    if si.find("ds:Reference", ns).get("URI") != "#" + inf.get("Id"):
        return False
    der = base64.b64decode(sig.find("ds:KeyInfo/ds:X509Data/ds:X509Certificate", ns).text)
    pub = x509.load_der_x509_certificate(der).public_key()
    try:
        pub.verify(base64.b64decode(sig.find("ds:SignatureValue", ns).text), base.c14n_isolado(si),
                   padding.PKCS1v15(), hashes.SHA1() if sha1 else hashes.SHA256())
        return True
    except Exception:
        return False


class RespostaFalsa:
    def __init__(self, status, dados=None, texto=""):
        self.status_code = status
        self._dados = dados
        self.text = texto

    def json(self):
        if self._dados is None:
            raise ValueError("sem JSON")
        return self._dados


class RequestsFalso:
    """Substitui o módulo requests: registra as chamadas e devolve respostas programadas."""

    def __init__(self, respostas=None, erro=None):
        self.respostas = list(respostas or [])
        self.erro = erro
        self.chamadas = []

    def _responde(self, metodo, url, **kw):
        self.chamadas.append((metodo, url, kw))
        if self.erro:
            raise self.erro
        return self.respostas.pop(0) if self.respostas else RespostaFalsa(404, {})

    def get(self, url, **kw):
        return self._responde("GET", url, **kw)

    def post(self, url, **kw):
        return self._responde("POST", url, **kw)
