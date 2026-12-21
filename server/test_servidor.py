"""Testes da API do servidor. Rodar da raiz do projeto:

    python -m unittest discover -s server -v

Para rodar os mesmos testes num Postgres (precisa do psycopg), passe o endereço de um banco de teste,
que será apagado: NIHONGO_TESTE_PG=postgresql://… python -m unittest discover -s server -v
"""
import datetime
import importlib.util
import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import servidor

servidor.PBKDF2_ITERACOES = 1_000  # deixa os testes rápidos

RAIZ = Path(__file__).resolve().parent.parent
TESTE_PG = os.environ.get("NIHONGO_TESTE_PG", "").strip()
TABELAS = ("login_falhas", "treino_lotes", "treino_dias", "treino_itens", "entregas", "atividade_alunos",
           "atividades", "aulas", "turma_alunos", "turmas", "sessoes", "usuarios")


def banco_de_teste(pasta):
    """SQLite numa pasta temporária ou, com NIHONGO_TESTE_PG, um Postgres zerado."""
    if not TESTE_PG:
        return servidor.Banco(Path(pasta) / "teste.db")
    import psycopg
    with psycopg.connect(TESTE_PG) as con:
        for t in TABELAS:
            con.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    return servidor.BancoPostgres(TESTE_PG)


