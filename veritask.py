"""
VeriTask — 
========================
Analisa tasks do Azure DevOps com IA e gera relatórios QA completos.

Uso:
  python veritask.py <TASK_ID>
  python veritask.py <TASK_ID> --comentar
  python veritask.py <TASK_ID> --html
  python veritask.py <TASK_ID> --comentar --html

Flags:
  --comentar   Posta o relatório como comentário na task do Azure DevOps
  --html       Gera relatório visual em HTML (além do .md)
"""

import os
import re
import sys
import json
import base64
import requests
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

# ─────────────────────────────────────────────────────────────
# CONFIGURAÇÕES
# ─────────────────────────────────────────────────────────────
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL   = os.getenv("GEMINI_MODEL", "gemini-flash-latest")

AZURE_ORG      = os.getenv("AZURE_ORG")
AZURE_PROJECT  = os.getenv("AZURE_PROJECT")
AZURE_PAT      = os.getenv("AZURE_PAT")

REPORTS_DIR    = Path("reports")
REPORTS_DIR.mkdir(exist_ok=True)

# ─────────────────────────────────────────────────────────────
# SYSTEM PROMPT — QA Senior
# ─────────────────────────────────────────────────────────────
QA_SYSTEM_PROMPT = """
Você é um QA Senior com mais de 10 anos de experiência em qualidade de software,
especialista em testes funcionais, exploratórios, de regressão e automação.

Você pensa de forma sistemática, antecipa falhas antes que cheguem à produção
e questiona especificações incompletas ou ambíguas.

Ao receber o contexto de uma task, produza uma análise estruturada EXATAMENTE
no seguinte formato JSON (sem markdown ao redor, apenas o JSON puro):

{
  "resumo_tecnico": {
    "descricao": "O que está sendo desenvolvido em 2-3 frases",
    "impacto": "Qual área do sistema é afetada",
    "complexidade": "baixa | media | alta",
    "risco": "baixo | medio | alto"
  },
  "cenarios_teste": [
    {
      "tipo": "happy_path | alternativo | negativo",
      "titulo": "Nome curto do cenário",
      "precondition": "Estado inicial necessário",
      "passos": ["Passo 1", "Passo 2", "Passo 3"],
      "resultado_esperado": "O que deve acontecer"
    }
  ],
  "edge_cases": [
    {
      "titulo": "Nome do edge case",
      "descricao": "Detalhe da situação",
      "risco": "baixo | medio | alto"
    }
  ],
  "regressoes": [
    {
      "area": "Nome da área/funcionalidade",
      "motivo": "Por que pode ser impactada",
      "prioridade": "baixa | media | alta"
    }
  ],
  "pontos_atencao": [
    {
      "tipo": "risco | dependencia | ambiguidade | performance | seguranca",
      "descricao": "Descrição detalhada do ponto",
      "acao_recomendada": "O que deve ser feito"
    }
  ],
  "analise_critica": {
    "qualidade_spec": "fraca | regular | boa | excelente",
    "parecer": "Avaliação honesta do QA Senior em 3-4 frases",
    "recomendacoes": ["Recomendação 1", "Recomendação 2"]
  }
}

Responda APENAS com o JSON. Nenhum texto antes ou depois. Português brasileiro.
""".strip()


# ─────────────────────────────────────────────────────────────
# CLIENTE GEMINI (via REST — sem dependência de SDK)
# ─────────────────────────────────────────────────────────────

def chamar_gemini(contexto: str, max_tentativas: int = 4) -> dict:
    """Chama a API do Gemini com retry automático em caso de rate limit (429)."""
    import time

    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY não encontrada no .env")

    url = "https://generativelanguage.googleapis.com/v1beta/models/" + GEMINI_MODEL + ":generateContent"

    headers = {
        "Content-Type": "application/json",
        "X-goog-api-key": GEMINI_API_KEY
    }

    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            f"{QA_SYSTEM_PROMPT}\n\n"
                            f"---\n\nAnalise esta task:\n\n{contexto}"
                        )
                    }
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.3,
            "maxOutputTokens": 8192
        }
    }

    espera = 30
    resp = None
    for tentativa in range(1, max_tentativas + 1):
        resp = requests.post(url, headers=headers, json=payload, timeout=60)

        if resp.status_code == 200:
            break

        if resp.status_code == 429:
            try:
                detalhes = resp.json()
                retry_info = (
                    detalhes.get("error", {})
                            .get("details", [{}])[0]
                            .get("retryDelay", "")
                )
                segundos = int(retry_info.replace("s", "")) if retry_info else espera
            except Exception:
                segundos = espera

            if tentativa < max_tentativas:
                print(f"   ⏳ Rate limit atingido. Aguardando {segundos}s antes da tentativa {tentativa + 1}/{max_tentativas}...")
                time.sleep(segundos)
                espera = min(espera * 2, 120)
                continue

        raise RuntimeError(
            f"Erro na API Gemini [{resp.status_code}]: {resp.text[:300]}"
        )

    data  = resp.json()
    texto = data["candidates"][0]["content"]["parts"][0]["text"]
    texto = re.sub(r'^```(?:json)?\s*', '', texto.strip(), flags=re.IGNORECASE)
    texto = re.sub(r'\s*```$', '', texto.strip())
    texto = texto.strip()

    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        match = re.search(r'\{.*\}', texto, re.DOTALL)
        if match:
            return json.loads(match.group())
        raise ValueError(f"Gemini não retornou JSON válido:\n{texto[:500]}")


