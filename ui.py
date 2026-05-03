from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlparse

from database import (
    delete_lead,
    get_lead,
    get_stats,
    init_db,
    save_lead,
    search_leads,
    set_contatado,
)
from exporter import export_csv, export_json

HOST = "127.0.0.1"
PORT = 8080
_HERE = Path(__file__).parent

# ---------------------------------------------------------------------------
# Scraper process state (shared across request threads)
# ---------------------------------------------------------------------------
_process: Optional[subprocess.Popen] = None
_log_lines: list = []
_log_lock = threading.Lock()
_ANSI = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])|\r")


def _stream_output(proc: subprocess.Popen) -> None:
    for raw in iter(proc.stdout.readline, b""):
        line = _ANSI.sub("", raw.decode("utf-8", errors="replace")).strip()
        if line:
            with _log_lock:
                _log_lines.append(line)
    proc.wait()
    with _log_lock:
        _log_lines.append(f"─── processo finalizado (código {proc.returncode}) ───")


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------

def _html(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def _checked(value: object) -> str:
    return " checked" if value else ""


def _status_label(lead: dict) -> str:
    return "Com site" if lead.get("website") else "Sem site"


def _form_value(data: dict, key: str) -> str:
    return _html(data.get(key, ""))


def _layout(title: str, body: str, flash: str = "") -> bytes:
    stats = get_stats()
    flash_html = f'<div class="flash">{_html(flash)}</div>' if flash else ""
    html = f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_html(title)} - LeadMap</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f5f6f8; --surface: #ffffff; --surface-raised: #ffffff;
      --line: #d7dce2; --text: #1d232b; --muted: #687382;
      --primary: #155eef; --primary-dark: #0f46b5;
      --danger: #bd1e1e; --ok: #1d7a4d; --warn: #9a6100;
      --header-bg: #17202a; --header-text: #ffffff;
      --input-bg: #ffffff; --secondary-hover: #edf0f4;
      --table-head: #eef1f5; --table-head-text: #3d4652;
      --flash-bg: #eaf2ff; --flash-line: #b8d2ff; --flash-text: #12336b;
      --pill-ok-bg: #e2f5ec; --pill-warn-bg: #fff0d0;
      --log-bg: #f0f2f5; --log-text: #3d4652;
    }}
    [data-theme="dark"] {{
      --bg: #101418; --surface: #171d24; --surface-raised: #1d252e;
      --line: #303a46; --text: #e7edf4; --muted: #a2adba;
      --primary: #6ea8ff; --primary-dark: #4e86dc;
      --danger: #e06060; --ok: #70d39b; --warn: #f0be61;
      --header-bg: #0b0f14; --header-text: #f2f6fb;
      --input-bg: #111820; --secondary-hover: #26313d;
      --table-head: #202832; --table-head-text: #c7d0dc;
      --flash-bg: #172944; --flash-line: #31527e; --flash-text: #d7e7ff;
      --pill-ok-bg: #123826; --pill-warn-bg: #3c2c12;
      --log-bg: #0b0f14; --log-text: #8ba0b8;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; background:var(--bg); color:var(--text); }}
    header {{ background:var(--header-bg); color:var(--header-text); padding:16px 24px; }}
    header .bar {{ max-width:1200px; margin:0 auto; display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap; }}
    h1 {{ margin:0; font-size:20px; font-weight:700; }}
    nav {{ display:flex; gap:8px; flex-wrap:wrap; }}
    .header-actions {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
    main {{ max-width:1200px; margin:0 auto; padding:24px 24px 48px; }}
    .stats {{ display:grid; grid-template-columns:repeat(3,minmax(130px,1fr)); gap:12px; margin-bottom:18px; }}
    .stat {{ background:var(--surface); border:1px solid var(--line); border-radius:8px; padding:12px 16px; }}
    .stat strong {{ display:block; font-size:22px; margin-bottom:2px; }}
    .stat span {{ color:var(--muted); font-size:13px; }}
    .toolbar {{ display:grid; grid-template-columns:minmax(200px,1fr) 160px 200px auto auto; gap:10px; align-items:end; margin-bottom:16px; }}
    label {{ display:block; font-size:13px; color:var(--muted); margin-bottom:5px; }}
    input,select,textarea {{ width:100%; border:1px solid var(--line); border-radius:7px; padding:9px 11px; font:inherit; background:var(--input-bg); color:var(--text); }}
    textarea {{ min-height:80px; resize:vertical; }}
    .button,button {{ display:inline-flex; align-items:center; justify-content:center; min-height:38px; border:1px solid transparent; border-radius:7px; padding:8px 13px; background:var(--primary); color:white; font:inherit; font-weight:650; text-decoration:none; cursor:pointer; white-space:nowrap; }}
    .button:hover,button:hover {{ background:var(--primary-dark); }}
    .button.secondary {{ background:var(--surface-raised); color:var(--text); border-color:var(--line); }}
    .button.secondary:hover {{ background:var(--secondary-hover); }}
    .button.danger,button.danger {{ background:var(--danger); }}
    button:disabled {{ opacity:.35; cursor:not-allowed; pointer-events:none; }}
    .table-wrap {{ overflow:auto; background:var(--surface); border:1px solid var(--line); border-radius:8px; }}
    table {{ width:100%; border-collapse:collapse; min-width:900px; }}
    th,td {{ border-bottom:1px solid var(--line); padding:10px 12px; text-align:left; vertical-align:top; font-size:14px; }}
    th {{ background:var(--table-head); color:var(--table-head-text); font-size:12px; text-transform:uppercase; }}
    tr:last-child td {{ border-bottom:0; }}
    .muted {{ color:var(--muted); }}
    .pill {{ display:inline-block; border-radius:999px; padding:3px 9px; font-size:12px; font-weight:700; }}
    .pill.ok {{ background:var(--pill-ok-bg); color:var(--ok); }}
    .pill.warn {{ background:var(--pill-warn-bg); color:var(--warn); }}
    .actions {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; }}
    .inline-form {{ display:inline; }}
    .form-grid {{ display:grid; grid-template-columns:repeat(2,minmax(200px,1fr)); gap:14px; background:var(--surface); border:1px solid var(--line); border-radius:8px; padding:18px; }}
    .full {{ grid-column:1/-1; }}
    .checkline {{ display:flex; align-items:center; gap:9px; min-height:38px; }}
    .checkline input {{ width:auto; }}
    .form-actions {{ display:flex; gap:10px; margin-top:16px; flex-wrap:wrap; }}
    .flash {{ border:1px solid var(--flash-line); background:var(--flash-bg); color:var(--flash-text); border-radius:8px; padding:11px 13px; margin-bottom:16px; }}
    .empty {{ background:var(--surface); border:1px dashed var(--line); border-radius:8px; padding:28px; text-align:center; color:var(--muted); }}
    @media(max-width:720px) {{ header {{ padding:14px 16px; }} main {{ padding:16px 16px 32px; }} .stats,.toolbar,.form-grid {{ grid-template-columns:1fr; }} }}
    @keyframes blink {{ 0%,100%{{opacity:1}} 50%{{opacity:.3}} }}
  </style>
  <script>
    (function(){{
      const t=localStorage.getItem("leadmap-theme");
      const d=window.matchMedia&&window.matchMedia("(prefers-color-scheme:dark)").matches;
      document.documentElement.dataset.theme=t||(d?"dark":"light");
    }})();
  </script>
</head>
<body>
  <header>
    <div class="bar">
      <h1>LeadMap</h1>
      <div class="header-actions">
        <nav>
          <a class="button secondary" href="/">Leads</a>
          <a class="button secondary" href="/collect">Coletar</a>
          <a class="button secondary" href="/new">Novo lead</a>
          <a class="button secondary" href="/export">Exportar CSV</a>
          <a class="button secondary" href="/export-json">Exportar JSON</a>
        </nav>
        <button class="button secondary" type="button" id="theme-toggle">Tema</button>
      </div>
    </div>
  </header>
  <main>
    <section class="stats">
      <div class="stat"><strong id="stat-total">{stats["total"]}</strong><span>Total mapeado</span></div>
      <div class="stat"><strong id="stat-sem-site">{stats["sem_site"]}</strong><span>Sem site</span></div>
      <div class="stat"><strong id="stat-com-site">{stats["com_site"]}</strong><span>Com site</span></div>
    </section>
    {flash_html}
    {body}
  </main>
  <script>
    (function(){{
      const btn=document.getElementById("theme-toggle");
      const root=document.documentElement;
      function sync(){{ btn.textContent=root.dataset.theme==="dark"?"Tema claro":"Tema escuro"; }}
      btn.addEventListener("click",function(){{
        root.dataset.theme=root.dataset.theme==="dark"?"light":"dark";
        localStorage.setItem("leadmap-theme",root.dataset.theme);
        sync();
      }});
      sync();

      function refreshTopStats() {{
        fetch('/api/stats', {{cache: 'no-store'}})
          .then(function(r) {{ return r.json(); }})
          .then(function(s) {{
            var total = document.getElementById('stat-total');
            var semSite = document.getElementById('stat-sem-site');
            var comSite = document.getElementById('stat-com-site');
            if (total) total.textContent = s.total;
            if (semSite) semSite.textContent = s.sem_site;
            if (comSite) comSite.textContent = s.com_site;
          }})
          .catch(function() {{}});
      }}

      refreshTopStats();
      setInterval(refreshTopStats, 2000);
    }})();
  </script>
</body>
</html>"""
    return html.encode("utf-8")


# ---------------------------------------------------------------------------
# Collect page (scraper controls + real-time log)
# ---------------------------------------------------------------------------

def _collect_page() -> bytes:
    body = """
<div style="display:grid;grid-template-columns:300px 1fr;gap:20px;align-items:start">

  <!-- Controls -->
  <div style="background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:18px;display:flex;flex-direction:column;gap:14px">
    <h2 style="margin:0;font-size:16px">Controles da coleta</h2>

    <div>
      <label for="inp-limite">Limite de registros</label>
      <input type="number" id="inp-limite" value="100" min="1" max="500">
    </div>

    <div style="display:flex;gap:10px">
      <button id="btn-start" onclick="startScraper()" style="flex:1">&#9654; Iniciar</button>
      <button id="btn-stop" class="danger" onclick="stopScraper()" style="flex:1" disabled>&#9632; Parar</button>
    </div>

    <div style="display:flex;align-items:center;gap:8px;font-size:13px;color:var(--muted)">
      <span id="sdot" style="width:9px;height:9px;border-radius:50%;background:var(--muted);flex-shrink:0;display:inline-block"></span>
      <span id="stxt">Ocioso</span>
    </div>

    <div style="border-top:1px solid var(--line);padding-top:14px">
      <div style="font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;margin-bottom:10px">Histórico</div>
      <div id="stats-panel" style="font-size:14px;display:flex;flex-direction:column;gap:6px"></div>
    </div>

    <div style="border-top:1px solid var(--line);padding-top:14px">
      <div style="font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;margin-bottom:10px">Últimos salvos</div>
      <div id="recent-panel" style="font-size:13px;display:flex;flex-direction:column;gap:8px"></div>
    </div>

    <div style="border-top:1px solid var(--line);padding-top:14px">
      <a class="button secondary" href="/" style="width:100%;justify-content:center">Ver tabela de leads</a>
    </div>
  </div>

  <!-- Log -->
  <div style="background:var(--surface);border:1px solid var(--line);border-radius:8px;overflow:hidden">
    <div style="padding:10px 14px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center">
      <span style="font-size:13px;font-weight:600;color:var(--muted)">Log em tempo real</span>
      <button class="secondary" onclick="clearLog()" style="font-size:12px;min-height:28px;padding:4px 10px">Limpar</button>
    </div>
    <pre id="log"
         style="margin:0;padding:14px;font-family:'SF Mono','Fira Code',Consolas,monospace;font-size:12px;line-height:1.6;
                min-height:460px;max-height:600px;overflow-y:auto;
                background:var(--log-bg);color:var(--log-text);white-space:pre-wrap;word-break:break-word"></pre>
  </div>

</div>

<script>
(function(){
  var sse = null, poll = null;

  function setRunning(on) {
    document.getElementById('btn-start').disabled = on;
    document.getElementById('btn-stop').disabled  = !on;
    var dot = document.getElementById('sdot');
    dot.style.background  = on ? 'var(--ok)' : 'var(--muted)';
    dot.style.animation   = on ? 'blink 1s ease-in-out infinite' : 'none';
    document.getElementById('stxt').textContent = on ? 'Coletando…' : 'Ocioso';
  }

  function appendLog(text) {
    var pre = document.getElementById('log');
    pre.textContent += text + '\\n';
    pre.scrollTop = pre.scrollHeight;
  }

  function esc(text) {
    return String(text || '').replace(/[&<>"']/g, function(ch) {
      return {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch];
    });
  }

  window.clearLog = function() {
    document.getElementById('log').textContent = '';
  };

  function refreshStats() {
    fetch('/api/stats', {cache: 'no-store'}).then(function(r){ return r.json(); }).then(function(s) {
      var total = document.getElementById('stat-total');
      var semSite = document.getElementById('stat-sem-site');
      var comSite = document.getElementById('stat-com-site');
      if (total) total.textContent = s.total;
      if (semSite) semSite.textContent = s.sem_site;
      if (comSite) comSite.textContent = s.com_site;

      document.getElementById('stats-panel').innerHTML =
        '<div><strong>' + s.total    + '</strong> total mapeado</div>' +
        '<div style="color:var(--ok)"><strong>'   + s.sem_site + '</strong> sem site (leads)</div>' +
        '<div style="color:var(--muted)"><strong>' + s.com_site + '</strong> com site</div>';
    });

    fetch('/api/recent', {cache: 'no-store'}).then(function(r){ return r.json(); }).then(function(items) {
      var panel = document.getElementById('recent-panel');
      if (!items.length) {
        panel.innerHTML = '<span style="color:var(--muted)">Nenhum lead salvo ainda.</span>';
        return;
      }
      panel.innerHTML = items.map(function(item) {
        var status = item.website ? 'Com site' : 'Sem site';
        return '<div style="border:1px solid var(--line);border-radius:7px;padding:8px;background:var(--surface-raised)">' +
          '<strong style="display:block;margin-bottom:3px">' + esc(item.nome) + '</strong>' +
          '<span style="color:var(--muted)">' + esc(status) + ' · #' + esc(item.id) + '</span>' +
        '</div>';
      }).join('');
    });
  }

  function connectSSE() {
    if (sse) { sse.close(); sse = null; }
    sse = new EventSource('/stream');
    sse.onmessage = function(e) {
      var line = JSON.parse(e.data);
      if (line) appendLog(line);
    };
    sse.onerror = function() { setTimeout(connectSSE, 2000); };
  }

  function startPoll() {
    if (poll) return;
    poll = setInterval(function() {
      refreshStats();
      fetch('/api/status').then(function(r){ return r.json(); }).then(function(d) {
        if (!d.running) {
          setRunning(false);
          clearInterval(poll); poll = null;
          refreshStats();
        }
      });
    }, 3000);
  }

  window.startScraper = function() {
    var limite = document.getElementById('inp-limite').value || '100';
    fetch('/api/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: 'limite=' + encodeURIComponent(limite)
    }).then(function(r){ return r.json(); }).then(function(d) {
      if (d.error) { appendLog('! ' + d.error); return; }
      clearLog();
      setRunning(true);
      connectSSE();
      startPoll();
    });
  };

  window.stopScraper = function() {
    fetch('/api/stop', {method:'POST'}).then(function(){ setRunning(false); });
  };

  // Init on page load
  refreshStats();
  setInterval(refreshStats, 3000);
  connectSSE();
  fetch('/api/status').then(function(r){ return r.json(); }).then(function(d) {
    if (d.running) { setRunning(true); startPoll(); }
  });
})();
</script>
"""
    return _layout("Coletar", body)


# ---------------------------------------------------------------------------
# Lead list / form helpers (unchanged)
# ---------------------------------------------------------------------------

def _lead_form(action: str, lead: Optional[dict] = None, title: str = "Lead") -> str:
    lead = lead or {}
    checked = _checked(lead.get("possui_presenca_digital"))
    return f"""
<h2>{_html(title)}</h2>
<form method="post" action="{_html(action)}">
  <div class="form-grid">
    <div class="full">
      <label for="nome">Nome</label>
      <input id="nome" name="nome" value="{_form_value(lead, "nome")}" required>
    </div>
    <div>
      <label for="telefone">Telefone</label>
      <input id="telefone" name="telefone" value="{_form_value(lead, "telefone")}">
    </div>
    <div>
      <label for="website">Website</label>
      <input id="website" name="website" value="{_form_value(lead, "website")}">
    </div>
    <div class="full">
      <label for="endereco">Endereço</label>
      <textarea id="endereco" name="endereco">{_form_value(lead, "endereco")}</textarea>
    </div>
    <div>
      <label for="origem">Origem</label>
      <input id="origem" name="origem" value="{_form_value(lead, "origem")}">
    </div>
    <div>
      <label for="data_coleta">Data da coleta</label>
      <input id="data_coleta" name="data_coleta" value="{_form_value(lead, "data_coleta")}">
    </div>
    <div class="full">
      <label for="place_url">URL do Google Maps</label>
      <input id="place_url" name="place_url" value="{_form_value(lead, "place_url")}">
    </div>
    <div class="full checkline">
      <input id="possui_presenca_digital" name="possui_presenca_digital" type="checkbox" value="1"{checked}>
      <label for="possui_presenca_digital">Possui presença digital</label>
    </div>
  </div>
  <div class="form-actions">
    <button type="submit">Salvar</button>
    <a class="button secondary" href="/">Cancelar</a>
  </div>
</form>"""


def _index_page(query: str, status: str, order_by: str, contatado: str = "todos", flash: str = "") -> bytes:
    order_options = {
        "nome": "Nome",
        "status_sem_site": "Status: sem site primeiro",
        "status_com_site": "Status: com site primeiro",
        "recentes": "Mais recentes",
        "antigos": "Mais antigos",
    }
    if order_by not in order_options:
        order_by = "nome"

    leads = search_leads(query=query, status=status, order_by=order_by, contatado=contatado)

    def sort_url(next_order: str) -> str:
        return f"/?{urlencode({'q': query, 'status': status, 'order_by': next_order, 'contatado': contatado})}"

    def sort_mark(active: str) -> str:
        return '<span class="sort-mark" style="color:var(--primary)">▲</span>' if order_by == active else ""

    rows = []
    for lead in leads:
        status_class = "ok" if lead.get("website") else "warn"
        website = lead.get("website") or ""
        if website:
            href = website if website.startswith(("http://", "https://")) else f"https://{website}"
            website_html = f'<a href="{_html(href)}" target="_blank" rel="noreferrer">{_html(website)}</a>'
        else:
            website_html = ""
        is_contatado = bool(lead.get("contatado"))
        ct_class = "pill ok" if is_contatado else "pill warn"
        ct_label = "✓ Contatado" if is_contatado else "Contatar"
        ct_val   = "1" if is_contatado else "0"
        rows.append(f"""
<tr id="row-{_html(lead.get('id'))}">
  <td>{_html(lead.get("id"))}</td>
  <td><strong>{_html(lead.get("nome"))}</strong><br><span class="muted">{_html(lead.get("endereco"))}</span></td>
  <td>{_html(lead.get("telefone"))}</td>
  <td>{website_html}</td>
  <td><span class="pill {status_class}">{_status_label(lead)}</span></td>
  <td><button class="{ct_class}" data-id="{_html(lead.get('id'))}" data-val="{ct_val}" onclick="toggleContatado(this)">{ct_label}</button></td>
  <td>{_html(lead.get("origem"))}</td>
  <td>
    <div class="actions">
      <a class="button secondary" href="/edit?id={_html(lead.get('id'))}">Editar</a>
      <form class="inline-form" method="post" action="/delete" onsubmit="return confirm('Remover este lead?');">
        <input type="hidden" name="id" value="{_html(lead.get('id'))}">
        <button class="danger" type="submit">Excluir</button>
      </form>
    </div>
  </td>
</tr>""")

    table_inner = (
        f"""<div class="table-wrap"><table>
  <thead><tr>
    <th>ID {sort_mark('antigos')}</th>
    <th>Lead {sort_mark('nome')}</th>
    <th>Telefone</th><th>Website</th>
    <th>Status {sort_mark('status_sem_site')}</th>
    <th>Contato</th>
    <th>Origem</th><th>Ações</th>
  </tr></thead>
  <tbody>{''.join(rows)}</tbody>
</table></div>"""
        if rows
        else '<div class="empty">Nenhum lead encontrado para esse filtro.</div>'
    )
    table = f'<div id="leads-container">{table_inner}</div>'

    body = f"""
<div class="muted" style="font-size:13px;margin:-4px 0 14px">
  A tabela atualiza automaticamente a cada 5 segundos para mostrar novos registros salvos durante a coleta.
</div>
<form class="toolbar" method="get" action="/">
  <div>
    <label for="q">Buscar</label>
    <input id="q" name="q" value="{_html(query)}" placeholder="Nome, endereço, telefone, site…">
  </div>
  <div>
    <label for="status">Status</label>
    <select id="status" name="status">
      <option value="todos"{' selected' if status=='todos' else ''}>Todos</option>
      <option value="sem_site"{' selected' if status=='sem_site' else ''}>Sem site</option>
      <option value="com_site"{' selected' if status=='com_site' else ''}>Com site</option>
    </select>
  </div>
  <div>
    <label for="contatado">Contato</label>
    <select id="contatado" name="contatado">
      <option value="todos"{' selected' if contatado=='todos' else ''}>Todos</option>
      <option value="nao"{' selected' if contatado=='nao' else ''}>Não contatado</option>
      <option value="sim"{' selected' if contatado=='sim' else ''}>Contatado</option>
    </select>
  </div>
  <div>
    <label for="order_by">Ordenar por</label>
    <select id="order_by" name="order_by">
      {''.join(f'<option value="{_html(v)}"{" selected" if v==order_by else ""}>{_html(l)}</option>' for v,l in order_options.items())}
    </select>
  </div>
  <button type="submit">Filtrar</button>
  <a class="button secondary" href="/">Limpar</a>
</form>
{table}
<script>
function toggleContatado(btn) {{
  var id  = btn.dataset.id;
  var cur = btn.dataset.val === '1';
  var next = cur ? 0 : 1;
  btn.disabled = true;
  fetch('/api/contatado', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/x-www-form-urlencoded'}},
    body: 'id=' + id + '&value=' + next
  }}).then(function(r) {{ return r.json(); }}).then(function(d) {{
    if (d.ok) {{
      btn.dataset.val = String(next);
      btn.textContent = next ? '✓ Contatado' : 'Contatar';
      btn.className   = next ? 'pill ok' : 'pill warn';
    }}
  }}).finally(function() {{ btn.disabled = false; }});
}}

