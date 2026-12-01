import os
import sys
from pathlib import Path

import pandas as pd
from psycopg2.extras import execute_values

from extractor import (
    BASE_DIR,
    SEPARATOR,
    carregar_configuracao,
    conectar,
    detectar_encoding,
    log,
)

COLUNAS_CSV = {
    "CO_ENTIDADE": "co_entidade",
    "CO_CURSO_EDUC_PROFISSIONAL": "co_curso",
    "NO_CURSO_EDUC_PROFISSIONAL": "no_curso",
}
TABELAS = ("instituicoes", "cursos", "instituicao_curso")

# Referência para as 13 UFs carregadas (Nordeste + Sudeste); divergir só gera aviso.
VINCULOS_ESPERADOS = 23_066
CURSOS_ESPERADOS = 185
ESCOLAS_ESPERADAS = 8_633


def resolver_csv_cursos() -> Path:
    """Lê CSV_CURSOS_PATH do .env (já carregado) e falha cedo se não existir."""
    valor = os.getenv("CSV_CURSOS_PATH")
    if not valor:
        raise ValueError(
            "Variável ausente no .env: CSV_CURSOS_PATH. "
            "Copie-a do .env.example para o seu .env."
        )
    caminho = BASE_DIR / valor
    if not caminho.is_file():
        raise ValueError(
            f"Arquivo de cursos não encontrado: {caminho}\n"
            "Extraia os microdados do INEP em datasets/ ou ajuste CSV_CURSOS_PATH no .env."
        )
    return caminho


def validar_colunas_origem(csv_path: Path, encoding: str) -> None:
    header = pd.read_csv(
        csv_path, sep=SEPARATOR, encoding=encoding, nrows=0
    ).columns.tolist()
    faltando = [c for c in COLUNAS_CSV if c not in header]
    if faltando:
        raise ValueError(f"Colunas ausentes no arquivo {csv_path.name}: {faltando}")
    log.info("Validação OK: colunas de cursos presentes em %s.", csv_path.name)


def ler_vinculos(csv_path: Path, encoding: str) -> pd.DataFrame:
    """Lê só as 3 colunas, descarta linhas inválidas e deduplica por (escola, curso)."""
    df = pd.read_csv(
        csv_path,
        sep=SEPARATOR,
        encoding=encoding,
        usecols=list(COLUNAS_CSV),
        dtype=str,
    ).rename(columns=COLUNAS_CSV)

    df["no_curso"] = df["no_curso"].str.strip()
    for coluna in ("co_entidade", "co_curso"):
        df[coluna] = pd.to_numeric(df[coluna], errors="coerce")

    invalidas = df.isna().any(axis=1) | (df["no_curso"] == "")
    if invalidas.any():
        log.warning("%d linhas com valor ausente/inválido descartadas.", invalidas.sum())
    df = df[~invalidas].astype({"co_entidade": int, "co_curso": int})

    total = len(df)
    df = df.drop_duplicates(["co_entidade", "co_curso"])
    log.info(
        "CSV de cursos: %d linhas lidas, %d vínculos distintos (escola, curso).",
        total,
        len(df),
    )
    return df


def extrair_cursos(vinculos: pd.DataFrame) -> pd.DataFrame:
    """Um registro por co_curso; se o nome divergir entre linhas, vale o primeiro."""
    divergentes = vinculos.groupby("co_curso")["no_curso"].nunique().gt(1).sum()
    if divergentes:
        log.warning("%d cursos com mais de um nome; mantido o primeiro.", divergentes)
    return vinculos.drop_duplicates("co_curso")[["co_curso", "no_curso"]].sort_values(
        "co_curso"
    )


def verificar_tabelas(cursor) -> list[str]:
    """Retorna as tabelas necessárias que ainda não existem."""
    ausentes = []
    for tabela in TABELAS:
        cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (f"public.{tabela}",))
        if not cursor.fetchone()[0]:
            ausentes.append(tabela)
    return ausentes


def contar(cursor, tabela: str) -> int:
    cursor.execute(f"SELECT COUNT(*) FROM {tabela}")
    return cursor.fetchone()[0]


def mapa_instituicoes(cursor) -> dict[int, int]:
    cursor.execute("SELECT co_entidade, id FROM instituicoes")
    return dict(cursor.fetchall())


def mapa_cursos(cursor, codigos: list[int]) -> dict[int, int]:
    cursor.execute(
        "SELECT co_curso, id FROM cursos WHERE co_curso = ANY(%s)", (codigos,)
    )
    return dict(cursor.fetchall())


def inserir_cursos(cursor, cursos: pd.DataFrame) -> None:
    execute_values(
        cursor,
        "INSERT INTO cursos (co_curso, no_curso) VALUES %s "
        "ON CONFLICT (co_curso) DO NOTHING",
        [(int(co), nome) for co, nome in cursos.itertuples(index=False, name=None)],
    )


