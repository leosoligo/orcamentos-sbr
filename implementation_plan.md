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

---

## 11. Fase 7 — Composições próprias, orçamento ativo, login com usuário e caminho /ConsultaReferencias (implementada em 04/12/2026; Funnel: / = início, /ConsultaReferencias = este app)

### 11.1 Composições próprias
- **Banco (tabelas novas, nada existente muda):**
  - `comp_propria`: id, código sequencial `PROP-001`, descrição, unidade, observações, datas.
  - `comp_propria_item`: composição própria, ordem, base (SINAPI/SETOP), tipo (C/I), código, descrição, unidade, **coeficiente**. Guarda base+código, como a cesta, para sobreviver a reimportações.
- **Custo:** soma de coeficiente × preço, calculado com a referência mais recente de cada base (atualiza sozinho quando importar novas tabelas). Item cujo código sumiu da base aparece em destaque, sem preço.
- **Telas:**
  - `Composições próprias` no menu: lista (código, descrição, unidade, custo, nº de itens) com Nova / Abrir / Duplicar / Excluir.
  - Editor: cabeçalho (descrição, unidade, obs) + tabela de itens com coeficiente editável e custo ao vivo + caixa de busca embutida (a mesma busca SINAPI/SETOP) com botão "+" para incluir insumo ou composição.
  - Exemplo: "Desobstrução de vaso sanitário", un, com 88267 Encanador × 2 h e 88248 Auxiliar × 2 h.
- **Uso no orçamento:** as próprias aparecem na pesquisa (selo "PRÓPRIA") e no botão "+ Orçamento". Ao entrar no orçamento, o preço é **congelado** (igual aos itens SINAPI/SETOP hoje) e fica editável.
- **Excel:** quando o orçamento tiver composições próprias, a planilha ganha a aba **"Composições próprias"** com a analítica (itens, coeficientes, preços, total), no formato do modelo do Castelo d'Água.

### 11.2 Orçamento ativo sempre visível
- Cabeçalho mostra o **nome do orçamento ativo** (encurtado no celular) além do nº de itens.
- Na pesquisa e nos detalhes, uma barra **"Adicionando em: [orçamento ▾]"** permite trocar o ativo sem sair da página. O aviso após o "+" já diz em qual orçamento entrou.

### 11.3 Login com usuário e senha
- Arquivo `~/.consultareferencias/acesso.json` com usuário e **hash** da senha (PBKDF2 com sal), não mais senha em texto.
- Tela de login com usuário + senha; mesmas proteções de hoje (5 erros/min, cookie de 1 ano, localhost sem login).
- Você define usuário e senha rodando `iniciar_acesso.bat` (pergunta no terminal). Assim eu não vejo a senha. Até você rodar, continua valendo a senha atual com o usuário que você escolher.
- Ao trocar a senha, todos os aparelhos precisam entrar de novo.

### 11.4 Caminho `desktop.tail8a116e.ts.net/ConsultaReferencias`
- O app passa a responder sempre sob `/ConsultaReferencias` (também em `localhost:8000/ConsultaReferencias`; `localhost:8000/` redireciona). Todos os links, formulários, `fetch` e redirecionamentos passam a usar esse prefixo (~44 pontos).
- Funnel: remover o handler `/` (hoje é este app) e criar `/ConsultaReferencias → http://127.0.0.1:8000/ConsultaReferencias`. Os outros apps (`/ventus`, `/inicio`, `/estakalc`, `/pilarkalc`, `/estructlab`, `/perfilkalc`) **não são tocados**.
- A raiz `https://desktop.tail8a116e.ts.net/` deixa de abrir este app.
- Links do MCP e atalho `iniciar.bat` atualizados.

### 11.5 Ordem e verificação
1. Caminho (mexe em todos os links; fazer primeiro) → 2. login → 3. orçamento ativo → 4. composições próprias.
- Testes no preview (desktop/celular, claro/escuro), Excel aberto no Excel com a nova aba, link público com login, e os outros apps do Funnel continuando a responder. Backup do banco antes.