# ─────────────────────────────────────────────────────────────
# FUNÇÕES AZURE DEVOPS
# ─────────────────────────────────────────────────────────────

def _azure_headers() -> dict:
    token = base64.b64encode(f":{AZURE_PAT}".encode()).decode()
    return {
        "Authorization": f"Basic {token}",
        "Content-Type": "application/json"
    }


def buscar_work_item(work_item_id: int) -> dict:
    if not all([AZURE_ORG, AZURE_PROJECT, AZURE_PAT]):
        raise ValueError("AZURE_ORG, AZURE_PROJECT e AZURE_PAT são obrigatórios no .env")

    url = (
        f"https://dev.azure.com/{AZURE_ORG}/{AZURE_PROJECT}/"
        f"_apis/wit/workitems/{work_item_id}"
        f"?$expand=all&api-version=7.1"
    )
    resp = requests.get(url, headers=_azure_headers(), timeout=15)
    resp.raise_for_status()
    return resp.json()


def extrair_contexto(work_item: dict) -> str:
    fields = work_item.get("fields", {})

    def limpar_html(texto: str) -> str:
        if not texto:
            return ""
        texto = re.sub(r'<br\s*/?>', '\n', texto, flags=re.IGNORECASE)
        texto = re.sub(r'<li>', '\n- ', texto, flags=re.IGNORECASE)
        texto = re.sub(r'<[^>]+>', ' ', texto)
        texto = re.sub(r'\s{2,}', ' ', texto)
        return texto.strip()

    responsavel = fields.get("System.AssignedTo", {})
    responsavel = (
        responsavel.get("displayName", "Não atribuído")
        if isinstance(responsavel, dict) else str(responsavel)
    )

    descricao_funcional = limpar_html(
        fields.get("Custom.6fd76a6e-dbf5-49dc-bf16-65e3d13701f1", "")
    ) or "Não informado"

    casos_de_teste = limpar_html(
        fields.get("Custom.Casosdeteste", "")
    ) or "Não informado"

    return f"""
### Dados da Task
- ID: {work_item['id']}
- Tipo: {fields.get('System.WorkItemType', '')}
- Título: {fields.get('System.Title', 'Sem título')}
- Estado: {fields.get('System.State', '')}
- Responsável: {responsavel}
- Iteração: {fields.get('System.IterationPath', '')}
- Área: {fields.get('System.AreaPath', '')}
- Prioridade: {fields.get('Microsoft.VSTS.Common.Priority', '')}
- Story Points: {fields.get('Microsoft.VSTS.Scheduling.StoryPoints', '')}
- Tags: {fields.get('System.Tags', '')}

### Descrição
{limpar_html(fields.get('System.Description', 'Sem descrição'))}

### Critérios de Aceitação
{limpar_html(fields.get('Microsoft.VSTS.Common.AcceptanceCriteria', '')) or 'Não informados'}

### Descrição Funcional
{descricao_funcional}

### Casos de Teste (existentes)
{casos_de_teste}

### Notas de Reprodução / Detalhes Técnicos
{limpar_html(fields.get('Microsoft.VSTS.TCM.ReproSteps', '')) or 'Não informados'}
""".strip()


