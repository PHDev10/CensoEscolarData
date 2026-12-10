import os

import pandas as pd

from extractor import (
    BASE_DIR,
    SEPARATOR,
    carregar_configuracao,
    conectar,
    detectar_encoding,
    log,
)

INDICADORES = {
    "is_internet": ("IN_INTERNET", False),
    "is_biblioteca": ("IN_BIBLIOTECA", False),
    "is_laboratorio_informatica": ("IN_LABORATORIO_INFORMATICA", False),
    "is_quadra_esportes": ("IN_QUADRA_ESPORTES", False),
    "is_acessibilidade": ("IN_ACESSIBILIDADE_INEXISTENTE", True),
    "is_agua_potavel": ("IN_AGUA_POTAVEL", False),
    "is_esgoto": ("IN_ESGOTO_INEXISTENTE", True),
}


def ler_csv_origem(variavel: str, colunas: list[str]) -> pd.DataFrame:
    valor = os.getenv(variavel)
    if not valor:
        raise ValueError(
            f"Variável ausente no .env: {variavel}. Copie-a do .env.example."
        )
    caminho = BASE_DIR / valor
    if not caminho.is_file():
        raise ValueError(
            f"Arquivo de origem não encontrado: {caminho}\n"
            f"Extraia os microdados do INEP em datasets/ ou ajuste {variavel} no .env."
        )

    encoding = detectar_encoding(caminho)
    header = pd.read_csv(caminho, sep=SEPARATOR, encoding=encoding, nrows=0).columns
    faltando = [c for c in colunas if c not in header]
    if faltando:
        raise ValueError(f"Colunas ausentes no arquivo {caminho.name}: {faltando}")

    log.info("Lendo %s", caminho.name)
    return pd.read_csv(
        caminho, sep=SEPARATOR, encoding=encoding, usecols=colunas, dtype=str
    )


def relacao_existe(cursor, nome: str) -> bool:
    cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (nome,))
    return cursor.fetchone()[0]


def exigir_tabelas(cursor, *tabelas: str) -> None:
    ausentes = [t for t in tabelas if not relacao_existe(cursor, t)]
    if ausentes:
        raise ValueError(
            f"Tabelas ausentes: {', '.join(ausentes)}. "
            "Rode antes 'python src/atualizar_esquema.py'."
        )


def contar(cursor, tabela: str) -> int:
    cursor.execute(f"SELECT COUNT(*) FROM {tabela}")
    return cursor.fetchone()[0]


def executar_rotina(preparar, aplicar) -> int:
    try:
        config = carregar_configuracao()
        dados = preparar()
    except ValueError as erro:
        log.error("%s", erro)
        return 1

    conexao = conectar(config["banco"])
    if conexao is None:
        return 1

    try:
        with conexao.cursor() as cursor:
            aplicar(cursor, dados)
        conexao.commit()
        log.info(
            "Transação confirmada (commit) no banco %s.", config["banco"]["dbname"]
        )
        return 0
    except ValueError as erro:
        conexao.rollback()
        log.error("%s\nNada foi alterado.", erro)
        return 1
    except Exception:
        conexao.rollback()
        log.exception("Erro fatal; transação revertida, nada gravado.")
        return 1
    finally:
        conexao.close()
