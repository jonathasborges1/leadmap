import argparse
import asyncio
import sys

from database import (
    init_db,
    insert_lead,
    get_visited_urls,
    get_known_lead_keys,
    get_known_lead_names,
    get_leads_without_website,
    get_stats,
    count_leads,
)
from scraper import scrape
from exporter import export_csv


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LeadMap — coleta escritórios de advocacia sem site em Manaus/AM"
    )
    parser.add_argument(
        "-n", "--limite",
        type=int,
        default=100,
        metavar="N",
        help="Quantidade máxima de leads a coletar (padrão: 100)",
    )
    parser.add_argument(
        "--visivel",
        action="store_true",
        default=False,
        help="Abre o navegador visível (útil para depuração)",
    )
    return parser.parse_args()


def _print_stats() -> None:
    s = get_stats()
    print("\n" + "─" * 55)
    print(f"  Histórico acumulado no banco")
    print(f"  {'Total mapeado:':<28} {s['total']:>5}")
    print(f"  {'✓  Com site (já têm presença):':<28} {s['com_site']:>5}")
    print(f"  {'✗  Sem site (leads ativos):':<28} {s['sem_site']:>5}")
    print("─" * 55)


async def main() -> None:
    args = parse_args()
    limite  = max(1, args.limite)
    headless = not args.visivel

    print("=" * 55)
    print("  LeadMap — escritórios de advocacia sem site / Manaus")
    print("=" * 55)
    print(f"  Limite desta execução: {limite} registros")
    print(f"  Navegador: {'visível' if args.visivel else 'background (headless)'}")

    init_db()

    # Carrega URLs já visitadas para evitar reprocessar estabelecimentos conhecidos
    visited_urls = get_visited_urls()
    known_lead_keys = get_known_lead_keys()
    known_lead_names = get_known_lead_names()
    if visited_urls:
        print(f"[histórico] {len(visited_urls)} estabelecimentos já mapeados — serão pulados")
    else:
        print("[histórico] Sem URLs anteriores para pular antes da visita")

    if known_lead_keys:
        print(f"[histórico] {len(known_lead_keys)} identidades nome+telefone/endereço já conhecidas")
    if known_lead_names:
        print(f"[histórico] {len(known_lead_names)} nomes já conhecidos para pular na listagem")

    inserted = 0

    def save_during_scrape(lead: dict) -> None:
        nonlocal inserted
        if insert_lead(lead):
            inserted += 1
            print(f"[db]   salvo em tempo real: {lead.get('nome', '')}")
        else:
            print(f"[db]   já existia, não salvo: {lead.get('nome', '')}")

    print(f"\n[main] Iniciando coleta...")
    raw_leads = await scrape(
        max_records=limite,
        visited_urls=visited_urls,
        known_lead_keys=known_lead_keys,
        known_lead_names=known_lead_names,
        on_lead=save_during_scrape,
        headless=headless,
    )

    if not raw_leads:
        print("[main] Nenhum resultado novo coletado.")
        _print_stats()
        sys.exit(0)

    print(f"\n[main] {len(raw_leads)} novos candidatos coletados.")
    print(f"[db]   {inserted} novos registros salvos em tempo real")

    sem_site = get_leads_without_website()
    print(f"\n[filtro] {len(sem_site)} leads SEM site identificados.")

    if sem_site:
        path = export_csv(sem_site)
        print(f"[export] CSV gerado em: {path}")

    _print_stats()
    print("\nPronto!")


if __name__ == "__main__":
    asyncio.run(main())
