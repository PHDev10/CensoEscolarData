# CensoEscolarData

Extrai os microdados do Censo Escolar 2025 (INEP), filtra as escolas do Nordeste e do Sudeste (13 UFs) e monta o banco PostgreSQL (Docker) com as instituições de ensino, os indicadores de infraestrutura, as UFs, os municípios e os cursos técnicos. Este repositório não tem endpoints: a API que consome o banco é o CensoEscolarApi.

## 1. Baixar os CSV

Baixe os microdados do Censo Escolar 2025: https://www.gov.br/inep/pt-br/acesso-a-informacao/dados-abertos/microdados/censo-escolar

Extraia o conteúdo em `datasets/`. Os arquivos usados ficam em `datasets/microdados_censo_escolar_2025_v2/dados/`:

| Arquivo | Usado para |
|---|---|
| `Tabela_Matricula_2025_V2.csv` | instituições de ensino |
| `Tabela_Escola_2025_V2.csv` | UFs, municípios e indicadores de infraestrutura |
| `Tabela_Curso_Tecnico_2025_V2.csv` | cursos técnicos e vínculo com as instituições |

A pasta `datasets/` é ignorada pelo git (os CSV têm cerca de 500 MB). Todas as tabelas são geradas a partir desses arquivos.

## 2. Subir o PostgreSQL (Docker)

Imagem: https://hub.docker.com/_/postgres

```bash
docker run --name postgres20262 \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=<sua_senha_aqui> \
  -e POSTGRES_DB=censoescolar \
  -p 5435:5432 \
  -d postgres:18.7-alpine3.24
```

- Container `postgres20262`, banco `censoescolar`, usuário `postgres`.
- Porta `5435` no host (evita conflito com um Postgres local na `5432`) apontando para a `5432` do container.
- As variáveis `POSTGRES_*` só valem na **primeira** inicialização do container.
- Se for usar volume, nesta versão o ponto de montagem é `/var/lib/postgresql` (e não `/var/lib/postgresql/data`).

## 3. Configurar o `.env`

```bash
cp .env.example .env
```

Edite o `.env` e troque `<sua_senha_aqui>` pela mesma senha usada no `docker run`. O `.env` não é versionado.

| Variável | Significado |
|---|---|
| `DB_HOST` / `DB_PORT` | Endereço e porta do host (`localhost` / `5435`) |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` | Banco, usuário e senha |
| `CSV_PATH` | CSV de matrículas (usado pelo `extractor.py`), relativo à raiz do projeto |
| `CSV_CURSOS_PATH` | CSV de cursos técnicos (usado por `carga_cursos.py`) |
| `CSV_ESCOLA_PATH` | CSV de escolas (usado por `carga_referencias.py` e `carga_indicadores.py`) |

## 4. Instalar as dependências

```bash
python -m venv .venv
source .venv/bin/activate      # no Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

`psycopg2-binary` é a versão com o `libpq` pré-compilado, então não é preciso compilar nada.

## 5. Executar a carga

Nesta ordem:

```bash
python src/extractor.py           # 1. carrega tb_instituicao_ensino
python src/atualizar_esquema.py   # 2. cria tabelas, colunas e índices
python src/carga_referencias.py   # 3. carrega tb_uf e tb_municipio e cria as FKs
python src/carga_indicadores.py   # 4. preenche os indicadores is_*
python src/carga_cursos.py        # 5. carrega cursos técnicos e vínculos
```

> **Banco que já tem os dados com os nomes antigos** (`instituicoes`, `cursos`, `instituicao_curso`): **não rode o `extractor.py`**. Comece pelo `atualizar_esquema.py`, que renomeia as tabelas sem perder dados. Se o extrator rodar antes, ele cria uma `tb_instituicao_ensino` ao lado da tabela antiga, e o `atualizar_esquema.py` aborta.

- Cada script grava em **uma única transação**: se algo falhar, nada fica gravado.
- Os scripts 2 a 5 podem ser executados de novo sem duplicar dados.
- O `extractor.py` faz só a carga inicial: se a tabela já tiver registros, aborta sem alterar nada.

## 6. Tabelas e relações

O banco tem 6 tabelas. Cinco são deste projeto:

| Tabela | Conteúdo | Linhas |
|---|---|---|
| `tb_instituicao_ensino` | escolas, matrículas e os 7 indicadores | 120.222 |
| `tb_uf` | unidades da federação | 13 |
| `tb_municipio` | municípios | 3.462 |
| `tb_curso_tecnico` | cursos técnicos, com a área de cada um | 185 |
| `tb_instituicao_curso` | vínculo entre instituição e curso | 23.066 |

A sexta é a `tb_usuario`, criada pela API; este projeto não a cria nem altera.

Relações:

- `tb_uf` 1:N `tb_municipio` (`tb_municipio.co_uf` → `tb_uf.co_uf`)
- `tb_municipio` 1:N `tb_instituicao_ensino` (`tb_instituicao_ensino.co_municipio` → `tb_municipio.co_municipio`)
- `tb_uf` 1:N `tb_instituicao_ensino` (`tb_instituicao_ensino.co_uf` → `tb_uf.co_uf`)
- `tb_instituicao_ensino` N:N `tb_curso_tecnico`, pela tabela associativa `tb_instituicao_curso`:
  - `instituicao_id` → `tb_instituicao_ensino.id` (`ON DELETE CASCADE`)
  - `curso_id` → `tb_curso_tecnico.id` (`ON DELETE CASCADE`)
  - chave primária composta (`instituicao_id`, `curso_id`)

