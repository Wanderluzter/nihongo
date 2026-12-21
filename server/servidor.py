"""Servidor do Nihongo: login, turmas, alunos, atividades, notas e cronograma.

Só usa a biblioteca padrão do Python (3.10+): http.server, sqlite3, hashlib.
Serve a pasta www/ e a API em /api/. Os dados ficam num arquivo SQLite ou, publicado na internet
(Vercel, veja api/index.py), num banco Postgres; para o Postgres é preciso o pacote psycopg.

Uso, a partir da raiz do projeto:
    python server/servidor.py criar-professor --usuario leo --nome "Leo"
    python server/servidor.py                       # http://127.0.0.1:8000
    python server/servidor.py --host 0.0.0.0 --porta 8000
    python server/servidor.py sql-professor --usuario leo --nome "Leo"   # SQL para criar o professor no Postgres

Veja `python server/servidor.py --help` para as outras opções.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import ipaddress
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
    ".webmanifest": "application/manifest+json",
}
RE_USUARIO = re.compile(r"^[a-z0-9._-]{3,32}$")
TEMPO_LIMITE_CONEXAO = 20  # segundos parado antes de fechar a conexão
CONEXOES_MAX = 64          # conexões abertas ao mesmo tempo
MODOS_PROXY = ("cloudflare", "x-forwarded-for")

# Treino (prática de kana, vocabulário e partículas) salvo no servidor.
MODULOS_TREINO = ("kana", "vocab", "particles")
RESULTADOS_TREINO = ("certo", "quase", "errado")
RE_ITEM_TREINO = {
    "kana": re.compile(r"^k-(hira|kata)-[\u3040-\u30ff]{1,3}$"),
    "vocab": re.compile(r"^v\d{1,5}$"),
    "particles": re.compile(r"^p-\d{1,3}-\d{1,3}$"),
}
RE_DIA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_LOTE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
TREINO_LOTE_MAX = 500
DOMINADO_CAIXA = 4  # caixa 4 ou 5 da repetição espaçada = item dominado (mesmo critério da tela de estudo)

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
-- Treino: um registro por aluno e item praticado (kana, palavra ou frase de partícula).
CREATE TABLE IF NOT EXISTS treino_itens (
  aluno_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  item TEXT NOT NULL,
  modulo TEXT NOT NULL CHECK (modulo IN ('kana','vocab','particles')),
  licao INTEGER,
  caixa INTEGER NOT NULL DEFAULT 1,
  acertos INTEGER NOT NULL DEFAULT 0,
  quase INTEGER NOT NULL DEFAULT 0,
  erros INTEGER NOT NULL DEFAULT 0,
  ultima_em TEXT NOT NULL,
  PRIMARY KEY (aluno_id, item)
);
-- Treino por dia (no fuso do aparelho do aluno), para ver a frequência.
CREATE TABLE IF NOT EXISTS treino_dias (
  aluno_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  dia TEXT NOT NULL,
  revisoes INTEGER NOT NULL DEFAULT 0,
  acertos INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (aluno_id, dia)
);
-- Lotes já recebidos, para não contar duas vezes se o app reenviar.
CREATE TABLE IF NOT EXISTS treino_lotes (
  aluno_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  lote TEXT NOT NULL,
  recebido_em TEXT NOT NULL,
  PRIMARY KEY (aluno_id, lote)
);
-- Senhas erradas recentes, para o limite de tentativas de login. Fica no banco para valer em todas as
-- cópias do servidor (na Vercel, cada pedido pode cair numa cópia diferente) e depois de reiniciar.
CREATE TABLE IF NOT EXISTS login_falhas (
  chave TEXT PRIMARY KEY,
  falhas INTEGER NOT NULL,
  ultima REAL NOT NULL,
  bloqueado_ate REAL NOT NULL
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
    def __init__(self, status: int, mensagem: str, codigo: str | None = None):
        super().__init__(mensagem)
        self.status = status
        self.mensagem = mensagem
        self.codigo = codigo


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

def esquema_postgres() -> list[str]:
    """O mesmo esquema, nos tipos do Postgres, um comando por item.

    Liga a segurança por linha (RLS) em todas as tabelas, sem nenhuma regra: só o dono das tabelas
    (o usuário do DATABASE_URL, que é quem o servidor usa) as enxerga. No Supabase, isso impede que a
    API automática do projeto mostre as tabelas a quem tiver a chave pública dele.
    """
    sql = "\n".join(l for l in ESQUEMA.splitlines() if not l.lstrip().startswith("--"))
    sql = sql.replace("PRAGMA foreign_keys = ON;", "")
    sql = sql.replace("id INTEGER PRIMARY KEY", "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
    sql = re.sub(r"\bINTEGER NOT NULL REFERENCES\b", "BIGINT NOT NULL REFERENCES", sql)
    sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)
    comandos = [c.strip() for c in sql.split(";") if c.strip()]
    tabelas = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql)
    return comandos + [f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY" for t in tabelas]


class _BancoBase:
    postgres = False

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
            return con.execute(
                "INSERT INTO usuarios (papel, nome, usuario, senha_hash, trocar_senha, criado_em) VALUES (?,?,?,?,?,?) RETURNING id",
                (papel, nome.strip(), usuario, hash_senha(senha), int(trocar_senha), iso(agora())),
            ).fetchone()[0]


class Banco(_BancoBase):
    """Banco num arquivo SQLite (para rodar o servidor no próprio computador)."""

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


class _Linha(dict):
    """Linha do Postgres que aceita linha["coluna"] e linha[0], como a sqlite3.Row."""

    __slots__ = ("_valores",)

    def __getitem__(self, chave):
        if isinstance(chave, int):
            return self._valores[chave]
        return dict.__getitem__(self, chave)


def _fabrica_linha(cursor):
    nomes = [c.name for c in cursor.description or ()]

    def fazer(valores):
        linha = _Linha(zip(nomes, valores))
        linha._valores = tuple(valores)
        return linha
    return fazer


class _ConexaoPostgres:
    """Fala com o Postgres usando o mesmo SQL do SQLite (marcadores ? viram %s)."""

    def __init__(self, con):
        self._con = con

    @staticmethod
    def _sql(sql: str) -> str:
        return sql.replace("?", "%s")

    def execute(self, sql, parametros=()):
        cur = self._con.cursor()
        cur.execute(self._sql(sql), tuple(parametros))
        return cur

    def executemany(self, sql, sequencia):
        sequencia = [tuple(p) for p in sequencia]
        cur = self._con.cursor()
        if sequencia:
            cur.executemany(self._sql(sql), sequencia)
        return cur


class BancoPostgres(_BancoBase):
    """Banco Postgres (Neon, Supabase ou outro), para o app publicado na internet."""

    postgres = True

    def __init__(self, url: str):
        try:
            import psycopg
        except ImportError:
            raise RuntimeError('Para usar o Postgres, instale o psycopg: pip install "psycopg[binary]"') from None
        self._psycopg = psycopg
        self.url = url
        for tentativa in range(2):
            try:
                with self.conexao() as con:
                    for comando in esquema_postgres():
                        con.execute(comando)
                break
            except psycopg.errors.UniqueViolation:
                # Duas cópias criando as tabelas ao mesmo tempo; a segunda tentativa já as encontra.
                if tentativa:
                    raise

    @contextmanager
    def conexao(self):
        """Abre uma conexão, faz commit no fim (ou rollback se der erro) e fecha.

        prepare_threshold=None: sem comandos preparados, o que permite usar o pooler de transações
        do Supabase (porta 6543) e o do Neon.
        """
        with self._psycopg.connect(self.url, row_factory=_fabrica_linha, prepare_threshold=None,
                                   connect_timeout=10) as con:
            yield _ConexaoPostgres(con)


def abrir_banco(destino: str | Path) -> _BancoBase:
    """Um endereço postgres:// ou postgresql:// abre o Postgres; qualquer outra coisa é um arquivo SQLite."""
    if str(destino).startswith(("postgres://", "postgresql://")):
        return BancoPostgres(str(destino))
    return Banco(destino)