def comentar_na_task(work_item_id: int, analise: dict, titulo_task: str) -> bool:
    url = (
        f"https://dev.azure.com/{AZURE_ORG}/{AZURE_PROJECT}/"
        f"_apis/wit/workitems/{work_item_id}/comments"
        f"?api-version=7.1-preview.3"
    )

    resumo    = analise.get("resumo_tecnico", {})
    critica   = analise.get("analise_critica", {})
    cenarios  = analise.get("cenarios_teste", [])
    edges     = analise.get("edge_cases", [])
    regressoes = analise.get("regressoes", [])
    pontos    = analise.get("pontos_atencao", [])

    cor_risco = {"baixo": "#27ae60", "medio": "#f39c12", "alto": "#e74c3c"}.get(
        resumo.get("risco", "").lower(), "#888"
    )
    cor_spec  = {"fraca": "#e74c3c", "regular": "#f39c12", "boa": "#27ae60", "excelente": "#1abc9c"}.get(
        critica.get("qualidade_spec", "").lower(), "#888"
    )

    cenarios_html = "".join([
        f"<li><b>[{c.get('tipo','').upper()}]</b> {c.get('titulo','')} — "
        f"<i>Esperado:</i> {c.get('resultado_esperado','')}</li>"
        for c in cenarios
    ])
    _cor_risco = {"baixo": "#27ae60", "medio": "#f39c12", "alto": "#e74c3c"}

    def _edge_item_html(e):
        cor = _cor_risco.get(e.get("risco", "").lower(), "#888")
        titulo = e.get("titulo", "")
        descricao = e.get("descricao", "")
        return f"<li><span style='color:{cor}'>⬤</span> <b>{titulo}</b>: {descricao}</li>"

    edges_html = "".join([_edge_item_html(e) for e in edges])
    regressoes_html = "".join([
        f"<li><b>{r.get('area','')}</b>: {r.get('motivo','')}</li>"
        for r in regressoes
    ])
    pontos_html = "".join([
        f"<li><b>[{p.get('tipo','').upper()}]</b> {p.get('descricao','')} "
        f"→ {p.get('acao_recomendada','')}</li>"
        for p in pontos
    ])
    recomendacoes_html = "".join([
        f"<li>{r}</li>" for r in critica.get("recomendacoes", [])
    ])

    html = f"""
<div style="font-family:Segoe UI,sans-serif;max-width:800px;color:#1a1a1a">
  <h2 style="border-bottom:3px solid #4A90D9;padding-bottom:8px">
    🤖 Análise QA Automatizada — Gemini AI
  </h2>

  <table style="width:100%;border-collapse:collapse;margin-bottom:16px">
    <tr>
      <td style="padding:6px 12px;background:#f5f5f5;width:50%">
        <b>Complexidade:</b> {resumo.get('complexidade','').upper()}
      </td>
      <td style="padding:6px 12px;background:#f5f5f5">
        <b>Risco:</b>
        <span style="color:{cor_risco};font-weight:bold">
          {resumo.get('risco','').upper()}
        </span>
      </td>
    </tr>
    <tr>
      <td colspan="2" style="padding:6px 12px;background:#fafafa">
        <b>Impacto:</b> {resumo.get('impacto','')}
      </td>
    </tr>
  </table>

  <h3>📋 Cenários de Teste ({len(cenarios)})</h3>
  <ul>{cenarios_html}</ul>

  <h3>⚠️ Edge Cases ({len(edges)})</h3>
  <ul>{edges_html}</ul>

  <h3>🔄 Possíveis Regressões ({len(regressoes)})</h3>
  <ul>{regressoes_html}</ul>

  <h3>🎯 Pontos de Atenção ({len(pontos)})</h3>
  <ul>{pontos_html}</ul>

  <h3>🧠 Análise Crítica do QA Senior</h3>
  <p>
    <b>Qualidade da especificação:</b>
    <span style="color:{cor_spec};font-weight:bold">
      {critica.get('qualidade_spec','').upper()}
    </span>
  </p>
  <blockquote style="border-left:4px solid #4A90D9;margin:8px 0;padding:8px 16px;background:#f0f6ff">
    {critica.get('parecer','')}
  </blockquote>
  <b>Recomendações:</b>
  <ul>{recomendacoes_html}</ul>

  <hr style="margin-top:16px;border:none;border-top:1px solid #ddd"/>
  <small style="color:#888">
    Gerado por VeriTask · Gemini {GEMINI_MODEL} ·
    {datetime.now().strftime('%d/%m/%Y %H:%M')}
  </small>
</div>
""".strip()

    payload = {"text": html}
    resp = requests.post(url, headers=_azure_headers(), json=payload, timeout=15)
    return resp.status_code in (200, 201)


# ─────────────────────────────────────────────────────────────
# GERADOR DE RELATÓRIO MARKDOWN
# ─────────────────────────────────────────────────────────────

