"""Servidor do Nihongo: login, turmas, alunos, atividades, notas e cronograma.

Só usa a biblioteca padrão do Python (3.10+): http.server, sqlite3, hashlib.
Serve a pasta www/ e a API em /api/. Os dados ficam num arquivo SQLite.

Uso, a partir da raiz do projeto:
    python server/servidor.py criar-professor --usuario leo --nome "Leo"
    python server/servidor.py                       # http://127.0.0.1:8000
    python server/servidor.py --host 0.0.0.0 --porta 8000

Veja `python server/servidor.py --help` para as outras opções.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import mimetypes
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

RAIZ = Path(__file__).resolve().parent.parent
WWW = RAIZ / "www"
BANCO_PADRAO = Path(__file__).resolve().parent / "nihongo.db"

SESSAO_DIAS = 30
PBKDF2_ITERACOES = 600_000
CORPO_MAX = 1_000_000  # bytes
TIPOS_ATIVIDADE = ("atividade", "tarefa", "prova")
TIPOS_ARQUIVO = {
    ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2",
}
RE_USUARIO = re.compile(r"^[a-z0-9._-]{3,32}$")

ESQUEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS usuarios (
  id INTEGER PRIMARY KEY,
  papel TEXT NOT NULL CHECK (papel IN ('professor','aluno')),
  nome TEXT NOT NULL,
  usuario TEXT NOT NULL UNIQUE,
  senha_hash TEXT NOT NULL,
  trocar_senha INTEGER NOT NULL DEFAULT 0,
  criado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessoes (
  token_hash TEXT PRIMARY KEY,
  usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  expira_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turmas (
  id INTEGER PRIMARY KEY,
  nome TEXT NOT NULL,
  descricao TEXT NOT NULL DEFAULT '',
  link_aula TEXT NOT NULL DEFAULT '',
  link_chat TEXT NOT NULL DEFAULT '',
  criado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turma_alunos (
  turma_id INTEGER NOT NULL REFERENCES turmas(id) ON DELETE CASCADE,
  aluno_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  PRIMARY KEY (turma_id, aluno_id)
);
CREATE TABLE IF NOT EXISTS aulas (
  id INTEGER PRIMARY KEY,
  turma_id INTEGER NOT NULL REFERENCES turmas(id) ON DELETE CASCADE,
  inicio TEXT NOT NULL,
  duracao_min INTEGER NOT NULL DEFAULT 60,
  titulo TEXT NOT NULL DEFAULT '',
  licao INTEGER,
  link_aula TEXT NOT NULL DEFAULT '',
  observacoes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS atividades (
  id INTEGER PRIMARY KEY,
  turma_id INTEGER NOT NULL REFERENCES turmas(id) ON DELETE CASCADE,
  tipo TEXT NOT NULL CHECK (tipo IN ('atividade','tarefa','prova')),
  titulo TEXT NOT NULL,
  descricao TEXT NOT NULL DEFAULT '',
  licao INTEGER,
  prazo TEXT,
  nota_maxima REAL NOT NULL DEFAULT 10,
  link_material TEXT NOT NULL DEFAULT '',
  criado_em TEXT NOT NULL
);
-- Se uma atividade tiver linhas aqui, só esses alunos a recebem; sem linhas, vale para a turma toda.
CREATE TABLE IF NOT EXISTS atividade_alunos (
  atividade_id INTEGER NOT NULL REFERENCES atividades(id) ON DELETE CASCADE,
  aluno_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  PRIMARY KEY (atividade_id, aluno_id)
);
CREATE TABLE IF NOT EXISTS entregas (
  atividade_id INTEGER NOT NULL REFERENCES atividades(id) ON DELETE CASCADE,
  aluno_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  resposta TEXT NOT NULL DEFAULT '',
  entregue_em TEXT,
  nota REAL,
  comentario TEXT NOT NULL DEFAULT '',
  corrigida_em TEXT,
  PRIMARY KEY (atividade_id, aluno_id)
);
CREATE INDEX IF NOT EXISTS idx_aulas_turma ON aulas(turma_id, inicio);
CREATE INDEX IF NOT EXISTS idx_atividades_turma ON atividades(turma_id);
"""


# ---------------------------------------------------------------- utilidades

def agora() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ErroApi(Exception):
    def __init__(self, status: int, mensagem: str):
        super().__init__(mensagem)
        self.status = status
        self.mensagem = mensagem


def hash_senha(senha: str) -> str:
    sal = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", senha.encode(), sal, PBKDF2_ITERACOES)
    return f"pbkdf2_sha256${PBKDF2_ITERACOES}${sal.hex()}${dk.hex()}"


def confere_senha(senha: str, guardado: str) -> bool:
    try:
        algo, it, sal, dk = guardado.split("$")
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), int(it))
        return hmac.compare_digest(calc.hex(), dk)
    except (ValueError, TypeError):
        return False


# Um hash qualquer, para gastar o mesmo tempo quando o usuário não existe.
_HASH_FALSO = hash_senha(secrets.token_hex(8))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def senha_temporaria() -> str:
    # Sem letras ambíguas (0/O, 1/l/I), fácil de ditar para o aluno.
    alfabeto = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alfabeto) for _ in range(4)) for _ in range(3))


def valida_senha(senha) -> str:
    if not isinstance(senha, str) or len(senha) < 8:
        raise ErroApi(400, "A senha precisa ter pelo menos 8 caracteres.")
    if len(senha) > 200:
        raise ErroApi(400, "A senha é longa demais.")
    return senha


def texto(dados: dict, campo: str, obrigatorio=False, maximo=200, padrao="") -> str:
    valor = dados.get(campo, padrao)
    if valor is None:
        valor = ""
    if not isinstance(valor, str):
        raise ErroApi(400, f"O campo '{campo}' precisa ser texto.")
    valor = valor.strip()
    if obrigatorio and not valor:
        raise ErroApi(400, f"Preencha o campo '{campo}'.")
    if len(valor) > maximo:
        raise ErroApi(400, f"O campo '{campo}' passou de {maximo} caracteres.")
    return valor