function esc(text) {{
  return String(text || '').replace(/[&<>"']/g, function(ch) {{
    return {{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[ch];
  }});
}}

var _leadsFingerprint = null;

function refreshLeads() {{
  var q         = (document.getElementById('q')         || {{}}).value || '';
  var status    = (document.getElementById('status')    || {{}}).value || 'todos';
  var order_by  = (document.getElementById('order_by')  || {{}}).value || 'recentes';
  var contatado = (document.getElementById('contatado') || {{}}).value || 'todos';
  var params = 'q=' + encodeURIComponent(q) + '&status=' + encodeURIComponent(status) +
    '&order_by=' + encodeURIComponent(order_by) + '&contatado=' + encodeURIComponent(contatado);
  fetch('/api/leads?' + params, {{cache: 'no-store'}})
    .then(function(r) {{ return r.json(); }})
    .then(function(leads) {{
      var fp = leads.length + ':' + (leads.length ? leads[0].id + ',' + leads[leads.length - 1].id : '');
      if (fp === _leadsFingerprint) return;
      _leadsFingerprint = fp;

      var container = document.getElementById('leads-container');
      if (!container) return;
      if (!leads.length) {{
        container.innerHTML = '<div class="empty">Nenhum lead encontrado para esse filtro.</div>';
        return;
      }}
      var rows = leads.map(function(lead) {{
        var statusClass = lead.website ? 'ok' : 'warn';
        var statusLabel = lead.website ? 'Com site' : 'Sem site';
        var websiteHtml = '';
        if (lead.website) {{
          var href = (lead.website.indexOf('http') === 0) ? lead.website : 'https://' + lead.website;
          websiteHtml = '<a href="' + esc(href) + '" target="_blank" rel="noreferrer">' + esc(lead.website) + '</a>';
        }}
        var isContatado = !!lead.contatado;
        var ctClass = isContatado ? 'pill ok' : 'pill warn';
        var ctLabel = isContatado ? '✓ Contatado' : 'Contatar';
        var ctVal   = isContatado ? '1' : '0';
        return '<tr id="row-' + lead.id + '">' +
          '<td>' + lead.id + '</td>' +
          '<td><strong>' + esc(lead.nome) + '</strong><br><span class="muted">' + esc(lead.endereco || '') + '</span></td>' +
          '<td>' + esc(lead.telefone || '') + '</td>' +
          '<td>' + websiteHtml + '</td>' +
          '<td><span class="pill ' + statusClass + '">' + statusLabel + '</span></td>' +
          '<td><button class="' + ctClass + '" data-id="' + lead.id + '" data-val="' + ctVal + '" onclick="toggleContatado(this)">' + ctLabel + '</button></td>' +
          '<td>' + esc(lead.origem || '') + '</td>' +
          '<td><div class="actions">' +
            '<a class="button secondary" href="/edit?id=' + lead.id + '">Editar</a>' +
            '<form class="inline-form" method="post" action="/delete" onsubmit="return confirm(\'Remover este lead?\')">' +
              '<input type="hidden" name="id" value="' + lead.id + '">' +
              '<button class="danger" type="submit">Excluir</button>' +
            '</form>' +
          '</div></td>' +
        '</tr>';
      }}).join('');
      container.innerHTML =
        '<div class="table-wrap"><table>' +
        '<thead><tr><th>ID</th><th>Lead</th><th>Telefone</th><th>Website</th>' +
        '<th>Status</th><th>Contato</th><th>Origem</th><th>Ações</th>' +
        '</tr></thead><tbody>' + rows + '</tbody></table></div>';
    }})
    .catch(function() {{}});
}}

(function(){{
  function userIsEditing() {{
    var el = document.activeElement;
    return el && ['INPUT', 'SELECT', 'TEXTAREA'].indexOf(el.tagName) >= 0;
  }}
  setInterval(function(){{
    if (!document.hidden && !userIsEditing()) {{
      refreshLeads();
    }}
  }}, 5000);
}})();
</script>"""
    return _layout("Leads", body, flash=flash)


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

def _parse_post(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length).decode("utf-8")
    data = parse_qs(raw)
    return {k: v[0] for k, v in data.items()}


def _lead_from_post(data: dict) -> dict:
    return {
        "nome": data.get("nome", ""),
        "endereco": data.get("endereco", ""),
        "telefone": data.get("telefone", ""),
        "website": data.get("website", ""),
        "origem": data.get("origem", ""),
        "data_coleta": data.get("data_coleta", ""),
        "place_url": data.get("place_url", ""),
        "possui_presenca_digital": data.get("possui_presenca_digital") == "1",
    }


class LeadMapHandler(BaseHTTPRequestHandler):

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        if parsed.path == "/":
            query     = params.get("q",         [""])[0]
            status    = params.get("status",    ["todos"])[0]
            order_by  = params.get("order_by",  ["recentes"])[0]
            contatado = params.get("contatado", ["todos"])[0]
            flash     = params.get("flash",     [""])[0]
            self._send(_index_page(query, status, order_by, contatado, flash))

        elif parsed.path == "/collect":
            self._send(_collect_page())

        elif parsed.path == "/new":
            self._send(_layout("Novo lead", _lead_form("/create", title="Novo lead")))

        elif parsed.path == "/edit":
            lead_id = int(params.get("id", ["0"])[0])
            lead = get_lead(lead_id)
            if not lead:
                self._redirect("/?flash=Lead%20não%20encontrado")
                return
            self._send(_layout("Editar lead", _lead_form(f"/update?id={lead_id}", lead, "Editar lead")))

        elif parsed.path == "/export":
            path = export_csv(search_leads(status="sem_site"))
            self._redirect(f"/?flash=CSV%20exportado%20em%20{Path(path).name}")

        elif parsed.path == "/export-json":
            path = export_json(search_leads(order_by="recentes"))
            self._redirect(f"/?flash=JSON%20exportado%20em%20{Path(path).name}")

        # JSON / SSE endpoints -----------------------------------------------

        elif parsed.path == "/stream":
            self._send_sse()

        elif parsed.path == "/api/status":
            running = _process is not None and _process.poll() is None
            self._json({"running": running})

        elif parsed.path == "/api/stats":
            self._json(get_stats())

        elif parsed.path == "/api/leads":
            query     = params.get("q",         [""])[0]
            status    = params.get("status",    ["todos"])[0]
            order_by  = params.get("order_by",  ["recentes"])[0]
            contatado = params.get("contatado", ["todos"])[0]
            self._json(search_leads(query=query, status=status, order_by=order_by, contatado=contatado))

        elif parsed.path == "/api/recent":
            leads = search_leads(order_by="recentes")[:8]
            self._json([
                {
                    "id": lead.get("id"),
                    "nome": lead.get("nome"),
                    "website": lead.get("website"),
                }
                for lead in leads
            ])

        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        global _process
        parsed = urlparse(self.path)
        data   = _parse_post(self)

        if parsed.path == "/create":
            lead_id = save_lead(_lead_from_post(data))
            self._redirect(f"/?flash=Lead%20%23{lead_id}%20criado")

        elif parsed.path == "/update":
            lead_id = int(parse_qs(parsed.query).get("id", ["0"])[0])
            save_lead(_lead_from_post(data), lead_id=lead_id)
            self._redirect(f"/?flash=Lead%20%23{lead_id}%20atualizado")

        elif parsed.path == "/delete":
            lead_id = int(data.get("id", "0"))
            delete_lead(lead_id)
            self._redirect(f"/?flash=Lead%20%23{lead_id}%20removido")

        elif parsed.path == "/api/run":
            if _process and _process.poll() is None:
                self._json({"error": "Scraper já está em execução"}, 409)
                return
            limite = int(data.get("limite", 100))
            cmd = [sys.executable, str(_HERE / "main.py"), "-n", str(limite)]
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            with _log_lock:
                _log_lines.clear()
            _process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                env=env,
            )
            threading.Thread(target=_stream_output, args=(_process,), daemon=True).start()
            self._json({"status": "started"})

        elif parsed.path == "/api/stop":
            if _process and _process.poll() is None:
                _process.terminate()
            self._json({"status": "stopped"})

        elif parsed.path == "/api/contatado":
            lead_id = int(data.get("id", "0"))
            value   = data.get("value", "0") == "1"
            ok = set_contatado(lead_id, value)
            self._json({"ok": ok})

        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    # -------------------------------------------------------------------------
    # Response helpers
    # -------------------------------------------------------------------------

    def _send(self, body: bytes, status: HTTPStatus = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: object, status: int = 200) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self.end_headers()

    def _send_sse(self) -> None:
        """Long-lived SSE response — streams log lines as they appear."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        pos = 0
        try:
            while True:
                with _log_lock:
                    batch = _log_lines[pos:]
                for line in batch:
                    pos += 1
                    self.wfile.write(f"data: {json.dumps(line)}\n\n".encode())
                    self.wfile.flush()
                if not batch:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    time.sleep(0.4)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def log_message(self, fmt: str, *args: object) -> None:
        pass  # silencia logs de acesso no terminal


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run() -> None:
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), LeadMapHandler)
    url = f"http://{HOST}:{PORT}"
    print(f"LeadMap UI  →  {url}")
    print("Ctrl+C para encerrar")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrado.")


if __name__ == "__main__":
    run()