### 11.6 Decisões para aprovar
1. Caminho: app sempre sob `/ConsultaReferencias` e a raiz do Funnel deixa de apontar para ele? (recomendado: sim)
2. Usuário e senha definidos por você no `iniciar_acesso.bat`, guardados com hash? (recomendado: sim)
3. Composições próprias com custo atualizado pela referência mais recente e preço congelado ao entrar no orçamento? (recomendado: sim)
4. Ferramentas MCP para criar/usar composições próprias pelo Claude: agora ou depois? (recomendado: depois)

## 12. Fase 8 — Seleção do orçamento ativo (implementada em 04/12/2026)

**Problema hoje:** uma barra "Adicionando em [lista]" no topo das páginas, separada do botão **+**. O select nativo parece um
filtro, o nome no menu é cortado e nada no **+** diz para onde o item vai.

**Proposta (o orçamento ativo passa a ser um só controle, no cabeçalho, presente em todas as páginas):**
1. **Seletor no cabeçalho** no lugar do item "Orçamento" do menu: um botão com destaque
   `📋 Escola Edsonina · 7 itens · R$ 12.345 ▾`. Sem orçamento ativo: `📋 Escolher orçamento ▾` (cor de alerta).
2. **Clicar abre um painel suspenso** com:
   - campo de busca e os orçamentos recentes (nome, Nº da OS, nº de itens e total); o ativo tem ✓;
   - clicar num orçamento o torna ativo (sem recarregar a página);
   - rodapé com **Abrir orçamento** e **+ Novo orçamento** (nome e OS no próprio painel, sem `prompt()`).
3. **Botão + mais claro:** a dica passa a dizer "Adicionar a *Escola Edsonina*". Se não houver orçamento ativo, o **+** abre o
   painel do item 2 e adiciona o item logo após a escolha.
4. **Confirmação visível:** ao adicionar, um aviso "Adicionado a *Escola Edsonina* · **Desfazer** · **Ver orçamento**", e o
   contador do botão do cabeçalho pisca com o novo total.
5. **Lista de orçamentos e página do orçamento:** um selo **Ativo** no orçamento ativo e o botão **Usar para adicionar**
   nos demais; abrir um orçamento continua o tornando ativo.
6. **Remove** a barra "Adicionando em" das páginas de pesquisa, composição e insumo.

Sem mudança no banco. Arquivos: `base.html`, `_ativo.html` (vira o painel), `orcamentos.html`, `cesta.html`, `app.js`,
`app.css`, rota nova `GET /cesta/resumo` (JSON da lista para o painel) e `POST /cesta/item/{id}/remover` reaproveitado no
**Desfazer**.

## 13. Fase 9 — Busca dentro do orçamento e macroitens (implementada em 04/12/2026)

### 13.1 Incluir serviços direto no orçamento
- Na página do orçamento, abaixo da tabela, um bloco **"Incluir serviço"** igual ao das composições próprias: campo de busca
  com resultados ao digitar (SINAPI, SETOP e próprias) e botão **+** em cada resultado.
- O **+** inclui o item **neste orçamento** (o que está aberto, não importa qual é o ativo), com quantidade 1, no fim do
  macroitem escolhido em **"Incluir em: [macroitem ▾]"**. A página rola até a linha nova e põe o cursor na quantidade.
- Preço congelado no momento da inclusão, como hoje.
- O select **"Trocar de orçamento"** no topo da página sai (o seletor do cabeçalho já faz isso).

### 13.2 Macroitens com numeração automática
- **Banco (aditivo):** coluna `cesta_item.nivel` (`'item'` | `'titulo'`). Um macroitem é uma linha `titulo` só com a
  descrição. Os itens abaixo dele, até o próximo macroitem, pertencem a ele. Nada existente muda; orçamentos atuais seguem
  sem macroitem.
