Context: graph read (2026-10-26, stale: predates §17–§23) · journal §19–§23 read · memory read (project_metron) ·
         spec/review new · glossary none · wiki read (Projetos/Comics Scraper: Visão geral e operação + Estado, pendentes e lições)
RTK: on (rtk gain ok). Advisor: session is Sonnet; consult `flow-advisor` before unit 2 (design choice + secrets/network).

# metron-libs — proxy para o Metron, mokkari, Simyan, MetronInfo.xml

Branch: `flow/metron-libs`. Pedido do utilizador (2026-12-19): usar `mokkari` (Metron) e `Simyan` (ComicVine), ver
`metron-tagger` / `metroninfo`, e passar tudo por um proxy porque o IP `188.250.141.2` está bloqueado pelo Metron
(SYN a `134.199.250.7:443` sem resposta, confirmado no servidor e no PC; o telemóvel abre).

## Decisões (interview 2026-12-19)
- Proxy: variável nova, opcional, **`METRON_PROXY_URL`** (vazia = sem proxy). Só o tráfego do Metron.
- Metron → **mokkari, migração completa** para os modelos pydantic (não um adaptador por trás do `get()`).
- ComicVine → **Simyan**, já.
- **MetronInfo.xml** escrito em cada `.cbz` **ao lado** do `ComicInfo.xml` (os dois).
- `metron-tagger`: é um CLI; não é dependência. Só serviu de referência (não acrescenta nada ao nosso tagger).

## Unidades e ordem de entrega (cada uma entra em `main` sozinha)
**U1 → U2 → U3 → U4.** U1 é pequena e entra e é deployada primeiro: é o que desbloqueia o Metron. U2–U4 só depois de
o utilizador confirmar, no servidor, que o proxy chega ao Metron (U2 exige token novo, não se pode testar contra o
Metron real a partir desta máquina).

### U1 — METRON_PROXY_URL no cliente atual
1. `config.METRON_PROXY_URL = os.getenv("METRON_PROXY_URL", "")`. Quando definida, o `requests.Session` de
   `metadata/metron_client.py` usa-a (`http` e `https`). Vazia → nada muda (e **não** se herda `HTTPS_PROXY` do
   ambiente por engano para o resto da app: `trust_env` fica como está).
   verify: teste `tests/test_metron_proxy.py`: com a env definida, `metron_client._session.proxies == {...}`; sem
   ela, `{}`.
2. Verificação em runtime: proxy CONNECT mínimo em stdlib (script em `tests/` ou no scratchpad) a ouvir em
   localhost; correr `metron_client.get(...)` com `METRON_PROXY_URL=http://127.0.0.1:<porta>`; o proxy tem de ver
   `CONNECT metron.cloud:443`. (A ligação seguinte falha — o proxy é falso — e é esperado.)
3. O fail-fast (90 s) continua a funcionar atrás do proxy (erro de ligação ao proxy conta como "Metron unreachable").
4. Docs: `docker-compose.yml` (linha comentada + comentário), CLAUDE.md (1 linha), wiki «Visão geral e operação».

### U2 — Metron → mokkari (completa)
1. `requirements.txt`: `mokkari` (versão fixa, ≥5.3.0). Auth por **token Bearer**: `METRON_API_TOKEN` (env-only).
   `METRON_USER`/`METRON_PASS` deixam de ser usados; se só estes estiverem definidos, log de erro claro no arranque
   e o Metron fica indisponível (falha-fechado), não um crash.
2. `metadata/metron_client.py` passa a ser o **único** dono da `mokkari.Session`: constrói-a uma vez, com proxy
   (`METRON_PROXY_URL`, via subclasse que sobrepõe `_build_http_session` — mokkari não tem opção de proxy) e
   `user_agent` da app. Mantém: `RateLimitedError`, `seconds_remaining()`, a semântica `block=True` (espera
   `retry_after`) / `block=False` (levanta `RateLimitedError` já), e o fail-fast de 90 s após erro de ligação.
   O limite **diário** (5000) do Metron passa a ser respeitado (mokkari lê os cabeçalhos).
3. Todos os sítios que hoje fazem `metron_get(url, ...).json()` passam a usar os métodos/modelos do mokkari:
   `metadata/get_comic_metadata_metron.py`, `metadata/metron_reading_lists.py` (+ `parse_item`),
   `web/app.py` (≈12 sítios: refresh de série, pesquisa, issues, reading lists, cv_id), `web/importer.py`,
   `web/metron_refresh.py`, `web/reading_list_suggest.py`. As caches na BD (`MetronIssue`, séries, reading lists)
   guardam o JSON dos modelos (`model_dump(mode="json")`), **o formato guardado não muda**, para as caches antigas
   continuarem a ler-se.
