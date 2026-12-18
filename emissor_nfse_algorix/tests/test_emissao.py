"""Testes do emissor existente (emitir_nfse.py). Rodam sem internet e sem certificado real."""
import base64
import datetime as dt
import gzip
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import openpyxl
from lxml import etree

from apoio import (base, config, parametros, nota, tomadores, certificado_teste, verificar_assinatura,
                   RespostaFalsa, RequestsFalso, CNPJ_TOMADOR)

D = Decimal


class Utilidades(unittest.TestCase):
    def test_cnpj(self):
        self.assertTrue(base.cnpj_valido("05.903.733/0001-50"))
        self.assertTrue(base.cnpj_valido(CNPJ_TOMADOR))
        self.assertFalse(base.cnpj_valido("05.903.733/0001-51"))
        self.assertFalse(base.cnpj_valido("11.111.111/1111-11"))
        self.assertFalse(base.cnpj_valido("123"))

    def test_formatos(self):
        self.assertEqual(base.fmt(0), "0")
        self.assertEqual(base.fmt(D("10")), "10.00")
        self.assertEqual(base.fmt(D("2.345")), "2.35")  # arredonda meio para cima
        self.assertEqual(base.dec(None), D("0"))
        self.assertEqual(base.so_digitos("05.903.733/0001-50"), "05903733000150")

    def test_codigo(self):
        self.assertEqual(base.codigo("01.01.01 - Análise", 6), "010101")
        self.assertEqual(base.codigo("100301 - Execução", 6), "100301")
        self.assertEqual(base.codigo("01.01.01.001 - x", 3), "001")
        self.assertEqual(base.codigo(None, 6), "")

    def test_email(self):
        self.assertTrue(base.email_valido("a@b.com"))
        self.assertFalse(base.email_valido("a@b.com, c@d.com"))
        self.assertFalse(base.email_valido(""))


class Calculo(unittest.TestCase):
    def test_com_retencao(self):
        c = base.calcular(nota(1000, "Sim"), parametros())
        self.assertEqual(c["pis"], D("6.50"))
        self.assertEqual(c["cofins"], D("30.00"))
        self.assertEqual(c["irrf"], D("15.00"))
        self.assertEqual(c["pcc"], D("46.50"))
        self.assertEqual(c["liquido"], D("938.50"))
        self.assertTrue(c["retem"])

    def test_sem_retencao_pcc(self):
        c = base.calcular(nota(1000, "Não"), parametros())
        self.assertEqual(c["pcc"], D("0"))
        self.assertEqual(c["liquido"], D("985.00"))
        self.assertFalse(c["retem"])

    def test_limite_de_dispensa(self):
        # IRRF de R$ 7,50 fica abaixo do limite de R$ 10: não é retido
        c = base.calcular(nota(500, "Sim"), parametros())
        self.assertEqual(c["irrf"], D("0"))
        self.assertEqual(c["pcc"], D("23.25"))
        # PIS/COFINS/CSLL de R$ 9,30 também fica abaixo do limite
        c = base.calcular(nota(200, "Sim"), parametros())
        self.assertEqual(c["pcc"], D("0"))
        self.assertFalse(c["retem"])


class Checagens(unittest.TestCase):
    def checar(self, n):
        return base.checar(n, base.calcular(n, parametros()), tomadores())

    def test_nota_correta_passa(self):
        self.assertEqual(self.checar(nota()), [])

    def test_problemas_sao_apontados(self):
        casos = {
            "valor não bate": nota(**{"Conferência com itens": 5}),
            "zerado": nota(0),
            "CNPJ do tomador inválido": nota(**{"CNPJ do tomador": "11.222.333/0001-82"}),
            "ISS retido": nota(**{"ISS retido?": "Sim"}),
            "IRRF retido (R$) da planilha": nota(**{"IRRF retido (R$)": 99}),
            "data de competência inválida": nota(**{"Data de competência": "dezembro"}),
            "2000 caracteres": nota(**{"Descrição do serviço (texto da nota)": "x" * 2001}),
        }
        for trecho, n in casos.items():
            with self.subTest(trecho):
                self.assertTrue(any(trecho in e for e in self.checar(n)), self.checar(n))


class Dps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = etree.XMLSchema(etree.parse(str(base.AQUI / "schemas" / "DPS_v1.01.xsd")))
        cls.cert = certificado_teste()

    @classmethod
    def tearDownClass(cls):
        cls.cert.apagar()

    def montar(self, n):
        calc = base.calcular(n, parametros())
        return base.montar_dps(n, calc, parametros(), tomadores(), config(), "2", "1", 42)

    def test_id_da_dps(self):
        _, id_dps = self.montar(nota())
        self.assertEqual(id_dps, "DPS" + "3304557" + "2" + "05903733000150" + "00001" + "0" * 13 + "42")
        self.assertEqual(len(id_dps), 45)

    def test_dps_valida_no_esquema_sem_e_com_assinatura(self):
        for retem in ("Sim", "Não"):
            with self.subTest(retem=retem):
                dps, _ = self.montar(nota(1000, retem))
                self.assertEqual(base.validar_xsd(dps, self.schema), [])
                base.assinar(dps, self.cert, "sha1")
                self.assertEqual(base.validar_xsd(dps, self.schema), [])

    def test_valores_na_dps(self):
        dps, _ = self.montar(nota(1000, "Sim"))
        ns = {"n": base.NS}
        self.assertEqual(dps.findtext(".//n:vServ", namespaces=ns), "1000.00")
        self.assertEqual(dps.findtext(".//n:vRetIRRF", namespaces=ns), "15.00")
        self.assertEqual(dps.findtext(".//n:vRetCSLL", namespaces=ns), "46.50")
        self.assertEqual(dps.findtext(".//n:tpRetPisCofins", namespaces=ns), "3")
        self.assertEqual(dps.findtext(".//n:tpRetISSQN", namespaces=ns), "1")
        self.assertEqual(dps.findtext(".//n:toma/n:CNPJ", namespaces=ns), "11222333000181")

    def test_assinatura_confere(self):
        for alg in ("sha1", "sha256"):
            with self.subTest(alg=alg):
                dps, _ = self.montar(nota())
                base.assinar(dps, self.cert, alg)
                self.assertTrue(verificar_assinatura(dps, "infDPS"))

    def test_assinatura_detecta_alteracao(self):
        dps, _ = self.montar(nota())
        base.assinar(dps, self.cert, "sha1")
        dps.find(f".//{{{base.NS}}}vServ").text = "1.00"
        self.assertFalse(verificar_assinatura(dps, "infDPS"))