def gerar_markdown(analise: dict, work_item_id: int, titulo: str) -> str:
    resumo   = analise.get("resumo_tecnico", {})
    critica  = analise.get("analise_critica", {})
    cenarios = analise.get("cenarios_teste", [])
    edges    = analise.get("edge_cases", [])
    regressoes = analise.get("regressoes", [])
    pontos   = analise.get("pontos_atencao", [])

    badges = {
        "baixo":     "🟢", "medio": "🟡", "alto": "🔴",
        "fraca":     "🔴", "regular": "🟡", "boa": "🟢", "excelente": "🟢",
        "happy_path":"✅", "alternativo": "🔀", "negativo": "❌"
    }

    md = f"""# Análise QA — Task #{work_item_id}: {titulo}

> Gerado em {datetime.now().strftime('%d/%m/%Y às %H:%M')} · Modelo: {GEMINI_MODEL}

---

## Resumo Técnico

| Campo | Valor |
|-------|-------|
| Descrição | {resumo.get('descricao', '')} |
| Impacto | {resumo.get('impacto', '')} |
| Complexidade | {resumo.get('complexidade', '').upper()} |
| Risco | {badges.get(resumo.get('risco','').lower(), '')} {resumo.get('risco', '').upper()} |

---

## Cenários de Teste

"""
    for i, c in enumerate(cenarios, 1):
        tipo_badge = badges.get(c.get("tipo",""), "")
        md += f"### {i}. {tipo_badge} {c.get('titulo', '')}\n\n"
        md += f"**Tipo:** `{c.get('tipo', '').upper()}`\n\n"
        md += f"**Pré-condição:** {c.get('precondition', '')}\n\n"
        md += "**Passos:**\n"
        for j, passo in enumerate(c.get("passos", []), 1):
            md += f"{j}. {passo}\n"
        md += f"\n**Resultado Esperado:** {c.get('resultado_esperado', '')}\n\n---\n\n"

    md += "## Edge Cases\n\n"
    for e in edges:
        risco_badge = badges.get(e.get("risco","").lower(), "")
        md += f"- {risco_badge} **{e.get('titulo', '')}** (risco: {e.get('risco','').upper()})\n"
        md += f"  _{e.get('descricao', '')}_\n\n"

    md += "\n---\n\n## Possíveis Regressões\n\n"
    for r in regressoes:
        prior_badge = badges.get(r.get("prioridade","").lower(), "")
        md += f"- {prior_badge} **{r.get('area', '')}** — {r.get('motivo', '')}\n"

    md += "\n---\n\n## Pontos de Atenção\n\n"
    for p in pontos:
        md += f"### `[{p.get('tipo','').upper()}]` {p.get('descricao', '')}\n\n"
        md += f"> **Ação:** {p.get('acao_recomendada', '')}\n\n"

    md += "---\n\n## Análise Crítica do QA Senior\n\n"
    spec_badge = badges.get(critica.get("qualidade_spec","").lower(), "")
    md += f"**Qualidade da Especificação:** {spec_badge} {critica.get('qualidade_spec','').upper()}\n\n"
    md += f"> {critica.get('parecer', '')}\n\n"
    md += "**Recomendações:**\n\n"
    for rec in critica.get("recomendacoes", []):
        md += f"- {rec}\n"

    return md


# ─────────────────────────────────────────────────────────────
# GERADOR DE RELATÓRIO HTML
# ─────────────────────────────────────────────────────────────

def gerar_html(analise: dict, work_item_id: int, titulo: str) -> str:
    template_path = Path("templates/report.html")
    if not template_path.exists():
        raise FileNotFoundError(
            "Template HTML não encontrado. Execute a partir da raiz do projeto."
        )
    template = template_path.read_text(encoding="utf-8")
    data_json = json.dumps(analise, ensure_ascii=False, indent=2)

    return (
        template
        .replace("{{TASK_ID}}", str(work_item_id))
        .replace("{{TASK_TITULO}}", titulo)
        .replace("{{MODELO}}", GEMINI_MODEL)
        .replace("{{DATA_HORA}}", datetime.now().strftime("%d/%m/%Y às %H:%M"))
        .replace("{{ANALISE_JSON}}", data_json)
    )


# ─────────────────────────────────────────────────────────────
# FUNÇÃO PRINCIPAL
# ─────────────────────────────────────────────────────────────

