# ConsultaReferencias — Plano de Implementação

Aplicação web local (uso próprio) para busca rápida de composições e insumos das bases **SINAPI** e **SETOP**, no estilo Orçafascio.

## 1. Diagnóstico dos dados (`Source/`)

| Base | Arquivo | Conteúdo | Formato |
|---|---|---|---|
| SINAPI 01/2024 MG ND | `SINAPI_Preco_Ref_Insumos_...xlsx` | ~4.900 insumos (código, descrição, unid., preço) | Tabela simples, cabeçalho na linha 7, números com vírgula |
| | `SINAPI_Custo_Ref_Composicoes_Sintetico_...xlsx` | ~7.500 composições (classe, tipo, agrupador, código, descrição, unid., custo) | Tabela, cabeçalho na linha 5 |
| | `SINAPI_Custo_Ref_Composicoes_Analitico_...xlsx` | ~46.700 linhas: itens de cada composição (insumos/subcomposições, coeficientes) | Tabela, cabeçalho na linha 6 |
| | `_SINAPI_Relatório_Família_de_Insumos...xlsx` | Insumos representativos × representados + coeficientes | Tabela, cabeçalho linha 3 |
| SETOP 01/2024 Central S/ Deson. | `..._XLS_SERVICOS.xlsx` (aba Relatório) | ~3.700 linhas: serviços agrupados por capítulo/subcapítulo (códigos `ED-xxxxx`, etc.) | Hierárquica — linhas de grupo sem unidade/preço |
| | `..._XLS_COMPOSICAO.xlsx` (aba Relatório) | ~87.700 linhas: composições analíticas em blocos (“Serviço: CO-2017 … Unidade: un”, seguido de seções Equipamento/Mão de obra/Material…) | Relatório em blocos → exige parser com máquina de estados |
| Documentos | `Cadernos Técnicos/*.pdf` (~180 PDFs, 524 MB), Livros SINAPI, Notas, Encargos | Referência técnica | PDF |

Também há abas úteis no SETOP: Encargos Sociais, BDI, Municípios (região).

## 2. Stack proposta

- **Backend:** Python 3.14 (já instalado) + **FastAPI** + **Uvicorn**
- **Banco:** **SQLite** com **FTS5** (busca full-text instantânea, sem servidor, arquivo único)
- **Importação:** `openpyxl` (xlsx) + `PyMuPDF` (indexar cadernos técnicos)
- **Frontend:** HTML + **HTMX** + **Alpine.js** + CSS simples (sem build/Node) — servido pelo próprio FastAPI
- **Execução:** `iniciar.bat` → sobe servidor em `http://localhost:8000` e abre o navegador

Motivo: zero infraestrutura, rápido (busca < 50 ms em ~150 mil linhas), Python é o melhor ecossistema para ler planilhas irregulares como o relatório SETOP.

## 3. Modelo de dados

```
referencia   (id, base[SINAPI|SETOP], uf/regiao, mes_ano, desonerado, data_import)
insumo       (id, referencia_id, codigo, descricao, unidade, preco, tipo[material|mao_obra|equip], origem_preco)
composicao   (id, referencia_id, codigo, descricao, unidade, custo_total, classe, grupo/capitulo, custo_mo, custo_mat, custo_equip)
comp_item    (composicao_id, tipo_item[insumo|composicao], codigo_item, descricao, unidade, coeficiente, preco_unit, custo_parcial)
familia_insumo (representativo, representado, coeficiente)
caderno_ref  (codigo_composicao, arquivo_pdf, pagina)
busca_fts    (FTS5: codigo, descricao, base, tipo — com normalização sem acento)
```

Cada importação é ligada a uma **referência** (mês/UF/desoneração) → permite carregar meses novos sem apagar os antigos.

## 4. Funcionalidades