4. `config.METRON_BASE_URL` passa a poder ser sobreposto por env (para testar contra um Metron falso); default igual.
5. Comportamento preservado (os testes existentes continuam a ser a rede): `status` autoritativo para "ended",
   Metron `block=False` nos handlers, cache-first, nightly, reading-list linking retomável, fail-fast.
verify: `pytest -q` (Docker) verde, com a fixture `metron_get` substituída por uma fixture que simula a sessão
mokkari; teste novo para cada ramo de `RateLimitError`/`ConnectionError`/`block`; verificação em runtime contra um
servidor HTTP falso em stdlib que serve JSON no formato real do Metron (copiado de respostas reais/da doc do
mokkari), a cobrir: pesquisa de séries, detalhe de série, lista de issues, issue, reading list.
**Risco declarado:** nenhum teste aqui toca o Metron real. Antes de dar a unidade por boa o utilizador faz um
smoke test no servidor (passos no journal): Adicionar série (pesquisa) → abre uma série → Refresh from Metron.

### U3 — ComicVine → Simyan
1. `requirements.txt`: `Simyan` (+ bump de `requests` para o mínimo que ele exige; `requests-cache`,
   `requests-ratelimiter` entram como dependências transitivas). Verificar que a imagem e `comicapi` continuam a
   resolver.
2. `metadata/get_volume_info.py` e `_get_metadata_comicvine` (`metadata/get_comic_metadata.py`) usam
   `simyan.comicvine.Comicvine`. Caches do Simyan em `/app/cache` (persistente), **não** em `~/.cache`.
3. Contrato igual: devolve o mesmo dict normalizado; sem `COMICVINE_API_KEY` → comportamento actual (None, log).
   403 / erro de rede → `None` com log, como hoje (ComicVine é fallback; nunca derruba a etiquetagem).
verify: testes que mockam a sessão do Simyan (volume por nome+ano, por id, issue encontrada, não encontrada, erro).
Sem proxy (o Simyan não tem opção; o utilizador só pediu proxy para o Metron).

### U4 — MetronInfo.xml
1. `process_downloaded_comic` / `tag_cbz_file` escrevem `MetronInfo.xml` (schema v1.2 da `metroninfo`, validado)
   dentro do `.cbz`, mantendo o `ComicInfo.xml`. Dados do modelo mokkari (series, número, título(s), data de loja,
   editora, descrição, ids Metron/ComicVine como `ID` com `source`). Se a fonte for ComicVine-fallback, só os campos
   que existirem; nunca bloqueia a etiquetagem se a escrita do MetronInfo falhar (log + só ComicInfo).
2. `retag_comics.py` / retag da biblioteca também escrevem o MetronInfo.
3. Escolher a implementação no build: pacote PyPI `metroninfo` (modelos + XML) se existir e for compatível, senão
   `comicapi` 3.2.0 se já suportar; **sem** escrever XML à mão se há lib.
verify: teste que gera o `.cbz` e abre-o: ambos os XML presentes, MetronInfo válido contra o XSD; ficheiro sem dados
Metron → só ComicInfo.

## Fora de âmbito
- Proxy para ComicVine/getcomics (o getcomics já tem `PROXY_URL` + Byparr).
- Ler MetronInfo.xml no import (continua ComicInfo → nome do ficheiro).
- Pedir/guardar o token (o utilizador cria-o em metron.cloud → conta; só vive no `.env`).

## Definition of done (por unidade)
Docker `pytest -q` verde (`docker build -f Dockerfile.test` quando `requirements.txt` muda) · `/code-review` limpo ·
U1 e U2 também `/security-review` (rede + segredos) · verificação em runtime descrita acima · journal `§N` ·
wiki atualizada e enviada (vault `push --dry-run` + `push`, commit no vault) · merge `flow/metron-libs` → `main`,
push de `main` (sem PR). CI só publica `:latest` com a suite verde.

## Docs
Wiki «Visão geral e operação» (variáveis `METRON_PROXY_URL`, `METRON_API_TOKEN`, MetronInfo.xml) e «Estado,
pendentes e lições» (bloqueio de IP, token). `docker-compose.yml` e CLAUDE.md.
