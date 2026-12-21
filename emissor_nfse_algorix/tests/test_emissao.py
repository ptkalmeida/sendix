"""Testes do emissor existente (emitir_nfse.py). Rodam sem internet e sem certificado real."""
import base64
import contextlib
import io
import sys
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
                   RespostaFalsa, RequestsFalso, CNPJ_TOMADOR, planilha_controle, linha_planilha)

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
    """Leitura da planilha de controle NFS-e_Emissor_Nacional_Algorix.xlsx."""

    def ler(self, linhas, **kw):
        return base.ler_planilha(str(planilha_controle(linhas, **kw)), config())

    def erros(self, n):
        return base.checar(n, base.calcular(n, n["_par"]), {})

    def test_le_as_notas_e_busca_servico_e_retencao(self):
        toma, notas = self.ler([linha_planilha(),
                                linha_planilha("OUTRO CLIENTE LTDA", pcc=0, status="Emitida", contrato="2026/00002")])
        self.assertEqual(toma, {})
        self.assertEqual(len(notas), 2)
        a, b = notas
        self.assertEqual((a["_linha"], a["Status"], a["Nº contrato"]), (5, "A emitir", "2026/00001"))
        self.assertEqual(a["Razão social do tomador"], "CLIENTE DE TESTE LTDA")
        self.assertEqual(a["CNPJ do tomador"], CNPJ_TOMADOR)
        self.assertEqual(a["E-mail p/ envio da NF"], "nf@cliente-teste.com.br")
        self.assertEqual((a["Retém PIS/COFINS/CSLL?"], b["Retém PIS/COFINS/CSLL?"]), ("Sim", "Não"))
        self.assertEqual(a["_par"]["Código de Tributação Nacional"], "010101")
        self.assertEqual(a["_par"]["Código Complementar Municipal"], "001")
        self.assertEqual(a["_par"]["Código NBS"], "115029000")
        self.assertEqual(a["_par"]["Situação PIS/COFINS"], "01")
        self.assertEqual(self.erros(a), [])
        self.assertEqual(self.erros(b), [])

    def test_nota_lida_gera_dps_valida(self):
        schema = etree.XMLSchema(etree.parse(str(base.AQUI / "schemas" / "DPS_v1.01.xsd")))
        _, (n,) = self.ler([linha_planilha()])
        calc = base.calcular(n, n["_par"])
        dps, _ = base.montar_dps(n, calc, n["_par"], {}, config(), "2", "1", 1)
        self.assertEqual(base.validar_xsd(dps, schema), [])
        self.assertIsNone(dps.find(f".//{{{base.NS}}}toma/{{{base.NS}}}end"))  # sem endereço

    def test_problemas_de_cadastro_e_casos_nao_tratados(self):
        casos = {
            "tomador não cadastrado": dict(tomador="CLIENTE DE TESTE LTDA", cnpj="não cadastrado"),
            "Retém PIS/COFINS/CSLL": dict(tomador="CLIENTE SEM CADASTRO LTDA"),
            "não encontrado na aba Serviços": dict(servico="Serviço inexistente"),
            "desconto": dict(desconto=100),
            "INSS": dict(inss=50),
            "difere do cálculo": dict(pcc=1.23),
        }
        for trecho, kw in casos.items():
            with self.subTest(trecho):
                _, (n,) = self.ler([linha_planilha(**kw)])
                self.assertTrue(any(trecho in e for e in self.erros(n)), self.erros(n))

    def test_linhas_vazias_sao_ignoradas(self):
        _, notas = self.ler([linha_planilha(), {"Nº": 2}, linha_planilha(status=None)])
        self.assertEqual(len(notas), 1)

    def test_planilha_errada_ou_sem_valores_calculados(self):
        vazia = Path(tempfile.mkdtemp()) / "vazia.xlsx"
        openpyxl.Workbook().save(vazia)
        with self.assertRaises(SystemExit):
            base.ler_planilha(str(vazia), config())
        with self.assertRaises(SystemExit):  # CNPJ é fórmula: sem valor = planilha não salva pelo Excel
            self.ler([linha_planilha(cnpj=None)])

    def test_config_sem_tributos(self):
        cfg = config()
        cfg.remove_option("tributos", "situacao_pis_cofins")
        with self.assertRaises(SystemExit):
            base.ler_planilha(str(planilha_controle([linha_planilha()])), cfg)

    def test_devolve_numero_e_chave_na_copia_da_planilha(self):
        caminho = planilha_controle([linha_planilha()])
        res = [dict(linha=5, situacao="EMITIDA", nfse="808", chave="9" * 50, mensagem="")]
        for amb, status in (("homologacao", "A emitir"), ("producao", "Emitida")):
            with self.subTest(amb=amb):
                pasta = Path(tempfile.mkdtemp())
                base.atualizar_planilha(str(caminho), res, pasta, amb)
                ws = openpyxl.load_workbook(pasta / f"NFS-e_Emissor_Nacional_Algorix_{amb}.xlsx")["Notas a Emitir"]
                self.assertEqual((ws["B5"].value, ws["V5"].value, ws["W5"].value), (status, "808", "9" * 50))
                self.assertIn(amb, ws["X5"].value)
        self.assertEqual(openpyxl.load_workbook(caminho)["Notas a Emitir"]["V5"].value, None)  # original intacta

    def test_simulacao_completa_pela_linha_de_comando(self):
        pasta = Path(tempfile.mkdtemp())
        cfg = config()
        cfg["saida"]["pasta"] = str(pasta / "saida")
        ini = pasta / "config.ini"
        with open(ini, "w", encoding="utf-8") as f:
            cfg.write(f)
        planilha = planilha_controle([linha_planilha(), linha_planilha("OUTRO CLIENTE LTDA", pcc=0, contrato="2026/00002"),
                                      linha_planilha(inss=50, contrato="2026/00003")])
        argv = sys.argv
        sys.argv = ["emitir_nfse.py", str(planilha), "--config", str(ini)]
        try:
            with contextlib.redirect_stdout(io.StringIO()) as saida:
                base.main()
        finally:
            sys.argv = argv
        self.assertIn("Notas a processar: 2", saida.getvalue())
        self.assertIn("INSS retido não é tratado", saida.getvalue())
        self.assertEqual(len(list((pasta / "saida").glob("simulacao_*/dps/*.xml"))), 2)


