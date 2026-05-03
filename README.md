# LeadMap

Coleta escritórios de advocacia em Manaus/AM que **não possuem site**, usando Google Maps + Playwright.

## Estrutura

```
leadmap/
├── main.py          # Orquestra tudo
├── scraper.py       # Playwright → Google Maps
├── database.py      # SQLite (leadmap.db)
├── exporter.py      # Gera exportações CSV e JSON
├── utils.py         # Normalização, deduplicação, detecção social
├── requirements.txt
└── leads_sem_site_manaus.csv  # gerado ao rodar
```

## Instalação

```bash
# 1. Crie e ative um ambiente virtual
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# 2. Instale as dependências
pip install -r requirements.txt

# 3. Instale o navegador Chromium usado pelo Playwright
playwright install chromium
```

## Uso

```bash
python main.py
```

Por padrão, o script roda em background (`headless`) e não abre uma janela sobre o VS Code.
Ao final, gera `leads_sem_site_manaus.csv`.

Para depurar com navegador visível:

```bash
python main.py --visivel
```

Nesse modo, o Chromium abre em uma janela compacta e deslocada para reduzir interferência no editor.

## UI local

Para consultar e editar o banco local pelo navegador:

```bash
python3 ui.py
python3 ui.py --reload

```

Acesse `http://127.0.0.1:8080`.

A interface permite:

- Buscar leads por nome, endereço, telefone, site ou origem.
- Filtrar entre todos, com site e sem site.
- Criar, editar e excluir leads no SQLite local.
- Acompanhar a coleta em tempo real pela página `Coletar`.
- Ver novos leads aparecerem durante a execução, pois o `main.py` salva cada lead assim que ele é encontrado.
- Exportar novamente o CSV de leads sem site.
- Exportar todos os leads em JSON.

### Porta 8080 em uso

Se a UI não iniciar porque a porta `8080` já está ocupada, encontre o processo usando a porta e encerre-o.

#### macOS

```bash
lsof -i :8080
kill -9 PID
```

Substitua `PID` pelo número exibido na coluna `PID`.

#### Linux

```bash
sudo lsof -i :8080
sudo kill -9 PID
```

Alternativa com `fuser`:

```bash
sudo fuser -k 8080/tcp
```

#### Windows

No PowerShell ou Prompt de Comando:

```bat
netstat -ano | findstr :8080
taskkill /PID PID /F
```

Substitua `PID` pelo número exibido na última coluna do `netstat`.

## Como funciona

1. **scraper.py** — para cada termo de busca ("advogado manaus" etc.):
   - Abre o Google Maps e rola o painel de resultados para coletar URLs dos estabelecimentos.
   - Visita cada URL individualmente e extrai: nome, endereço, telefone, website.
   - Detecta menções a Instagram/Facebook na página para preencher `possui_presenca_digital`.
   - Aplica delays aleatórios entre requisições para evitar bloqueio.

2. **database.py** — persiste no SQLite com verificação de duplicatas por nome + telefone/endereço.

3. **ui.py** — expõe uma UI web local para interagir com `leadmap.db`.

4. **utils.py** — normaliza texto (unicode→ASCII), telefone (só dígitos) e deduplica em memória.

5. **Histórico de coleta** — a cada nova execução, o app carrega o banco local antes da varredura e compara em tempo de execução:
   - URLs do Google Maps já visitadas (`place_url`);
   - nomes já mapeados, ainda na listagem do Maps quando possível;
   - combinação nome + telefone/endereço após abrir o detalhe.

   Isso faz a varredura pular registros conhecidos e rolar mais fundo para buscar candidatos novos, inclusive quando registros antigos ainda não possuem `place_url`.

6. **exporter.py** — exporta CSV de leads sem website com encoding UTF-8 BOM (compatível com Excel) e JSON com todos os leads.

## Limites intencionais

- Máximo de 100 registros por execução (`MAX_RECORDS` em `main.py`).
- Delays aleatórios de 1–3 s entre páginas e 3–7 s entre termos de busca.
- Sem uso de APIs pagas.

## Notas

- O Google Maps muda seus seletores periodicamente. Se a coleta retornar vazia,
  inspecione o painel de resultados no navegador e atualize os seletores em `scraper.py`.
- Execute com o navegador visível (`headless=False`) para facilitar depuração.
- Para aumentar o limite edite `MAX_RECORDS` em `main.py`.
