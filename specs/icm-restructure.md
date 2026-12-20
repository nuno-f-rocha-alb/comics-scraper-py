Context: graph read (GRAPH_REPORT.md 2026-12-19, header only) · journal §N read (BACKEND §19–§25 titles, MIGRATION §12–§15 titles) · memory read · spec/review new · glossary none · wiki Projetos/Comics Scraper/_Índice.md read (index only) · prompt-audit re-run (claude-sonnet-5-5, project scope only; ~/.claude already tagged) · icm planned

# Spec: icm-restructure — estruturar o repo para agentes (ICM Restructure) + prompt-audit

Branch: `flow/icm-restructure` (off main 5d224e6). Status: **awaiting approval** (Q1–Q5 below carry a recommended answer).

## Objective
Um agente sem memória orienta-se só pelos ficheiros: `AGENTS.md` (≤ ~60 linhas, só encaminha) → `docs/` (factos, uma vez cada) → contratos das pastas de trabalho → estado no disco. O texto de prompt do projeto passa por uma auditoria só de relatório.

## Hard constraints
- Docs, notas, ficheiros de instruções e raiz apenas. **Não tocar**: código-fonte (`*.py`, `frontend/src/`), `tests/`, scripts (`retag_comics.py`, `repair_nested_cbz.py`), config de build (`Dockerfile*`, `docker-compose.yml`, `pytest.ini`, `requirements.txt`, `.dockerignore`, `.gitignore`, `.github/`, `frontend/*.json|ts|js`), `.env`/credenciais, `settings*.json`, `.mcp.json`, `.claude/launch.json`, `.claude/skills/`.
- Nada é apagado: obsoleto → `_archive/`. Ficheiro com referência viva fica onde está.
- Sem mudança de comportamento. Sem push; commit só via commit-safe (doc-only → sem /code-review, regra global).

## Requirements
1. **R1 entry file** — `AGENTS.md` na raiz, ≤ 60 linhas, responde: onde estou, onde vive cada coisa, para onde vou para a tarefa X, como se corre o gate, onde está o estado. Só liga; não guarda factos. verify: `wc -l AGENTS.md` ≤ 60; nenhum facto de `docs/` repetido.
2. **R2 CLAUDE.md** — uma linha `@AGENTS.md`. verify: `wc -l CLAUDE.md` = 1.
3. **R3 sem perda** — todo o conteúdo do CLAUDE.md atual passa **verbatim** para `docs/*.md` (tabela abaixo); os hunks do prompt-audit NÃO são aplicados (ficam como proposta em `reviews/icm-restructure.md`). verify: script no scratchpad confirma que cada linha não-vazia do CLAUDE.md original existe em `docs/`.
4. **R4 uma fonte por facto** — cada facto num só ficheiro; `AGENTS.md`, READMEs e contratos ligam em vez de copiar. verify: walk-test #5.
5. **R5 contratos** — um `CONTEXT.md` (inputs · tarefa · output · check) por pasta de trabalho que exista: ver Q3. Nenhuma pasta para estágios que não existem.
6. **R6 refs vivas** — `CLAUDE.md §6` (BACKEND-JOURNAL.md:238,255), `specs/reading-lists.md` (CLAUDE.md:122), `specs/code-revamp.md` (tests/test_revamp_correctness.py:1), `Dockerfile.test`/`pytest.ini`/`coderabbit-gate.txt` (.dockerignore, .gitignore, CI): nenhum movido; `§6` ganha nota «(antes CLAUDE.md §6)» no novo cabeçalho.
7. **R7 arquivo** — só o que cumprir Q1 vai para `_archive/` (proposta: `frontend/README.md` template Vite → `_archive/frontend-README.vite-template.md`).
8. **R8 baseline** — antes (já medido): `pytest` 295 passed; `frontend: npm run build` exit 0; `npm run lint` exit 0. Depois: idênticos. verify: reexecutar os 3 e colar ambos em `reviews/icm-restructure.md`.
9. **R9 walk-test** em `reviews/icm-restructure.md`: (a) onde estou/para onde vou a partir do AGENTS.md + ≤2 leituras; (b) contrato de cada pasta de trabalho; (c) estado visível no disco (1.ª linha dos `reviews/*.md`, últimos `§N` dos journals); (d) todos os links/caminhos resolvem (script no scratchpad); (e) cada facto num só sítio.
10. **R10 prompt-audit** — relatório + diff proposto em `reviews/icm-restructure.md`, nada aplicado; `.claude/prompt-audit.tag` com `claude-sonnet-5-5 2026-12-20` (feito).
11. **R11 wiki** — nota «Visão geral e operação» do vault (Projetos/Comics Scraper) ganha uma linha «docs do repo vivem em `docs/`, entrada em `AGENTS.md`»; `vault.py push --dry-run` e `push` (se credenciais falharem → dizer, não saltar em silêncio).

