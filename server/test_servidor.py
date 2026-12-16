"""Testes da API do servidor. Rodar da raiz do projeto:

    python -m unittest discover -s server -v
"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import servidor

servidor.PBKDF2_ITERACOES = 1_000  # deixa os testes rápidos


class ApiTeste(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.banco = servidor.Banco(Path(self.tmp.name) / "teste.db")
        self.banco.criar_usuario("professor", "Leo", "leo", "senha-do-prof")
        self.srv = servidor.criar_servidor(self.banco, "127.0.0.1", 0, ["*"])
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.prof = self.entrar("leo", "senha-do-prof")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def pedir(self, metodo, caminho, corpo=None, token=None, esperado=200):
        dados = json.dumps(corpo).encode() if corpo is not None else None
        req = urllib.request.Request(self.base + caminho, data=dados, method=metodo)
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req) as r:
                status, resposta = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            status, resposta = e.code, json.loads(e.read())
        self.assertEqual(status, esperado, resposta)
        return resposta

    def entrar(self, usuario, senha):
        return self.pedir("POST", "/api/login", {"usuario": usuario, "senha": senha})["token"]

    def novo_aluno(self, nome, usuario, turma_id=None):
        r = self.pedir("POST", "/api/alunos", {"nome": nome, "usuario": usuario, "turma_id": turma_id}, self.prof)
        token = self.entrar(usuario, r["senha_temporaria"])
        eu = self.pedir("GET", "/api/eu", token=token)["usuario"]
        self.assertTrue(eu["trocar_senha"])
        self.pedir("POST", "/api/eu/senha", {"atual": r["senha_temporaria"], "nova": "nova-senha-1"}, token)
        self.assertFalse(self.pedir("GET", "/api/eu", token=token)["usuario"]["trocar_senha"])
        return r["aluno"]["id"], token

    def test_login_e_permissoes(self):
        self.pedir("POST", "/api/login", {"usuario": "leo", "senha": "errada"}, esperado=401)
        self.pedir("POST", "/api/login", {"usuario": "ninguem", "senha": "x"}, esperado=401)
        self.pedir("GET", "/api/eu", esperado=401)
        self.pedir("GET", "/api/eu", token="token-falso", esperado=401)
        self.assertEqual(self.pedir("GET", "/api/eu", token=self.prof)["usuario"]["papel"], "professor")
        _, aluno = self.novo_aluno("Ana", "ana")
        self.pedir("GET", "/api/alunos", token=aluno, esperado=403)
        self.pedir("POST", "/api/turmas", {"nome": "X"}, aluno, esperado=403)
        self.pedir("POST", "/api/logout", {}, aluno)
        self.pedir("GET", "/api/eu", token=aluno, esperado=401)

    def test_bloqueia_depois_de_muitas_tentativas(self):
        for _ in range(servidor.LimiteLogin.MAX_FALHAS):
            self.pedir("POST", "/api/login", {"usuario": "leo", "senha": "errada"}, esperado=401)
        self.pedir("POST", "/api/login", {"usuario": "leo", "senha": "senha-do-prof"}, esperado=429)

    def test_validacoes(self):
        self.pedir("POST", "/api/turmas", {"nome": ""}, self.prof, esperado=400)
        self.pedir("POST", "/api/turmas", {"nome": "T", "link_chat": "javascript:alert(1)"}, self.prof, esperado=400)
        self.pedir("POST", "/api/alunos", {"nome": "B", "usuario": "a b"}, self.prof, esperado=400)
        self.novo_aluno("Bia", "bia")
        self.pedir("POST", "/api/alunos", {"nome": "Outra", "usuario": "BIA"}, self.prof, esperado=409)

    def test_fluxo_completo(self):
        turma = self.pedir("POST", "/api/turmas", {
            "nome": "Básico 1", "link_aula": "https://meet.example.com/abc",
            "link_chat": "https://discord.gg/exemplo"}, self.prof)["turma"]
        outra = self.pedir("POST", "/api/turmas", {"nome": "Básico 2"}, self.prof)["turma"]
        ana_id, ana = self.novo_aluno("Ana", "ana", turma["id"])
        beto_id, beto = self.novo_aluno("Beto", "beto")
        _, carla = self.novo_aluno("Carla", "carla", outra["id"])
        self.pedir("PUT", f"/api/turmas/{turma['id']}/alunos", {"aluno_ids": [ana_id, beto_id]}, self.prof)
        self.assertEqual(len(self.pedir("GET", f"/api/turmas/{turma['id']}", token=self.prof)["turma"]["alunos"]), 2)

        # O aluno vê só as próprias turmas, com os links.
        turmas_ana = self.pedir("GET", "/api/turmas", token=ana)["turmas"]
        self.assertEqual([t["nome"] for t in turmas_ana], ["Básico 1"])
        self.assertEqual(turmas_ana[0]["link_chat"], "https://discord.gg/exemplo")

        # Cronograma: aula semanal repetida 3 vezes, usando o link da turma.
        r = self.pedir("POST", "/api/aulas", {"turma_id": turma["id"], "inicio": "2027-01-05T22:00:00Z",
                                              "titulo": "Lição 1", "licao": 1, "repetir_semanas": 3}, self.prof)
        self.assertEqual(len(r["ids"]), 3)
        aulas = self.pedir("GET", "/api/aulas", token=ana)["aulas"]
        self.assertEqual([a["inicio"] for a in aulas],
                         ["2027-01-05T22:00:00Z", "2027-01-12T22:00:00Z", "2027-01-19T22:00:00Z"])
        self.assertEqual(aulas[0]["link_efetivo"], "https://meet.example.com/abc")
        self.pedir("PATCH", f"/api/aulas/{r['ids'][1]}", {"link_aula": "https://meet.example.com/especial"}, self.prof)
        self.assertEqual(self.pedir("GET", "/api/aulas", token=ana)["aulas"][1]["link_efetivo"],
                         "https://meet.example.com/especial")
        self.assertEqual(self.pedir("GET", "/api/aulas", token=carla)["aulas"], [])

        # Tarefa para a turma toda e prova só para a Ana.
        tarefa = self.pedir("POST", "/api/atividades", {
            "tipo": "tarefa", "titulo": "Exercícios da lição 1", "turma_id": turma["id"],
            "prazo": "2027-01-10T23:59:00-03:00", "nota_maxima": 10}, self.prof)["atividade"]
        self.assertEqual(tarefa["prazo"], "2027-01-11T02:59:00Z")
        prova = self.pedir("POST", "/api/atividades", {
            "tipo": "prova", "titulo": "Prova 1", "turma_id": turma["id"], "so_alunos": [ana_id]}, self.prof)["atividade"]
        self.pedir("POST", "/api/atividades", {"tipo": "prova", "titulo": "X", "turma_id": turma["id"],
                                               "so_alunos": [999]}, self.prof, esperado=400)
        self.assertEqual(len(self.pedir("GET", "/api/atividades", token=ana)["atividades"]), 2)
        self.assertEqual(len(self.pedir("GET", "/api/atividades", token=beto)["atividades"]), 1)
        self.assertEqual(self.pedir("GET", "/api/atividades", token=carla)["atividades"], [])
        self.pedir("GET", f"/api/atividades/{prova['id']}", token=beto, esperado=404)

        # Entrega e correção.
        self.pedir("PUT", f"/api/atividades/{tarefa['id']}/entrega", {"resposta": "わたしは アナです。"}, ana)
        self.pedir("PUT", f"/api/atividades/{prova['id']}/entrega", {"resposta": "x"}, beto, esperado=404)
        self.pedir("PUT", f"/api/atividades/{tarefa['id']}/entrega", {"resposta": "x"}, self.prof, esperado=403)
        lista = self.pedir("GET", "/api/atividades", token=self.prof)["atividades"]
        t = next(a for a in lista if a["id"] == tarefa["id"])
        self.assertEqual((t["total_alunos"], t["total_entregas"], t["total_corrigidas"]), (2, 1, 0))
        self.pedir("PUT", f"/api/atividades/{tarefa['id']}/notas/{ana_id}", {"nota": 11}, self.prof, esperado=400)
        self.pedir("PUT", f"/api/atividades/{tarefa['id']}/notas/{ana_id}", {"nota": "9,5", "comentario": "Muito bem!"}, self.prof)
        self.pedir("PUT", f"/api/atividades/{prova['id']}/notas/{ana_id}", {"nota": 8}, self.prof)
        self.pedir("PUT", f"/api/atividades/{prova['id']}/notas/{beto_id}", {"nota": 8}, self.prof, esperado=400)
        self.pedir("PUT", f"/api/atividades/{tarefa['id']}/entrega", {"resposta": "de novo"}, ana, esperado=409)

        minha = self.pedir("GET", f"/api/atividades/{tarefa['id']}", token=ana)["atividade"]
        self.assertEqual(minha["entrega"]["nota"], 9.5)
        self.assertEqual(minha["entrega"]["comentario"], "Muito bem!")
        self.assertNotIn("so_alunos", minha)

        det = self.pedir("GET", f"/api/atividades/{prova['id']}", token=self.prof)["atividade"]
        self.assertEqual({a["nome"]: a["recebe"] for a in det["alunos"]}, {"Ana": True, "Beto": False})

        boletim = self.pedir("GET", f"/api/turmas/{turma['id']}/boletim", token=self.prof)
        self.assertEqual(len(boletim["notas"]), 2)
        self.assertEqual(boletim["atribuicoes"][str(prova["id"])], [ana_id])

        # Tirar a Ana da turma tira a prova dela da lista explícita.
        self.pedir("PUT", f"/api/turmas/{turma['id']}/alunos", {"aluno_ids": [beto_id]}, self.prof)
        self.assertEqual(self.pedir("GET", "/api/atividades", token=ana)["atividades"], [])

        # Excluir a turma apaga aulas e atividades dela.
        self.pedir("DELETE", f"/api/turmas/{turma['id']}", token=self.prof)
        self.assertEqual(self.pedir("GET", "/api/aulas", token=self.prof)["aulas"], [])
        self.assertEqual(self.pedir("GET", "/api/atividades", token=self.prof)["atividades"], [])

    def test_redefinir_senha_encerra_sessao(self):
        aluno_id, aluno = self.novo_aluno("Dani", "dani")
        nova = self.pedir("POST", f"/api/alunos/{aluno_id}/redefinir-senha", {}, self.prof)["senha_temporaria"]
        self.pedir("GET", "/api/eu", token=aluno, esperado=401)
        self.entrar("dani", nova)

    def test_arquivos_estaticos(self):
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn(b"<html", r.read())
        for caminho in ("/../server/servidor.py", "/%2e%2e/server/servidor.py", "/nao-existe.js"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(self.base + caminho)
            self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