class ControleNumeracao(unittest.TestCase):
    def test_salva_e_recarrega(self):
        caminho = Path(tempfile.mkdtemp()) / "controle.json"
        c = base.Controle(caminho, "homologacao")
        c.amb["proximo_numero"] = 7
        c.salvar()
        self.assertEqual(json.loads(caminho.read_text("utf-8"))["homologacao"]["proximo_numero"], 7)
        self.assertEqual(base.Controle(caminho, "homologacao").amb["proximo_numero"], 7)
        self.assertEqual(base.Controle(caminho, "producao").amb["proximo_numero"], 1)

    def test_numero_inicial_continua_a_serie_sem_voltar(self):
        caminho = Path(tempfile.mkdtemp()) / "controle.json"
        c = base.Controle(caminho, "producao", 245)
        self.assertEqual(c.amb["proximo_numero"], 245)
        c.amb["proximo_numero"] = 260
        c.salvar()
        self.assertEqual(base.Controle(caminho, "producao", 245).amb["proximo_numero"], 260)

    def _rodar_main(self, modo, proximo):
        pasta = Path(tempfile.mkdtemp())
        cfg = config()
        cfg["saida"]["pasta"] = str(pasta / "saida")
        cfg["emissao"]["proximo_numero_dps"] = proximo
        ini = pasta / "config.ini"
        with open(ini, "w", encoding="utf-8") as f:
            cfg.write(f)
        argv = sys.argv
        sys.argv = ["emitir_nfse.py", str(planilha_controle([linha_planilha()])), "--config", str(ini), "--modo", modo]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                base.main()
        finally:
            sys.argv = argv

    def test_producao_exige_proximo_numero_dps(self):
        with self.assertRaises(SystemExit) as erro:
            self._rodar_main("producao", "")
        self.assertIn("proximo_numero_dps", str(erro.exception))

    def test_proximo_numero_dps_invalido(self):
        with self.assertRaises(SystemExit) as erro:
            self._rodar_main("producao", "abc")
        self.assertIn("número inteiro", str(erro.exception))

    def test_chave_da_nota(self):
        self.assertEqual(base.chave_nota(nota()), "2026/00001|11222333000181|2026-12")
        n = nota(**{"Data de competência": dt.date(2026, 11, 30)})
        self.assertEqual(base.chave_nota(n), "2026/00001|11222333000181|2026-11")


if __name__ == "__main__":
    unittest.main()
