import sqlite3
from pathlib import Path
from typing import Optional

from utils import lead_identity_key, normalize_text

DB_PATH = Path(__file__).parent / "leadmap.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS leads (
                id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                nome                    TEXT NOT NULL,
                endereco                TEXT,
                telefone                TEXT,
                website                 TEXT,
                origem                  TEXT,
                data_coleta             TEXT,
                possui_presenca_digital INTEGER DEFAULT 0,
                place_url               TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_nome_tel ON leads(nome, telefone)")

        existing = {row[1] for row in conn.execute("PRAGMA table_info(leads)")}
        if "place_url" not in existing:
            conn.execute("ALTER TABLE leads ADD COLUMN place_url TEXT")
        if "contatado" not in existing:
            conn.execute("ALTER TABLE leads ADD COLUMN contatado INTEGER DEFAULT 0")

        # Índice único garante sem duplicatas por URL (equivalente a UNIQUE constraint)
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_place_url ON leads(place_url)"
            " WHERE place_url IS NOT NULL"
        )


def get_visited_urls() -> set:
    """Retorna todas as URLs do Maps já visitadas em execuções anteriores."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT place_url FROM leads WHERE place_url IS NOT NULL"
        ).fetchall()
        return {row[0] for row in rows}


def get_known_lead_keys() -> set:
    """Retorna chaves nome+telefone/endereco já mapeadas no banco."""
    with get_conn() as conn:
        rows = conn.execute("SELECT nome, telefone, endereco FROM leads").fetchall()
        return {key for key in (lead_identity_key(dict(row)) for row in rows) if key}


def get_known_lead_names() -> set:
    """Retorna nomes normalizados já mapeados no banco."""
    with get_conn() as conn:
        rows = conn.execute("SELECT nome FROM leads").fetchall()
        return {name for name in (normalize_text(row["nome"]) for row in rows) if name}


def _is_duplicate(conn: sqlite3.Connection, nome: str, telefone: str, endereco: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM leads WHERE nome = ? AND (telefone = ? OR endereco = ?) LIMIT 1",
        (nome, telefone or "", endereco or ""),
    ).fetchone()
    return row is not None


def insert_lead(lead: dict) -> bool:
    """Insere lead se não for duplicata. Retorna True em caso de sucesso."""
    with get_conn() as conn:
        # Checa por URL exata primeiro (mais rápido e confiável)
        place_url = lead.get("place_url")
        if place_url:
            if conn.execute(
                "SELECT 1 FROM leads WHERE place_url = ? LIMIT 1", (place_url,)
            ).fetchone():
                return False

        if _is_duplicate(
            conn,
            lead.get("nome", ""),
            lead.get("telefone", ""),
            lead.get("endereco", ""),
        ):
            return False

        conn.execute(
            """
            INSERT INTO leads
                (nome, endereco, telefone, website, origem, data_coleta,
                 possui_presenca_digital, place_url)
            VALUES
                (:nome, :endereco, :telefone, :website, :origem, :data_coleta,
                 :possui_presenca_digital, :place_url)
            """,
            {
                "nome":                   lead.get("nome"),
                "endereco":               lead.get("endereco"),
                "telefone":               lead.get("telefone"),
                "website":                lead.get("website"),
                "origem":                 lead.get("origem"),
                "data_coleta":            lead.get("data_coleta"),
                "possui_presenca_digital": 1 if lead.get("possui_presenca_digital") else 0,
                "place_url":              place_url,
            },
        )
        return True


def get_leads_without_website() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM leads WHERE (website IS NULL OR website = '') ORDER BY nome"
        ).fetchall()
        return [dict(r) for r in rows]


def get_leads_with_website() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM leads WHERE website IS NOT NULL AND website != '' ORDER BY nome"
        ).fetchall()
        return [dict(r) for r in rows]


def set_contatado(lead_id: int, value: bool) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE leads SET contatado = ? WHERE id = ?",
            (1 if value else 0, lead_id),
        )
        return cur.rowcount > 0


def search_leads(query: str = "", status: str = "todos", order_by: str = "nome", contatado: str = "todos") -> list[dict]:
    clauses: list[str] = []
    params: list[str] = []

    query = query.strip()
    if query:
        clauses.append(
            "(nome LIKE ? OR endereco LIKE ? OR telefone LIKE ? OR website LIKE ? OR origem LIKE ?)"
        )
        like = f"%{query}%"
        params.extend([like, like, like, like, like])

    if status == "sem_site":
        clauses.append("(website IS NULL OR website = '')")
    elif status == "com_site":
        clauses.append("(website IS NOT NULL AND website != '')")

    if contatado == "sim":
        clauses.append("contatado = 1")
    elif contatado == "nao":
        clauses.append("(contatado IS NULL OR contatado = 0)")

    order_options = {
        "nome": "nome COLLATE NOCASE ASC",
        "status_sem_site": "(website IS NOT NULL AND website != '') ASC, nome COLLATE NOCASE ASC",
        "status_com_site": "(website IS NOT NULL AND website != '') DESC, nome COLLATE NOCASE ASC",
        "recentes": "id DESC",
        "antigos": "id ASC",
    }
    order_sql = order_options.get(order_by, order_options["nome"])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM leads {where} ORDER BY {order_sql}"

    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def get_lead(lead_id: int) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return dict(row) if row else None


def save_lead(lead: dict, lead_id: Optional[int] = None) -> int:
    place_url = lead.get("place_url", "").strip()
    payload = {
        "nome": lead.get("nome", "").strip(),
        "endereco": lead.get("endereco", "").strip(),
        "telefone": lead.get("telefone", "").strip(),
        "website": lead.get("website", "").strip(),
        "origem": lead.get("origem", "").strip(),
        "data_coleta": lead.get("data_coleta", "").strip(),
        "possui_presenca_digital": 1 if lead.get("possui_presenca_digital") else 0,
        "place_url": place_url or None,
    }

    with get_conn() as conn:
        if lead_id is None:
            cur = conn.execute(
                """
                INSERT INTO leads
                    (nome, endereco, telefone, website, origem, data_coleta,
                     possui_presenca_digital, place_url)
                VALUES
                    (:nome, :endereco, :telefone, :website, :origem, :data_coleta,
                     :possui_presenca_digital, :place_url)
                """,
                payload,
            )
            return int(cur.lastrowid)

        conn.execute(
            """
            UPDATE leads
               SET nome = :nome,
                   endereco = :endereco,
                   telefone = :telefone,
                   website = :website,
                   origem = :origem,
                   data_coleta = :data_coleta,
                   possui_presenca_digital = :possui_presenca_digital,
                   place_url = :place_url,
                   contatado = :contatado
             WHERE id = :id
            """,
            {**payload, "contatado": 1 if lead.get("contatado") else 0, "id": lead_id},
        )
        return lead_id


def delete_lead(lead_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
        return cur.rowcount > 0


def get_stats() -> dict:
    with get_conn() as conn:
        total     = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
        com_site  = conn.execute(
            "SELECT COUNT(*) FROM leads WHERE website IS NOT NULL AND website != ''"
        ).fetchone()[0]
        sem_site  = total - com_site
        return {"total": total, "com_site": com_site, "sem_site": sem_site}


def count_leads() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