class ApiTeste(unittest.TestCase):
    modo_proxy = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.banco = banco_de_teste(self.tmp.name)
        self.banco.criar_usuario("professor", "Leo", "leo", "senha-do-prof")
        self.srv = servidor.criar_servidor(self.banco, "127.0.0.1", 0, ["*"], self.modo_proxy)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.prof = self.entrar("leo", "senha-do-prof")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def pedir(self, metodo, caminho, corpo=None, token=None, esperado=200, cabecalhos=None):
        dados = json.dumps(corpo).encode() if corpo is not None else None
        req = urllib.request.Request(self.base + caminho, data=dados, method=metodo)
        req.add_header("Content-Type", "application/json")
        for k, v in (cabecalhos or {}).items():
            req.add_header(k, v)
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
        # Com a senha temporária, o servidor só deixa trocar a senha (ou sair).
        r403 = self.pedir("GET", "/api/turmas", token=token, esperado=403)
        self.assertEqual(r403["codigo"], "trocar_senha")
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

    def errar_senha(self, usuario, vezes, esperado=401, cabecalhos=None):
        for _ in range(vezes):
            self.pedir("POST", "/api/login", {"usuario": usuario, "senha": "errada"}, esperado=esperado, cabecalhos=cabecalhos)

    def test_bloqueia_quem_erra_a_senha_sem_travar_os_outros(self):
        self.novo_aluno("Ana", "ana")
        self.errar_senha("leo", servidor.LimiteLogin.LIMITES["ipu"])
        # A mesma pessoa (mesmo IP, mesmo usuário) precisa esperar, mesmo com a senha certa...
        r = self.pedir("POST", "/api/login", {"usuario": "leo", "senha": "senha-do-prof"}, esperado=429)
        self.assertIn("Espere", r["erro"])
        # ...mas outro usuário, vindo do mesmo IP (todos atrás de um túnel), entra normalmente.
        self.entrar("ana", "nova-senha-1")

    def limites(self, relogio):
        """O limite na memória e o limite no banco (o que a API usa), com o mesmo relógio de teste."""
        yield servidor.LimiteLogin(relogio=lambda: relogio[0])
        with self.banco.conexao() as con:
            con.execute("DELETE FROM login_falhas")
        yield servidor.LimiteLoginBanco(self.banco, relogio=lambda: relogio[0])

    def test_espera_cresce_e_passa(self):
        for lim in self.limites(relogio := [1000.0]):
            with self.subTest(limite=type(lim).__name__):
                relogio[0] = 1000.0
                self._espera_cresce_e_passa(lim, relogio)

    def _espera_cresce_e_passa(self, lim, relogio):
        ch = lim.chaves("1.2.3.4", "ana")
        for _ in range(lim.LIMITES["ipu"] - 1):
            lim.falhou(*ch)
        self.assertEqual(lim.espera(*ch), 0)
        lim.falhou(*ch)
        self.assertEqual(lim.espera(*ch), lim.ESPERA_BASE)
        lim.falhou(*ch)
        self.assertEqual(lim.espera(*ch), lim.ESPERA_BASE * 2)
        relogio[0] += lim.ESPERA_BASE * 2
        self.assertEqual(lim.espera(*ch), 0)
        # Muitas falhas não passam do teto.
        for _ in range(20):
            lim.falhou(*ch)
        self.assertEqual(lim.espera(*ch), lim.ESPERA_MAX)
        # Outro IP tentando a mesma conta não é afetado pela chave ip+usuário.
        self.assertEqual(lim.espera(*lim.chaves("5.6.7.8", "bia")), 0)
        # Acertar zera as chaves da conta.
        relogio[0] += lim.ESPERA_MAX
        lim.acertou(*ch)
        self.assertEqual(lim.espera(*lim.chaves("9.9.9.9", "ana")), 0)

    def test_muitas_contas_do_mesmo_ip_e_muitos_ips_na_mesma_conta(self):
        for lim in self.limites(relogio := [0.0]):
            with self.subTest(limite=type(lim).__name__):
                relogio[0] = 0.0
                self._muitas_contas(lim, relogio)

    def _muitas_contas(self, lim, relogio):
        for i in range(lim.LIMITES["ip"]):
            lim.falhou(*lim.chaves("1.1.1.1", f"conta{i}"))
        self.assertGreater(lim.espera(*lim.chaves("1.1.1.1", "outra")), 0)
        self.assertEqual(lim.espera(*lim.chaves("2.2.2.2", "outra")), 0)
        for i in range(lim.LIMITES["u"]):
            lim.falhou(*lim.chaves(f"10.0.0.{i}", "alvo"))
        self.assertGreater(lim.espera(*lim.chaves("10.0.1.1", "alvo")), 0)
        # Depois da janela sem erros, tudo é esquecido.
        relogio[0] += lim.JANELA + lim.ESPERA_MAX + 1
        self.assertEqual(lim.espera(*lim.chaves("10.0.1.1", "alvo")), 0)

    def test_ip_do_cliente(self):
        f = servidor.ip_do_cliente
        cab = {"CF-Connecting-IP": "203.0.113.7", "X-Forwarded-For": "1.1.1.1, 198.51.100.2"}
        self.assertEqual(f("127.0.0.1", cab, None), "127.0.0.1")
        self.assertEqual(f("127.0.0.1", cab, "cloudflare"), "203.0.113.7")
        self.assertEqual(f("127.0.0.1", cab, "x-forwarded-for"), "198.51.100.2")
        self.assertEqual(f("::1", cab, "cloudflare"), "203.0.113.7")
        # Conexão de fora da máquina: o cabeçalho não vale (qualquer um poderia inventá-lo).
        self.assertEqual(f("192.168.0.5", cab, "cloudflare"), "192.168.0.5")
        # Cabeçalho ausente ou inválido: fica o endereço da conexão.
        self.assertEqual(f("127.0.0.1", {"CF-Connecting-IP": "não é ip"}, "cloudflare"), "127.0.0.1")
        self.assertEqual(f("127.0.0.1", {}, "x-forwarded-for"), "127.0.0.1")
        # Na Vercel, a plataforma escreve X-Real-IP / X-Forwarded-For; a conexão não vem da própria máquina.
        self.assertEqual(f("169.254.1.1", {"X-Real-IP": "203.0.113.5"}, "vercel"), "203.0.113.5")
        self.assertEqual(f("169.254.1.1", {"X-Forwarded-For": "203.0.113.6, 10.0.0.1"}, "vercel"), "203.0.113.6")
        self.assertEqual(f("169.254.1.1", {}, "vercel"), "169.254.1.1")

    def test_limite_de_login_vale_entre_copias_do_servidor(self):
        # Na Vercel, cada pedido pode cair numa cópia nova do servidor; o limite fica no banco.
        outra = servidor.criar_servidor(self.banco, "127.0.0.1", 0, ["*"], self.modo_proxy)
        threading.Thread(target=outra.serve_forever, daemon=True).start()
        base = self.base
        try:
            n = servidor.LimiteLogin.LIMITES["ipu"]
            self.errar_senha("leo", n - 1)
            self.base = f"http://127.0.0.1:{outra.server_address[1]}"
            self.errar_senha("leo", 1)
            self.pedir("POST", "/api/login", {"usuario": "leo", "senha": "senha-do-prof"}, esperado=429)
        finally:
            self.base = base
            outra.shutdown()
            outra.server_close()

    def test_conteudo_com_tamanho_negativo_nao_prende_a_conexao(self):
        with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=5) as s:
            s.sendall(b"POST /api/login HTTP/1.1\r\nHost: x\r\nContent-Length: -5\r\n\r\n")
            resposta = s.recv(4096)
        self.assertIn(b" 400 ", resposta.split(b"\r\n")[0] + b" ")

    def test_cabecalhos_de_protecao_da_pagina(self):
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
            self.assertEqual(r.headers["X-Frame-Options"], "DENY")
            self.assertEqual(r.headers["Referrer-Policy"], "no-referrer")

    def test_senha_temporaria_so_permite_trocar_senha(self):
        r = self.pedir("POST", "/api/alunos", {"nome": "Edu", "usuario": "edu"}, self.prof)
        token = self.entrar("edu", r["senha_temporaria"])
        for metodo, caminho in (("GET", "/api/atividades"), ("GET", "/api/aulas"), ("GET", "/api/treino/meu")):
            self.assertEqual(self.pedir(metodo, caminho, token=token, esperado=403)["codigo"], "trocar_senha")
        self.pedir("POST", "/api/treino", {"lote": "x" * 10, "respostas": []}, token, esperado=403)
        self.pedir("POST", "/api/eu/senha", {"atual": r["senha_temporaria"], "nova": "senha-do-edu"}, token)
        self.pedir("GET", "/api/atividades", token=token)
        # Ao redefinir a senha, volta a exigir a troca.
        aluno_id = r["aluno"]["id"]
        nova = self.pedir("POST", f"/api/alunos/{aluno_id}/redefinir-senha", {}, self.prof)["senha_temporaria"]
        token = self.entrar("edu", nova)
        self.pedir("GET", "/api/atividades", token=token, esperado=403)
        self.pedir("POST", "/api/logout", {}, token)

    def test_atras_do_cloudflare_cada_aluno_tem_seu_ip(self):
        srv = servidor.criar_servidor(self.banco, "127.0.0.1", 0, ["*"], "cloudflare")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base, self.base = self.base, f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            lim = servidor.LimiteLogin.LIMITES
            # Muitas falhas de vários "alunos" (IPs diferentes) não travam quem acerta de outro IP.
            for i in range(lim["ip"] + 1):
                self.pedir("POST", "/api/login", {"usuario": f"x{i}", "senha": "errada"}, esperado=401,
                           cabecalhos={"CF-Connecting-IP": f"203.0.113.{i}"})
            self.errar_senha("leo", lim["ipu"], cabecalhos={"CF-Connecting-IP": "198.51.100.9"})
            self.pedir("POST", "/api/login", {"usuario": "leo", "senha": "senha-do-prof"}, esperado=429,
                       cabecalhos={"CF-Connecting-IP": "198.51.100.9"})
            self.pedir("POST", "/api/login", {"usuario": "leo", "senha": "senha-do-prof"},
                       cabecalhos={"CF-Connecting-IP": "198.51.100.10"})
        finally:
            self.base = base
            srv.shutdown()
            srv.server_close()

    # ---- treino

    @staticmethod
    def hoje():
        return datetime.datetime.now(datetime.timezone.utc).date()

    def resp(self, item, modulo, resultado, caixa, licao=None, dias_atras=0):
        r = {"item": item, "modulo": modulo, "resultado": resultado, "caixa": caixa,
             "dia": (self.hoje() - datetime.timedelta(days=dias_atras)).isoformat()}
        if licao is not None:
            r["licao"] = licao
        return r

    def test_treino_salvo_e_visivel_ao_professor(self):
        turma = self.pedir("POST", "/api/turmas", {"nome": "Básico 1"}, self.prof)["turma"]
        ana_id, ana = self.novo_aluno("Ana", "ana", turma["id"])
        beto_id, beto = self.novo_aluno("Beto", "beto", turma["id"])
        _, carla = self.novo_aluno("Carla", "carla")  # fora da turma

        lote = [
            self.resp("v10", "vocab", "certo", 2, licao=1),
            self.resp("v10", "vocab", "certo", 3, licao=1),
            self.resp("v10", "vocab", "certo", 4, licao=1),
            self.resp("v11", "vocab", "errado", 1, licao=1),
            self.resp("v11", "vocab", "errado", 1, licao=1),
            self.resp("v40", "vocab", "quase", 1, licao=2, dias_atras=3),
            self.resp("k-hira-あ", "kana", "certo", 2),
            self.resp("p-0-1", "particles", "errado", 1, dias_atras=10),
        ]
        r = self.pedir("POST", "/api/treino", {"lote": "lote-ana-0001", "respostas": lote}, ana)
        self.assertEqual(r["recebidas"], 8)
        # Reenviar o mesmo lote (resposta perdida no caminho) não conta duas vezes.
        self.assertTrue(self.pedir("POST", "/api/treino", {"lote": "lote-ana-0001", "respostas": lote}, ana)["repetido"])
        self.pedir("POST", "/api/treino", {"lote": "lote-beto-001", "respostas": [
            self.resp("v11", "vocab", "errado", 1, licao=1)]}, beto)
        self.pedir("POST", "/api/treino", {"lote": "lote-carla-01", "respostas": [
            self.resp("v11", "vocab", "errado", 1, licao=1)]}, carla)

        # O aluno recebe as caixas de volta (outro aparelho continua de onde parou).
        meu = self.pedir("GET", "/api/treino/meu", token=ana)
        self.assertEqual(meu["caixas"], {"v10": 4, "v11": 1, "v40": 1, "k-hira-あ": 2, "p-0-1": 1})
        self.assertEqual((meu["revisoes"], meu["acertos"]), (8, 4))

        # Professor: visão da turma.
        t = self.pedir("GET", f"/api/treino/turmas/{turma['id']}", token=self.prof)
        por_nome = {a["nome"]: a["treino"] for a in t["alunos"]}
        self.assertEqual(set(por_nome), {"Ana", "Beto"})
        a = por_nome["Ana"]
        self.assertEqual((a["revisoes"], a["acertos"], a["quase"], a["erros"]), (8, 4, 1, 3))
        self.assertEqual(a["grupos"]["1"], {"vistos": 2, "dominados": 1, "acertos": 3, "quase": 0, "erros": 2})
        self.assertEqual(a["grupos"]["2"]["vistos"], 1)
        self.assertEqual(a["grupos"]["kana"]["acertos"], 1)
        self.assertEqual(a["grupos"]["particulas"]["erros"], 1)
        self.assertEqual((a["dias_7"], a["dias_30"]), (2, 3))
        self.assertEqual(a["revisoes_7"], 7)
        self.assertIsNotNone(a["ultima_em"])
        self.assertEqual(por_nome["Beto"]["revisoes"], 1)
        # A palavra que a turma mais erra vem primeiro, com quantos alunos erraram (a Carla não conta).
        self.assertEqual(t["mais_erradas"][0]["item"], "v11")
        self.assertEqual((t["mais_erradas"][0]["erros"], t["mais_erradas"][0]["alunos"]), (3, 2))

        # Professor: detalhe do aluno.
        d = self.pedir("GET", f"/api/treino/alunos/{ana_id}", token=self.prof)
        self.assertEqual(d["aluno"]["turmas"][0]["nome"], "Básico 1")
        self.assertEqual([x["item"] for x in d["mais_erradas"]], ["v11", "p-0-1", "v40"])
        self.assertEqual(len(d["dias"]), 3)
        self.assertEqual(d["treino"]["revisoes"], 8)

        # Permissões.
        self.pedir("GET", f"/api/treino/turmas/{turma['id']}", token=ana, esperado=403)
        self.pedir("GET", f"/api/treino/alunos/{beto_id}", token=ana, esperado=403)
        self.pedir("POST", "/api/treino", {"lote": "lote-prof-001", "respostas": lote}, self.prof, esperado=403)
        self.pedir("GET", "/api/treino/meu", esperado=401)
        self.pedir("GET", f"/api/treino/alunos/{self.pedir('GET', '/api/eu', token=self.prof)['usuario']['id']}",
                   token=self.prof, esperado=404)

        # Excluir o aluno apaga o treino dele.
        self.pedir("DELETE", f"/api/alunos/{ana_id}", token=self.prof)
        t = self.pedir("GET", f"/api/treino/turmas/{turma['id']}", token=self.prof)
        self.assertEqual(t["mais_erradas"][0]["erros"], 1)

    def test_treino_validacoes(self):
        _, ana = self.novo_aluno("Ana", "ana")
        ok = self.resp("v1", "vocab", "certo", 2, licao=1)
        ruins = [
            dict(ok, modulo="kanji"),
            dict(ok, item="v1; DROP TABLE"),
            dict(ok, item="k-hira-あ"),
            dict(ok, resultado="talvez"),
            dict(ok, caixa=9),
            {k: v for k, v in ok.items() if k != "licao"},
            dict(ok, dia="2020-01-01"),
            dict(ok, dia="ontem"),
            self.resp("k-hira-abc", "kana", "certo", 2),
            "texto",
        ]
        for i, r in enumerate(ruins):
            self.pedir("POST", "/api/treino", {"lote": f"lote-ruim-{i:03d}", "respostas": [ok, r]}, ana, esperado=400)
        self.pedir("POST", "/api/treino", {"lote": "curto", "respostas": [ok]}, ana, esperado=400)
        self.pedir("POST", "/api/treino", {"lote": "lote-vazio-01", "respostas": []}, ana, esperado=400)
        self.pedir("POST", "/api/treino", {"lote": "lote-grande-1",
                                           "respostas": [ok] * (servidor.TREINO_LOTE_MAX + 1)}, ana, esperado=400)
        # Nada do que foi recusado ficou salvo, nem a resposta boa que veio junto.
        self.assertEqual(self.pedir("GET", "/api/treino/meu", token=ana)["revisoes"], 0)
        self.pedir("POST", "/api/treino", {"lote": "lote-bom-0001", "respostas": [ok, self.resp("k-kata-キャ", "kana", "quase", 1)]}, ana)
        self.assertEqual(self.pedir("GET", "/api/treino/meu", token=ana)["revisoes"], 2)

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



