"""Autorização: toda rota exige login, cada perfil só faz o que a matriz permite,
CSRF, escopo por distrito e proteções da administração de usuários."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from coleta import models as coleta_models
from previsao import models as previsao_models
from seguranca import config
from seguranca.models import Auditoria, Usuario
from seguranca.permissoes import PAPEIS, PERMISSOES_POR_PAPEL, permissoes_do_papel
from tests.helpers import SENHA, criar_usuario, csrf, entrar_como, login

CSV_MINIMO = ("a.csv", b"ID,Quantidade manual\nX1,1\n", "text/csv")

# (id, método, caminho, kwargs do request) -- o mínimo pra a rota "chegar" na checagem de permissão
ROTAS = {
    "ler:distritos": ("GET", "/coleta/distritos", {}),
    "ler:bairros": ("GET", "/coleta/bairros", {}),
    "ler:armadilhas": ("GET", "/coleta/armadilhas", {}),
    "ler:ciclos": ("GET", "/coleta/ciclos", {}),
    "ler:risco": ("GET", "/dashboard/risco-por-bairro", {}),
    "ler:contagem": ("GET", "/dashboard/contagem-por-bairro?ciclo_numero=1", {}),
    "ler:alertas": ("GET", "/dashboard/central-de-alertas", {}),
    "ler:serie": ("GET", "/dashboard/serie-historica?distrito_id=1", {}),
    "ler:historico": ("GET", "/dashboard/historico-bairro?bairro_id=1", {}),
    "ler:ml": ("GET", "/dashboard/modelo-risco", {}),
    "usuarios:gerir:base": ("POST", "/auth/base", {"json": {"base": "real"}}),
    "usuarios:gerir:redefinir_mfa": ("POST", "/usuarios/1/redefinir-mfa", {}),
    "coleta:registrar": ("POST", "/coleta/registros", {"json": {"armadilha_codigo": "X1", "ciclo_numero": 1, "contagem_ovos": 1}}),
    "ciclo:criar": ("POST", "/coleta/ciclos", {"json": {"data_inicio": "2030-01-01", "data_fim": "2030-01-15"}}),
    "coleta:importar": ("POST", "/coleta/importar", {"files": {"arquivo": CSV_MINIMO}}),
    "risco:recalcular": ("POST", "/previsao/recalcular", {}),
    "alerta:gerir": ("POST", "/previsao/alertas/1/status?novo_status=visto", {}),
    "usuarios:gerir:listar": ("GET", "/usuarios", {}),
    "usuarios:gerir:criar": ("POST", "/usuarios", {"json": {"username": "novo.user", "nome": "N", "papel": "gestor"}}),
    "usuarios:gerir:editar": ("PATCH", "/usuarios/1", {"json": {"nome": "Y"}}),
    "usuarios:gerir:redefinir": ("POST", "/usuarios/1/redefinir-senha", {}),
    "usuarios:gerir:desbloquear": ("POST", "/usuarios/1/desbloquear", {}),
    "auditoria:ver": ("GET", "/auditoria", {}),
}


def permissao_da_rota(rota_id: str) -> str:
    """Permissão que a rota deveria exigir (a verdade vem de fora do código das rotas)."""
    if rota_id.startswith("ler:"):
        return "ler"
    if rota_id.startswith("usuarios:gerir"):
        return "usuarios:gerir"
    return rota_id


def chamar(cliente, rota_id, headers=None):
    metodo, caminho, kwargs = ROTAS[rota_id]
    return cliente.request(metodo, caminho, headers=headers or {}, **kwargs)


# ---------------------------------------------------------------- sem login
@pytest.mark.parametrize("rota_id", sorted(ROTAS))
def test_toda_rota_de_dados_exige_login(cliente, rota_id):
    assert chamar(cliente, rota_id).status_code == 401


def test_so_o_health_e_o_login_sao_publicos(cliente):
    assert cliente.get("/api").json() == {"status": "ok"}
    assert cliente.post("/auth/login", json={"username": "x", "senha": "y"}).status_code == 401  # chega na regra
    assert cliente.get("/").status_code == 200  # a página (HTML) é pública, o DADO não


# ---------------------------------------------------------------- matriz de perfis
@pytest.mark.parametrize("papel", PAPEIS)
@pytest.mark.parametrize("rota_id", sorted(ROTAS))
def test_matriz_de_permissoes_por_perfil(cliente, sessao_db, papel, rota_id):
    _, headers = entrar_como(cliente, sessao_db, papel)
    status = chamar(cliente, rota_id, headers).status_code
    if permissao_da_rota(rota_id) in permissoes_do_papel(papel):
        assert status not in (401, 403), f"{papel} deveria poder {rota_id}, mas levou {status}"
    else:
        assert status == 403, f"{papel} NÃO deveria poder {rota_id}, mas levou {status}"


def test_papel_desconhecido_nao_tem_nenhuma_permissao(cliente, sessao_db):
    u, headers = entrar_como(cliente, sessao_db, "gestor")
    u.papel = "inventado"
    sessao_db.commit()
    assert cliente.get("/coleta/bairros").status_code == 403
    assert permissoes_do_papel("inventado") == frozenset()


def test_so_o_admin_tem_gestao_de_usuarios_e_auditoria():
    for papel, perms in PERMISSOES_POR_PAPEL.items():
        assert ("usuarios:gerir" in perms) == (papel == "admin")
        assert ("auditoria:ver" in perms) == (papel == "admin")


def test_acesso_negado_fica_na_auditoria(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "gestor")
    cliente.post("/previsao/recalcular", headers={"X-CSRF-Token": cliente.get("/auth/me").json()["csrf_token"]})
    negado = sessao_db.query(Auditoria).filter_by(acao="acesso_negado").one()
    assert negado.username == "u_gestor" and negado.sucesso is False
    assert "risco:recalcular" in negado.detalhe


# ---------------------------------------------------------------- CSRF
def test_escrita_sem_token_csrf_e_recusada(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "admin")
    r = cliente.post("/previsao/recalcular")  # cookie de sessão vai, header não
    assert r.status_code == 403 and "csrf" in r.json()["detail"].lower()


def test_escrita_com_token_csrf_errado_e_recusada(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "admin")
    assert cliente.post("/previsao/recalcular", headers=csrf("token-errado")).status_code == 403


def test_escrita_de_origem_externa_e_recusada_mesmo_com_token_certo(cliente, sessao_db):
    _, headers = entrar_como(cliente, sessao_db, "admin")
    r = cliente.post("/previsao/recalcular", headers={**headers, "Origin": "https://site-malicioso.example"})
    assert r.status_code == 403


def test_leitura_nao_exige_csrf(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "gestor")
    assert cliente.get("/coleta/bairros").status_code == 200


def test_token_csrf_de_outra_sessao_nao_vale(cliente, sessao_db, app_db):
    from main import app

    criar_usuario(sessao_db, "ana")
    criar_usuario(sessao_db, "beto")
    token_da_ana = login(cliente, "ana")
    outro = TestClient(app)
    login(outro, "beto")
    assert outro.post("/previsao/recalcular", headers=csrf(token_da_ana)).status_code == 403


# ---------------------------------------------------------------- escopo por distrito
def _dois_distritos_com_alerta(db):
    ds = [coleta_models.Distrito(nome=f"Distrito {i}") for i in (1, 2)]
    db.add_all(ds)
    db.flush()
    bs = [coleta_models.Bairro(nome=f"BAIRRO {i}", distrito_id=ds[i - 1].id) for i in (1, 2)]
    db.add_all(bs)
    db.flush()
    ciclo = coleta_models.Ciclo(numero=1, data_inicio=date(2026, 1, 1), data_fim=date(2026, 1, 15))
    db.add(ciclo)
    db.flush()
    alertas = [
        previsao_models.Alerta(bairro_id=b.id, distrito_id=b.distrito_id, ciclo_id=ciclo.id, contagem_atual=9, media_historica=1.0, razao=9.0)
        for b in bs
    ]
    db.add_all(alertas)
    db.commit()
    return ds, alertas


def test_supervisor_de_um_distrito_so_ve_os_alertas_dele(cliente, sessao_db):
    ds, alertas = _dois_distritos_com_alerta(sessao_db)
    entrar_como(cliente, sessao_db, "supervisor", distrito_id=ds[0].id)
    # tentar espiar o outro distrito pelo parâmetro não funciona: o filtro é do servidor
    lista = cliente.get(f"/dashboard/central-de-alertas?distrito_id={ds[1].id}").json()
    assert [a["distrito_id"] for a in lista] == [ds[0].id]


def test_supervisor_so_altera_alerta_do_proprio_distrito(cliente, sessao_db):
    ds, alertas = _dois_distritos_com_alerta(sessao_db)
    _, headers = entrar_como(cliente, sessao_db, "supervisor", distrito_id=ds[0].id)
    meu, alheio = alertas
    assert cliente.post(f"/previsao/alertas/{meu.id}/status?novo_status=visto", headers=headers).status_code == 200
    r = cliente.post(f"/previsao/alertas/{alheio.id}/status?novo_status=resolvido", headers=headers)
    assert r.status_code == 403
    sessao_db.expire_all()
    assert sessao_db.get(previsao_models.Alerta, alheio.id).status == "novo"  # nada mudou
    assert sessao_db.query(Auditoria).filter_by(acao="acesso_negado", entidade="alerta").count() == 1


def test_supervisor_sem_distrito_e_admin_atuam_em_qualquer_distrito(cliente, sessao_db):
    ds, alertas = _dois_distritos_com_alerta(sessao_db)
    _, headers = entrar_como(cliente, sessao_db, "supervisor")
    assert len(cliente.get("/dashboard/central-de-alertas").json()) == 2
    assert cliente.post(f"/previsao/alertas/{alertas[1].id}/status?novo_status=em_acao", headers=headers).status_code == 200


def test_status_de_alerta_invalido_e_recusado(cliente, sessao_db):
    _, alertas = _dois_distritos_com_alerta(sessao_db)
    _, headers = entrar_como(cliente, sessao_db, "admin")
    assert cliente.post(f"/previsao/alertas/{alertas[0].id}/status?novo_status=hackeado", headers=headers).status_code == 422


# ---------------------------------------------------------------- administração de usuários
def test_admin_cria_usuario_recebe_senha_temporaria_uma_vez_e_ela_nao_fica_em_claro(cliente, sessao_db):
    _, headers = entrar_como(cliente, sessao_db, "admin")
    r = cliente.post("/usuarios", headers=headers, json={"username": "Maria.Silva", "nome": "Maria", "papel": "agente"})
    assert r.status_code == 201
    temporaria = r.json()["senha_temporaria"]
    assert r.json()["usuario"]["username"] == "maria.silva" and r.json()["usuario"]["troca_senha_obrigatoria"] is True
    # a lista de usuários não devolve senha nem hash
    assert temporaria not in cliente.get("/usuarios").text and "hash" not in cliente.get("/usuarios").text
    # nem a auditoria
    assert temporaria not in cliente.get("/auditoria").text
    # e a pessoa consegue entrar com ela, mas só pra trocar a senha
    nova = TestClient(cliente.app)
    h2 = csrf(login(nova, "maria.silva", temporaria))
    assert nova.get("/coleta/bairros").status_code == 403
    assert nova.post("/auth/trocar-senha", headers=h2, json={"senha_atual": temporaria, "nova_senha": "Outra-Senha-789"}).status_code == 200
    assert nova.get("/coleta/bairros").status_code == 200


@pytest.mark.parametrize(
    "corpo, status",
    [
        ({"username": "ab", "nome": "N", "papel": "gestor"}, 422),  # curto
        ({"username": "Nome Com Espaço", "nome": "N", "papel": "gestor"}, 422),  # caracteres inválidos
        ({"username": "valido", "nome": "N", "papel": "superusuario"}, 422),  # papel inexistente
        ({"username": "valido", "nome": "N", "papel": "gestor", "distrito_id": 1}, 422),  # distrito só pra supervisor
        ({"username": "valido", "nome": "N", "papel": "gestor", "extra": 1}, 422),  # campo desconhecido
        ({"username": "valido", "nome": "x" * 500, "papel": "gestor"}, 422),  # nome gigante
    ],
)
def test_criar_usuario_valida_a_entrada(cliente, sessao_db, corpo, status):
    _, headers = entrar_como(cliente, sessao_db, "admin")
    assert cliente.post("/usuarios", headers=headers, json=corpo).status_code == status


def test_username_duplicado_da_409(cliente, sessao_db):
    _, headers = entrar_como(cliente, sessao_db, "admin")
    corpo = {"username": "repetido", "nome": "N", "papel": "gestor"}
    assert cliente.post("/usuarios", headers=headers, json=corpo).status_code == 201
    assert cliente.post("/usuarios", headers=headers, json=corpo).status_code == 409


def test_nao_deixa_o_sistema_sem_administrador(cliente, sessao_db):
    admin, headers = entrar_como(cliente, sessao_db, "admin")
    outro = criar_usuario(sessao_db, "outro.admin", "admin")
    # admin não rebaixa nem desativa a si mesmo
    assert cliente.patch(f"/usuarios/{admin.id}", headers=headers, json={"ativo": False}).status_code == 409
    assert cliente.patch(f"/usuarios/{admin.id}", headers=headers, json={"papel": "gestor"}).status_code == 409
    # com dois admins, um pode rebaixar o outro...
    assert cliente.patch(f"/usuarios/{outro.id}", headers=headers, json={"papel": "gestor"}).status_code == 200
    # ...e agora ele é o único: ninguém (nem ele) o remove
    sessao_db.expire_all()
    assert sessao_db.query(Usuario).filter_by(papel="admin", ativo=True).count() == 1


def test_mudar_perfil_derruba_as_sessoes_do_usuario(cliente, sessao_db, app_db):
    from main import app

    _, headers = entrar_como(cliente, sessao_db, "admin")
    alvo = criar_usuario(sessao_db, "alvo", "analista")
    navegador = TestClient(app)
    login(navegador, "alvo")
    assert navegador.get("/auth/me").status_code == 200
    assert cliente.patch(f"/usuarios/{alvo.id}", headers=headers, json={"papel": "gestor"}).status_code == 200
    assert navegador.get("/auth/me").status_code == 401  # tem que entrar de novo, já com o perfil novo


def test_redefinir_senha_derruba_sessoes_e_exige_troca(cliente, sessao_db, app_db):
    from main import app

    _, headers = entrar_como(cliente, sessao_db, "admin")
    alvo = criar_usuario(sessao_db, "alvo", "agente")
    navegador = TestClient(app)
    login(navegador, "alvo")
    r = cliente.post(f"/usuarios/{alvo.id}/redefinir-senha", headers=headers)
    assert r.status_code == 200
    assert navegador.get("/auth/me").status_code == 401
    assert login(navegador, "alvo", r.json()["senha_temporaria"])
    assert navegador.get("/auth/me").json()["troca_senha_obrigatoria"] is True


def test_admin_desbloqueia_conta(cliente, sessao_db):
    _, headers = entrar_como(cliente, sessao_db, "admin")
    alvo = criar_usuario(sessao_db, "alvo", "agente")
    outro = TestClient(cliente.app)
    for _ in range(config.LOGIN_MAX_FALHAS):
        outro.post("/auth/login", json={"username": "alvo", "senha": "errada-errada-1"})
    assert outro.post("/auth/login", json={"username": "alvo", "senha": SENHA}).status_code == 401
    assert cliente.post(f"/usuarios/{alvo.id}/desbloquear", headers=headers).json()["bloqueado"] is False
    assert outro.post("/auth/login", json={"username": "alvo", "senha": SENHA}).status_code == 200


def test_acoes_administrativas_ficam_na_auditoria(cliente, sessao_db):
    _, headers = entrar_como(cliente, sessao_db, "admin")
    cliente.post("/usuarios", headers=headers, json={"username": "novo.user", "nome": "N", "papel": "gestor"})
    acoes = [a["acao"] for a in cliente.get("/auditoria").json()]
    assert "usuario_criado" in acoes and "login" in acoes


def test_auditoria_so_permite_leitura_e_limita_o_tamanho_da_pagina(cliente, sessao_db):
    _, headers = entrar_como(cliente, sessao_db, "admin")
    assert cliente.delete("/auditoria", headers=headers).status_code == 405
    assert cliente.post("/auditoria", headers=headers, json={}).status_code == 405
    assert cliente.patch("/auditoria/1", headers=headers, json={}).status_code in (404, 405)
    for _ in range(3):
        cliente.post("/auth/login", json={"username": "x" * 5, "senha": "qualquer-coisa-1"})
    assert len(cliente.get("/auditoria?limite=2").json()) == 2
    assert len(cliente.get("/auditoria?limite=999999").json()) <= 500