# ---------------------------------------------------------------- limite de tentativas de login

class LimiteLogin:
    """Espera crescente depois de senhas erradas.

    Conta as falhas em três chaves, cada uma com o seu limite:
    - ("ipu", ip, usuário): quem está errando a senha de uma conta. Trava cedo.
    - ("ip", ip): um endereço tentando muitas contas.
    - ("u", usuário): muitas tentativas numa conta, vindas de vários endereços.
    Passado o limite, cada nova falha dobra a espera (de ESPERA_BASE até ESPERA_MAX).
    As falhas são esquecidas depois de JANELA segundos sem erro.
    Assim um aluno errando a própria senha não trava a turma inteira, mesmo atrás de túnel,
    e ninguém trava a conta de outra pessoa para sempre.
    """

    JANELA = 15 * 60
    ESPERA_BASE = 30
    ESPERA_MAX = 15 * 60
    LIMITES = {"ipu": 5, "ip": 30, "u": 15}

    def __init__(self, relogio=time.monotonic):
        self._relogio = relogio
        self._estado: dict[tuple, list[float]] = {}  # chave -> [falhas, última falha, bloqueado até]
        self._trava = threading.Lock()

    @staticmethod
    def chaves(ip: str, usuario: str) -> tuple:
        return (("ipu", ip, usuario), ("ip", ip), ("u", usuario))

    def _atual(self, chave, agora_s):
        e = self._estado.get(chave)
        if e and agora_s - e[1] > self.JANELA and agora_s >= e[2]:
            del self._estado[chave]
            return None
        return e

    def espera(self, *chaves) -> int:
        """Segundos que ainda faltam para poder tentar de novo (0 = pode tentar)."""
        with self._trava:
            agora_s = self._relogio()
            restante = 0.0
            for c in chaves:
                e = self._atual(c, agora_s)
                if e:
                    restante = max(restante, e[2] - agora_s)
            return int(restante + 0.999)

    def falhou(self, *chaves):
        with self._trava:
            agora_s = self._relogio()
            if len(self._estado) > 50_000:  # limpeza ocasional
                for c in list(self._estado):
                    self._atual(c, agora_s)
            for c in chaves:
                e = self._atual(c, agora_s) or [0, agora_s, 0.0]
                e[0] += 1
                e[1] = agora_s
                limite = self.LIMITES[c[0]]
                if e[0] >= limite:
                    e[2] = agora_s + min(self.ESPERA_BASE * 2 ** (e[0] - limite), self.ESPERA_MAX)
                self._estado[c] = e

    def acertou(self, *chaves):
        with self._trava:
            for c in chaves:
                if c[0] != "ip":  # a chave do endereço continua contando (pode ser compartilhado)
                    self._estado.pop(c, None)


