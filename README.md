# VeriTask

Agente de IA que busca tasks do Azure DevOps, analisa com IA e gera relatórios QA completos — cenários, edge cases, regressões e
parecer crítico como um QA Senior.

**Custo: R$ 0,00** — usa o tier gratuito do Gemini API.

---

## Estrutura do projeto

```
veritask_gemini/
├── veritask.py          ← script principal
├── requirements.txt     ← dependências (só 2)
├── .env.example         ← template de configuração
├── .env                 ← suas credenciais (não versionar!)
├── templates/
│   └── report.html      ← template do relatório visual
└── reports/             ← relatórios gerados (criado automaticamente)
    ├── qa_1234_*.md
    ├── qa_1234_*.html
    └── qa_1234_*.json
```

---

## Setup (uma única vez)

### 1. Instalar dependências

```bash
pip install -r requirements.txt
```

### 2. Criar o arquivo `.env`

```bash
cp .env.example .env
```

Edite o `.env` com seus dados:

```
GEMINI_API_KEY=sua_chave_aqui
AZURE_ORG=nome-da-organizacao
AZURE_PROJECT=nome-do-projeto
AZURE_PAT=seu_pat_aqui
```

### 3. Obter a chave do Gemini (grátis, sem cartão)

1. Acesse **https://aistudio.google.com/apikey**
2. Faça login com sua conta Google
3. Clique em **Create API Key**
4. Copie a chave e cole em `GEMINI_API_KEY` no `.env`

Limite gratuito: **1.500 requisições/dia · 15 req/min** — mais do suficiente.

### 4. Gerar o PAT do Azure DevOps

1. Acesse `https://dev.azure.com/{sua-org}`
2. Clique no ícone do usuário → **Personal access tokens**
3. **New Token** → nome: `qa-agent`
4. Scope: **Work Items → Read & Write**
5. Copie e cole em `AZURE_PAT` no `.env`

---

## Como usar

```bash
# Análise básica — gera relatório .md
python veritask.py 1234

# Análise + relatório HTML visual
python veritask.py 1234 --html

# Análise + postar comentário na task
python veritask.py 1234 --comentar

# Tudo junto
python veritask.py 1234 --html --comentar
```

---

## O que é gerado

Para cada task, o agente produz até 3 arquivos na pasta `reports/`:

| Arquivo          | Conteúdo                                   |
| ---------------- | ------------------------------------------ |
| `qa_1234_*.md`   | Relatório formatado em Markdown            |
| `qa_1234_*.html` | Interface visual interativa (com `--html`) |
| `qa_1234_*.json` | Dados brutos da análise (sempre gerado)    |

### Estrutura da análise

| Seção                    | Descrição                                                  |
| ------------------------ | ---------------------------------------------------------- |
| **Resumo técnico**       | Complexidade, risco e impacto da task                      |
| **Cenários de teste**    | Happy path, alternativos e negativos com passos detalhados |
| **Edge cases**           | Situações limítrofes e entradas inesperadas                |
| **Possíveis regressões** | Áreas do sistema que podem ser afetadas                    |
| **Pontos de atenção**    | Riscos, dependências, ambiguidades e questões de segurança |
| **Análise crítica**      | Parecer do QA Senior + recomendações de melhoria           |

---

## Dicas

**Para o Gemini funcionar bem**, sua task precisa ter pelo menos:

- Um título descritivo
- Uma descrição do que deve ser desenvolvido
- Critérios de aceitação (mesmo que simples)

Tasks sem descrição geram análises genéricas.

**Nunca versione o `.env`** — adicione ao `.gitignore`:

```
.env
reports/
```

---

## Problemas comuns

**`401 Unauthorized` (Azure)**
→ PAT expirado ou sem permissão de Work Items. Gere um novo.

**`404 Not Found` (Azure)**
→ `AZURE_ORG` ou `AZURE_PROJECT` errados, ou task não existe nesse projeto.

**`400 Bad Request` (Gemini)**
→ `GEMINI_API_KEY` inválida. Verifique em aistudio.google.com/apikey.

**Análise com JSON inválido**
→ O modelo teve dificuldade de formatar. Rode novamente — costuma resolver.