class ClienteApi(unittest.TestCase):
    def api(self, falso):
        class C:  # só os caminhos do certificado importam para o cliente
            pem_cert, pem_chave = "c.pem", "k.pem"
        api = base.Api("https://exemplo.invalido/base/", C(), 5)
        api.req = falso
        return api

    def test_envio_compacta_a_dps(self):
        falso = RequestsFalso([RespostaFalsa(201, {"chaveAcesso": "1" * 50})])
        st, j = self.api(falso).enviar(b"<DPS/>")
        metodo, url, kw = falso.chamadas[0]
        self.assertEqual((metodo, url), ("POST", "https://exemplo.invalido/base/nfse"))
        self.assertEqual(gzip.decompress(base64.b64decode(kw["json"]["dpsXmlGZipB64"])), b"<DPS/>")
        self.assertEqual(kw["cert"], ("c.pem", "k.pem"))
        self.assertEqual((st, j["chaveAcesso"]), (201, "1" * 50))

    def test_resposta_sem_json(self):
        falso = RequestsFalso([RespostaFalsa(502, None, "Bad Gateway")])
        st, j = self.api(falso).consultar_nfse("1" * 50)
        self.assertEqual(st, 502)
        self.assertIn("Bad Gateway", j["_texto"])

    def test_erros_da_api_em_texto(self):
        j = {"erros": [{"Codigo": "E0714", "Descricao": "Assinatura inválida"}]}
        self.assertEqual(base.erros_api(j), "E0714 Assinatura inválida")
        self.assertEqual(base.pega({"ChaveAcesso": "x"}, "chaveAcesso"), "x")


class Planilha(unittest.TestCase):
    def test_le_planilha_no_formato_esperado(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Notas do mês"
        cab = ["Nº", "Status", "Data de competência", "CNPJ do tomador", "Razão social do tomador",
               "E-mail p/ envio da NF", "Nº contrato", "Descrição do serviço (texto da nota)", "Valor do serviço (R$)",
               "Conferência com itens", "ISS retido?", "Retém PIS/COFINS/CSLL?", "IRRF retido (R$)",
               "Total PIS/COFINS/CSLL retido (R$)", "PIS próprio (R$)", "COFINS próprio (R$)", "Valor líquido (R$)"]
        for i, c in enumerate(cab, 1):
            ws.cell(4, i, c)
        n = nota()
        for i, c in enumerate(cab, 1):
            v = n[c]
            ws.cell(5, i, float(v) if isinstance(v, Decimal) else v)
        par = wb.create_sheet("Parâmetros")
        for i, (k, v) in enumerate(parametros().items(), 5):
            par.cell(i, 1, k)
            par.cell(i, 2, v)
        caminho = Path(tempfile.mkdtemp()) / "Faturamento_NFSe_Teste.xlsx"
        wb.save(caminho)
        p, toma, notas = base.ler_planilha(str(caminho))
        self.assertEqual(len(notas), 1)
        self.assertEqual(notas[0]["Nº contrato"], "2026/00001")
        self.assertEqual(p["Código NBS"], "115029000")
        self.assertEqual(toma, {})

    def test_planilha_sem_aba_obrigatoria(self):
        caminho = Path(tempfile.mkdtemp()) / "vazia.xlsx"
        openpyxl.Workbook().save(caminho)
        with self.assertRaises(SystemExit):
            base.ler_planilha(str(caminho))


class ControleNumeracao(unittest.TestCase):
    def test_salva_e_recarrega(self):
        caminho = Path(tempfile.mkdtemp()) / "controle.json"
        c = base.Controle(caminho, "homologacao")
        c.amb["proximo_numero"] = 7
        c.salvar()
        self.assertEqual(json.loads(caminho.read_text("utf-8"))["homologacao"]["proximo_numero"], 7)
        self.assertEqual(base.Controle(caminho, "homologacao").amb["proximo_numero"], 7)
        self.assertEqual(base.Controle(caminho, "producao").amb["proximo_numero"], 1)

    def test_chave_da_nota(self):
        self.assertEqual(base.chave_nota(nota()), "2026/00001|11222333000181|2026-12")
        n = nota(**{"Data de competência": dt.date(2026, 11, 30)})
        self.assertEqual(base.chave_nota(n), "2026/00001|11222333000181|2026-11")


if __name__ == "__main__":
    unittest.main()