def link(dados: dict, campo: str) -> str:
    valor = texto(dados, campo, maximo=500)
    if valor and not re.match(r"^https?://[^\s<>\"']+$", valor, re.I):
        raise ErroApi(400, f"O link em '{campo}' precisa começar com http:// ou https://.")
    return valor


def inteiro(dados: dict, campo: str, minimo=None, maximo=None, opcional=True):
    valor = dados.get(campo)
    if valor in (None, ""):
        if opcional:
            return None
        raise ErroApi(400, f"Preencha o campo '{campo}'.")
    if isinstance(valor, bool):
        raise ErroApi(400, f"O campo '{campo}' precisa ser um número inteiro.")
    try:
        valor = int(valor)
    except (TypeError, ValueError):
        raise ErroApi(400, f"O campo '{campo}' precisa ser um número inteiro.")
    if (minimo is not None and valor < minimo) or (maximo is not None and valor > maximo):
        raise ErroApi(400, f"O campo '{campo}' está fora do intervalo permitido.")
    return valor


def numero(dados: dict, campo: str, minimo=None, maximo=None, opcional=True):
    valor = dados.get(campo)
    if valor in (None, ""):
        if opcional:
            return None
        raise ErroApi(400, f"Preencha o campo '{campo}'.")
    if isinstance(valor, bool):
        raise ErroApi(400, f"O campo '{campo}' precisa ser um número.")
    try:
        valor = float(str(valor).replace(",", "."))
    except (TypeError, ValueError):
        raise ErroApi(400, f"O campo '{campo}' precisa ser um número.")
    if valor != valor or (minimo is not None and valor < minimo) or (maximo is not None and valor > maximo):
        raise ErroApi(400, f"O campo '{campo}' está fora do intervalo permitido.")
    return valor


