"""Define o usuário e a senha de acesso ao app (pergunta no terminal; a senha não aparece).

Uso:  python -m app.acesso      (ou dê dois cliques em iniciar_acesso.bat)
"""
import getpass
import json
import secrets

from app.auth import ACESSO, ITERACOES, hash_senha
from app.db import DATA_DIR


def main():
    print("Consulta Referências — definir usuário e senha de acesso\n")
    usuario = input("Usuário: ").strip()
    if not usuario:
        print("Usuário vazio. Nada foi alterado.")
        return
    while True:
        s1 = getpass.getpass("Senha (mín. 8 caracteres): ")
        if len(s1) < 8:
            print("Senha curta demais.")
            continue
        if s1 != getpass.getpass("Repita a senha: "):
            print("As senhas não conferem.")
            continue
        break
    sal = secrets.token_hex(16)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ACESSO.write_text(json.dumps(dict(usuario=usuario, sal=sal, iteracoes=ITERACOES,
                                      hash=hash_senha(s1, sal)), indent=2), encoding="utf-8")
    antiga = DATA_DIR / "senha.txt"
    if antiga.exists():
        antiga.unlink()
    print(f"\nPronto. Usuário '{usuario}' salvo em {ACESSO}.")
    print("Todos os aparelhos precisarão entrar de novo (o servidor lê o arquivo na hora, não precisa reiniciar).")


if __name__ == "__main__":
    main()
