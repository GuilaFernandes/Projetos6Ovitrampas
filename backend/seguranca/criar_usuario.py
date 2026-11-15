"""Cria um usuário pela linha de comando -- é assim que nasce o PRIMEIRO administrador
(o sistema não traz nenhum login/senha padrão).

    python -m seguranca.criar_usuario --username bruno --nome "Bruno Vilar" --papel admin

A senha é pedida no terminal (não aparece na tela nem no histórico do shell). Pra
automação: `--senha-stdin` lê a senha da entrada padrão.
"""
import argparse
import getpass
import sys

from seguranca import models as _modelos  # noqa: F401  (registra as tabelas)
from seguranca import service
from seguranca.permissoes import PAPEIS
from shared.ajustes_schema import aplicar_ajustes_de_schema
from shared.database import Base, SessionLocal, engine


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Cria um usuário do sistema de ovitrampas.")
    ap.add_argument("--username", required=True)
    ap.add_argument("--nome", required=True)
    ap.add_argument("--papel", required=True, choices=PAPEIS)
    ap.add_argument("--distrito-id", type=int, default=None, help="só pra supervisor: restringe a um distrito")
    ap.add_argument("--senha-stdin", action="store_true", help="lê a senha da entrada padrão (automação)")
    ap.add_argument("--exigir-troca", action="store_true", help="obriga trocar a senha no primeiro acesso")
    args = ap.parse_args(argv)

    if args.senha_stdin:
        # lstrip do BOM: o PowerShell do Windows acrescenta "﻿" ao redirecionar texto pra um
        # programa, e ele viraria parte da senha (ninguém conseguiria entrar digitando-a).
        senha = sys.stdin.readline().rstrip("\r\n").lstrip("﻿")
    else:
        senha = getpass.getpass("Senha: ")
        if senha != getpass.getpass("Repita a senha: "):
            print("As senhas não conferem.", file=sys.stderr)
            return 1

    Base.metadata.create_all(bind=engine)
    aplicar_ajustes_de_schema(engine)  # banco antigo: acrescenta as colunas novas (ex.: 2ª etapa) antes de gravar
    db = SessionLocal()
    try:
        usuario = service.criar_usuario(
            db, args.username, args.nome, args.papel, senha,
            distrito_id=args.distrito_id, troca_senha_obrigatoria=args.exigir_troca,
        )
        # lê os campos AGORA: depois do commit/close o objeto fica "expirado" e solta DetachedInstanceError
        criado = {"id": usuario.id, "username": usuario.username, "papel": usuario.papel}
        service.registrar_auditoria(db, "usuario_criado", username="(linha de comando)", entidade="usuario",
                                    entidade_id=criado["id"], detalhe={"username": criado["username"], "papel": criado["papel"]})
    except service.ErroNegocio as exc:
        print(f"Erro: {exc.mensagem}", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"Usuário '{criado['username']}' criado com o perfil '{criado['papel']}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
