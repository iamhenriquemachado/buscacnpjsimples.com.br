<h1 align="center">BuscaCnpjSimples API</h1>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./frontend/assets/wordmark-dark.svg" />
    <img src="./frontend/assets/wordmark.svg" alt="Busca CNPJ Simples" width="360" />
  </picture>
</p>




## Comece por aqui 
**BuscaCnpjSimples** é uma API pública de alta disponibilidade que usa como base os dados de pessoas jurídicas disponibilizados pela Receita Federal do Brasil. Com base em arquivos `csv`, foi criado um pipeline `ETL` em Python que faz o tratamento dos dados e gera uma API com um único Endpoint de alta disponibilidade e de simples consumo (sem necessidade de autenticação).

## Estrutura do Projeto
O projeto tem uma estrutura simples e enxuta que conta as seguintes pastas:
- `backend`: ETL e script para a execução da aplicação que faz download, processa os arquivos e converte para a publicação dos dados. 
- `frontend`: Página simples e estática em HTML que viabiliza a consulta da documentação e chamadas a API. 

## Por que eu criei este projeto? 
- Este projeto iniciou-se como inspiração em diversos projetos que vi no LinkedIn, mas especificamente o projeto [OpenCnpj](https://github.com/Hitmasu/OpenCNPJ). A ideia era fazer algo desafiador e útil para a comunidade e desenvolvedores, enquanto eu melhorava minhas habilidades em Python e banco de dados. 
- Inicialmente, começou mais descobrindo como baixar arquivos, processar grandes volumes de dados e com o tempo evoluiu para algo disponível para toda a comunidade. 

## Como executar o projeto?

Requisitos: [uv](https://docs.astral.sh/uv/) e espaço em disco para os dados (veja [Recursos](#recursos)).

```bash
cd backend
uv sync

# Baixa o mês mais recente, gera a base e a publica em backend/data
uv run python -m scripts.run_etl

# API em http://localhost:8000 (documentação em /docs)
uv run uvicorn api.main:app --port 8000
```

Para abrir a página, sirva a pasta `frontend` em outro terminal e acesse http://localhost:5500. Em `localhost`, ela consulta a API local.

```bash
python -m http.server 5500 --directory frontend
```

### Opções do ETL

| Opção | Uso |
|---|---|
| `--month 2026-12` | Baixa um mês específico. |
| `--source-dir PASTA` | Usa CSVs já extraídos, sem baixar nada. |
| `--skip-download` | Refaz a base de `--month` com os CSVs já baixados. |
| `--keep 2` | Quantas bases geradas manter; as mais antigas são apagadas. |
| `--cleanup` | Apaga os ZIPs e CSVs baixados depois de publicar. |

Downloads interrompidos são retomados na próxima execução. A base nova só substitui a atual depois de validada, e a API passa a usá-la em até 30 segundos, sem reiniciar.

As variáveis de ambiente disponíveis estão em [backend/.env.example](backend/.env.example).

### Testes

```bash
cd backend
uv run pytest
uv run ruff check .
```

## API

### `GET /cnpj/{cnpj}`

Aceita CNPJ numérico ou alfanumérico, com ou sem pontuação. O formato da resposta está em [sample.json](backend/database/sample.json).

```bash
curl https://api-buscacnpjsimples.com.br/cnpj/00000000000191
```

| Código | `erro` | Significado |
|---|---|---|
| 400 | `cnpj_invalido` | Formato ou dígito verificador incorreto. |
| 404 | `cnpj_nao_encontrado` | CNPJ válido, mas ausente da base. |
| 429 | `limite_excedido` | Mais de 50 requisições por segundo. O IP é bloqueado por 1, 5 ou 15 minutos, conforme a reincidência. Veja `Retry-After`. |
| 503 | `base_indisponivel` | Nenhuma base publicada. |

CPFs que aparecem em nomes de empresas são mascarados (`***456789**`).

### `GET /status`

Mês de referência, data de extração e total de CNPJs da base.

## Publicação em um servidor

1. Aponte os dois domínios para o servidor e libere as portas 80 e 443.
2. Copie `.env.example` para `.env` e ajuste os domínios.
3. Gere a base e suba os serviços:

```bash
docker compose build
docker compose run --rm etl --cleanup
docker compose up -d
```

O Caddy emite os certificados HTTPS e serve a página. Se mudar o domínio da API, atualize também `frontend/scripts/animations.js` e a `Content-Security-Policy` no `Caddyfile`.

Para atualizar todo mês, agende o ETL no cron do servidor:

```cron
0 3 15 * * cd /caminho/do/projeto && docker compose run --rm etl --cleanup
```

O limite por IP fica na memória do processo, então mantenha um único processo da API. Publique apenas registros DNS IPv4 (A), a menos que habilite IPv6 na rede do Docker: sem isso, todos os visitantes IPv6 aparecem com o mesmo IP.

@@RECURSOS@@

## Como Contribuir

Toda contribuição é bem-vinda! 

Existem três formas principais de ajudar:

* ⭐ **Dê uma Estrela:** Ajuda o projeto a ganhar visibilidade.
* 💡 **Abra uma Issue:** Se você tem uma sugestão, quer reportar um bug ou iniciar uma discussão.
* 🛠️ **Envie um Pull Request:** Para correções de bugs ou adição de novas funcionalidades.
