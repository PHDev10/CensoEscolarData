import sys

from psycopg2.extras import execute_values

from comum import contar, executar_rotina, exigir_tabelas, ler_csv_origem
from extractor import filtrar_regioes, log

COLUNAS_CSV = ["SG_UF", "CO_UF", "NO_UF", "CO_MUNICIPIO", "NO_MUNICIPIO"]

UFS_ESPERADAS = 13
MUNICIPIOS_ESPERADOS = 3_462

CHAVES_ESTRANGEIRAS = (
    ("co_municipio", "tb_municipio", "fk_tb_instituicao_ensino_municipio"),
    ("co_uf", "tb_uf", "fk_tb_instituicao_ensino_uf"),
)


def preparar_referencias() -> tuple[list, list]:
    df = filtrar_regioes(ler_csv_origem("CSV_ESCOLA_PATH", COLUNAS_CSV))
    if df[COLUNAS_CSV].isna().any().any():
        raise ValueError("Há UF ou município sem código/nome no CSV de escolas.")

    ufs = df.drop_duplicates("CO_UF").sort_values("CO_UF")
    municipios = df.drop_duplicates("CO_MUNICIPIO").sort_values("CO_MUNICIPIO")
    linhas_uf = [(int(co), nome.strip()) for co, nome in zip(ufs.CO_UF, ufs.NO_UF)]
    linhas_municipio = [
        (int(co), int(co_uf), nome.strip())
        for co, co_uf, nome in zip(
            municipios.CO_MUNICIPIO, municipios.CO_UF, municipios.NO_MUNICIPIO
        )
    ]
    log.info("No CSV: %d UFs e %d municípios.", len(linhas_uf), len(linhas_municipio))
    return linhas_uf, linhas_municipio


def upsert_ufs(cursor, linhas: list) -> None:
    execute_values(
        cursor,
        "INSERT INTO tb_uf (co_uf, no_uf) VALUES %s "
        "ON CONFLICT (co_uf) DO UPDATE SET no_uf = EXCLUDED.no_uf",
        linhas,
    )


def upsert_municipios(cursor, linhas: list) -> None:
    execute_values(
        cursor,
        "INSERT INTO tb_municipio (co_municipio, co_uf, no_municipio) VALUES %s "
        "ON CONFLICT (co_municipio) DO UPDATE "
        "SET co_uf = EXCLUDED.co_uf, no_municipio = EXCLUDED.no_municipio",
        linhas,
        page_size=1_000,
    )


def validar_referencias(cursor) -> None:
    problemas = []
    for coluna, tabela, _ in CHAVES_ESTRANGEIRAS:
        cursor.execute(f"""
            SELECT co_entidade, {coluna}
            FROM tb_instituicao_ensino i
            WHERE {coluna} IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM {tabela} r WHERE r.{coluna} = i.{coluna})
            ORDER BY co_entidade
            """)
        linhas = cursor.fetchall()
        if linhas:
            detalhe = ", ".join(
                f"co_entidade {escola} ({coluna}={valor})" for escola, valor in linhas
            )
            problemas.append(f"{len(linhas)} linhas violam {coluna}: {detalhe}")
    if problemas:
        raise ValueError("Não é possível criar as FKs.\n" + "\n".join(problemas))


def criar_chaves_estrangeiras(cursor) -> None:
    for coluna, tabela, nome in CHAVES_ESTRANGEIRAS:
        cursor.execute(
            "SELECT 1 FROM pg_constraint WHERE contype = 'f' "
            "AND conrelid = to_regclass('tb_instituicao_ensino') "
            "AND confrelid = to_regclass(%s)",
            (tabela,),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                f"ALTER TABLE tb_instituicao_ensino ADD CONSTRAINT {nome} "
                f"FOREIGN KEY ({coluna}) REFERENCES {tabela}({coluna})"
            )
            log.info("FK %s criada.", nome)


def carregar_referencias(cursor, dados: tuple[list, list]) -> None:
    linhas_uf, linhas_municipio = dados
    exigir_tabelas(cursor, "tb_instituicao_ensino", "tb_uf", "tb_municipio")

    upsert_ufs(cursor, linhas_uf)
    upsert_municipios(cursor, linhas_municipio)
    validar_referencias(cursor)
    criar_chaves_estrangeiras(cursor)

    obtidos = (contar(cursor, "tb_uf"), contar(cursor, "tb_municipio"))
    log.info("Conferência no banco: %d UFs, %d municípios.", *obtidos)
    if obtidos != (UFS_ESPERADAS, MUNICIPIOS_ESPERADOS):
        log.warning(
            "Difere da referência: esperado %d UFs e %d municípios.",
            UFS_ESPERADAS,
            MUNICIPIOS_ESPERADOS,
        )


if __name__ == "__main__":
    sys.exit(executar_rotina(preparar_referencias, carregar_referencias))
