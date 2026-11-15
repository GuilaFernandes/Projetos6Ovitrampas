"""Entidades-base do domínio: onde as ovitrampas ficam e o que foi coletado nelas.

Estas tabelas são a fonte de dado real pro módulo de previsão -- ele nunca deve
inserir/alterar registros aqui, só ler via as funções de coleta/service.py.
"""
from sqlalchemy import Column, Integer, String, Date, ForeignKey, Index
from sqlalchemy.orm import relationship

from shared.database import Base


class Distrito(Base):
    """Distrito Sanitário -- é pra ele que o alerta de um bairro é roteado.

    ATENÇÃO: nomes abaixo (no seed) são placeholder. Substituir pelos Distritos
    Sanitários reais do Recife/GEVACZ antes da entrega -- não confirmamos os nomes
    oficiais aqui.
    """

    __tablename__ = "distritos"

    id = Column(Integer, primary_key=True)
    nome = Column(String, unique=True, nullable=False)

    bairros = relationship("Bairro", back_populates="distrito")


class Bairro(Base):
    __tablename__ = "bairros"

    id = Column(Integer, primary_key=True)
    nome = Column(String, unique=True, nullable=False)
    distrito_id = Column(Integer, ForeignKey("distritos.id"), nullable=False)

    distrito = relationship("Distrito", back_populates="bairros")
    armadilhas = relationship("Armadilha", back_populates="bairro")


class Armadilha(Base):
    __tablename__ = "armadilhas"

    id = Column(Integer, primary_key=True)
    codigo = Column(String, unique=True, nullable=False)  # identificador físico da ovitrampa
    bairro_id = Column(Integer, ForeignKey("bairros.id"), nullable=False)

    bairro = relationship("Bairro", back_populates="armadilhas")


class Ciclo(Base):
    """Ciclo de monitoramento (~15 dias). `numero` é sequencial e é o que usamos
    pra decidir o que é "anterior" a um ciclo atual -- não a data, pra simplificar."""

    __tablename__ = "ciclos"

    id = Column(Integer, primary_key=True)
    numero = Column(Integer, unique=True, nullable=False)
    data_inicio = Column(Date, nullable=False)
    data_fim = Column(Date, nullable=False)


class Coleta(Base):
    """Um registro de contagem de ovos numa armadilha, num ciclo.

    `contagem_ovos` é a contagem CONFIRMADA (vem do técnico digitando direto, ou
    confirmando/corrigindo a sugestão da IA -- o módulo de leitura, quando existir,
    escreve aqui através de coleta/service.py, nunca direto na tabela)."""

    __tablename__ = "coletas"
    # Uma contagem por armadilha por ciclo, garantido PELO BANCO (e não só pelo código): evita
    # duplicata por clique duplo, duas abas ou importação concorrente. Em bancos que já existiam,
    # shared/ajustes_schema.py cria o mesmo índice na inicialização.
    __table_args__ = (Index("ux_coletas_armadilha_ciclo", "armadilha_id", "ciclo_id", unique=True),)

    id = Column(Integer, primary_key=True)
    armadilha_id = Column(Integer, ForeignKey("armadilhas.id"), nullable=False)
    ciclo_id = Column(Integer, ForeignKey("ciclos.id"), nullable=False)
    contagem_ovos = Column(Integer, nullable=False)

    armadilha = relationship("Armadilha")
    ciclo = relationship("Ciclo")