def inserir_vinculos(cursor, pares: list[tuple[int, int]]) -> None:
    execute_values(
        cursor,
        "INSERT INTO instituicao_curso (instituicao_id, curso_id) VALUES %s",
        pares,
        page_size=5_000,
    )


def conferir_carga(cursor, esperados_inseridos: int) -> None:
    """Resume o que ficou no banco e avisa se divergir dos valores de referência."""
    total_cursos = contar(cursor, "cursos")
    total_vinculos = contar(cursor, "instituicao_curso")
    cursor.execute("SELECT COUNT(DISTINCT instituicao_id) FROM instituicao_curso")
    escolas_com_curso = cursor.fetchone()[0]
    cursor.execute(
        """
        SELECT c.co_curso, c.no_curso, COUNT(*) AS escolas
        FROM instituicao_curso ic
        JOIN cursos c ON c.id = ic.curso_id
        GROUP BY c.id
        ORDER BY escolas DESC, c.no_curso
        LIMIT 5
        """
    )
    top5 = cursor.fetchall()

    log.info(
        "Conferência no banco: %d cursos, %d vínculos, %d escolas com curso.",
        total_cursos,
        total_vinculos,
        escolas_com_curso,
    )
    for co_curso, no_curso, escolas in top5:
        log.info("  Top curso: %s - %s (%d instituições)", co_curso, no_curso, escolas)

    if total_vinculos != esperados_inseridos:
        raise RuntimeError(
            f"Vínculos no banco ({total_vinculos}) diferem dos inseridos "
            f"({esperados_inseridos})."
        )
    obtidos = (total_vinculos, total_cursos, escolas_com_curso)
    esperados = (VINCULOS_ESPERADOS, CURSOS_ESPERADOS, ESCOLAS_ESPERADAS)
    if obtidos != esperados:
        log.warning(
            "Resultado difere da referência (vínculos, cursos, escolas): "
            "esperado %s, obtido %s.",
            esperados,
            obtidos,
        )


def executar_carga(conexao, vinculos: pd.DataFrame) -> bool:
    """Grava cursos e vínculos em uma única transação. Retorna True se confirmada."""
    with conexao.cursor() as cursor:
        ausentes = verificar_tabelas(cursor)
        if ausentes:
            log.error(
                "Tabelas ausentes: %s. Rode antes 'python src/extractor.py' e "
                "'python src/criar_tabelas_cursos.py'; nada foi alterado.",
                ", ".join(ausentes),
            )
            conexao.rollback()
            return False

        existentes = contar(cursor, "instituicao_curso")
        if existentes > 0:
            log.error(
                "A tabela instituicao_curso já tem %d registros. Carga abortada para "
                "não duplicar dados; nada foi alterado.",
                existentes,
            )
            conexao.rollback()
            return False

        ids_instituicao = mapa_instituicoes(cursor)
        conhecidos = vinculos["co_entidade"].isin(ids_instituicao)
        log.info(
            "Vínculos descartados (escola fora de instituicoes): %d; mantidos: %d.",
            (~conhecidos).sum(),
            conhecidos.sum(),
        )
        vinculos = vinculos[conhecidos]

        # Só entram em `cursos` os cursos que têm ao menos uma escola carregada.
        cursos = extrair_cursos(vinculos)
        inserir_cursos(cursor, cursos)
        ids_curso = mapa_cursos(cursor, [int(c) for c in cursos["co_curso"]])

        pares = [
            (ids_instituicao[int(entidade)], ids_curso[int(curso)])
            for entidade, curso in zip(vinculos["co_entidade"], vinculos["co_curso"])
        ]
        inserir_vinculos(cursor, pares)
        log.info("Inseridos: %d cursos e %d vínculos.", len(cursos), len(pares))

        conferir_carga(cursor, len(pares))

    conexao.commit()
    return True


def main() -> int:
    try:
        config = carregar_configuracao()
        csv_path = resolver_csv_cursos()
        encoding = detectar_encoding(csv_path)
        validar_colunas_origem(csv_path, encoding)
        vinculos = ler_vinculos(csv_path, encoding)
    except ValueError as erro:
        log.error("%s", erro)
        return 1

    conexao = conectar(config["banco"])
    if conexao is None:
        return 1

    try:
        if not executar_carga(conexao, vinculos):
            return 1
        log.info("Carga de cursos confirmada (commit) no banco %s.", config["banco"]["dbname"])
        return 0
    except Exception:
        conexao.rollback()
        log.exception("Erro fatal na carga de cursos; transação revertida, nada gravado.")
        return 1
    finally:
        conexao.close()


if __name__ == "__main__":
    sys.exit(main())