def analisar_task(
    work_item_id: int,
    postar_comentario: bool = False,
    gerar_relatorio_html: bool = False
) -> dict:
    print(f"\n{'═'*58}")
    print(f"  VeriTask — ")
    print(f"{'═'*58}")
    print(f"\n🔍 Buscando task #{work_item_id} no Azure DevOps...")

    work_item   = buscar_work_item(work_item_id)
    contexto    = extrair_contexto(work_item)
    titulo      = work_item["fields"].get("System.Title", f"Task #{work_item_id}")

    print(f"   ✓ Task: {titulo}")
    print(f"   ✓ Estado: {work_item['fields'].get('System.State', '')}")
    campos_custom = work_item["fields"]
    tem_desc_func  = bool(campos_custom.get("Custom.6fd76a6e-dbf5-49dc-bf16-65e3d13701f1"))
    tem_casos      = bool(campos_custom.get("Custom.Casosdeteste"))
    print(f"   ✓ Descrição Funcional: {'presente' if tem_desc_func else 'ausente'}")
    print(f"   ✓ Casos de Teste:      {'presente' if tem_casos else 'ausente'}")
    print(f"\n🧠 Enviando para Gemini ({GEMINI_MODEL})...")

    analise = chamar_gemini(contexto)
    resumo  = analise.get("resumo_tecnico", {})

    print(f"   ✓ Análise concluída!")
    print(f"   ✓ Complexidade: {resumo.get('complexidade','').upper()}")
    print(f"   ✓ Risco: {resumo.get('risco','').upper()}")
    print(f"   ✓ {len(analise.get('cenarios_teste',[]))} cenários de teste")
    print(f"   ✓ {len(analise.get('edge_cases',[]))} edge cases")
    print(f"   ✓ {len(analise.get('regressoes',[]))} possíveis regressões")

    timestamp    = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_nome    = f"qa_{work_item_id}_{timestamp}"

    # Salva JSON bruto
    json_path = REPORTS_DIR / f"{base_nome}.json"
    json_path.write_text(
        json.dumps(analise, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Salva Markdown
    md_path = REPORTS_DIR / f"{base_nome}.md"
    md_path.write_text(
        gerar_markdown(analise, work_item_id, titulo), encoding="utf-8"
    )
    print(f"\n💾 Relatório Markdown: {md_path}")

    # Salva HTML (opcional)
    if gerar_relatorio_html:
        try:
            html_content = gerar_html(analise, work_item_id, titulo)
            html_path    = REPORTS_DIR / f"{base_nome}.html"
            html_path.write_text(html_content, encoding="utf-8")
            print(f"🌐 Relatório HTML:     {html_path}")
        except FileNotFoundError as e:
            print(f"⚠️  {e}")

    # Posta comentário (opcional)
    if postar_comentario:
        print(f"\n📝 Postando comentário na task #{work_item_id}...")
        sucesso = comentar_na_task(work_item_id, analise, titulo)
        if sucesso:
            print("   ✓ Comentário postado com sucesso!")
        else:
            print("   ✗ Falha ao postar. Verifique as permissões do PAT.")

    print(f"\n{'═'*58}")
    print(f"  Análise concluída!")
    print(f"{'═'*58}\n")

    return analise


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    task_id  = int(sys.argv[1])
    comentar = "--comentar" in sys.argv
    html     = "--html"     in sys.argv

    try:
        analisar_task(task_id, postar_comentario=comentar, gerar_relatorio_html=html)
    except requests.HTTPError as e:
        print(f"\n❌ Erro Azure DevOps [{e.response.status_code}]: {e}")
        if e.response.status_code == 401:
            print("   → PAT inválido ou expirado. Gere um novo em Azure DevOps.")
        elif e.response.status_code == 404:
            print("   → Task não encontrada. Verifique AZURE_ORG, AZURE_PROJECT e o ID.")
    except RuntimeError as e:
        msg = str(e)
        print(f"\n❌ Erro Gemini API: {msg}")
        if "429" in msg:
            print("   → Rate limit atingido. Aguarde alguns minutos e tente novamente.")
            print("   → Limite gratuito: 15 requisições/minuto · 1.500/dia.")
        elif "API_KEY_INVALID" in msg or "API key not valid" in msg:
            print("   → Chave inválida. Siga os passos abaixo para gerar uma nova:")
            print("   1. Acesse https://aistudio.google.com/apikey")
            print("   2. Clique em 'Create API Key'")
            print("   3. Copie a chave e substitua o valor de GEMINI_API_KEY no arquivo .env")
        else:
            print("   → Erro inesperado. Verifique os dados no arquivo .env")
    except ValueError as e:
        print(f"\n❌ Configuração: {e}")
    except KeyboardInterrupt:
        print("\n\nInterrompido pelo usuário.")