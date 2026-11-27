"""Senha de acesso (necessária porque o app pode ficar exposto na internet via Tailscale Funnel).

A senha fica em ~/.consultareferencias/senha.txt (criada na primeira execução).
Acessos locais diretos (localhost, sem proxy) não pedem senha.
"""
import hashlib
import hmac
import secrets
import time
from html import escape

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db import DATA_DIR

COOKIE = "sessao"
ANO = 60 * 60 * 24 * 365
_falhas: list[float] = []  # instantes das tentativas erradas (limite global: 5 por minuto)


def senha() -> str:
    arq = DATA_DIR / "senha.txt"
    if not arq.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        arq.write_text(secrets.token_urlsafe(9), encoding="utf-8")
    return arq.read_text(encoding="utf-8").strip()


def _token() -> str:
    return hmac.new(senha().encode(), b"consulta-referencias-v1", hashlib.sha256).hexdigest()


def local_direto(request: Request) -> bool:
    """Conexão do próprio PC sem passar por proxy (o Funnel/Serve manda X-Forwarded-For)."""
    return (request.client and request.client.host in ("127.0.0.1", "::1")
            and "x-forwarded-for" not in request.headers)


def autenticado(request: Request) -> bool:
    return local_direto(request) or hmac.compare_digest(request.cookies.get(COOKIE, ""), _token())


def _pagina(erro: str = "", destino: str = "/") -> HTMLResponse:
    msg = f'<p style="color:#b00020">{escape(erro)}</p>' if erro else ""
    return HTMLResponse(f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Entrar</title>
<style>body{{font-family:system-ui,sans-serif;background:#f4f6f9;display:grid;place-items:center;height:100vh;margin:0}}
form{{background:#fff;padding:28px;border-radius:10px;box-shadow:0 2px 12px #0002;width:min(320px,90vw)}}
h1{{font-size:18px;color:#1f4e79;margin:0 0 14px}}input,button{{width:100%;padding:10px;font-size:16px;box-sizing:border-box;margin-top:8px}}
button{{background:#1f4e79;color:#fff;border:0;border-radius:6px}}</style></head><body>
<form method="post" action="/login"><h1>Consulta Referências</h1>{msg}
<input type="password" name="senha" placeholder="Senha" autofocus required>
<input type="hidden" name="destino" value="{escape(destino)}"><button>Entrar</button></form></body></html>""")


async def middleware(request: Request, call_next):
    if request.url.path == "/login":
        if request.method == "POST":
            form = await request.form()
            agora = time.time()
            _falhas[:] = [t for t in _falhas if agora - t < 60]
            if len(_falhas) >= 5:
                return _pagina("Muitas tentativas. Aguarde 1 minuto.")
            if hmac.compare_digest(str(form.get("senha", "")), senha()):
                destino = str(form.get("destino", "/"))
                destino = destino if destino.startswith("/") and not destino.startswith("//") else "/"
                resp = RedirectResponse(destino, status_code=303)
                resp.set_cookie(COOKIE, _token(), max_age=ANO, httponly=True, samesite="lax",
                                secure=request.headers.get("x-forwarded-proto") == "https")
                return resp
            _falhas.append(agora)
            return _pagina("Senha incorreta.")
        return _pagina()
    if autenticado(request):
        return await call_next(request)
    if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        return RedirectResponse("/login", status_code=303)
    return HTMLResponse("Não autorizado", status_code=401)


senha()  # garante que o arquivo da senha exista desde a inicialização