- **Numeração calculada pela ordem**, nunca gravada: macroitens `1`, `2`, `3`…; itens `1.1`, `1.2`, `2.1`…
  Itens antes do primeiro macroitem ficam `1`, `2`… sem grupo. Mover, inserir ou excluir renumera na hora.
- **Tela:**
  - botão **+ Macroitem** (pede o nome, por exemplo "Pintura"), inserido no fim;
  - a linha do macroitem fica em destaque, com nome editável, **subtotal** (com BDI) e botões ↑ ↓ ✕;
  - ↑ ↓ num macroitem **movem o grupo inteiro** (título e itens); nos itens, movem a linha e podem passar de um grupo a outro;
  - excluir um macroitem pergunta se apaga só o título (os itens sobem para o grupo anterior) ou o grupo todo.
- **Excel:** coluna Item com `1`, `1.1`…; linha do macroitem em negrito com fundo e subtotal por fórmula; o TOTAL soma só os
  itens, então não conta subtotal em dobro.
- **MCP:** `criar_macroitem(cesta_id, nome)`. `adicionar_itens` recebe `macroitem` (nome ou número) opcional. `ver_cesta`
  devolve a numeração e os subtotais.

### 13.3 Perguntas
1. **Um nível de macroitem basta** (1 › 1.1), ou precisa de submacroitem (1 › 1.1 › 1.1.1)? Recomendo um nível agora; o
   banco já fica preparado para um segundo nível.
2. Ao incluir pela busca do orçamento, **quantidade 1 com o cursor no campo** (recomendado) ou perguntar a quantidade antes?


## 14. Fase 10 — SINAPI 11/2026 e data-base por orçamento (implementada)

### 14.1 O que mudou no modelo das planilhas
| | 01/2024 | 11/2026 |
|---|---|---|
| Arquivos | um conjunto por UF (Insumos, Sintético, Analítico) | um só `SINAPI_Referência`, com as 27 UFs em colunas |
| Desoneração | no nome do arquivo | em abas: `ISD`/`CSD` (sem), `ICD`/`CCD` (com), `ISE`/`CSE` (sem encargos) |
| Código na aba de custos | valor comum | fórmula `HYPERLINK`, cujo valor salvo é **0** (tem de ser lido do texto da fórmula) |
| Analítico | com preço e custo de cada item | só coeficientes; o preço vem das abas de insumos e de custos |
| Composição sem custo | ausente | presente com custo **0** e situação "SEM CUSTO" (2.206) |
| Classe | classe / tipo / agrupador | só "Grupo" |
| Insumo sem preço na UF | — | em branco; o custo oficial usa o preço de SP (coluna `%AS`) |

O importador atual não reconhece a pasta nova, então nada foi importado errado.

### 14.2 Leitura de teste (MG, sem desoneração, sem gravar)
- 5.038 insumos (506 sem preço em MG) e 10.757 composições (8.549 com custo maior que zero), 57.401 itens.
- Recalculando pelos itens (truncando cada linha em 2 casas, regra da própria planilha; preço de SP onde falta o de MG):
  **8.545 de 8.549 iguais ao centavo**, 4 a até 1 centavo.
- Em relação a 01/2024: 571 composições e 282 insumos saíram; 3.765 e 410 são novos; nenhuma unidade mudou.

### 14.3 Risco: a referência "mais recente" vira a padrão
Hoje a busca, o "+", as composições próprias e o MCP usam a referência mais recente. Só importar faria tudo passar a
11/2026: itens já lançados não mudam (preço congelado), mas os novos entrariam com preço de 2026 nos orçamentos da
licitação 01/2024. Ex.: 88489 de 11,82 para 14,62; 94990 de 779,14 para 938,46.