def carregar_api_vercel():
    spec = importlib.util.spec_from_file_location("nihongo_api_vercel", RAIZ / "api" / "index.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


class VercelTeste(unittest.TestCase):
    """O que vai para a Vercel: configuração, esquema do Postgres e a função de api/index.py."""

    def test_vercel_json_tem_os_cabecalhos_de_protecao(self):
        cfg = json.loads((RAIZ / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["outputDirectory"], "www")
        cab = {h["key"]: h["value"] for h in cfg["headers"][0]["headers"]}
        # Na Vercel, o app pode aparecer dentro do portfólio (leobotelho.vercel.app) e de nenhum outro site.
        # X-Frame-Options não sabe liberar um site só, então fica de fora; quem decide é o frame-ancestors.
        esperado = dict(servidor.CABECALHOS_PAGINA)
        esperado.pop("X-Frame-Options")
        esperado["Content-Security-Policy"] = esperado["Content-Security-Policy"].replace(
            "frame-ancestors 'none'", "frame-ancestors 'self' https://leobotelho.vercel.app")
        self.assertEqual(cab, esperado)

    def test_esquema_postgres(self):
        cmds = servidor.esquema_postgres()
        tudo = "\n".join(cmds)
        self.assertNotIn("PRAGMA", tudo)
        self.assertNotIn(" REAL", tudo)
        self.assertIn("id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", tudo)
        for t in TABELAS:
            self.assertIn(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY", cmds)

    def test_sql_professor(self):
        sql = servidor.sql_professor("Leo O'Hara", "Leo", "senha-do-prof")
        self.assertIn("'Leo O''Hara', 'leo', 'pbkdf2_sha256$", sql)
        self.assertNotIn("senha-do-prof", sql)
        with self.assertRaises(servidor.ErroApi):
            servidor.sql_professor("Leo", "leo", "curta")

    def servir(self, classe):
        from http.server import ThreadingHTTPServer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), classe)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def pedir(self, url, corpo=None, token=None, cabecalhos=None):
        req = urllib.request.Request(url, data=json.dumps(corpo).encode() if corpo is not None else None,
                                     method="POST" if corpo is not None else "GET")
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        for k, v in (cabecalhos or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_funcao_sem_banco_configurado_avisa(self):
        antes = {k: os.environ.pop(k, None) for k in ("DATABASE_URL", "POSTGRES_URL")}
        try:
            base = self.servir(carregar_api_vercel().handler)
            status, r = self.pedir(base + "/api/index?__caminho=eu")
            self.assertEqual(status, 503)
            self.assertIn("DATABASE_URL", r["erro"])
        finally:
            for k, v in antes.items():
                if v is not None:
                    os.environ[k] = v

    @unittest.skipUnless(TESTE_PG, "precisa de NIHONGO_TESTE_PG")
    def test_funcao_com_postgres(self):
        banco = banco_de_teste(None)
        banco.criar_usuario("professor", "Leo", "leo", "senha-do-prof")
        os.environ["DATABASE_URL"] = TESTE_PG
        self.addCleanup(os.environ.pop, "DATABASE_URL", None)
        base = self.servir(carregar_api_vercel().handler)
        ip = {"X-Real-IP": "203.0.113.20"}
        # O endereço reescrito (como a regra de vercel.json manda) e o original funcionam.
        status, r = self.pedir(base + "/api/index?__caminho=login", {"usuario": "leo", "senha": "senha-do-prof"}, cabecalhos=ip)
        self.assertEqual(status, 200, r)
        token = r["token"]
        self.assertEqual(self.pedir(base + "/api/eu", token=token)[1]["usuario"]["papel"], "professor")
        status, r = self.pedir(base + "/api/index?__caminho=turmas", {"nome": "Básico 1"}, token)
        self.assertEqual(status, 200, r)
        self.assertEqual(self.pedir(base + "/api/turmas", token=token)[1]["turmas"][0]["nome"], "Básico 1")
        # Sem CORS: o site e a API ficam no mesmo endereço.
        req = urllib.request.Request(base + "/api/eu", headers={"Origin": "https://outro.site", "Authorization": "Bearer " + token})
        with urllib.request.urlopen(req) as resp:
            self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))
        # O limite de senha errada usa o IP que a Vercel informa.
        for _ in range(servidor.LimiteLogin.LIMITES["ipu"]):
            self.assertEqual(self.pedir(base + "/api/login", {"usuario": "leo", "senha": "errada"}, cabecalhos=ip)[0], 401)
        self.assertEqual(self.pedir(base + "/api/login", {"usuario": "leo", "senha": "senha-do-prof"}, cabecalhos=ip)[0], 429)
        status, _ = self.pedir(base + "/api/login", {"usuario": "leo", "senha": "senha-do-prof"},
                               cabecalhos={"X-Real-IP": "203.0.113.21"})
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
