"""Testes da consulta de parâmetros do município (parametros_municipio.py). Sem internet."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from apoio import base, config, RespostaFalsa, RequestsFalso
import parametros_municipio as pm


def api_com(respostas):
    class C:
        pem_cert, pem_chave = "c.pem", "k.pem"
    api = base.Api("https://exemplo.invalido/base", C(), 5)
    api.req = RequestsFalso(respostas)
    return api


class Caminhos(unittest.TestCase):
    def test_caminhos_padrao_do_manual(self):
        caminhos = [c for _, c in pm.consultas(config())]
        self.assertEqual(caminhos, ["/parametros_municipais/3304557/convenio",
                                    "/parametros_municipais/3304557/010101",
                                    "/parametros_municipais/3304557/05903733000150"])

    def test_servico_informado_e_caminho_do_config(self):
        cfg = config()
        cfg["parametros"]["caminho_servico"] = "/parametrizacao/{municipio}/servicos/{servico}"
        self.assertEqual(pm.consultas(cfg, "01.07.01")[1][1], "/parametrizacao/3304557/servicos/010701")

    def test_funciona_sem_a_secao_no_config(self):
        cfg = config()
        cfg.remove_section("parametros")
        self.assertEqual(pm.consultas(cfg)[1][1], "/parametros_municipais/3304557/010101")


class Aliquotas(unittest.TestCase):
    def test_acha_aliquotas_em_qualquer_nivel(self):
        j = {"aliquotas": [{"servico": "010101", "aliq": 5.0}], "outro": {"AliquotaMinima": "2,00"},
             "aliqTexto": "não é número", "ativo": True}
        self.assertEqual(pm.aliquotas(j), [("aliquotas[0].aliq", Decimal("5.0")),
                                           ("outro.AliquotaMinima", Decimal("2.00"))])

    def test_conferencia(self):
        self.assertEqual(pm.conferir_aliquota([("a", Decimal("5"))], "5"), "CONFERE")
        self.assertEqual(pm.conferir_aliquota([("a", Decimal("0.05"))], "5"), "CONFERE")
        self.assertEqual(pm.conferir_aliquota([("a", Decimal("2")), ("b", Decimal("5.00"))], "5"), "CONFERE")
        self.assertEqual(pm.conferir_aliquota([("a", Decimal("2"))], "5"), "DIFERENTE")
        self.assertEqual(pm.conferir_aliquota([], "5"), "AUSENTE")


class Execucao(unittest.TestCase):
    def rodar(self, respostas):
        pasta, msgs = Path(tempfile.mkdtemp()), []
        api = api_com(respostas)
        situacao = pm.executar(config(), api, pasta, saida=msgs.append)
        return situacao, msgs, pasta, api

    def test_so_faz_consultas_get(self):
        situacao, msgs, pasta, api = self.rodar([RespostaFalsa(200, {"convenio": True}),
                                                 RespostaFalsa(200, {"aliquota": 5}),
                                                 RespostaFalsa(200, {"retencoes": []})])
        self.assertEqual(situacao, "CONFERE")
        self.assertEqual({c[0] for c in api.req.chamadas}, {"GET"})
        self.assertEqual(len(list(pasta.glob("*.json"))), 3)

    def test_avisa_aliquota_diferente(self):
        situacao, msgs, _, _ = self.rodar([RespostaFalsa(200, {}), RespostaFalsa(200, {"aliquota": 2}),
                                           RespostaFalsa(200, {})])
        self.assertEqual(situacao, "DIFERENTE")
        self.assertTrue(any("ATENÇÃO" in m for m in msgs))

    def test_erro_de_uma_consulta_nao_interrompe_as_outras(self):
        situacao, msgs, _, api = self.rodar([RespostaFalsa(404, {"erros": [{"descricao": "Rota inexistente"}]}),
                                             RespostaFalsa(200, {"aliquota": 5}), RespostaFalsa(403, None, "Proibido")])
        self.assertEqual(situacao, "CONFERE")
        self.assertEqual(len(api.req.chamadas), 3)
        self.assertTrue(any("Rota inexistente" in m for m in msgs))


if __name__ == "__main__":
    unittest.main()