**MVP (Fase 1–3)**
1. Barra de busca única: digita “alvenaria bloco 14” ou “87292” → resultados instantâneos de SINAPI + SETOP, insumos e composições
2. Busca tolerante: ignora acentos/maiúsculas, todas as palavras em qualquer ordem, prefixo (“alven” acha “alvenaria”)
3. Filtros: base (SINAPI/SETOP), tipo (insumo/composição), unidade, classe/capítulo, referência
4. Detalhe da composição: cabeçalho + tabela analítica (insumos e subcomposições com coeficiente, preço, parcial), subcomposições expansíveis em árvore, totais por MO/material/equipamento
5. Detalhe do insumo: preço + “usado em” (lista de composições que o contêm) + família de insumos
6. Copiar código/descrição/unidade/preço com 1 clique (para colar no Excel do orçamento)

**Fase 4 — extras úteis**
7. Link “Caderno Técnico”: abre o PDF na página da composição (índice código → página gerado na importação)
8. Favoritos / itens recentes
9. “Cesta” de itens (rascunho de orçamento com quantidades) → exportar para Excel
10. Tela de importação: escolher novos arquivos SINAPI/SETOP de outro mês e reimportar

## 5. Estrutura de pastas

```
ConsultaReferencias/
├─ Source/                 (dados originais — não alterados)
├─ app/
│  ├─ main.py              (FastAPI, rotas)
│  ├─ db.py                (conexão SQLite, schema)
│  ├─ search.py            (consultas FTS)
│  ├─ templates/           (HTML Jinja2 + HTMX)
│  └─ static/              (css, js)
├─ importers/
│  ├─ sinapi.py            (insumos, sintético, analítico, famílias)
│  ├─ setop.py             (serviços + parser de blocos de composição)
│  └─ cadernos.py          (índice PDF código→página)
├─ data/referencias.db     (gerado)
├─ requirements.txt
└─ iniciar.bat
```

## 6. Fases de execução

| Fase | Entrega | Validação |
|---|---|---|
| 1 | Setup (venv, deps) + schema + importador SINAPI | Contagens batem com planilhas; conferir 3 composições contra o PDF analítico |
| 2 | Importador SETOP (serviços + parser de composições em blocos) | Conferir 3 composições contra `SETOP.pdf`; custo total recalculado = custo publicado |
| 3 | API de busca + interface (busca, filtros, detalhe composição/insumo) | Testes manuais de busca típica |
| 4 | Cadernos técnicos, favoritos, cesta + export Excel, tela de importação | — |

## 7. Decisões confirmadas

1. **Abrangência:** por enquanto só **MG**. O importador recebe a UF e a desoneração como parâmetros, e a tela de importação (Fase 4) aceita planilhas de outros estados e meses sem mudar código.
2. **Acesso:** PC + **celular e notebook via Tailscale**:
   - O servidor escuta em `0.0.0.0:8000`, e o acesso fica em `http://<nome-do-pc>:8000` pela rede Tailscale (opcional: `tailscale serve` para HTTPS).
   - A interface é **responsiva / mobile-first**: busca em tela cheia, resultados em cartões no celular e tabela no desktop.
   - Senha simples de acesso (opcional), para o caso de outros dispositivos entrarem na tailnet.
   - Iniciar junto com o Windows (tarefa agendada) para estar sempre disponível.
3. **Cesta/orçamento com exportação Excel:** **entra no escopo** (Fase 4). Os dados ficam salvos no servidor, então a mesma cesta aparece no PC, no celular e no notebook. A exportação gera `.xlsx` com código, base, descrição, unidade, quantidade, preço unitário e total.
4. **SETOP:** somente **Região Central** por enquanto; o modelo já guarda a região.

