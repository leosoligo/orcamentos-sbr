"""Inicia o servidor sem janela (pythonw), gravando o log em ~/.consultareferencias/servidor.log.

Uso:  pythonw -m app.servidor
"""
import sys

import uvicorn

from app.db import DATA_DIR

PORTA = 8000


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # pythonw não tem console: sem isso o logging do uvicorn falha
    log = open(DATA_DIR / "servidor.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    uvicorn.run("app.main:asgi", host="0.0.0.0", port=PORTA, log_level="warning")


if __name__ == "__main__":
    main()