### 14.4 Proposta
1. **Importador novo** (`importers/sinapi_nacional.py`): UF e desoneração à escolha; código lido da fórmula; custo 0 "SEM CUSTO"
   gravado como sem preço (nunca R$ 0,00); preço de item vindo de SP sinalizado; soma conferida ao final. O antigo fica para 2024.
2. **Data-base por orçamento** (coluna nova em `cesta`): os orçamentos atuais ficam em SINAPI 01/2024. Incluir pelo site ou MCP
   usa a data-base do orçamento; código inexistente nela dá aviso, nunca troca de mês em silêncio.
3. **Referência padrão** marcada na tela Importar (usada na busca sem orçamento e em orçamentos novos): continua 01/2024.
   A 11/2026 fica disponível no filtro de referência.
4. **Composições próprias** calculadas na data-base do orçamento ao entrar nele; fora de orçamento, na referência padrão.
5. SETOP continua só em 01/2024; o orçamento avisa quando misturar meses diferentes.
6. Backup do banco, teste em cópia, só depois o banco real. Orçamentos e composições próprias conferidos antes e depois.

### 14.5 Decisões do usuário
1. Importador novo para o modelo nacional.
2. Data-base por orçamento, alterável pelo usuário para comparar preços.
3. Backup e teste em cópia antes do banco real.
4. Importar todos os estados: o usuário escolhe também o estado de referência.
5. Padrão: MG 01/2024.

### 14.6 Como ficou
- **`importers/sinapi_nacional.py`**: lê e confere tudo antes de gravar; 27 estados, com e sem desoneração (as abas "sem encargos"
  não entram). Reimportar substitui o mês inteiro.
- **Banco**: cada estado × regime é uma `referencia` com seus insumos e composições (preços). Itens, índice de busca e famílias são
  iguais em todas e ficam uma vez só, na referência apontada por `catalogo_id`. `config` guarda a referência padrão;
  `cesta.ref_sinapi`/`ref_setop` guardam a data-base por chave (`SINAPI:MG:2024-01:0`), que sobrevive à reimportação.
- **`app/refs.py`**: escolha da referência (padrão, orçamento, consulta) e itens precificados. `orcamento.localizar` exige o contexto
  e nunca procura em outro mês ou estado.
- **Orçamento**: "Comparar ou mudar" mostra a diferença sem gravar; depois é possível criar cópia com os novos preços, atualizar o
  próprio orçamento ou usar a referência só nos próximos itens. Preço informado à mão, código ausente e item sem preço são mantidos.
- **Insumo sem preço no estado**: dentro de composição usa o de São Paulo, sinalizado (regra do SINAPI); lançado sozinho, fica sem preço.
- **MCP**: `referencia` e `cesta_id` nas consultas; `comparar_referencia` e `mudar_referencia` novas.

## 15. Fase 11 — Módulos, categorias e tela de orçamento no estilo Orçafascio (Fases A e B implementadas)

### 15.1 Módulos
Um só sistema, banco e login, com menu lateral recolhível (gaveta no celular):
- **Orçamentos**: lista por categoria e a tela do orçamento.
- **Composições próprias**.
- **Consulta**: pesquisa SINAPI/SETOP, páginas de composição e insumo, favoritos. Só consulta, sem botão de adicionar.
- **Referências**: importar bases e escolher a referência padrão.

Os endereços atuais continuam funcionando.

### 15.2 Categorias
- Tabela `categoria` (nome único, ordem) e `cesta.categoria_id` (opcional): uma categoria por orçamento.
- Criar, renomear e excluir. Excluir a categoria move seus orçamentos para "Sem categoria"; nunca apaga orçamento.
- Lista em seções recolhíveis, com quantidade e total de cada uma; o filtro procura em todas.
- Escolhida ao criar e alterável no orçamento. Duplicar e "criar cópia" (mudança de data-base) mantêm a categoria.
- Os 6 orçamentos atuais ficam em "Sem categoria" até o usuário classificar.
- MCP: `criar_cesta`, `editar_cesta` e `listar_cestas` passam a tratar a categoria.

