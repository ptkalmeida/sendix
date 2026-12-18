"""Testes de consulta e cancelamento (eventos_nfse.py). Sem internet e sem certificado real."""
import base64
import datetime as dt
import gzip
import tempfile
import unittest
from pathlib import Path

from apoio import (base, config, certificado_teste, verificar_assinatura, RespostaFalsa, RequestsFalso,
                   CHAVE_TESTE)
import eventos_nfse as ev

NS = base.NS
NFSE_XML = f"""<NFSe xmlns="{NS}"><infNFSe><nNFSe>123</nNFSe><dhProc>2026-12-10T10:00:00-03:00</dhProc>
<valores><vLiq>938.50</vLiq></valores><DPS><infDPS><dCompet>2026-12-01</dCompet>
<toma><CNPJ>11222333000181</CNPJ><xNome>CLIENTE DE TESTE LTDA</xNome></toma>
<valores><vServPrest><vServ>1000.00</vServ></vServPrest></valores></infDPS></DPS></infNFSe></NFSe>""".encode()
EVENTO_CANCEL = f'<evento xmlns="{NS}"><infEvento><pedRegEvento><infPedReg><e101101/></infPedReg></pedRegEvento></infEvento></evento>'.encode()
EVENTO_OUTRO = f'<evento xmlns="{NS}"><infEvento><pedRegEvento><infPedReg><e202201/></infPedReg></pedRegEvento></infEvento></evento>'.encode()
JUSTIFICATIVA = "Valor do serviço informado errado na nota"


def gz(b):
    return base64.b64encode(gzip.compress(b)).decode()


def api_com(respostas, erro_no_envio=None):
    class C:
        pem_cert, pem_chave = "c.pem", "k.pem"
    api = base.Api("https://exemplo.invalido/base", C(), 5)
    api.req = RequestsFalso(respostas)
    if erro_no_envio:
        def falha(*a, **k):
            api.req.chamadas.append(("POST", a[0] if a else "", k))
            raise erro_no_envio
        api.req.post = falha
    return api


def nota_ativa():
    return [RespostaFalsa(200, {"chaveAcesso": CHAVE_TESTE, "nfseXmlGZipB64": gz(NFSE_XML)}),
            RespostaFalsa(404, {"erros": [{"descricao": "Nenhum evento"}]})]


def nota_cancelada():
    return [RespostaFalsa(200, {"nfseXmlGZipB64": gz(NFSE_XML)}),
            RespostaFalsa(200, {"eventos": [{"tipoEvento": "101101", "arquivoXml": gz(EVENTO_CANCEL)}]})]


def posts(api):
    return [c for c in api.req.chamadas if c[0] == "POST"]


