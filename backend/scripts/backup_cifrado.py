"""Backup CIFRADO do banco (cópia consistente mesmo com o servidor no ar).

    python scripts/backup_cifrado.py --gerar-chave                       # gera a chave (guarde-a FORA do servidor)
    set OVITRAMPAS_BACKUP_KEY=<chave>
    python scripts/backup_cifrado.py                                     # cria backups/ovitrampas-AAAAMMDD-HHMMSS.db.enc
    python scripts/backup_cifrado.py --restaurar backups/X.db.enc --saida restaurado.db

Usa a API de backup do SQLite (não é um copy do arquivo: não pega o banco "pela metade") e Fernet
(AES-128-CBC + HMAC-SHA256). Sem a chave o arquivo é ilegível; sem o arquivo da chave do MFA
(backend/segredos/mfa.key ou OVITRAMPAS_MFA_KEY) o backup restaura, mas ninguém passa na 2ª etapa
(o admin teria de redefinir o MFA de todos) -- guarde as DUAS chaves, longe do servidor.
"""
import argparse
import os
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

RAIZ = Path(__file__).resolve().parent.parent


def _chave() -> Fernet:
    chave = os.getenv("OVITRAMPAS_BACKUP_KEY", "").strip()
    if not chave:
        sys.exit("Defina OVITRAMPAS_BACKUP_KEY (gere uma com --gerar-chave).")
    try:
        return Fernet(chave.encode())
    except ValueError:
        sys.exit("OVITRAMPAS_BACKUP_KEY inválida.")


def _caminho_do_banco() -> Path:
    url = os.getenv("OVITRAMPAS_DB_URL", "sqlite:///./ovitrampas.db")
    if not url.startswith("sqlite:///"):
        sys.exit("Este script cobre só SQLite. Para PostgreSQL use pg_dump + cifra do seu provedor.")
    caminho = Path(url.removeprefix("sqlite:///"))
    return caminho if caminho.is_absolute() else RAIZ / caminho


def criar(destino_dir: Path) -> Path:
    fernet = _chave()
    origem = _caminho_do_banco()
    if not origem.exists():
        sys.exit(f"Banco não encontrado: {origem}")
    destino_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "copia.db"
        src, dst = sqlite3.connect(origem), sqlite3.connect(copia)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        cifrado = fernet.encrypt(copia.read_bytes())
    saida = destino_dir / f"ovitrampas-{datetime.now():%Y%m%d-%H%M%S}.db.enc"
    saida.write_bytes(cifrado)
    return saida


def restaurar(arquivo: Path, saida: Path) -> None:
    if saida.exists():
        sys.exit(f"{saida} já existe: não sobrescrevo. Escolha outro nome.")
    try:
        saida.write_bytes(_chave().decrypt(arquivo.read_bytes()))
    except InvalidToken:
        sys.exit("Chave errada ou arquivo corrompido/adulterado.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gerar-chave", action="store_true")
    ap.add_argument("--destino", type=Path, default=RAIZ / "backups")
    ap.add_argument("--restaurar", type=Path)
    ap.add_argument("--saida", type=Path)
    args = ap.parse_args()
    if args.gerar_chave:
        print(Fernet.generate_key().decode())
    elif args.restaurar:
        if not args.saida:
            sys.exit("Informe --saida para onde gravar o banco restaurado.")
        restaurar(args.restaurar, args.saida)
        print(f"Restaurado em {args.saida}")
    else:
        print(f"Backup cifrado criado: {criar(args.destino)}")


if __name__ == "__main__":
    main()
