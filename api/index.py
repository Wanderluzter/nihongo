"""API do Nihongo na Vercel (função Python).

A Vercel serve a pasta www/ como site estático e manda tudo o que começa com /api/ para esta função
(veja vercel.json). A função reaproveita o servidor de server/servidor.py, com os dados num banco
Postgres cujo endereço vem da variável de ambiente DATABASE_URL (ou POSTGRES_URL, que a integração
do Neon na Vercel cria sozinha).
"""
import os
import sys
import threading
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

import servidor  # noqa: E402

_api = None
_trava = threading.Lock()


def endereco_banco() -> str:
    return (os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or "").strip()


def obter_api() -> servidor.Api:
    """Abre o banco no primeiro pedido (e cria as tabelas, se faltarem); depois reaproveita."""
    global _api
    if _api is not None:
        return _api
    with _trava:
        if _api is None:
            url = endereco_banco()
            if not url:
                raise servidor.ErroApi(503, "O banco de dados ainda não foi configurado no servidor (falta DATABASE_URL).")
            try:
                _api = servidor.Api(servidor.BancoPostgres(url))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                raise servidor.ErroApi(503, "Não consegui falar com o banco de dados. Tente de novo em instantes.")
    return _api


class handler(servidor.Manipulador):
    # O site e a API ficam no mesmo endereço, então não há pedidos de outras origens para liberar.
    origens: list = []
    modo_proxy = "vercel"

    def obter_api(self):
        return obter_api()

    def caminho_api(self) -> str:
        partes = urlsplit(self.path)
        caminho = partes.path
        # A regra de vercel.json leva /api/<resto> para /api/index?__caminho=<resto>. Dependendo de como a
        # Vercel entrega o pedido, chega o endereço original ou o reescrito; os dois funcionam.
        if caminho.rstrip("/") in ("/api", "/api/index"):
            resto = parse_qs(partes.query).get("__caminho")
            if resto:
                return "/api/" + resto[0].lstrip("/")
        return caminho

    def _estatico(self, so_cabecalho=False):
        # O site estático é servido pela própria Vercel, a partir de www/.
        self._json(404, {"erro": "Endereço não encontrado."})