### 15.3 Fim do orçamento ativo
- **Sai**: seletor do topo (`base.html`, `app.js`), cookie e `obter_cesta_ativa`/`cesta_atual` (`web.py`), rotas `/cesta/adicionar`,
  `/cesta/resumo`, `/cesta/{id}/ativar`, o retorno JSON de `/cesta/nova` e os botões "+ Orçamento" da consulta.
- **Fica**: favoritos (dividem o mesmo clique no `app.js`) e a busca dentro do orçamento, que passa a permitir ver os itens da
  composição antes de incluir.
- `/orcamento` sem número leva à lista (hoje adivinha ou cria um).
- A Consulta usa a referência escolhida nela ou a padrão. Item aberto a partir de um orçamento continua na data-base dele.
- O MCP não usa orçamento ativo (conferido): sempre recebe o número.

### 15.4 Tela do orçamento
- **Barra de ações** Exibir · Editar · Ferramentas · Relatórios, só com ações que funcionam.
- **Cabeçalho** compacto: nome, status, OS, categoria, data-base e BDI.
- **Tabela** em largura total: item, código e base, descrição, unidade, quantidade, valor unitário, valor com BDI (coluna nova) e
  total. Macroitens recolhíveis; menu ⋮ por linha; seleção de várias linhas para mover de macroitem ou remover.
- **Rodapé fixo**: total sem BDI, valor do BDI e total.
- No celular, cada linha vira um cartão.

### 15.5 Cores (logo e página inicial da Métrica)
| Uso | Claro | Escuro |
|---|---|---|
| Menu lateral | grafite `#1b1f27` | `#12151a` |
| Fundo / superfície | `#f7f4ef` / `#ffffff` | `#12151a` / `#1a1f27` |
| Botões e links | `#b85a14` | `#f09a52` |
| Destaque | `#e07a2b` | `#f09a52` |
| Linha de macroitem | `#fdf0e4` | `#2b2118` |

Texto branco sobre `#e07a2b` tem contraste baixo; por isso os botões usam o tom mais escuro. A etiqueta SETOP, hoje marrom/laranja, muda de
cor para não se confundir. Login, ícone e tema acompanham. As cores do Excel exportado **não mudam** nesta fase.

### 15.6 Menus do Orçafascio: o que entra
| Situação | Itens |
|---|---|
| Já existe, vai para a barra | copiar orçamento, comparação de preços e troca de base, BDI, exportar Excel (sintético), cadernos técnicos, apagar |
| **Fase A** | módulos, categorias, fim do ativo, tela nova, cores |
| **Fase B** | resumo por etapa, coluna de peso, orçamento analítico, listas de insumos e de composições, curva ABC de serviços e de insumos, importar itens de outro orçamento, finalizar e bloquear edição |
| Depois, se fizer falta | cronograma, memorial de cálculo, composição do BDI, observações por item, logo e assinaturas no relatório, histórico, recuperar itens |
| Fora | BIM, IA, pregão, CDE, permissões, medições, planejamento, financeiro |

Regra da Fase B: preços do orçamento são congelados e editáveis; a soma dos insumos explodidos pode não fechar com o total. O relatório
mostra essa diferença, nunca a esconde.

### 15.7 Ordem e verificação (Fase A)
1. Backup do banco e trabalho em cópia (`CONSULTAREF_DATA`).
2. Categorias e MCP → 3. remoção do ativo → 4. menu lateral e cores → 5. tela do orçamento.
6. Comparar os 6 orçamentos antes e depois: itens, totais e valores das células do Excel idênticos.
7. Conferir favoritos, composições próprias, comparação, busca, temas claro e escuro, computador e celular.
8. Banco real, reinício do servidor, commit e push. Como o MCP muda, será preciso reabrir o Claude.