## 7. Indicadores de infraestrutura

Sete colunas `INTEGER` (0 ou 1) em `tb_instituicao_ensino`, vindas de `Tabela_Escola_2025_V2.csv`:

| Coluna | Origem no CSV | Regra |
|---|---|---|
| `is_internet` | `IN_INTERNET` | direta |
| `is_biblioteca` | `IN_BIBLIOTECA` | direta |
| `is_laboratorio_informatica` | `IN_LABORATORIO_INFORMATICA` | direta |
| `is_quadra_esportes` | `IN_QUADRA_ESPORTES` | direta |
| `is_acessibilidade` | `IN_ACESSIBILIDADE_INEXISTENTE` | **invertida**: `1 - valor` |
| `is_agua_potavel` | `IN_AGUA_POTAVEL` | direta (as outras `IN_AGUA_*` indicam a origem da água e não entram) |
| `is_esgoto` | `IN_ESGOTO_INEXISTENTE` | **invertida**: `1 - valor` |

Nas duas invertidas o INEP marca a **ausência** do recurso. A acessibilidade assim calculada equivale a ter ao menos um dos recursos `IN_ACESSIBILIDADE_*`.

Para contar escolas com um recurso, use `SUM(coluna)` ou `COUNT(*) FILTER (WHERE coluna = 1)`. **Nunca `COUNT(coluna)`**, que conta também os zeros.

## 8. Cursos técnicos

A origem é `Tabela_Curso_Tecnico_2025_V2.csv`, que lista os cursos de educação profissional técnica de cada escola:

| Coluna no CSV | Coluna no banco |
|---|---|
| `CO_CURSO_EDUC_PROFISSIONAL` / `NO_CURSO_EDUC_PROFISSIONAL` | `tb_curso_tecnico.co_curso` / `no_curso` |
| `ID_AREA_CURSO_PROFISSIONAL` / `NO_AREA_CURSO_PROFISSIONAL` | `tb_curso_tecnico.co_area` / `no_area` |
| `NU_ANO_CENSO` | `tb_instituicao_curso.ano_censo` |
| `QT_CURSO_TEC` (vale sempre 1 nestes dados) | `tb_instituicao_curso.qt_cursos` |
| `QT_MAT_CURSO_TEC` | `tb_instituicao_curso.qt_matriculas` |

Só entram os vínculos de escolas que existem em `tb_instituicao_ensino` e apenas os cursos oferecidos por elas. Referência: 23.066 vínculos, 185 cursos e 8.633 escolas com curso.

## 9. Conferir no banco

```bash
docker exec -it postgres20262 psql -U postgres -d censoescolar
```

```sql
-- contagens
SELECT COUNT(*) FROM tb_instituicao_ensino WHERE ativo = 1;            -- 120222
SELECT COUNT(*) FROM tb_uf;                                            -- 13
SELECT COUNT(*) FROM tb_municipio;                                     -- 3462
SELECT COUNT(*) FROM tb_curso_tecnico;                                 -- 185
SELECT COUNT(*) FROM tb_instituicao_curso;                             -- 23066
SELECT COUNT(DISTINCT instituicao_id) FROM tb_instituicao_curso;       -- 8633

-- carga inteira
SELECT SUM(is_acessibilidade), SUM(is_agua_potavel)
FROM tb_instituicao_ensino;                                            -- 93531 | 117721

-- indicadores da Paraíba
SELECT COUNT(*), SUM(is_internet), SUM(is_biblioteca), SUM(is_laboratorio_informatica),
       SUM(is_quadra_esportes), SUM(is_acessibilidade), SUM(is_agua_potavel), SUM(is_esgoto)
FROM tb_instituicao_ensino i
INNER JOIN tb_municipio m ON i.co_municipio = m.co_municipio
WHERE m.co_uf = 25 AND i.ativo = 1;
-- 4624 | 4379 | 1502 | 866 | 1164 | 3785 | 4595 | 4584

-- 5 cursos com mais instituições
SELECT c.co_curso, c.no_curso, COUNT(*) AS instituicoes
FROM tb_instituicao_curso ic
JOIN tb_curso_tecnico c ON c.id = ic.curso_id
GROUP BY c.id
ORDER BY instituicoes DESC, c.no_curso
LIMIT 5;

-- cursos de uma escola (exemplo: 4 cursos; troque pelo CO_ENTIDADE desejado)
SELECT i.no_entidade, c.no_curso, c.no_area, ic.qt_matriculas
FROM tb_instituicao_ensino i
JOIN tb_instituicao_curso ic ON ic.instituicao_id = i.id
JOIN tb_curso_tecnico c ON c.id = ic.curso_id
WHERE i.co_entidade = 21004013
ORDER BY c.no_curso;

-- chaves estrangeiras
SELECT conrelid::regclass AS tabela, conname, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE contype = 'f'
ORDER BY 1, 2;
```

## Comandos básicos do Docker

```bash
docker ps                          # containers em execução
docker ps -a                       # todos os containers (inclusive parados)
docker start postgres20262         # inicia
docker stop postgres20262          # para
docker restart postgres20262       # reinicia
docker logs postgres20262          # logs (-f para acompanhar)
docker exec -it postgres20262 sh   # shell dentro do container
```