class LimiteLoginBanco(LimiteLogin):
    """O mesmo limite de LimiteLogin, guardado no banco (tabela login_falhas).

    É o que a API usa: vale para todas as cópias do servidor (na Vercel, cada pedido pode cair numa
    cópia nova, sem memória da anterior) e continua valendo depois de reiniciar.
    """

    def __init__(self, banco, relogio=time.time):
        self.banco = banco
        self._relogio = relogio

    @staticmethod
    def _texto(chave) -> str:
        return json.dumps(chave, ensure_ascii=False)

    def _esquecer_antigas(self, con, agora_s):
        con.execute("DELETE FROM login_falhas WHERE ultima < ? AND bloqueado_ate <= ?", (agora_s - self.JANELA, agora_s))

    def espera(self, *chaves) -> int:
        agora_s = self._relogio()
        textos = [self._texto(c) for c in chaves]
        with self.banco.conexao() as con:
            linhas_ = con.execute(
                f"SELECT ultima, bloqueado_ate FROM login_falhas WHERE chave IN ({','.join('?' * len(textos))})",
                textos).fetchall()
        restante = 0.0
        for r in linhas_:
            if agora_s - r["ultima"] > self.JANELA and agora_s >= r["bloqueado_ate"]:
                continue  # já esquecida
            restante = max(restante, r["bloqueado_ate"] - agora_s)
        return int(restante + 0.999)

    def falhou(self, *chaves):
        agora_s = self._relogio()
        with self.banco.conexao() as con:
            self._esquecer_antigas(con, agora_s)
            for c in chaves:
                # Soma a falha numa só operação (a linha fica travada até o fim), para que tentativas
                # em paralelo não se percam.
                falhas = con.execute(
                    "INSERT INTO login_falhas (chave, falhas, ultima, bloqueado_ate) VALUES (?, 1, ?, 0) "
                    "ON CONFLICT (chave) DO UPDATE SET falhas = login_falhas.falhas + 1, ultima = excluded.ultima "
                    "RETURNING falhas", (self._texto(c), agora_s)).fetchone()[0]
                limite = self.LIMITES[c[0]]
                if falhas >= limite:
                    espera = min(self.ESPERA_BASE * 2 ** min(falhas - limite, 20), self.ESPERA_MAX)
                    con.execute("UPDATE login_falhas SET bloqueado_ate = ? WHERE chave = ?", (agora_s + espera, self._texto(c)))

    def acertou(self, *chaves):
        textos = [self._texto(c) for c in chaves if c[0] != "ip"]
        if not textos:
            return
        with self.banco.conexao() as con:
            con.execute(f"DELETE FROM login_falhas WHERE chave IN ({','.join('?' * len(textos))})", textos)


def ip_do_cliente(endereco_direto: str, cabecalhos, modo_proxy: str | None) -> str:
    """O IP de quem está usando o app.

    Sem proxy, é o endereço da conexão. Atrás de um túnel ou proxy na mesma máquina, todas as
    conexões chegam de 127.0.0.1; aí o IP real vem do cabeçalho que o proxy envia. O cabeçalho só é
    aceito quando a conexão vem da própria máquina, para ninguém de fora inventar um IP.
    """
    if not modo_proxy:
        return endereco_direto
    if modo_proxy == "vercel":
        # Na Vercel, a própria plataforma escreve estes cabeçalhos e descarta o que o cliente mandar neles.
        valor = (cabecalhos.get("X-Real-IP") or "").strip()
        if not valor:
            valor = (cabecalhos.get("X-Forwarded-For") or "").split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(valor))
        except ValueError:
            return endereco_direto
    try:
        if not ipaddress.ip_address(endereco_direto).is_loopback:
            return endereco_direto
    except ValueError:
        return endereco_direto
    valor = ""
    if modo_proxy == "cloudflare":
        valor = (cabecalhos.get("CF-Connecting-IP") or "").strip()
    elif modo_proxy == "x-forwarded-for":
        # O último endereço da lista é o que o nosso proxy viu; os anteriores o cliente pode inventar.
        partes = [x.strip() for x in (cabecalhos.get("X-Forwarded-For") or "").split(",") if x.strip()]
        valor = partes[-1] if partes else ""
    try:
        return str(ipaddress.ip_address(valor))
    except ValueError:
        return endereco_direto


