import sys

import pandas as pd
from psycopg2.extras import execute_values

from comum import INDICADORES, executar_rotina, exigir_tabelas, ler_csv_origem
from extractor import log

COLUNAS_CSV = ["CO_ENTIDADE", *(origem for origem, _ in INDICADORES.values())]
ATUALIZADAS_ESPERADAS = 120_222


def preparar_escolas() -> pd.DataFrame:
    df = ler_csv_origem("CSV_ESCOLA_PATH", COLUNAS_CSV)
    df["CO_ENTIDADE"] = pd.to_numeric(df["CO_ENTIDADE"], errors="raise").astype(int)
    if df["CO_ENTIDADE"].duplicated().any():
        raise ValueError("CO_ENTIDADE repetido no CSV de escolas.")
    return df


def validar_valores(df: pd.DataFrame) -> None:
    problemas = []
    for origem, _ in INDICADORES.values():
        invalidos = df[~df[origem].isin(["0", "1"])]
        if not invalidos.empty:
            problemas.append(
                f"{origem}: {len(invalidos)} valores inválidos, "
                f"ex. CO_ENTIDADE {invalidos['CO_ENTIDADE'].head(5).tolist()}"
            )
    if problemas:
        raise ValueError("Indicadores fora de 0/1.\n" + "\n".join(problemas))


def calcular_indicadores(df: pd.DataFrame) -> list[tuple]:
    colunas = [df["CO_ENTIDADE"]]
    for origem, invertida in INDICADORES.values():
        valor = df[origem].astype(int)
        colunas.append(1 - valor if invertida else valor)
    return [tuple(int(v) for v in linha) for linha in zip(*colunas)]


def carregar_temporaria(cursor, linhas: list[tuple]) -> None:
    definicao = ", ".join(f"{coluna} INTEGER NOT NULL" for coluna in INDICADORES)
    cursor.execute(
        "CREATE TEMPORARY TABLE tmp_indicadores "
        f"(co_entidade INTEGER PRIMARY KEY, {definicao}) ON COMMIT DROP"
    )
    execute_values(
        cursor,
        f"INSERT INTO tmp_indicadores (co_entidade, {', '.join(INDICADORES)}) VALUES %s",
        linhas,
        page_size=5_000,
    )


def atualizar_instituicoes(cursor) -> int:
    atribuicoes = ", ".join(f"{coluna} = t.{coluna}" for coluna in INDICADORES)
    cursor.execute(
        f"UPDATE tb_instituicao_ensino i SET {atribuicoes} "
        "FROM tmp_indicadores t WHERE i.co_entidade = t.co_entidade"
    )
    return cursor.rowcount


def avisar_sem_correspondencia(cursor) -> None:
    cursor.execute("""
        SELECT co_entidade, no_entidade, ativo
        FROM tb_instituicao_ensino i
        WHERE NOT EXISTS
            (SELECT 1 FROM tmp_indicadores t WHERE t.co_entidade = i.co_entidade)
        ORDER BY co_entidade
        """)
    linhas = cursor.fetchall()
    if linhas:
        log.warning(
            "%d instituições sem correspondência no CSV (indicadores não alterados).",
            len(linhas),
        )
        for co_entidade, nome, ativo in linhas[:10]:
            log.warning("  co_entidade %s - %s (ativo=%s)", co_entidade, nome, ativo)


def carregar_indicadores(cursor, escolas: pd.DataFrame) -> None:
    exigir_tabelas(cursor, "tb_instituicao_ensino")
    cursor.execute("SELECT co_entidade FROM tb_instituicao_ensino")
    no_banco = {linha[0] for linha in cursor.fetchall()}

    escolas = escolas[escolas["CO_ENTIDADE"].isin(no_banco)]
    validar_valores(escolas)

    carregar_temporaria(cursor, calcular_indicadores(escolas))
    atualizadas = atualizar_instituicoes(cursor)
    log.info("Instituições atualizadas: %d.", atualizadas)
    if atualizadas != ATUALIZADAS_ESPERADAS:
        log.warning("Esperado atualizar %d.", ATUALIZADAS_ESPERADAS)
    avisar_sem_correspondencia(cursor)


if __name__ == "__main__":
    sys.exit(executar_rotina(preparar_escolas, carregar_indicadores))