class MontagemDoPedido(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = ev.esquema_evento()
        cls.cert = certificado_teste()

    @classmethod
    def tearDownClass(cls):
        cls.cert.apagar()

    def montar(self, **kw):
        dados = dict(chave=CHAVE_TESTE, cnpj_autor="05.903.733/0001-50", motivo="1",
                     justificativa=JUSTIFICATIVA, tp_amb="2")
        dados.update(kw)
        return ev.montar_cancelamento(**dados)

    def test_id_e_campos(self):
        ped, id_ped = self.montar(agora=dt.datetime(2026, 12, 18, 15, 0, 30, tzinfo=base.FUSO))
        self.assertEqual(id_ped, "PRE" + CHAVE_TESTE + "101101")
        self.assertEqual(len(id_ped), 59)
        ns = {"n": NS}
        self.assertEqual(ped.findtext("n:infPedReg/n:dhEvento", namespaces=ns), "2026-12-18T14:59:30-03:00")
        self.assertEqual(ped.findtext("n:infPedReg/n:CNPJAutor", namespaces=ns), "05903733000150")
        self.assertEqual(ped.findtext(".//n:e101101/n:cMotivo", namespaces=ns), "1")

    def test_valido_no_esquema_oficial_sem_e_com_assinatura(self):
        for motivo in ("1", "2", "9"):
            with self.subTest(motivo=motivo):
                ped, _ = self.montar(motivo=motivo)
                self.assertEqual(base.validar_xsd(ped, self.schema), [])
                base.assinar(ped, self.cert, "sha1", "infPedReg")
                self.assertEqual(base.validar_xsd(ped, self.schema), [])
                self.assertTrue(verificar_assinatura(ped, "infPedReg"))

    def test_assinatura_sha256(self):
        ped, _ = self.montar()
        base.assinar(ped, self.cert, "sha256", "infPedReg")
        self.assertTrue(verificar_assinatura(ped, "infPedReg"))

    def test_dados_invalidos_sao_recusados(self):
        casos = {
            "chave curta": dict(chave="123"),
            "chave com letra": dict(chave=CHAVE_TESTE[:-1] + "A"),
            "motivo inexistente": dict(motivo="3"),
            "justificativa curta": dict(justificativa="erro"),
            "só espaços": dict(justificativa=" " * 30),
            "CNPJ inválido": dict(cnpj_autor="05.903.733/0001-51"),
        }
        for nome, kw in casos.items():
            with self.subTest(nome):
                with self.assertRaises(ev.ErroPedido):
                    self.montar(**kw)

    def test_chave_com_espacos_e_aceita(self):
        espacada = " ".join(CHAVE_TESTE[i:i + 10] for i in range(0, 50, 10))
        self.assertEqual(ev.validar_chave(espacada), CHAVE_TESTE)

    def test_justificativa_longa_e_cortada_em_255(self):
        ped, _ = self.montar(justificativa="x" * 400)
        self.assertEqual(len(ped.findtext(f".//{{{NS}}}xMotivo")), 255)
        self.assertEqual(base.validar_xsd(ped, self.schema), [])


class LeituraDasRespostas(unittest.TestCase):
    def test_resumo_da_nota(self):
        r = ev.resumo_nfse(NFSE_XML)
        self.assertEqual((r["numero"], r["tomador"], r["valor"], r["liquido"], r["competencia"]),
                         ("123", "CLIENTE DE TESTE LTDA", "1000.00", "938.50", "2026-12-01"))
        self.assertEqual(ev.resumo_nfse(b"nao e xml"), {})

    def test_acha_xml_em_qualquer_campo(self):
        j = {"a": {"b": [{"c": gz(EVENTO_CANCEL)}]}, "texto": "qualquer coisa comum", "n": 3}
        self.assertEqual(ev.xmls_na_resposta(j), [EVENTO_CANCEL])
        self.assertEqual(ev.xmls_na_resposta({"x": base64.b64encode(b"sem gzip nenhum aqui").decode()}), [])

    def test_reconhece_cancelamento(self):
        self.assertEqual(ev.cancelamentos([EVENTO_CANCEL]), ["Cancelada pelo emitente"])
        self.assertEqual(ev.cancelamentos([EVENTO_OUTRO]), [])
        self.assertEqual(ev.cancelamentos([b"<quebrado"]), [])


class FluxoDeCancelamento(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cert = certificado_teste()

    @classmethod
    def tearDownClass(cls):
        cls.cert.apagar()

    def setUp(self):
        self.pasta = Path(tempfile.mkdtemp())
        self.msgs = []

    def cancelar(self, modo, api, entrada=lambda _: "", cert="padrao"):
        return ev.cancelar(CHAVE_TESTE, "1", JUSTIFICATIVA, modo, config(),
                           self.cert if cert == "padrao" else cert, api, self.pasta,
                           entrada=entrada, saida=self.msgs.append)

    def test_simular_nao_usa_a_api(self):
        self.assertEqual(self.cancelar("simular", None, cert=None), "SIMULADO")
        self.assertTrue((self.pasta / f"pedido_cancelamento_{CHAVE_TESTE}.xml").exists())

    def test_homologacao_envia_o_pedido_assinado(self):
        api = api_com(nota_ativa() + [RespostaFalsa(201, {"eventoXmlGZipB64": gz(EVENTO_CANCEL)})])
        self.assertEqual(self.cancelar("homologacao", api), "CANCELADA")
        (metodo, url, kw), = posts(api)
        self.assertEqual(url, f"https://exemplo.invalido/base/nfse/{CHAVE_TESTE}/eventos")
        enviado = gzip.decompress(base64.b64decode(kw["json"]["pedidoRegistroEventoXmlGZipB64"]))
        self.assertIn(b"<tpAmb>2</tpAmb>", enviado)
        self.assertIn(b"SignatureValue", enviado)
        self.assertTrue(list(self.pasta.glob("evento_cancelamento_*.xml")))

    def test_producao_sem_confirmacao_nao_envia(self):
        for resposta in ("", "sim", "CANCELAR 999", "cancelar 123"):
            with self.subTest(resposta=resposta):
                api = api_com(nota_ativa())
                self.assertEqual(self.cancelar("producao", api, entrada=lambda _: resposta), "DESISTIU")
                self.assertEqual(posts(api), [])

    def test_producao_com_confirmacao_envia(self):
        api = api_com(nota_ativa() + [RespostaFalsa(200, {"eventoXmlGZipB64": gz(EVENTO_CANCEL)})])
        self.assertEqual(self.cancelar("producao", api, entrada=lambda _: "CANCELAR 123"), "CANCELADA")
        self.assertIn(b"<tpAmb>1</tpAmb>", gzip.decompress(base64.b64decode(
            posts(api)[0][2]["json"]["pedidoRegistroEventoXmlGZipB64"])))

    def test_nota_ja_cancelada_nao_envia(self):
        api = api_com(nota_cancelada())
        self.assertEqual(self.cancelar("producao", api, entrada=lambda _: "CANCELAR 123"), "JA_CANCELADA")
        self.assertEqual(posts(api), [])

    def test_nota_inexistente_nao_envia(self):
        api = api_com([RespostaFalsa(404, {"erros": [{"codigo": "E404", "descricao": "Não encontrada"}]})])
        self.assertEqual(self.cancelar("homologacao", api), "NAO_ENCONTRADA")
        self.assertEqual(posts(api), [])

    def test_rejeicao_mostra_o_erro(self):
        api = api_com(nota_ativa() + [RespostaFalsa(400, {"erros": [{"codigo": "E1234", "descricao": "Prazo expirado"}]})])
        self.assertEqual(self.cancelar("homologacao", api), "REJEITADA")
        self.assertTrue(any("E1234 Prazo expirado" in m for m in self.msgs))

    def test_sem_resposta_orienta_a_consultar(self):
        api = api_com(nota_ativa(), erro_no_envio=TimeoutError("demorou"))
        self.assertEqual(self.cancelar("homologacao", api), "SEM_RESPOSTA")
        self.assertTrue(any("consultar" in m for m in self.msgs))

    def test_campo_do_envio_vem_do_config(self):
        cfg = config()
        cfg["api"]["campo_envio_evento"] = "outroNome"
        api = api_com(nota_ativa() + [RespostaFalsa(201, {})])
        ev.cancelar(CHAVE_TESTE, "2", JUSTIFICATIVA, "homologacao", cfg, self.cert, api, self.pasta,
                    saida=self.msgs.append)
        self.assertIn("outroNome", posts(api)[0][2]["json"])


class Consulta(unittest.TestCase):
    def test_consulta_nota_ativa_e_cancelada(self):
        for respostas, esperado in ((nota_ativa(), "ativa"), (nota_cancelada(), "CANCELADA PELO EMITENTE")):
            with self.subTest(esperado=esperado):
                msgs, pasta = [], Path(tempfile.mkdtemp())
                s = ev.consultar(CHAVE_TESTE, api_com(respostas), pasta, saida=msgs.append)
                self.assertEqual(s["resumo"]["numero"], "123")
                self.assertTrue(any(esperado in m for m in msgs), msgs)
                self.assertTrue((pasta / "NFSe_123.xml").exists())

    def test_consulta_de_nota_inexistente(self):
        msgs = []
        s = ev.consultar(CHAVE_TESTE, api_com([RespostaFalsa(404, {})]), Path(tempfile.mkdtemp()), saida=msgs.append)
        self.assertEqual(s["status"], 404)
        self.assertTrue(any("não encontrada" in m.lower() for m in msgs))


class LinhaDeComando(unittest.TestCase):
    def test_cancelar_simulado_pela_linha_de_comando(self):
        pasta = Path(tempfile.mkdtemp())
        ini = pasta / "config.ini"
        cfg = config()
        cfg["saida"]["pasta"] = str(pasta / "saida")
        with open(ini, "w", encoding="utf-8") as f:
            cfg.write(f)
        ev.main(["cancelar", CHAVE_TESTE, "--motivo", "1", "--justificativa", JUSTIFICATIVA, "--config", str(ini)])
        self.assertEqual(len(list((pasta / "saida").glob("eventos_simulacao_*/pedido_cancelamento_*.xml"))), 1)

    def test_chave_invalida_para_o_programa(self):
        with self.assertRaises(SystemExit):
            ev.main(["consultar", "123", "--config", str(base.AQUI / "config.ini")])


if __name__ == "__main__":
    unittest.main()