# ---------------------------------------------------------------- API

class Api:
    def __init__(self, banco: _BancoBase, limite: LimiteLogin | None = None):
        self.banco = banco
        self.limite = limite or LimiteLoginBanco(banco)
        self.rotas = []
        r = self._rota
        r("POST", r"/api/login", self.login, publica=True)
        # Estas três funcionam mesmo com a senha temporária; o resto exige trocá-la antes.
        r("POST", r"/api/logout", self.logout, com_senha_temporaria=True)
        r("GET", r"/api/eu", self.eu, com_senha_temporaria=True)
        r("POST", r"/api/eu/senha", self.trocar_senha, com_senha_temporaria=True)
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
        # treino (prática de kana, vocabulário e partículas)
        r("POST", r"/api/treino", self.registrar_treino, aluno=True)
        r("GET", r"/api/treino/meu", self.meu_treino, aluno=True)
        r("GET", r"/api/treino/turmas/(\d+)", self.treino_turma, professor=True)
        r("GET", r"/api/treino/alunos/(\d+)", self.treino_aluno, professor=True)

    def _rota(self, metodo, padrao, funcao, publica=False, professor=False, aluno=False, com_senha_temporaria=False):
        self.rotas.append((metodo, re.compile(padrao + r"/?$"), funcao, publica, professor, aluno, com_senha_temporaria))

    def tratar(self, metodo: str, caminho: str, dados: dict, token: str | None, ip: str):
        casou_caminho = False
        for m, padrao, funcao, publica, professor, aluno, com_senha_temporaria in self.rotas:
            achou = padrao.match(caminho)
            if not achou:
                continue
            casou_caminho = True
            if m != metodo:
                continue
            usuario = None if publica else self.autenticar(token)
            if usuario and usuario["trocar_senha"] and not com_senha_temporaria:
                raise ErroApi(403, "Troque a senha temporária antes de continuar.", codigo="trocar_senha")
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
        chaves = self.limite.chaves(ip, usuario)
        espera = self.limite.espera(*chaves)
        if espera:
            minutos = (espera + 59) // 60
            quando = "1 minuto" if minutos <= 1 else f"{minutos} minutos"
            raise ErroApi(429, f"Muitas tentativas erradas. Espere {quando} e tente de novo.")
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
                "SELECT id, nome, usuario, trocar_senha, criado_em FROM usuarios WHERE papel = 'aluno' ORDER BY LOWER(nome)"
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
                con.execute("INSERT INTO turma_alunos (turma_id, aluno_id) VALUES (?,?) ON CONFLICT DO NOTHING", (turma_id, novo_id))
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
                    "FROM turmas t ORDER BY LOWER(t.nome)"
                ))
            else:
                turmas = linhas(con.execute(
                    "SELECT t.id, t.nome, t.descricao, t.link_aula, t.link_chat FROM turmas t "
                    "JOIN turma_alunos ta ON ta.turma_id = t.id WHERE ta.aluno_id = ? ORDER BY LOWER(t.nome)",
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
            novo_id = con.execute(
                "INSERT INTO turmas (nome, descricao, link_aula, link_chat, criado_em) VALUES (?,?,?,?,?) RETURNING id",
                (d["nome"], d["descricao"], d["link_aula"], d["link_chat"], iso(agora())),
            ).fetchone()[0]
            return {"turma": self._turma(con, novo_id)}

    def ver_turma(self, u, dados, turma_id):
        with self.banco.conexao() as con:
            turma = self._turma(con, turma_id)
            turma["alunos"] = linhas(con.execute(
                "SELECT u.id, u.nome, u.usuario FROM turma_alunos ta JOIN usuarios u ON u.id = ta.aluno_id "
                "WHERE ta.turma_id = ? ORDER BY LOWER(u.nome)", (turma_id,)))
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
                "WHERE ta.turma_id = ? ORDER BY LOWER(u.nome)", (turma_id,)))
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
                criadas.append(con.execute(
                    "INSERT INTO aulas (turma_id, inicio, duracao_min, titulo, licao, link_aula, observacoes) "
                    "VALUES (?,?,?,?,?,?,?) RETURNING id",
                    (d["turma_id"], iso(inicio + timedelta(weeks=i)), d["duracao_min"], d["titulo"],
                     d["licao"], d["link_aula"], d["observacoes"]),
                ).fetchone()[0])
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
            novo_id = con.execute(
                "INSERT INTO atividades (turma_id, tipo, titulo, descricao, licao, prazo, nota_maxima, link_material, criado_em) "
                "VALUES (?,?,?,?,?,?,?,?,?) RETURNING id",
                (d["turma_id"], d["tipo"], d["titulo"], d["descricao"], d["licao"], d["prazo"],
                 d["nota_maxima"], d["link_material"], iso(agora())),
            ).fetchone()[0]
            con.executemany("INSERT INTO atividade_alunos (atividade_id, aluno_id) VALUES (?,?)",
                            [(novo_id, a) for a in d["so_alunos"]])
            return {"atividade": self._atividade(con, novo_id)}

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
                "WHERE ta.turma_id = ? ORDER BY LOWER(u.nome)", (a["turma_id"],)))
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


    # ---- treino

    def _resposta_treino(self, r, hoje) -> dict:
        if not isinstance(r, dict):
            raise ErroApi(400, "Cada resposta do treino precisa ser um objeto.")
        modulo = r.get("modulo")
        if modulo not in MODULOS_TREINO:
            raise ErroApi(400, "Módulo de treino desconhecido.")
        item = r.get("item")
        if not isinstance(item, str) or not RE_ITEM_TREINO[modulo].match(item):
            raise ErroApi(400, "Item de treino inválido.")
        resultado = r.get("resultado")
        if resultado not in RESULTADOS_TREINO:
            raise ErroApi(400, "O resultado deve ser certo, quase ou errado.")
        licao = inteiro(r, "licao", minimo=1, maximo=50) if modulo == "vocab" else None
        if modulo == "vocab" and licao is None:
            raise ErroApi(400, "Informe a lição da palavra.")
        caixa = inteiro(r, "caixa", minimo=1, maximo=5, opcional=False)
        dia = r.get("dia")
        if not isinstance(dia, str) or not RE_DIA.match(dia):
            raise ErroApi(400, "Dia do treino inválido.")
        try:
            d = datetime.strptime(dia, "%Y-%m-%d").date()
        except ValueError:
            raise ErroApi(400, "Dia do treino inválido.")
        # O dia vem do aparelho (fuso do aluno). Aceita respostas guardadas offline por até 30 dias.
        if not (hoje - timedelta(days=30) <= d <= hoje + timedelta(days=1)):
            raise ErroApi(400, "Dia do treino fora do intervalo aceito.")
        return {"item": item, "modulo": modulo, "licao": licao, "resultado": resultado, "caixa": caixa, "dia": dia}

    def registrar_treino(self, u, dados):
        lote = dados.get("lote")
        if not isinstance(lote, str) or not RE_LOTE.match(lote):
            raise ErroApi(400, "Lote de treino inválido.")
        respostas = dados.get("respostas")
        if not isinstance(respostas, list) or not respostas:
            raise ErroApi(400, "Envie a lista de respostas do treino.")
        if len(respostas) > TREINO_LOTE_MAX:
            raise ErroApi(400, f"Envie no máximo {TREINO_LOTE_MAX} respostas por vez.")
        agora_dt = agora()
        respostas = [self._resposta_treino(r, agora_dt.date()) for r in respostas]
        quando = iso(agora_dt)
        with self.banco.conexao() as con:
            if con.execute("SELECT 1 FROM treino_lotes WHERE aluno_id = ? AND lote = ?", (u["id"], lote)).fetchone():
                return {"ok": True, "repetido": True}
            con.execute("INSERT INTO treino_lotes (aluno_id, lote, recebido_em) VALUES (?,?,?)", (u["id"], lote, quando))
            con.execute("DELETE FROM treino_lotes WHERE recebido_em < ?", (iso(agora_dt - timedelta(days=60)),))
            for r in respostas:
                certo = int(r["resultado"] == "certo")
                quase = int(r["resultado"] == "quase")
                errado = int(r["resultado"] == "errado")
                con.execute(
                    "INSERT INTO treino_itens (aluno_id, item, modulo, licao, caixa, acertos, quase, erros, ultima_em) "
                    "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (aluno_id, item) DO UPDATE SET "
                    "modulo = excluded.modulo, licao = excluded.licao, caixa = excluded.caixa, "
                    "acertos = treino_itens.acertos + excluded.acertos, quase = treino_itens.quase + excluded.quase, "
                    "erros = treino_itens.erros + excluded.erros, "
                    "ultima_em = excluded.ultima_em",
                    (u["id"], r["item"], r["modulo"], r["licao"], r["caixa"], certo, quase, errado, quando),
                )
                con.execute(
                    "INSERT INTO treino_dias (aluno_id, dia, revisoes, acertos) VALUES (?,?,1,?) "
                    "ON CONFLICT (aluno_id, dia) DO UPDATE SET revisoes = treino_dias.revisoes + 1, "
                    "acertos = treino_dias.acertos + excluded.acertos",
                    (u["id"], r["dia"], certo),
                )
        return {"ok": True, "recebidas": len(respostas)}

    def meu_treino(self, u, dados):
        with self.banco.conexao() as con:
            itens = con.execute("SELECT item, caixa, acertos, quase, erros FROM treino_itens WHERE aluno_id = ?", (u["id"],)).fetchall()
        return {
            "caixas": {r["item"]: r["caixa"] for r in itens},
            "revisoes": sum(r["acertos"] + r["quase"] + r["erros"] for r in itens),
            "acertos": sum(r["acertos"] for r in itens),
        }

    @staticmethod
    def _grupo_treino(modulo, licao) -> str:
        if modulo == "vocab":
            return str(licao)
        return "kana" if modulo == "kana" else "particulas"

    def _resumo_treino(self, con, aluno_ids: list[int]) -> dict[int, dict]:
        """Por aluno: totais, frequência e números por lição (vocabulário), kana e partículas."""
        resumo = {a: {"ultima_em": None, "revisoes": 0, "acertos": 0, "quase": 0, "erros": 0,
                      "dias_7": 0, "dias_30": 0, "revisoes_7": 0, "grupos": {}} for a in aluno_ids}
        if not aluno_ids:
            return resumo
        marcas = ",".join("?" * len(aluno_ids))
        for r in con.execute(
                f"SELECT aluno_id, modulo, licao, COUNT(*) AS vistos, SUM(CASE WHEN caixa >= {DOMINADO_CAIXA} THEN 1 ELSE 0 END) AS dominados, "
                f"SUM(acertos) AS acertos, SUM(quase) AS quase, SUM(erros) AS erros, MAX(ultima_em) AS ultima_em "
                f"FROM treino_itens WHERE aluno_id IN ({marcas}) GROUP BY aluno_id, modulo, licao", aluno_ids):
            a = resumo[r["aluno_id"]]
            g = a["grupos"].setdefault(self._grupo_treino(r["modulo"], r["licao"]),
                                       {"vistos": 0, "dominados": 0, "acertos": 0, "quase": 0, "erros": 0})
            for k in ("vistos", "dominados", "acertos", "quase", "erros"):
                g[k] += r[k] or 0
            for k in ("acertos", "quase", "erros"):
                a[k] += r[k] or 0
            if not a["ultima_em"] or r["ultima_em"] > a["ultima_em"]:
                a["ultima_em"] = r["ultima_em"]
        for a in resumo.values():
            a["revisoes"] = a["acertos"] + a["quase"] + a["erros"]
        hoje = agora().date()
        de7, de30 = (hoje - timedelta(days=6)).isoformat(), (hoje - timedelta(days=29)).isoformat()
        for r in con.execute(
                f"SELECT aluno_id, SUM(CASE WHEN dia >= ? THEN 1 ELSE 0 END) AS d7, "
                f"SUM(CASE WHEN dia >= ? THEN 1 ELSE 0 END) AS d30, "
                f"SUM(CASE WHEN dia >= ? THEN revisoes ELSE 0 END) AS r7 "
                f"FROM treino_dias WHERE aluno_id IN ({marcas}) GROUP BY aluno_id", [de7, de30, de7, *aluno_ids]):
            a = resumo[r["aluno_id"]]
            a["dias_7"], a["dias_30"], a["revisoes_7"] = r["d7"] or 0, r["d30"] or 0, r["r7"] or 0
        return resumo

    def treino_turma(self, u, dados, turma_id):
        with self.banco.conexao() as con:
            turma = self._turma(con, turma_id)
            alunos = linhas(con.execute(
                "SELECT u.id, u.nome, u.usuario FROM turma_alunos ta JOIN usuarios u ON u.id = ta.aluno_id "
                "WHERE ta.turma_id = ? ORDER BY LOWER(u.nome)", (turma_id,)))
            ids_ = [a["id"] for a in alunos]
            resumo = self._resumo_treino(con, ids_)
            mais_erradas = []
            if ids_:
                marcas = ",".join("?" * len(ids_))
                mais_erradas = linhas(con.execute(
                    f"SELECT item, MAX(modulo) AS modulo, MAX(licao) AS licao, SUM(erros) AS erros, SUM(quase) AS quase, SUM(acertos) AS acertos, "
                    f"COUNT(DISTINCT CASE WHEN erros > 0 THEN aluno_id END) AS alunos "
                    f"FROM treino_itens WHERE aluno_id IN ({marcas}) GROUP BY item HAVING SUM(erros) > 0 "
                    f"ORDER BY SUM(erros) DESC, SUM(quase) DESC, item LIMIT 15", ids_))
        for a in alunos:
            a["treino"] = resumo[a["id"]]
        return {"turma": {"id": turma["id"], "nome": turma["nome"]}, "alunos": alunos, "mais_erradas": mais_erradas}

    def treino_aluno(self, u, dados, aluno_id):
        with self.banco.conexao() as con:
            self._aluno_existe(con, aluno_id)
            aluno = dict(con.execute("SELECT id, nome, usuario FROM usuarios WHERE id = ?", (aluno_id,)).fetchone())
            aluno["turmas"] = linhas(con.execute(
                "SELECT t.id, t.nome FROM turma_alunos ta JOIN turmas t ON t.id = ta.turma_id "
                "WHERE ta.aluno_id = ? ORDER BY LOWER(t.nome)", (aluno_id,)))
            resumo = self._resumo_treino(con, [aluno_id])[aluno_id]
            mais_erradas = linhas(con.execute(
                "SELECT item, modulo, licao, caixa, acertos, quase, erros, ultima_em FROM treino_itens "
                "WHERE aluno_id = ? AND (erros > 0 OR quase > 0) "
                "ORDER BY erros DESC, quase DESC, acertos ASC, item LIMIT 20", (aluno_id,)))
            desde = (agora().date() - timedelta(days=29)).isoformat()
            dias = linhas(con.execute(
                "SELECT dia, revisoes, acertos FROM treino_dias WHERE aluno_id = ? AND dia >= ? ORDER BY dia",
                (aluno_id, desde)))
        return {"aluno": aluno, "treino": resumo, "mais_erradas": mais_erradas, "dias": dias}