### 15.8 Perguntas
1. O sistema abre direto na lista de orçamentos (recomendado) ou numa tela de escolha de módulo?
2. Fase A primeiro e Fase B depois de usar (recomendado), ou as duas juntas?
3. Quais relatórios da Fase B são mais importantes?

### 15.9 Como ficou a Fase A
- Abre na lista de orçamentos (recomendação da pergunta 1; o usuário aprovou a Fase A sem outra indicação).
- Categorias em ordem alfabética (sem coluna de ordem); "+ Nova categoria" também dentro do campo de escolha.
- Mudar a categoria não altera a data de atualização do orçamento.
- MCP: categoria inexistente dá erro com a lista das que existem; só cria com `criar_categoria=true`.
- Subir, descer e remover foram para o menu ⋮ da linha; várias linhas de uma vez pela seleção.
- Corrigido defeito da Fase 9 (commit 452ebd5), que tinha apagado do `app.js` a expansão de subcomposições, a calculadora
  de distância da SETOP e o acompanhamento automático da importação.
- Verificação: 6 orçamentos com itens, totais e 920 células do Excel idênticos antes e depois.

### 15.10 Como ficou a Fase B
- **Relatórios** (`app/relatorios.py`): resumo por etapa, analítico, curvas ABC de serviços e de insumos, listas de insumos e de
  composições. A mesma tabela alimenta a tela, a impressão/PDF, o Excel (uma aba por relatório) e a ferramenta `relatorio` do MCP.
- **Insumos:** cada composição é aberta até os insumos na referência do item; SETOP por hora ÷ produção (regra única em
  `proprias.coeficientes`). Composição sem itens publicados entra inteira, como "COMPOSIÇÃO SEM DETALHAMENTO".
- **Diferença para o orçamento** em linha própria; a nota lista serviços com preço editado e itens sem preço.
- **Curva ABC:** A até 80%, B até 95%, C o restante. Serviços: peso sobre o total com BDI. Insumos: sobre a soma dos insumos, sem BDI.
- **Peso:** coluna opcional na tela (fica lembrada no aparelho) e no Excel. O Excel padrão não mudou.
- **Importar itens:** por item ou grupo; preços da data-base deste orçamento (padrão) ou iguais aos do outro; no macroitem de mesmo
  nome, num macroitem escolhido ou sem macroitem. Item editado à mão, sem preço ou inexistente na data-base mantém o preço do outro.
- **Finalizar:** trava no próprio banco (gatilhos em `db.py`), vale para site e MCP. Status e categoria seguem livres; copiar é
  permitido e a cópia nasce aberta. Reabrir só pelo site.
- Corrigido: o SDK do MCP escondia as mensagens de erro das ferramentas (ex.: categoria inexistente).
- Verificação: 6 orçamentos e Excel idênticos antes e depois; diferença dos insumos de até 0,1% nos orçamentos reais; amostra de
  9.000 composições oficiais aberta (uma difere no 1º nível, por R$ 0,03).

## 16. Encargos: os dois preços na Consulta, escolha no orçamento (implementada)

- **Consulta** (busca, composição, insumo): o seletor tem só mês e estado. Os preços não desonerado e desonerado aparecem
  lado a lado, também nos itens da analítica. A página parte sempre do não desonerado (`refs.para_consulta`, `refs.par`).
- Mês com um só regime importado (SINAPI 01/2024 e SETOP): mostra só esse preço, com o regime indicado.
- **Orçamento**: campo "Encargos" ao criar, no cabeçalho e em "comparar ou mudar". Sem itens, a troca é direta; com itens,
  abre a comparação antes, porque os preços são congelados. Só aparecem os regimes importados para o mês e o estado.
- Composição própria e referência padrão também têm "Encargos", porque alimentam os orçamentos.
- As chaves (`SINAPI:MG:2026-11:0`) não mudaram: orçamentos salvos, links e MCP continuam iguais.
