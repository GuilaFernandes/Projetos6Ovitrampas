"""Migração e rotação das chaves de criptografia.

    python -m seguranca.rotacionar_chaves --gerar       # cria uma chave nova e a coloca NA FRENTE da lista
    python -m seguranca.rotacionar_chaves --recifrar    # recifra tudo com a chave atual (a primeira da lista)

Rotação sem perder nada, em 3 passos:
 1. `--gerar`: a chave nova entra em primeiro lugar (arquivo `segredos/mfa.key`, uma por linha; ou, se você usa
    `OVITRAMPAS_MFA_KEY`, o comando só mostra o valor "NOVA,ANTIGA" para você colocar na variável).
 2. Reinicie o servidor e rode `--recifrar`: segredos de MFA e dados pessoais passam a usar a chave nova.
 3. Só então apague a chave antiga da lista (antes disso, ela ainda é necessária para ler o que não foi recifrado).

O mesmo `--recifrar` também cifra dado pessoal gravado em claro antes da criptografia de campos existir.
A cadeia de integridade da auditoria aceita as chaves antigas na verificação, então não quebra com a rotação.
"""
from __future__ import annotations

import argparse
import os
import sys

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.engine import Engine

from seguranca import config, cripto, mfa

# Nomes de tabela/coluna vêm SÓ desta lista fixa (nunca de entrada de usuário): por isso os `nosec B608` abaixo.
CAMPOS_CIFRADOS = [("usuarios", "nome"), ("sessoes", "ip"), ("sessoes", "user_agent"), ("auditoria", "ip")]


def cifrar_legado(engine: Engine) -> int:
    """Cifra só o que ainda está em claro (roda na subida do servidor, é idempotente). Devolve quantos campos."""
    n = 0
    with engine.begin() as con:
        for tabela, coluna in CAMPOS_CIFRADOS:
            try:
                linhas = con.execute(text(  # nosec B608
                    f"SELECT id, {coluna} FROM {tabela} WHERE {coluna} IS NOT NULL AND {coluna} != '' AND {coluna} NOT LIKE :p"  # nosec B608
                ), {"p": cripto.PREFIXO + "%"}).fetchall()
            except Exception:  # noqa: BLE001  (tabela ainda não existe em banco novo)
                continue
            for id_, valor in linhas:
                con.execute(text(f"UPDATE {tabela} SET {coluna} = :v WHERE id = :i"), {"v": cripto.cifrar_campo(valor), "i": id_})  # nosec B608
                n += 1
    return n


def recifrar_tudo(engine: Engine) -> dict:
    """Recifra com a chave ATUAL: campos pessoais (inclusive os em claro) e segredos de MFA."""
    campos = 0
    with engine.begin() as con:
        for tabela, coluna in CAMPOS_CIFRADOS:
            linhas = con.execute(text(f"SELECT id, {coluna} FROM {tabela} WHERE {coluna} IS NOT NULL AND {coluna} != ''")).fetchall()  # nosec B608
            for id_, valor in linhas:
                if cripto.precisa_recifrar(valor):
                    novo = cripto.cifrar_campo(cripto.decifrar_campo(valor))
                    con.execute(text(f"UPDATE {tabela} SET {coluna} = :v WHERE id = :i"), {"v": novo, "i": id_})  # nosec B608
                    campos += 1
        segredos = 0
        for id_, cifrado in con.execute(text("SELECT id, mfa_segredo FROM usuarios WHERE mfa_segredo IS NOT NULL")).fetchall():
            claro = mfa.decifrar(cifrado)
            if claro is not None:
                con.execute(text("UPDATE usuarios SET mfa_segredo = :v WHERE id = :i"), {"v": mfa.cifrar(claro), "i": id_})
                segredos += 1
    return {"campos_recifrados": campos, "segredos_mfa_recifrados": segredos}


def gerar_chave_nova() -> str:
    nova = Fernet.generate_key().decode()
    if config.MFA_CHAVE_ENV:
        print("Você usa OVITRAMPAS_MFA_KEY. Troque o valor da variável por (a nova PRIMEIRO, a antiga depois):")
        print(f"{nova},{config.MFA_CHAVE_ENV}")
        return nova
    caminho = config.MFA_ARQUIVO_CHAVE
    antigas = open(caminho, "rb").read().decode().strip() if os.path.exists(caminho) else ""
    if antigas:
        with open(caminho + ".bak", "w", encoding="ascii") as f:  # cópia de segurança do arquivo antigo
            f.write(antigas + "\n")
    with open(caminho, "w", encoding="ascii") as f:
        f.write(nova + "\n" + (antigas + "\n" if antigas else ""))
    try:
        os.chmod(caminho, 0o600)
    except OSError:
        pass
    print(f"Chave nova gravada em primeiro lugar em {caminho} (cópia do arquivo antigo em {caminho}.bak).")
    return nova


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--gerar", action="store_true")
    g.add_argument("--recifrar", action="store_true")
    args = ap.parse_args()
    if args.gerar:
        gerar_chave_nova()
        print("Agora reinicie o servidor, rode --recifrar e só depois remova a chave antiga.")
        return 0
    from seguranca import models as _m  # noqa: F401
    from shared.database import engine

    print(recifrar_tudo(engine))
    print("Pronto. Se a lista tem uma chave antiga, já pode removê-la.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