# ---------------------------------------------------------------- HTTP

# Cabeçalhos de proteção das páginas. O app usa scripts e estilos no próprio HTML, daí o 'unsafe-inline';
# o resto fecha o que dá: só fala com o próprio servidor, não abre dentro de outro site e não envia o
# endereço da página para links externos (como o da aula ou do Discord).
CABECALHOS_PAGINA = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
        "object-src 'none'"
    ),
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


class Manipulador(BaseHTTPRequestHandler):
    api: Api = None  # type: ignore[assignment]
    origens: list[str] = ["*"]
    modo_proxy: str | None = None
    server_version = "Nihongo"
    sys_version = ""
    # Fecha conexões paradas (cliente lento ou que não termina de enviar o pedido).
    timeout = TEMPO_LIMITE_CONEXAO

    def ip_cliente(self) -> str:
        return ip_do_cliente(self.client_address[0], self.headers, self.modo_proxy)

    def obter_api(self) -> Api:
        return self.api

    def caminho_api(self) -> str:
        return urlsplit(self.path).path

    def log_message(self, formato, *args):
        ip = self.ip_cliente() if getattr(self, "headers", None) is not None else self.client_address[0]
        sys.stderr.write("%s - %s\n" % (ip, formato % args))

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
        self.send_header("Referrer-Policy", "no-referrer")
        self._cors()
        self.end_headers()
        self.wfile.write(dados)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _api(self, metodo):
        try:
            caminho = self.caminho_api()
            dados = {}
            try:
                tamanho = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                tamanho = -1
            if tamanho < 0:
                self.close_connection = True
                raise ErroApi(400, "Tamanho do envio inválido.")
            if tamanho > CORPO_MAX:
                self.close_connection = True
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
            resposta = self.obter_api().tratar(metodo, caminho, dados, token, self.ip_cliente())
            self._json(200, resposta)
        except ErroApi as e:
            corpo = {"erro": e.mensagem}
            if e.codigo:
                corpo["codigo"] = e.codigo
            self._json(e.status, corpo)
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
        for nome, valor in CABECALHOS_PAGINA.items():
            self.send_header(nome, valor)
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