def data_hora(dados: dict, campo: str, opcional=True):
    valor = dados.get(campo)
    if valor in (None, ""):
        if opcional:
            return None
        raise ErroApi(400, f"Preencha o campo '{campo}'.")
    if not isinstance(valor, str):
        raise ErroApi(400, f"O campo '{campo}' precisa ser uma data.")
    try:
        dt = datetime.fromisoformat(valor.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ErroApi(400, f"A data em '{campo}' não é válida.")
    if dt.tzinfo is None:
        raise ErroApi(400, f"A data em '{campo}' precisa ter fuso horário.")
    return iso(dt)


def ids(dados: dict, campo: str) -> list[int]:
    valor = dados.get(campo) or []
    if not isinstance(valor, list) or len(valor) > 1000:
        raise ErroApi(400, f"O campo '{campo}' precisa ser uma lista.")
    saida = []
    for v in valor:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ErroApi(400, f"O campo '{campo}' precisa ter só números.")
        saida.append(v)
    return sorted(set(saida))


def linhas(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------- banco

class Banco:
    def __init__(self, caminho: Path | str):
        self.caminho = str(caminho)
        with self.conexao() as con:
            con.executescript(ESQUEMA)

    @contextmanager
    def conexao(self):
        """Abre uma conexão, faz commit no fim (ou rollback se der erro) e fecha."""
        con = sqlite3.connect(self.caminho, timeout=10)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys = ON")
            con.execute("PRAGMA journal_mode = WAL")
            with con:
                yield con
        finally:
            con.close()

    def criar_usuario(self, papel: str, nome: str, usuario: str, senha: str, trocar_senha=False) -> int:
        usuario = usuario.strip().lower()
        if not RE_USUARIO.match(usuario):
            raise ErroApi(400, "O usuário deve ter de 3 a 32 caracteres: letras minúsculas, números, ponto, hífen ou sublinhado.")
        if not nome.strip():
            raise ErroApi(400, "Preencha o nome.")
        valida_senha(senha)
        with self.conexao() as con:
            if con.execute("SELECT 1 FROM usuarios WHERE usuario = ?", (usuario,)).fetchone():
                raise ErroApi(409, "Já existe alguém com esse usuário.")
            cur = con.execute(
                "INSERT INTO usuarios (papel, nome, usuario, senha_hash, trocar_senha, criado_em) VALUES (?,?,?,?,?,?)",
                (papel, nome.strip(), usuario, hash_senha(senha), int(trocar_senha), iso(agora())),
            )
            return cur.lastrowid


# ---------------------------------------------------------------- limite de tentativas de login

class LimiteLogin:
    """Bloqueia por alguns minutos depois de muitas senhas erradas seguidas."""

    JANELA = 15 * 60
    MAX_FALHAS = 8

    def __init__(self):
        self._falhas: dict[str, list[float]] = {}
        self._trava = threading.Lock()

    def _recentes(self, chave: str) -> list[float]:
        limite = time.monotonic() - self.JANELA
        lista = [t for t in self._falhas.get(chave, []) if t > limite]
        self._falhas[chave] = lista
        return lista

    def bloqueado(self, *chaves: str) -> bool:
        with self._trava:
            return any(len(self._recentes(c)) >= self.MAX_FALHAS for c in chaves)

    def falhou(self, *chaves: str):
        with self._trava:
            for c in chaves:
                self._recentes(c).append(time.monotonic())

    def acertou(self, *chaves: str):
        with self._trava:
            for c in chaves:
                self._falhas.pop(c, None)


# ---------------------------------------------------------------- API

class Api:
    def __init__(self, banco: Banco):
        self.banco = banco
        self.limite = LimiteLogin()
        self.rotas = []
        r = self._rota
        r("POST", r"/api/login", self.login, publica=True)
        r("POST", r"/api/logout", self.logout)
        r("GET", r"/api/eu", self.eu)
        r("POST", r"/api/eu/senha", self.trocar_senha)
        # alunos (professor)
        r("GET", r"/api/alunos", self.listar_alunos, professor=True)
        r("POST", r"/api/alunos", self.criar_aluno, professor=True)
        r("PATCH", r"/api/alunos/(\d+)", self.editar_aluno, professor=True)
        r("DELETE", r"/api/alunos/(\d+)", self.excluir_aluno, professor=True)
        r("POST", r"/api/alunos/(\d+)/redefinir-senha", self.redefinir_senha, professor=True)
        # turmas
        r("GET", r"/api/turmas", self.listar_turmas)
        r("POST", r"/api/turmas", self.criar_turma, professor=True)
        r("GET", r"/api/turmas/(\d+)", self.ver_turma, professor=True)
        r("PATCH", r"/api/turmas/(\d+)", self.editar_turma, professor=True)
        r("DELETE", r"/api/turmas/(\d+)", self.excluir_turma, professor=True)
        r("PUT", r"/api/turmas/(\d+)/alunos", self.definir_alunos_turma, professor=True)
        r("GET", r"/api/turmas/(\d+)/boletim", self.boletim, professor=True)
        # aulas (cronograma)
        r("GET", r"/api/aulas", self.listar_aulas)
        r("POST", r"/api/aulas", self.criar_aulas, professor=True)
        r("PATCH", r"/api/aulas/(\d+)", self.editar_aula, professor=True)
        r("DELETE", r"/api/aulas/(\d+)", self.excluir_aula, professor=True)
        # atividades, tarefas e provas
        r("GET", r"/api/atividades", self.listar_atividades)
        r("POST", r"/api/atividades", self.criar_atividade, professor=True)
        r("GET", r"/api/atividades/(\d+)", self.ver_atividade)
        r("PATCH", r"/api/atividades/(\d+)", self.editar_atividade, professor=True)
        r("DELETE", r"/api/atividades/(\d+)", self.excluir_atividade, professor=True)
        r("PUT", r"/api/atividades/(\d+)/entrega", self.entregar, aluno=True)
        r("PUT", r"/api/atividades/(\d+)/notas/(\d+)", self.dar_nota, professor=True)

    def _rota(self, metodo, padrao, funcao, publica=False, professor=False, aluno=False):
        self.rotas.append((metodo, re.compile(padrao + r"/?$"), funcao, publica, professor, aluno))

    def tratar(self, metodo: str, caminho: str, dados: dict, token: str | None, ip: str):
        casou_caminho = False
        for m, padrao, funcao, publica, professor, aluno in self.rotas:
            achou = padrao.match(caminho)
            if not achou:
                continue
            casou_caminho = True
            if m != metodo:
                continue
            usuario = None if publica else self.autenticar(token)
            if professor and usuario["papel"] != "professor":
                raise ErroApi(403, "Só o professor pode fazer isso.")
            if aluno and usuario["papel"] != "aluno":
                raise ErroApi(403, "Só alunos podem fazer isso.")
            args = [int(g) for g in achou.groups()]
            if publica:
                return funcao(dados, ip, *args)
            return funcao(usuario, dados, *args)
        if casou_caminho:
            raise ErroApi(405, "Método não permitido.")
        raise ErroApi(404, "Endereço não encontrado.")

    def autenticar(self, token: str | None) -> dict:
        if not token:
            raise ErroApi(401, "Entre com seu usuário e senha.")
        with self.banco.conexao() as con:
            linha = con.execute(
                "SELECT u.id, u.papel, u.nome, u.usuario, u.trocar_senha, s.expira_em FROM sessoes s "
                "JOIN usuarios u ON u.id = s.usuario_id WHERE s.token_hash = ?",
                (hash_token(token),),
            ).fetchone()
            if not linha or linha["expira_em"] < iso(agora()):
                if linha:
                    con.execute("DELETE FROM sessoes WHERE token_hash = ?", (hash_token(token),))
                raise ErroApi(401, "Sua sessão expirou. Entre de novo.")
        u = dict(linha)
        u.pop("expira_em")
        u["trocar_senha"] = bool(u["trocar_senha"])
        u["_token"] = token
        return u

    @staticmethod
    def _publico(u: dict) -> dict:
        return {k: v for k, v in u.items() if not k.startswith("_")}

    # ---- sessão

    def login(self, dados, ip):
        usuario = texto(dados, "usuario", obrigatorio=True, maximo=64).lower()
        senha = dados.get("senha")
        if not isinstance(senha, str) or not senha:
            raise ErroApi(400, "Preencha a senha.")
        chaves = ("ip:" + ip, "u:" + usuario)
        if self.limite.bloqueado(*chaves):
            raise ErroApi(429, "Muitas tentativas erradas. Espere alguns minutos e tente de novo.")
        with self.banco.conexao() as con:
            linha = con.execute("SELECT * FROM usuarios WHERE usuario = ?", (usuario,)).fetchone()
            if not linha:
                confere_senha(senha, _HASH_FALSO)
                self.limite.falhou(*chaves)
                raise ErroApi(401, "Usuário ou senha incorretos.")
            if not confere_senha(senha, linha["senha_hash"]):
                self.limite.falhou(*chaves)
                raise ErroApi(401, "Usuário ou senha incorretos.")
            self.limite.acertou(*chaves)
            token = secrets.token_urlsafe(32)
            con.execute("DELETE FROM sessoes WHERE expira_em < ?", (iso(agora()),))
            con.execute(
                "INSERT INTO sessoes (token_hash, usuario_id, expira_em) VALUES (?,?,?)",
                (hash_token(token), linha["id"], iso(agora() + timedelta(days=SESSAO_DIAS))),
            )
        return {
            "token": token,
            "usuario": {
                "id": linha["id"], "papel": linha["papel"], "nome": linha["nome"],
                "usuario": linha["usuario"], "trocar_senha": bool(linha["trocar_senha"]),
            },
        }

    def logout(self, u, dados):
        with self.banco.conexao() as con:
            con.execute("DELETE FROM sessoes WHERE token_hash = ?", (hash_token(u["_token"]),))
        return {"ok": True}

    def eu(self, u, dados):
        return {"usuario": self._publico(u)}

    def trocar_senha(self, u, dados):
        atual = dados.get("atual")
        nova = valida_senha(dados.get("nova"))
        with self.banco.conexao() as con:
            linha = con.execute("SELECT senha_hash FROM usuarios WHERE id = ?", (u["id"],)).fetchone()
            if not isinstance(atual, str) or not confere_senha(atual, linha["senha_hash"]):
                raise ErroApi(400, "A senha atual não confere.")
            if atual == nova:
                raise ErroApi(400, "Escolha uma senha diferente da atual.")
            con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 0 WHERE id = ?", (hash_senha(nova), u["id"]))
            # Encerra as outras sessões; mantém a atual.
            con.execute("DELETE FROM sessoes WHERE usuario_id = ? AND token_hash <> ?", (u["id"], hash_token(u["_token"])))
        return {"ok": True}

    # ---- alunos

    def _aluno_existe(self, con, aluno_id):
        if not con.execute("SELECT 1 FROM usuarios WHERE id = ? AND papel = 'aluno'", (aluno_id,)).fetchone():
            raise ErroApi(404, "Aluno não encontrado.")

    def listar_alunos(self, u, dados):
        with self.banco.conexao() as con:
            alunos = linhas(con.execute(
                "SELECT id, nome, usuario, trocar_senha, criado_em FROM usuarios WHERE papel = 'aluno' ORDER BY nome COLLATE NOCASE"
            ))
            turmas = linhas(con.execute(
                "SELECT ta.aluno_id, t.id, t.nome FROM turma_alunos ta JOIN turmas t ON t.id = ta.turma_id ORDER BY t.nome"
            ))
        por_aluno: dict[int, list] = {}
        for t in turmas:
            por_aluno.setdefault(t["aluno_id"], []).append({"id": t["id"], "nome": t["nome"]})
        for a in alunos:
            a["trocar_senha"] = bool(a["trocar_senha"])
            a["turmas"] = por_aluno.get(a["id"], [])
        return {"alunos": alunos}

    def criar_aluno(self, u, dados):
        nome = texto(dados, "nome", obrigatorio=True, maximo=120)
        usuario = texto(dados, "usuario", obrigatorio=True, maximo=32).lower()
        turma_id = inteiro(dados, "turma_id")
        senha = senha_temporaria()
        if turma_id is not None:
            with self.banco.conexao() as con:
                if not con.execute("SELECT 1 FROM turmas WHERE id = ?", (turma_id,)).fetchone():
                    raise ErroApi(404, "Turma não encontrada.")
        novo_id = self.banco.criar_usuario("aluno", nome, usuario, senha, trocar_senha=True)
        if turma_id is not None:
            with self.banco.conexao() as con:
                con.execute("INSERT OR IGNORE INTO turma_alunos (turma_id, aluno_id) VALUES (?,?)", (turma_id, novo_id))
        return {"aluno": {"id": novo_id, "nome": nome, "usuario": usuario}, "senha_temporaria": senha}

    def editar_aluno(self, u, dados, aluno_id):
        nome = texto(dados, "nome", obrigatorio=True, maximo=120)
        with self.banco.conexao() as con:
            self._aluno_existe(con, aluno_id)
            con.execute("UPDATE usuarios SET nome = ? WHERE id = ?", (nome, aluno_id))
        return {"ok": True}

    def excluir_aluno(self, u, dados, aluno_id):
        with self.banco.conexao() as con:
            self._aluno_existe(con, aluno_id)
            con.execute("DELETE FROM usuarios WHERE id = ?", (aluno_id,))
        return {"ok": True}

    def redefinir_senha(self, u, dados, aluno_id):
        senha = senha_temporaria()
        with self.banco.conexao() as con:
            self._aluno_existe(con, aluno_id)
            con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 1 WHERE id = ?", (hash_senha(senha), aluno_id))
            con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (aluno_id,))
        return {"senha_temporaria": senha}

    # ---- turmas

    def _turma(self, con, turma_id) -> dict:
        linha = con.execute("SELECT * FROM turmas WHERE id = ?", (turma_id,)).fetchone()
        if not linha:
            raise ErroApi(404, "Turma não encontrada.")
        return dict(linha)

    def _turmas_do_aluno(self, con, aluno_id) -> list[int]:
        return [r[0] for r in con.execute("SELECT turma_id FROM turma_alunos WHERE aluno_id = ?", (aluno_id,))]

    def listar_turmas(self, u, dados):
        with self.banco.conexao() as con:
            if u["papel"] == "professor":
                turmas = linhas(con.execute(
                    "SELECT t.*, (SELECT COUNT(*) FROM turma_alunos ta WHERE ta.turma_id = t.id) AS total_alunos "
                    "FROM turmas t ORDER BY t.nome COLLATE NOCASE"
                ))
            else:
                turmas = linhas(con.execute(
                    "SELECT t.id, t.nome, t.descricao, t.link_aula, t.link_chat FROM turmas t "
                    "JOIN turma_alunos ta ON ta.turma_id = t.id WHERE ta.aluno_id = ? ORDER BY t.nome COLLATE NOCASE",
                    (u["id"],),
                ))
        return {"turmas": turmas}

    def _dados_turma(self, dados) -> dict:
        return {
            "nome": texto(dados, "nome", obrigatorio=True, maximo=120),
            "descricao": texto(dados, "descricao", maximo=2000),
            "link_aula": link(dados, "link_aula"),
            "link_chat": link(dados, "link_chat"),
        }

    def criar_turma(self, u, dados):
        d = self._dados_turma(dados)
        with self.banco.conexao() as con:
            cur = con.execute(
                "INSERT INTO turmas (nome, descricao, link_aula, link_chat, criado_em) VALUES (?,?,?,?,?)",
                (d["nome"], d["descricao"], d["link_aula"], d["link_chat"], iso(agora())),
            )
            return {"turma": self._turma(con, cur.lastrowid)}

    def ver_turma(self, u, dados, turma_id):
        with self.banco.conexao() as con:
            turma = self._turma(con, turma_id)
            turma["alunos"] = linhas(con.execute(
                "SELECT u.id, u.nome, u.usuario FROM turma_alunos ta JOIN usuarios u ON u.id = ta.aluno_id "
                "WHERE ta.turma_id = ? ORDER BY u.nome COLLATE NOCASE", (turma_id,)))
        return {"turma": turma}

    def editar_turma(self, u, dados, turma_id):
        d = self._dados_turma(dados)
        with self.banco.conexao() as con:
            self._turma(con, turma_id)
            con.execute(
                "UPDATE turmas SET nome = ?, descricao = ?, link_aula = ?, link_chat = ? WHERE id = ?",
                (d["nome"], d["descricao"], d["link_aula"], d["link_chat"], turma_id),
            )
            return {"turma": self._turma(con, turma_id)}

    def excluir_turma(self, u, dados, turma_id):
        with self.banco.conexao() as con:
            self._turma(con, turma_id)
            con.execute("DELETE FROM turmas WHERE id = ?", (turma_id,))
        return {"ok": True}

    def definir_alunos_turma(self, u, dados, turma_id):
        alunos = ids(dados, "aluno_ids")
        with self.banco.conexao() as con:
            self._turma(con, turma_id)
            for a in alunos:
                self._aluno_existe(con, a)
            con.execute("DELETE FROM turma_alunos WHERE turma_id = ?", (turma_id,))
            con.executemany("INSERT INTO turma_alunos (turma_id, aluno_id) VALUES (?,?)", [(turma_id, a) for a in alunos])
            # Quem saiu da turma deixa de constar em atribuições individuais dela.
            con.execute(
                "DELETE FROM atividade_alunos WHERE atividade_id IN (SELECT id FROM atividades WHERE turma_id = ?) "
                "AND aluno_id NOT IN (SELECT aluno_id FROM turma_alunos WHERE turma_id = ?)",
                (turma_id, turma_id),
            )
        return {"ok": True}

    def boletim(self, u, dados, turma_id):
        with self.banco.conexao() as con:
            turma = self._turma(con, turma_id)
            alunos = linhas(con.execute(
                "SELECT u.id, u.nome FROM turma_alunos ta JOIN usuarios u ON u.id = ta.aluno_id "
                "WHERE ta.turma_id = ? ORDER BY u.nome COLLATE NOCASE", (turma_id,)))
            atividades = linhas(con.execute(
                "SELECT id, tipo, titulo, nota_maxima, prazo FROM atividades WHERE turma_id = ? "
                "ORDER BY COALESCE(prazo, criado_em), id", (turma_id,)))
            notas = linhas(con.execute(
                "SELECT e.atividade_id, e.aluno_id, e.nota FROM entregas e JOIN atividades a ON a.id = e.atividade_id "
                "WHERE a.turma_id = ? AND e.nota IS NOT NULL", (turma_id,)))
            atribuicoes = self._atribuicoes(con, [a["id"] for a in atividades])
        return {"turma": {"id": turma["id"], "nome": turma["nome"]}, "alunos": alunos,
                "atividades": atividades, "notas": notas,
                "atribuicoes": {str(k): v for k, v in atribuicoes.items()}}

    # ---- aulas

    def _dados_aula(self, con, dados, parcial_de: dict | None = None) -> dict:
        base = dict(parcial_de or {})
        base.update({k: v for k, v in dados.items()})
        turma_id = inteiro(base, "turma_id", opcional=False)
        self._turma(con, turma_id)
        return {
            "turma_id": turma_id,
            "inicio": data_hora(base, "inicio", opcional=False),
            "duracao_min": inteiro(base, "duracao_min", minimo=5, maximo=600) or 60,
            "titulo": texto(base, "titulo", maximo=200),
            "licao": inteiro(base, "licao", minimo=1, maximo=50),
            "link_aula": link(base, "link_aula"),
            "observacoes": texto(base, "observacoes", maximo=2000),
        }

    def listar_aulas(self, u, dados):
        with self.banco.conexao() as con:
            sql = ("SELECT a.*, t.nome AS turma_nome, t.link_chat AS link_chat, "
                   "CASE WHEN a.link_aula <> '' THEN a.link_aula ELSE t.link_aula END AS link_efetivo "
                   "FROM aulas a JOIN turmas t ON t.id = a.turma_id")
            if u["papel"] == "professor":
                aulas = linhas(con.execute(sql + " ORDER BY a.inicio"))
            else:
                aulas = linhas(con.execute(
                    sql + " JOIN turma_alunos ta ON ta.turma_id = a.turma_id WHERE ta.aluno_id = ? ORDER BY a.inicio",
                    (u["id"],)))
        return {"aulas": aulas}

    def criar_aulas(self, u, dados):
        semanas = inteiro(dados, "repetir_semanas", minimo=1, maximo=52) or 1
        criadas = []
        with self.banco.conexao() as con:
            d = self._dados_aula(con, dados)
            inicio = datetime.fromisoformat(d["inicio"].replace("Z", "+00:00"))
            for i in range(semanas):
                cur = con.execute(
                    "INSERT INTO aulas (turma_id, inicio, duracao_min, titulo, licao, link_aula, observacoes) VALUES (?,?,?,?,?,?,?)",
                    (d["turma_id"], iso(inicio + timedelta(weeks=i)), d["duracao_min"], d["titulo"],
                     d["licao"], d["link_aula"], d["observacoes"]),
                )
                criadas.append(cur.lastrowid)
        return {"ids": criadas}

    def editar_aula(self, u, dados, aula_id):
        with self.banco.conexao() as con:
            atual = con.execute("SELECT * FROM aulas WHERE id = ?", (aula_id,)).fetchone()
            if not atual:
                raise ErroApi(404, "Aula não encontrada.")
            d = self._dados_aula(con, dados, dict(atual))
            con.execute(
                "UPDATE aulas SET turma_id=?, inicio=?, duracao_min=?, titulo=?, licao=?, link_aula=?, observacoes=? WHERE id=?",
                (d["turma_id"], d["inicio"], d["duracao_min"], d["titulo"], d["licao"], d["link_aula"], d["observacoes"], aula_id),
            )
        return {"ok": True}

    def excluir_aula(self, u, dados, aula_id):
        with self.banco.conexao() as con:
            if con.execute("DELETE FROM aulas WHERE id = ?", (aula_id,)).rowcount == 0:
                raise ErroApi(404, "Aula não encontrada.")
        return {"ok": True}

    # ---- atividades

    def _atribuicoes(self, con, atividade_ids) -> dict[int, list[int]]:
        """Para cada atividade, os alunos que a recebem (lista explícita ou a turma toda)."""
        if not atividade_ids:
            return {}
        marcas = ",".join("?" * len(atividade_ids))
        explicitas: dict[int, list[int]] = {}
        for r in con.execute(f"SELECT atividade_id, aluno_id FROM atividade_alunos WHERE atividade_id IN ({marcas})", atividade_ids):
            explicitas.setdefault(r[0], []).append(r[1])
        saida = {}
        for r in con.execute(f"SELECT id, turma_id FROM atividades WHERE id IN ({marcas})", atividade_ids):
            if r[0] in explicitas:
                saida[r[0]] = sorted(explicitas[r[0]])
            else:
                saida[r[0]] = [x[0] for x in con.execute("SELECT aluno_id FROM turma_alunos WHERE turma_id = ? ORDER BY aluno_id", (r[1],))]
        return saida

    def _atividade(self, con, atividade_id) -> dict:
        linha = con.execute(
            "SELECT a.*, t.nome AS turma_nome FROM atividades a JOIN turmas t ON t.id = a.turma_id WHERE a.id = ?",
            (atividade_id,)).fetchone()
        if not linha:
            raise ErroApi(404, "Atividade não encontrada.")
        a = dict(linha)
        a["so_alunos"] = [r[0] for r in con.execute(
            "SELECT aluno_id FROM atividade_alunos WHERE atividade_id = ? ORDER BY aluno_id", (atividade_id,))]
        return a

    def _aluno_recebe(self, con, aluno_id, atividade_id) -> bool:
        return aluno_id in self._atribuicoes(con, [atividade_id]).get(atividade_id, [])

    def _dados_atividade(self, con, dados) -> dict:
        tipo = texto(dados, "tipo", obrigatorio=True, maximo=20)
        if tipo not in TIPOS_ATIVIDADE:
            raise ErroApi(400, "O tipo deve ser atividade, tarefa ou prova.")
        turma_id = inteiro(dados, "turma_id", opcional=False)
        self._turma(con, turma_id)
        so_alunos = ids(dados, "so_alunos")
        membros = set(r[0] for r in con.execute("SELECT aluno_id FROM turma_alunos WHERE turma_id = ?", (turma_id,)))
        if any(a not in membros for a in so_alunos):
            raise ErroApi(400, "Só dá para atribuir a alunos que estão na turma.")
        return {
            "tipo": tipo,
            "turma_id": turma_id,
            "titulo": texto(dados, "titulo", obrigatorio=True, maximo=200),
            "descricao": texto(dados, "descricao", maximo=10000),
            "licao": inteiro(dados, "licao", minimo=1, maximo=50),
            "prazo": data_hora(dados, "prazo"),
            "nota_maxima": numero(dados, "nota_maxima", minimo=0.5, maximo=1000) or 10.0,
            "link_material": link(dados, "link_material"),
            "so_alunos": so_alunos,
        }

    def listar_atividades(self, u, dados):
        with self.banco.conexao() as con:
            todas = linhas(con.execute(
                "SELECT a.*, t.nome AS turma_nome FROM atividades a JOIN turmas t ON t.id = a.turma_id "
                "ORDER BY (a.prazo IS NULL), a.prazo, a.id"))
            atrib = self._atribuicoes(con, [a["id"] for a in todas])
            if u["papel"] == "professor":
                contagem = {}
                for r in con.execute(
                        "SELECT atividade_id, aluno_id, entregue_em, nota FROM entregas"):
                    c = contagem.setdefault(r[0], {"entregues": set(), "corrigidas": set()})
                    if r[2]:
                        c["entregues"].add(r[1])
                    if r[3] is not None:
                        c["corrigidas"].add(r[1])
                for a in todas:
                    alvo = set(atrib.get(a["id"], []))
                    c = contagem.get(a["id"], {"entregues": set(), "corrigidas": set()})
                    a["total_alunos"] = len(alvo)
                    a["total_entregas"] = len(c["entregues"] & alvo)
                    a["total_corrigidas"] = len(c["corrigidas"] & alvo)
                return {"atividades": todas}
            minhas = [a for a in todas if u["id"] in atrib.get(a["id"], [])]
            entregas = {r["atividade_id"]: dict(r) for r in con.execute(
                "SELECT atividade_id, resposta, entregue_em, nota, comentario, corrigida_em FROM entregas WHERE aluno_id = ?",
                (u["id"],))}
            for a in minhas:
                a["entrega"] = entregas.get(a["id"])
        return {"atividades": minhas}

    def criar_atividade(self, u, dados):
        with self.banco.conexao() as con:
            d = self._dados_atividade(con, dados)
            cur = con.execute(
                "INSERT INTO atividades (turma_id, tipo, titulo, descricao, licao, prazo, nota_maxima, link_material, criado_em) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (d["turma_id"], d["tipo"], d["titulo"], d["descricao"], d["licao"], d["prazo"],
                 d["nota_maxima"], d["link_material"], iso(agora())),
            )
            con.executemany("INSERT INTO atividade_alunos (atividade_id, aluno_id) VALUES (?,?)",
                            [(cur.lastrowid, a) for a in d["so_alunos"]])
            return {"atividade": self._atividade(con, cur.lastrowid)}

    def ver_atividade(self, u, dados, atividade_id):
        with self.banco.conexao() as con:
            a = self._atividade(con, atividade_id)
            if u["papel"] == "aluno":
                if not self._aluno_recebe(con, u["id"], atividade_id):
                    raise ErroApi(404, "Atividade não encontrada.")
                a.pop("so_alunos")
                linha = con.execute(
                    "SELECT resposta, entregue_em, nota, comentario, corrigida_em FROM entregas WHERE atividade_id = ? AND aluno_id = ?",
                    (atividade_id, u["id"])).fetchone()
                a["entrega"] = dict(linha) if linha else None
                return {"atividade": a}
            alvo = self._atribuicoes(con, [atividade_id]).get(atividade_id, [])
            entregas = {r["aluno_id"]: dict(r) for r in con.execute(
                "SELECT * FROM entregas WHERE atividade_id = ?", (atividade_id,))}
            alunos = linhas(con.execute(
                "SELECT u.id, u.nome, u.usuario FROM turma_alunos ta JOIN usuarios u ON u.id = ta.aluno_id "
                "WHERE ta.turma_id = ? ORDER BY u.nome COLLATE NOCASE", (a["turma_id"],)))
            a["alunos"] = [dict(al, recebe=al["id"] in alvo, entrega=entregas.get(al["id"])) for al in alunos]
        return {"atividade": a}

    def editar_atividade(self, u, dados, atividade_id):
        with self.banco.conexao() as con:
            atual = self._atividade(con, atividade_id)
            base = {k: atual[k] for k in ("tipo", "turma_id", "titulo", "descricao", "licao", "prazo", "nota_maxima", "link_material")}
            base["so_alunos"] = atual["so_alunos"]
            base.update(dados)
            if inteiro(base, "turma_id", opcional=False) != atual["turma_id"] and "so_alunos" not in dados:
                base["so_alunos"] = []
            d = self._dados_atividade(con, base)
            con.execute(
                "UPDATE atividades SET turma_id=?, tipo=?, titulo=?, descricao=?, licao=?, prazo=?, nota_maxima=?, link_material=? WHERE id=?",
                (d["turma_id"], d["tipo"], d["titulo"], d["descricao"], d["licao"], d["prazo"],
                 d["nota_maxima"], d["link_material"], atividade_id),
            )
            con.execute("DELETE FROM atividade_alunos WHERE atividade_id = ?", (atividade_id,))
            con.executemany("INSERT INTO atividade_alunos (atividade_id, aluno_id) VALUES (?,?)",
                            [(atividade_id, a) for a in d["so_alunos"]])
            return {"atividade": self._atividade(con, atividade_id)}

    def excluir_atividade(self, u, dados, atividade_id):
        with self.banco.conexao() as con:
            if con.execute("DELETE FROM atividades WHERE id = ?", (atividade_id,)).rowcount == 0:
                raise ErroApi(404, "Atividade não encontrada.")
        return {"ok": True}

    def entregar(self, u, dados, atividade_id):
        resposta = texto(dados, "resposta", obrigatorio=True, maximo=20000)
        with self.banco.conexao() as con:
            self._atividade(con, atividade_id)
            if not self._aluno_recebe(con, u["id"], atividade_id):
                raise ErroApi(404, "Atividade não encontrada.")
            atual = con.execute("SELECT nota FROM entregas WHERE atividade_id = ? AND aluno_id = ?",
                                (atividade_id, u["id"])).fetchone()
            if atual and atual["nota"] is not None:
                raise ErroApi(409, "Essa atividade já foi corrigida e não aceita nova entrega.")
            con.execute(
                "INSERT INTO entregas (atividade_id, aluno_id, resposta, entregue_em) VALUES (?,?,?,?) "
                "ON CONFLICT (atividade_id, aluno_id) DO UPDATE SET resposta = excluded.resposta, entregue_em = excluded.entregue_em",
                (atividade_id, u["id"], resposta, iso(agora())),
            )
        return {"ok": True}

    def dar_nota(self, u, dados, atividade_id, aluno_id):
        with self.banco.conexao() as con:
            a = self._atividade(con, atividade_id)
            if not self._aluno_recebe(con, aluno_id, atividade_id):
                raise ErroApi(400, "Esse aluno não recebeu essa atividade.")
            nota = numero(dados, "nota", minimo=0, maximo=a["nota_maxima"])
            comentario = texto(dados, "comentario", maximo=5000)
            con.execute(
                "INSERT INTO entregas (atividade_id, aluno_id, nota, comentario, corrigida_em) VALUES (?,?,?,?,?) "
                "ON CONFLICT (atividade_id, aluno_id) DO UPDATE SET nota = excluded.nota, "
                "comentario = excluded.comentario, corrigida_em = excluded.corrigida_em",
                (atividade_id, aluno_id, nota, comentario, iso(agora()) if nota is not None else None),
            )
        return {"ok": True}