## Migration table (proposta — nada movido ainda)
| Caminho antigo | Novo | Papel | Referências (verificadas com `git grep`) |
|---|---|---|---|
| `CLAUDE.md` (153 l.) | `CLAUDE.md` (1 linha) | ponteiro | memória do utilizador; journals/specs citam-no só por nome |
| `CLAUDE.md` L1–22, 77–97 | `docs/architecture.md` | como corre, armazenamento, web, estados, import | «CLAUDE.md §18/§Web interface» em specs/reading-list-filter-import.md:90 (nome, sem âncora) |
| `CLAUDE.md` L23–76 | `docs/decisions.md` | decisões já tomadas (Metron, ComicVine, staging, nomes) | BACKEND-JOURNAL.md:238,255 «CLAUDE.md §6» → nota «antes CLAUDE.md §6» |
| `CLAUDE.md` L99–122 | `docs/reading-lists.md` | reading lists + Komga | `specs/reading-lists.md` (liga daqui, não se move) |
| `CLAUDE.md` L124–153 | `docs/testing-and-tooling.md` | gate backend (Docker), SPA, gotchas | CI `docker-image.yml` (cita Dockerfile.test, não o doc) |
| — (novo) | `AGENTS.md` | entrada/router | — |
| — (novo) | `docs/CONTEXT.md`, `specs/CONTEXT.md`, `reviews/CONTEXT.md` | contratos de pasta | — |
| `frontend/README.md` | `_archive/frontend-README.vite-template.md` | boilerplate Vite, 0 referências | nenhuma (`git grep` vazio) |
| `README.md` | fica | doc de utilizador (compose, env) | nenhuma; ver flag METRON_USER/PASS no relatório |
| `BACKEND-JOURNAL.md`, `MIGRATION-JOURNAL.md` | ficam | journal (flow exige `*-JOURNAL.md` na raiz) | CLAUDE.md:141, flow skill |
| `specs/*`, `reviews/*` (22 ficheiros) | ficam | estado do flow | tests/test_revamp_correctness.py:1, journals, CLAUDE.md:122 |
| `coderabbit-gate.txt` | fica (ignorado pelo git) | log descartável | .dockerignore:13, .gitignore:192 |
| `Dockerfile.test`, `pytest.ini`, `.github/`, `.vscode/`, `.claude/launch.json`, `graphify-out/`, `logs/` | ficam | build/CI/gerado | ver acima |

## Open for spec — respostas recomendadas (aprovar com «sim»)
- **Q1 «obsoleto»** = sem nenhuma referência viva (código, config, CI, specs, tests) **e** substituído/boilerplate. Recomendado: só `frontend/README.md` (template Vite). Specs/reviews de unidades fechadas NÃO são obsoletos (são estado + citados).
- **Q2 intocáveis** = tudo na lista «Hard constraints» + `specs/`/`reviews/` existentes (só se lhes acrescenta `CONTEXT.md`) + os dois journals (append-only, não se editam).
- **Q3 contratos** em `docs/`, `specs/`, `reviews/`. Os pacotes de código (`web/`, `comic_search/`, `downloader/`, `metadata/`, `tests/`, `frontend/`) ficam só com linha na tabela do AGENTS.md — sem ficheiros novos em pastas de código.
- **Q4 divisão de docs** em 4 ficheiros por tema (acima) em vez de um só.
- **Q5 «CLAUDE.md §6» nos journals**: journals não se editam; a âncora sobrevive como nota no novo cabeçalho de `docs/decisions.md`.

## Definition of done (gate)
Pytest 295 passed + `npm run build` + `npm run lint` iguais ao baseline (via `rtk bypass`); R1–R11 MET com evidência; `reviews/icm-restructure.md` com walk-test, ambos os resultados do gate e linha 1 `Iteration n/4`; recibo do passo 0 no topo (`icm planned`, `prompt-audit` preenchido). Doc-only → sem /code-review; commit via commit-safe.

## Docs
Nota do vault (R11). Nenhuma outra.