class ServidorNihongo(ThreadingHTTPServer):
    """ThreadingHTTPServer com um teto de conexões abertas ao mesmo tempo."""

    daemon_threads = True

    def __init__(self, endereco, manipulador, conexoes_max=CONEXOES_MAX):
        self._vagas = threading.BoundedSemaphore(conexoes_max)
        super().__init__(endereco, manipulador)

    def process_request(self, request, client_address):
        if not self._vagas.acquire(blocking=False):
            # Lotado: recusa em vez de abrir mais uma thread.
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._vagas.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._vagas.release()


def criar_servidor(banco: Banco, host: str, porta: int, origens: list[str], modo_proxy: str | None = None,
                   conexoes_max: int = CONEXOES_MAX) -> ThreadingHTTPServer:
    if modo_proxy not in (None, *MODOS_PROXY):
        raise ValueError(f"modo de proxy desconhecido: {modo_proxy}")
    classe = type("ManipuladorNihongo", (Manipulador,), {"api": Api(banco), "origens": origens, "modo_proxy": modo_proxy})
    return ServidorNihongo((host, porta), classe, conexoes_max)


def endereco_local(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ---------------------------------------------------------------- linha de comando

def sql_professor(nome: str, usuario: str, senha: str) -> str:
    """SQL que cria as tabelas (se ainda não existirem) e um professor no Postgres.

    Só a versão protegida da senha (PBKDF2) entra no SQL; a senha em si não sai do computador.
    """
    usuario = usuario.strip().lower()
    if not RE_USUARIO.match(usuario):
        raise ErroApi(400, "O usuário deve ter de 3 a 32 caracteres: letras minúsculas, números, ponto, hífen ou sublinhado.")
    if not nome.strip():
        raise ErroApi(400, "Preencha o nome.")
    valida_senha(senha)

    def lit(v: str) -> str:
        return "'" + v.replace("'", "''") + "'"

    comandos = esquema_postgres() + [
        "INSERT INTO usuarios (papel, nome, usuario, senha_hash, trocar_senha, criado_em) VALUES "
        f"('professor', {lit(nome.strip())}, {lit(usuario)}, {lit(hash_senha(senha))}, 0, {lit(iso(agora()))})"
    ]
    return "-- Cole no editor SQL do banco (Neon ou Supabase) e rode uma vez.\n" + ";\n".join(comandos) + ";"


def main(argv=None):
    p = argparse.ArgumentParser(description="Servidor do Nihongo (login, turmas, atividades, notas e cronograma).")
    p.add_argument("--banco", default=str(BANCO_PADRAO),
                   help="arquivo SQLite (padrão: server/nihongo.db) ou endereço postgresql://… (precisa do psycopg)")
    p.add_argument("--host", default="127.0.0.1", help="endereço (use 0.0.0.0 para aceitar a rede)")
    p.add_argument("--porta", type=int, default=8000)
    p.add_argument("--origens", default="*",
                   help="origens permitidas para o app .exe/arquivo, separadas por vírgula (padrão: *)")
    p.add_argument("--proxy", choices=MODOS_PROXY, default=None,
                   help="use quando o servidor estiver atrás de um túnel ou proxy na mesma máquina: "
                        "'cloudflare' (Cloudflare Tunnel) lê o IP real de CF-Connecting-IP; "
                        "'x-forwarded-for' (Caddy, nginx) lê o último endereço de X-Forwarded-For")
    sub = p.add_subparsers(dest="comando")

    c = sub.add_parser("criar-professor", help="cria uma conta de professor")
    c.add_argument("--usuario", required=True)
    c.add_argument("--nome", required=True)
    c.add_argument("--senha", help="senha (se omitida, é pedida no terminal)")

    a = sub.add_parser("senha-professor", help="troca a senha de um professor")
    a.add_argument("--usuario", required=True)
    a.add_argument("--senha", help="nova senha (se omitida, é pedida no terminal)")

    q = sub.add_parser("sql-professor",
                       help="mostra o SQL que cria um professor no Postgres (para colar no editor SQL do Neon ou do Supabase)")
    q.add_argument("--usuario", required=True)
    q.add_argument("--nome", required=True)
    q.add_argument("--senha", help="senha (se omitida, é pedida no terminal)")

    args = p.parse_args(argv)

    def pedir_senha(dada):
        if dada:
            return dada
        s1 = getpass.getpass("Senha (mínimo 8 caracteres): ")
        s2 = getpass.getpass("Repita a senha: ")
        if s1 != s2:
            sys.exit("As senhas não conferem.")
        return s1

    if args.comando == "sql-professor":
        try:
            print(sql_professor(args.nome, args.usuario, pedir_senha(args.senha)))
        except ErroApi as e:
            sys.exit(e.mensagem)
        return

    try:
        banco = abrir_banco(args.banco)
    except RuntimeError as e:
        sys.exit(str(e))
    try:
        if args.comando == "criar-professor":
            banco.criar_usuario("professor", args.nome, args.usuario, pedir_senha(args.senha))
            print(f"Professor '{args.usuario.lower()}' criado em {'Postgres' if banco.postgres else args.banco}.")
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
    servidor = criar_servidor(banco, args.host, args.porta, origens, args.proxy)
    if not endereco_local(args.host):
        print("Aviso: o servidor está aceitando conexões de outras máquinas, sem HTTPS. Use só na rede local.\n"
              "  Para os alunos entrarem pela internet, deixe o --host padrão (127.0.0.1) e use um túnel ou proxy\n"
              "  com HTTPS na frente (veja 'Abrir para os alunos pela internet' no README).")
        if args.proxy:
            print("Aviso: com --proxy, o IP real só é lido de conexões vindas da própria máquina.")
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
