"""Login com usuário e senha (necessário porque o app fica exposto na internet via Tailscale Funnel).

Credenciais em ~/.consultareferencias/acesso.json (usuário + hash PBKDF2), definidas com
`iniciar_acesso.bat` (python -m app.acesso). Enquanto não existir, vale o usuário "admin" com a
senha de ~/.consultareferencias/senha.txt. Acessos locais diretos (localhost, sem proxy) não pedem login.
"""
import hashlib
import hmac
import json
import secrets
import time
from html import escape

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.db import DATA_DIR
from app.web import PREFIXO

COOKIE = "sessao"
ANO = 60 * 60 * 24 * 365
_falhas: list[float] = []  # instantes das tentativas erradas (limite global: 5 por minuto)


def senha() -> str:
    arq = DATA_DIR / "senha.txt"
    if not arq.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        arq.write_text(secrets.token_urlsafe(9), encoding="utf-8")
    return arq.read_text(encoding="utf-8").strip()


ACESSO = DATA_DIR / "acesso.json"
ITERACOES = 240_000


def hash_senha(senha_txt: str, sal: str, iteracoes: int = ITERACOES) -> str:
    return hashlib.pbkdf2_hmac("sha256", senha_txt.encode(), bytes.fromhex(sal), iteracoes).hex()


def _credenciais() -> dict:
    if ACESSO.exists():
        return json.loads(ACESSO.read_text(encoding="utf-8"))
    return {}


def verificar(usuario: str, senha_txt: str) -> bool:
    c = _credenciais()
    if c:
        ok_user = hmac.compare_digest(usuario.strip().lower(), c["usuario"].lower())
        ok_senha = hmac.compare_digest(hash_senha(senha_txt, c["sal"], c.get("iteracoes", ITERACOES)), c["hash"])
        return ok_user and ok_senha
    return hmac.compare_digest(usuario.strip().lower(), "admin") and hmac.compare_digest(senha_txt, senha())


def _token() -> str:
    """Muda quando a senha muda: trocar a senha desloga todos os aparelhos."""
    chave = _credenciais().get("hash") or senha()
    return hmac.new(chave.encode(), b"consulta-referencias-v2", hashlib.sha256).hexdigest()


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
<form method="post" action="{PREFIXO}/login"><h1>Consulta Referências</h1>{msg}
<input name="usuario" placeholder="Usuário" autocomplete="username" autocapitalize="none" autofocus required>
<input type="password" name="senha" placeholder="Senha" autocomplete="current-password" required>
<input type="hidden" name="destino" value="{escape(destino)}"><button>Entrar</button></form></body></html>""")


async def middleware(request: Request, call_next):
    if request.url.path == "/login":
        if request.method == "POST":
            form = await request.form()
            agora = time.time()
            _falhas[:] = [t for t in _falhas if agora - t < 60]
            if len(_falhas) >= 5:
                return _pagina("Muitas tentativas. Aguarde 1 minuto.")
            if verificar(str(form.get("usuario", "")), str(form.get("senha", ""))):
                destino = str(form.get("destino", PREFIXO + "/"))
                destino = destino if destino.startswith(PREFIXO + "/") else PREFIXO + "/"
                resp = RedirectResponse(destino, status_code=303)
                resp.set_cookie(COOKIE, _token(), max_age=ANO, httponly=True, samesite="lax",
                                secure=request.headers.get("x-forwarded-proto") == "https")
                return resp
            _falhas.append(agora)
            return _pagina("Usuário ou senha incorretos.")
        return _pagina()
    if autenticado(request):
        return await call_next(request)
    if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        return RedirectResponse(PREFIXO + "/login", status_code=303)
    return HTMLResponse("Não autorizado", status_code=401)


if not ACESSO.exists():
    senha()  # garante a senha provisória (usuário "admin") até definir usuário e senha
