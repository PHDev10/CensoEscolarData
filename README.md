# CensoEscolarData

Extrai os microdados do Censo Escolar 2025 (INEP), filtra as escolas do Nordeste e do Sudeste e faz a **carga inicial** na tabela `instituicoes` de um PostgreSQL rodando em Docker. Este repositório não tem endpoints: a API que consome o banco é o CensoEscolarApi.

## 1. Baixar o CSV

Baixe os microdados do Censo Escolar 2025: https://www.gov.br/inep/pt-br/acesso-a-informacao/dados-abertos/microdados/censo-escolar

Extraia o conteúdo em `datasets/`. O arquivo usado é:

```
datasets/microdados_censo_escolar_2025_v2/dados/Tabela_Matricula_2025_V2.csv
```

A pasta `datasets/` é ignorada pelo git (os CSV têm cerca de 500 MB).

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
| `CSV_PATH` | Caminho do CSV, relativo à raiz do projeto |
| `CSV_CURSOS_PATH` | Caminho do CSV de cursos técnicos (usado só em `carga_cursos.py`), relativo à raiz |

## 4. Instalar as dependências

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`psycopg2-binary` é a versão com o `libpq` pré-compilado, então não é preciso compilar nada.

## 5. Executar a carga

```bash
python src/extractor.py
```

- Tudo é gravado em **uma única transação**: se algo falhar, nada fica gravado.
- Se a tabela `instituicoes` já tiver registros, a carga é abortada sem alterar nada.
- Ao final, o script confere `COUNT(*)` e `GROUP BY sg_uf` no banco contra o que foi lido. Referência: 120.222 escolas em 13 UFs.

## 6. Conferir no banco

```bash
docker exec -it postgres20262 psql -U postgres -d censoescolar
```

```sql
SELECT COUNT(*) FROM instituicoes;
SELECT sg_uf, COUNT(*) FROM instituicoes GROUP BY sg_uf ORDER BY sg_uf;
\d instituicoes
\q
```

## 7. Cursos (relação N:N)

Uma instituição pode oferecer vários cursos e um mesmo curso é oferecido por várias instituições. Essa relação **N:N** fica em três tabelas:

- `instituicoes`: as escolas, já carregadas pelo `extractor.py`.
- `cursos`: um registro por curso (`co_curso` único e `no_curso`).
- `instituicao_curso`: tabela associativa, com uma linha por par (`instituicao_id`, `curso_id`). A chave primária é composta pelas duas colunas, as duas chaves estrangeiras têm `ON DELETE CASCADE` e há um índice em `curso_id`.

**Origem dos dados:** `Tabela_Curso_Tecnico_2025_V2.csv`, dos microdados do Censo Escolar 2025 (INEP), que lista os cursos de educação profissional técnica de cada escola. São usadas as colunas `CO_ENTIDADE`, `CO_CURSO_EDUC_PROFISSIONAL` (código) e `NO_CURSO_EDUC_PROFISSIONAL` (nome). O arquivo vem em `latin1`, o que o script detecta sozinho. O caminho vem do `CSV_CURSOS_PATH` no `.env`:

```
datasets/microdados_censo_escolar_2025_v2/dados/Tabela_Curso_Tecnico_2025_V2.csv
```

Só entram os vínculos de escolas que existem em `instituicoes` (as 13 UFs carregadas) e apenas os cursos oferecidos por elas.

**Ordem de execução** (com o `.venv` ativo):

```bash
python src/extractor.py              # 1. carrega instituicoes
python src/criar_tabelas_cursos.py   # 2. cria cursos e instituicao_curso
python src/carga_cursos.py           # 3. carrega cursos e vínculos
```

- `criar_tabelas_cursos.py` é idempotente (`IF NOT EXISTS`) e exige que `instituicoes` exista.
- `carga_cursos.py` grava tudo em **uma única transação**. Se as tabelas não existirem ou se `instituicao_curso` já tiver registros, aborta sem alterar nada.
- Ao final, o script confere no banco o total de cursos, de vínculos, de escolas com curso e os 5 cursos com mais instituições. Referência: 23.066 vínculos, 185 cursos e 8.633 escolas com curso (divergência gera só um aviso no log).

Consultas de conferência (`docker exec -it postgres20262 psql -U postgres -d censoescolar`):

```sql
SELECT COUNT(*) FROM cursos;                                   -- 185
SELECT COUNT(*) FROM instituicao_curso;                        -- 23066
SELECT COUNT(DISTINCT instituicao_id) FROM instituicao_curso;  -- 8633

-- 5 cursos com mais instituições
SELECT c.co_curso, c.no_curso, COUNT(*) AS instituicoes
FROM instituicao_curso ic
JOIN cursos c ON c.id = ic.curso_id
GROUP BY c.id
ORDER BY instituicoes DESC, c.no_curso
LIMIT 5;

-- cursos de uma escola (exemplo: 4 cursos; troque pelo CO_ENTIDADE desejado)
SELECT i.no_entidade, c.co_curso, c.no_curso
FROM instituicoes i
JOIN instituicao_curso ic ON ic.instituicao_id = i.id
JOIN cursos c ON c.id = ic.curso_id
WHERE i.co_entidade = 21004013
ORDER BY c.no_curso;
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