**Observação técnica:** o banco SQLite **não** ficará dentro do OneDrive, porque a sincronização pode travar ou corromper o arquivo. O banco e o venv ficam em `%USERPROFILE%\.consultareferencias\` (`referencias.db` e `venv\`), e o código e as planilhas continuam no OneDrive. Não usamos `%LOCALAPPDATA%` porque o app Claude é empacotado (MSIX) e as gravações feitas a partir dele em AppData são redirecionadas para outra pasta.

## 8. Status

- **Fase 1 concluída:** SINAPI MG 01/2024 ND importado com 4.910 insumos, 7.563 composições e 39.126 itens; a importação leva cerca de 5 s. Validações:
  - Em todas as composições, a soma dos itens bate com o custo publicado.
  - Todos os itens têm cadastro no banco.
  - Os custos de 87292, 94965 e 103335 conferem com o PDF oficial.
- **Fase 2 concluída:** SETOP Central 01/2024 ND importado com 3.216 serviços com preço, 4.403 composições (1.198 são auxiliares, sem capítulo), 18.063 itens e 2.068 insumos; a importação leva cerca de 7 s. Validações:
  - O custo de cada uma das 3.216 composições é igual ao preço da tabela de serviços.
  - O custo recalculado (execução + materiais + serviços + transporte/FIC/FIT) bate com o publicado em todas.
  - Cada insumo tem o mesmo preço em todas as composições onde aparece.
  - Numa amostra de 40, os 38 itens localizados no `SETOP.pdf` conferem.
  - 14 serviços de transporte têm custo dado por fórmula em função da distância (ex.: `3,06X + 3,06`). Ficam sem valor numérico e com a fórmula guardada em `extra`.
  - O SETOP não publica uma tabela de insumos: os insumos (MAT/EQ/MO/IT) foram tirados das próprias composições.
- **Fase 3 concluída:** busca + interface. Em vez de HTMX/Alpine, usei JS puro (~120 linhas), sem dependências externas, para funcionar offline na rede Tailscale.
  - **Índice de busca:** números ficam separados das letras ("25MPA" → "25 MPA"), então "fck 25" não traz 250. Um termo numérico sozinho busca pelo início do código ("8729" → 87292…).
  - **Ordenação:** código exato vem primeiro; depois, descrições com os termos no começo e na ordem digitada; por último, a relevância do índice. Cada busca leva de 2 a 3 ms.
  - **Telas:** busca ao vivo com filtros (base, tipo, referência, classe, unidade); detalhe da composição com árvore expansível de subcomposições, divisão do custo e dados da SETOP; detalhe do insumo com família e "usado em". O botão Copiar gera texto separado por tabulação para colar no Excel e funciona também em http.
  - **Transporte SETOP:** calculadora de custo pela distância X.
  - Para abrir: `iniciar.bat` (http://localhost:8000; pelo Tailscale, http://<nome-do-pc>:8000).
- **Fase 4 concluída:**
  - **Cesta:** várias cestas com nome, quantidade e preço editáveis, BDI, reordenar e remover. Ficam salvas no servidor, então aparecem iguais em todos os dispositivos. A exportação gera `.xlsx` com fórmulas (preço c/ BDI = ARRED(preço×(1+BDI);2)).
  - **Cadernos técnicos:** índice de 173 PDFs (cerca de 25 s). Na composição SINAPI aparece o link "Caderno técnico", que abre o PDF na página da ficha.
    - Os cadernos são de uma edição mais nova que a base 01/2024, então algumas composições não têm ficha.
    - A "ficha" de uma composição é a página onde o código dela aparece primeiro. Em composições de mão de obra (ex.: 88309) isso pode marcar páginas onde ela é só citada.
  - **Favoritos e recentes:** botão ★ e lista na tela inicial.
  - **Tela de importação** (`/importar`): mostra as referências carregadas (com opção de excluir), reconhece sozinha as subpastas de `Source/`, importa em segundo plano com acompanhamento e reindexa os cadernos.
  - Cesta, favoritos e recentes guardam base + código, então continuam funcionando depois de uma reimportação.
- **Início automático:** configurado pela tarefa agendada `ConsultaReferencias`, que roda no logon com atraso de 30 s e executa `servidor_oculto.vbs`, que por sua vez chama `pythonw -m app.servidor`.
  - O servidor roda sem janela e grava o log em `%USERPROFILE%\.consultareferencias\servidor.log`.
  - `iniciar.bat` só abre o navegador quando o servidor já está rodando; se não estiver, inicia antes. `parar.bat` encerra o servidor.
  - Depois de atualizar o código, rode `parar.bat` e depois `iniciar.bat`.
  - Para remover o início automático: `schtasks /delete /tn ConsultaReferencias /f`.
- **Pendente (opcional):** senha de acesso.

## 9. Fase 5 (proposta): servidor MCP para usar a base dentro do Claude

**Objetivo:** pedir em uma conversa do Claude algo como "monte o orçamento deste muro: 40 m² de alvenaria, chapisco, reboco e pintura, BDI 25%". O Claude consulta as bases importadas, monta a cesta com os preços reais e exporta o Excel.

**Ferramentas (tools) expostas pelo MCP**, reaproveitando `app/search.py` e o mesmo banco:

| Tool | Faz | Altera dados? |
|---|---|---|
| `buscar` | Busca composições/insumos (texto ou código, filtros de base, tipo e unidade) | não |
| `detalhar_composicao` | Composição analítica: itens, coeficientes, divisão de custos e link do caderno técnico | não |
| `detalhar_insumo` | Preço, família e "usado em" | não |
| `listar_referencias` | Bases e meses carregados | não |
| `listar_cestas` / `ver_cesta` | Orçamentos existentes, com itens e totais | não |
| `criar_cesta` | Nova cesta com nome e BDI | sim |
| `adicionar_itens` | Vários itens de uma vez (base, código, quantidade); o preço vem sempre do banco | sim |
| `editar_item` / `remover_item` | Quantidade ou preço | sim |
| `exportar_excel` | Gera o `.xlsx` e devolve o caminho e o link de download | sim |

Também um *prompt* MCP "orçamento" com as regras de trabalho:
- citar sempre base, código e referência;
- nunca inventar preço;
- perguntar quando houver mais de uma composição candidata;
- mostrar o resumo antes de gravar na cesta.

As cestas criadas pelo Claude aparecem no site (PC e celular) e vice-versa.

**Onde funciona:**
1. **Claude Desktop / Claude Code neste PC** (recomendado para começar): MCP local por stdio, configurado no `claude_desktop_config.json`. Não expõe nada na internet.
2. **Claude no celular / claude.ai (opcional, etapa 2):** exige um *conector personalizado*, que precisa de um endereço HTTPS **público**. A rede Tailscale não é alcançável pelos servidores da Anthropic. Caminho possível: MCP via HTTP + **Tailscale Funnel**, com token de acesso. Isso expõe o serviço na internet, então precisa de autenticação e só deve liberar as tools do MCP, não o site inteiro.

**Etapas:**
1. Implementar o `app/mcp_server.py` (SDK oficial `mcp`, FastMCP) com as tools acima e testar com o MCP Inspector.
2. Registrar no Claude Desktop e testar um orçamento real de ponta a ponta.
3. (Opcional) Expor de forma remota com Funnel + autenticação.

**Status (etapas 1 e 2):**
- **Implementado** em `app/mcp_server.py`, com SDK `mcp` 2.3 (`MCPServer`, o novo nome do FastMCP): 12 tools + o prompt `montar_orcamento`.
- **Lógica compartilhada:** a lógica da cesta foi para `app/orcamento.py` e é usada pelo site e pelo MCP.
- **Testado** com um cliente MCP via stdio:
  - busca e detalhe funcionam, incluindo o link do caderno;
  - criar cesta, adicionar itens e exportar o Excel funcionam;
  - os totais são iguais aos do site (R$ 21.985,42 com BDI de 25%);
  - item com fórmula e código inexistente voltam como erro claro.
- **Registrado** em `%LOCALAPPDATA%\Claude-Data\claude_pzs8sxrjxfjjc\claude_desktop_config.json`; há um backup `.bak-AAAAMMDD-HHMMSS` na mesma pasta.
- **Pendente:** reiniciar o Claude Desktop e testar um orçamento real.
- **Excel gerado pelo MCP:** fica em `Orcamentos/` dentro do projeto, que sincroniza pelo OneDrive.

---

## 10. Fase 6 — Tema claro/escuro e Orçamentos salvos (proposta, aguardando aprovação)

### 10.1 Situação atual
- O tema escuro já existe, mas só segue o sistema (`prefers-color-scheme`); não há como escolher.
- Já existem várias "cestas" salvas no banco (nome, BDI, itens, Excel), mas a página inicial é a busca e a lista de cestas é só um `<select>` dentro da página da cesta.

### 10.2 Entregas
**A. Seletor de tema (pequeno)**
- Botão no cabeçalho alternando **Automático → Claro → Escuro** (ícone sol/lua), salvo em `localStorage`.
- Script mínimo no `<head>` aplica `data-tema` antes de renderizar (sem piscar).
- `app.css`: o bloco escuro passa a valer para `[data-tema=escuro]` e, em modo automático, para `prefers-color-scheme: dark`. Cores atuais mantidas.

**B. Orçamentos salvos, estilo Orçafascio (principal)**
- "Cesta" passa a se chamar **Orçamento** na interface. Os dados já salvos são preservados (mesma tabela).
- **Nova página inicial `/` = lista de orçamentos**: tabela/cartões com nome, obra/cliente, nº de itens, total com BDI, atualizado em, status; filtro por texto; ordenação por mais recente; botões **+ Novo orçamento**, **Abrir**, **Duplicar**, **Excluir**, **Excel**.
- A busca atual vai para `/pesquisa` (link "Pesquisar" no menu). Rotas antigas (`/cesta`, `/cesta?id=`) redirecionam para o orçamento correspondente.
- **Orçamento ativo:** o nome do orçamento ativo aparece no cabeçalho; os botões "+" da busca continuam adicionando a ele, e dá para trocar de orçamento sem sair da busca.
- Página do orçamento: cabeçalho com nome, obra/cliente, BDI, status (Em elaboração / Enviado / Aprovado) e observações; tabela de itens como hoje.
- Banco: migração aditiva em `cesta` (colunas `cliente`, `obs`, `status`), feita em `init_db`, sem apagar nada. Backup do `referencias.db` antes de aplicar.

**C. Opcional (decidir): tela dividida ao estilo Orçafascio**
- No notebook, o orçamento abre com um painel lateral "Buscar e adicionar" (mesma busca ao vivo), para montar sem trocar de página. No celular fica uma aba/alternância.
- É a parte mais trabalhosa; pode ficar para uma Fase 7.

### 10.3 Arquivos afetados
`app/db.py` (migração), `app/orcamento.py` (duplicar, listar com totais), `app/usuario.py` e `app/main.py` (rotas, redirecionamentos), `app/templates/` (`base.html`, nova `orcamentos.html`, `cesta.html`→orçamento, `index.html`→pesquisa), `app/static/app.css` e `app.js` (tema, lista, versão `?v=`). O servidor MCP e o Excel não mudam.

### 10.4 Verificação
Preview no navegador (claro/escuro, desktop e celular), criar/duplicar/excluir/abrir orçamento, conferir que o total da lista bate com o Excel e que os orçamentos já existentes continuam abrindo; reiniciar o servidor e testar o link público com login.

### 10.5 Decisões para aprovar
1. A lista de orçamentos vira a página inicial e a busca vai para `/pesquisa`? (recomendado: sim)
2. Campos extras do orçamento: obra/cliente, status e observações — manter os três? (recomendado: sim)
3. Incluir a tela dividida (C) agora ou deixar para depois? (recomendado: depois)