# ---------------------------------------------------------------- HTTP

class Manipulador(BaseHTTPRequestHandler):
    api: Api = None  # type: ignore[assignment]
    origens: list[str] = ["*"]
    server_version = "Nihongo"
    sys_version = ""

    def log_message(self, formato, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), formato % args))

    def _cors(self):
        origem = self.headers.get("Origin")
        if not origem:
            return
        if "*" in self.origens:
            self.send_header("Access-Control-Allow-Origin", "*")
        elif origem in self.origens:
            self.send_header("Access-Control-Allow-Origin", origem)
            self.send_header("Vary", "Origin")
        else:
            return
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Max-Age", "600")

    def _json(self, status: int, corpo: dict):
        dados = json.dumps(corpo, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self._cors()
        self.end_headers()
        self.wfile.write(dados)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _api(self, metodo):
        caminho = urlsplit(self.path).path
        try:
            dados = {}
            tamanho = int(self.headers.get("Content-Length") or 0)
            if tamanho > CORPO_MAX:
                raise ErroApi(413, "Envio grande demais.")
            if tamanho:
                try:
                    dados = json.loads(self.rfile.read(tamanho).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise ErroApi(400, "JSON inválido.")
                if not isinstance(dados, dict):
                    raise ErroApi(400, "O corpo precisa ser um objeto JSON.")
            token = None
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                token = auth[7:].strip() or None
            resposta = self.api.tratar(metodo, caminho, dados, token, self.client_address[0])
            self._json(200, resposta)
        except ErroApi as e:
            self._json(e.status, {"erro": e.mensagem})
        except Exception:  # noqa: BLE001 — nunca derruba o servidor por um pedido
            import traceback
            traceback.print_exc()
            self._json(500, {"erro": "Erro interno no servidor."})

    def _estatico(self, so_cabecalho=False):
        caminho = urlsplit(self.path).path
        if caminho in ("", "/"):
            caminho = "/index.html"
        alvo = (WWW / caminho.lstrip("/")).resolve()
        if WWW.resolve() not in alvo.parents or not alvo.is_file():
            self.send_error(404, "Não encontrado")
            return
        # Tipos fixos para os arquivos do app: no Windows o registro pode dizer que .js é text/plain,
        # e o navegador recusa o script por causa do nosniff.
        tipo = TIPOS_ARQUIVO.get(alvo.suffix.lower()) or mimetypes.guess_type(alvo.name)[0] or "application/octet-stream"
        if tipo.startswith("text/") or tipo in ("application/javascript", "application/json"):
            tipo += "; charset=utf-8"
        conteudo = alvo.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(conteudo)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not so_cabecalho:
            self.wfile.write(conteudo)

    def do_GET(self):
        if urlsplit(self.path).path.startswith("/api/"):
            self._api("GET")
        else:
            self._estatico()

    def do_HEAD(self):
        self._estatico(so_cabecalho=True)

    def do_POST(self):
        self._api("POST")

    def do_PUT(self):
        self._api("PUT")

    def do_PATCH(self):
        self._api("PATCH")

    def do_DELETE(self):
        self._api("DELETE")


def criar_servidor(banco: Banco, host: str, porta: int, origens: list[str]) -> ThreadingHTTPServer:
    classe = type("ManipuladorNihongo", (Manipulador,), {"api": Api(banco), "origens": origens})
    return ThreadingHTTPServer((host, porta), classe)


# ---------------------------------------------------------------- linha de comando

def main(argv=None):
    p = argparse.ArgumentParser(description="Servidor do Nihongo (login, turmas, atividades, notas e cronograma).")
    p.add_argument("--banco", default=str(BANCO_PADRAO), help="arquivo SQLite (padrão: server/nihongo.db)")
    p.add_argument("--host", default="127.0.0.1", help="endereço (use 0.0.0.0 para aceitar a rede)")
    p.add_argument("--porta", type=int, default=8000)
    p.add_argument("--origens", default="*",
                   help="origens permitidas para o app .exe/arquivo, separadas por vírgula (padrão: *)")
    sub = p.add_subparsers(dest="comando")

    c = sub.add_parser("criar-professor", help="cria uma conta de professor")
    c.add_argument("--usuario", required=True)
    c.add_argument("--nome", required=True)
    c.add_argument("--senha", help="senha (se omitida, é pedida no terminal)")

    a = sub.add_parser("senha-professor", help="troca a senha de um professor")
    a.add_argument("--usuario", required=True)
    a.add_argument("--senha", help="nova senha (se omitida, é pedida no terminal)")

    args = p.parse_args(argv)
    banco = Banco(args.banco)

    def pedir_senha(dada):
        if dada:
            return dada
        s1 = getpass.getpass("Senha (mínimo 8 caracteres): ")
        s2 = getpass.getpass("Repita a senha: ")
        if s1 != s2:
            sys.exit("As senhas não conferem.")
        return s1

    try:
        if args.comando == "criar-professor":
            banco.criar_usuario("professor", args.nome, args.usuario, pedir_senha(args.senha))
            print(f"Professor '{args.usuario.lower()}' criado em {args.banco}.")
            return
        if args.comando == "senha-professor":
            senha = valida_senha(pedir_senha(args.senha))
            with banco.conexao() as con:
                cur = con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 0 WHERE usuario = ? AND papel = 'professor'",
                                  (hash_senha(senha), args.usuario.lower()))
                if cur.rowcount == 0:
                    sys.exit("Professor não encontrado.")
                con.execute("DELETE FROM sessoes WHERE usuario_id = (SELECT id FROM usuarios WHERE usuario = ?)",
                            (args.usuario.lower(),))
            print("Senha trocada.")
            return
    except ErroApi as e:
        sys.exit(e.mensagem)

    origens = [o.strip() for o in args.origens.split(",") if o.strip()] or ["*"]
    servidor = criar_servidor(banco, args.host, args.porta, origens)
    with banco.conexao() as con:
        if not con.execute("SELECT 1 FROM usuarios WHERE papel = 'professor'").fetchone():
            print("Aviso: ainda não há professor. Crie um com:\n"
                  "  python server/servidor.py criar-professor --usuario SEU_USUARIO --nome \"Seu nome\"")
    print(f"Nihongo rodando em http://{args.host}:{args.porta}  (Ctrl+C para parar)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor parado.")


if __name__ == "__main__":
    main()
