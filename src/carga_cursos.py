import sys

import pandas as pd
from psycopg2.extras import execute_values

from comum import contar, executar_rotina, exigir_tabelas, ler_csv_origem
from extractor import log

COLUNAS_CSV = {
    "NU_ANO_CENSO": "ano_censo",
    "CO_ENTIDADE": "co_entidade",
    "CO_CURSO_EDUC_PROFISSIONAL": "co_curso",
    "NO_CURSO_EDUC_PROFISSIONAL": "no_curso",
    "ID_AREA_CURSO_PROFISSIONAL": "co_area",
    "NO_AREA_CURSO_PROFISSIONAL": "no_area",
    "QT_CURSO_TEC": "qt_cursos",
    "QT_MAT_CURSO_TEC": "qt_matriculas",
}
COLUNAS_TEXTO = ["no_curso", "no_area"]
COLUNAS_NUMERICAS = [c for c in COLUNAS_CSV.values() if c not in COLUNAS_TEXTO]
CAMPOS_CURSO = ["co_curso", "no_curso", "co_area", "no_area"]

VINCULOS_ESPERADOS = 23_066
CURSOS_ESPERADOS = 185
ESCOLAS_ESPERADAS = 8_633


def ler_vinculos() -> pd.DataFrame:
    df = ler_csv_origem("CSV_CURSOS_PATH", list(COLUNAS_CSV)).rename(
        columns=COLUNAS_CSV
    )
    for coluna in COLUNAS_TEXTO:
        df[coluna] = df[coluna].str.strip()
    for coluna in COLUNAS_NUMERICAS:
        df[coluna] = pd.to_numeric(df[coluna], errors="coerce")

    invalidas = df.isna().any(axis=1) | (df[COLUNAS_TEXTO] == "").any(axis=1)
    if invalidas.any():
        log.warning(
            "%d linhas com valor ausente/inválido descartadas.", invalidas.sum()
        )
    df = df[~invalidas].astype({coluna: int for coluna in COLUNAS_NUMERICAS})

    total = len(df)
    df = df.drop_duplicates(["co_entidade", "co_curso"])
    log.info(
        "CSV de cursos: %d linhas lidas, %d vínculos distintos (escola, curso).",
        total,
        len(df),
    )
    return df


def extrair_cursos(vinculos: pd.DataFrame) -> pd.DataFrame:
    cursos = vinculos[CAMPOS_CURSO].drop_duplicates()
    divergentes = cursos["co_curso"].duplicated().sum()
    if divergentes:
        log.warning(
            "%d divergências de nome/área por curso; mantida a 1ª.", divergentes
        )
    return cursos.drop_duplicates("co_curso").sort_values("co_curso")


def mapa_instituicoes(cursor) -> dict[int, int]:
    cursor.execute(
        "SELECT co_entidade, id FROM tb_instituicao_ensino ORDER BY ativo, id"
    )
    return dict(cursor.fetchall())


def mapa_cursos(cursor, codigos: list[int]) -> dict[int, int]:
    cursor.execute(
        "SELECT co_curso, id FROM tb_curso_tecnico WHERE co_curso = ANY(%s)",
        (codigos,),
    )
    return dict(cursor.fetchall())


def upsert_cursos(cursor, cursos: pd.DataFrame) -> None:
    execute_values(
        cursor,
        "INSERT INTO tb_curso_tecnico (co_curso, no_curso, co_area, no_area) VALUES %s "
        "ON CONFLICT (co_curso) DO UPDATE SET no_curso = EXCLUDED.no_curso, "
        "co_area = EXCLUDED.co_area, no_area = EXCLUDED.no_area",
        [
            (int(co), nome, int(co_area), no_area)
            for co, nome, co_area, no_area in cursos.itertuples(index=False, name=None)
        ],
    )


def upsert_vinculos(cursor, linhas: list[tuple]) -> None:
    execute_values(
        cursor,
        "INSERT INTO tb_instituicao_curso "
        "(instituicao_id, curso_id, ano_censo, qt_cursos, qt_matriculas) VALUES %s "
        "ON CONFLICT (instituicao_id, curso_id) DO UPDATE SET "
        "ano_censo = EXCLUDED.ano_censo, qt_cursos = EXCLUDED.qt_cursos, "
        "qt_matriculas = EXCLUDED.qt_matriculas",
        linhas,
        page_size=5_000,
    )


def conferir_carga(cursor) -> None:
    total_cursos = contar(cursor, "tb_curso_tecnico")
    total_vinculos = contar(cursor, "tb_instituicao_curso")
    cursor.execute("SELECT COUNT(DISTINCT instituicao_id) FROM tb_instituicao_curso")
    escolas_com_curso = cursor.fetchone()[0]
    cursor.execute("""
        SELECT c.co_curso, c.no_curso, COUNT(*) AS escolas
        FROM tb_instituicao_curso ic
        JOIN tb_curso_tecnico c ON c.id = ic.curso_id
        GROUP BY c.id
        ORDER BY escolas DESC, c.no_curso
        LIMIT 5
        """)
    top5 = cursor.fetchall()

    log.info(
        "Conferência no banco: %d cursos, %d vínculos, %d escolas com curso.",
        total_cursos,
        total_vinculos,
        escolas_com_curso,
    )
    for co_curso, no_curso, escolas in top5:
        log.info("  Top curso: %s - %s (%d instituições)", co_curso, no_curso, escolas)

    obtidos = (total_vinculos, total_cursos, escolas_com_curso)
    esperados = (VINCULOS_ESPERADOS, CURSOS_ESPERADOS, ESCOLAS_ESPERADAS)
    if obtidos != esperados:
        log.warning(
            "Resultado difere da referência (vínculos, cursos, escolas): "
            "esperado %s, obtido %s.",
            esperados,
            obtidos,
        )


def carregar_cursos(cursor, vinculos: pd.DataFrame) -> None:
    exigir_tabelas(
        cursor, "tb_instituicao_ensino", "tb_curso_tecnico", "tb_instituicao_curso"
    )

    ids_instituicao = mapa_instituicoes(cursor)
    conhecidos = vinculos["co_entidade"].isin(ids_instituicao)
    log.info(
        "Vínculos descartados (escola fora de tb_instituicao_ensino): %d; mantidos: %d.",
        (~conhecidos).sum(),
        conhecidos.sum(),
    )
    vinculos = vinculos[conhecidos]

    cursos = extrair_cursos(vinculos)
    upsert_cursos(cursor, cursos)
    ids_curso = mapa_cursos(cursor, [int(c) for c in cursos["co_curso"]])

    linhas = [
        (
            ids_instituicao[int(v.co_entidade)],
            ids_curso[int(v.co_curso)],
            int(v.ano_censo),
            int(v.qt_cursos),
            int(v.qt_matriculas),
        )
        for v in vinculos.itertuples(index=False)
    ]
    upsert_vinculos(cursor, linhas)
    log.info("Gravados (upsert): %d cursos e %d vínculos.", len(cursos), len(linhas))
    conferir_carga(cursor)


if __name__ == "__main__":
    sys.exit(executar_rotina(ler_vinculos, carregar_cursos))
