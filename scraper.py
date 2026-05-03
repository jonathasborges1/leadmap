import asyncio
import json
import random
import re
from datetime import date
from pathlib import Path
from typing import Optional

from playwright.async_api import async_playwright, BrowserContext, TimeoutError as PlaywrightTimeout
from tqdm import tqdm

from utils import normalize_text, normalize_phone, detect_social_media, lead_identity_key

SEARCH_TERMS = [
    # Termos gerais
    "advogado manaus",
    "escritório de advocacia manaus",
    "advogados associados manaus",
    "escritório jurídico manaus",
    # Especialidades — cada uma atrai um conjunto diferente de resultados
    "advogado trabalhista manaus",
    "advogado criminal manaus",
    "advogado família manaus",
    "advogado empresarial manaus",
    "advogado tributário manaus",
    "advogado previdenciário manaus",
    "advogado imobiliário manaus",
    "advogado civil manaus",
    "advogado divórcio manaus",
    "advogado inventário manaus",
    "advogado trabalhista amazonas",
    # Bairros com concentração comercial em Manaus
    "advogado adrianópolis manaus",
    "advogado aleixo manaus",
    "advogado chapada manaus",
    "advogado flores manaus",
    "advogado centro manaus",
    "advogado nossa senhora das graças manaus",
    "advogado ponta negra manaus",
    "advogado parque dez manaus",
    "advogado são geraldo manaus",
    "advogado dom pedro manaus",
    "advogado cachoeirinha manaus",
    "advogado japiim manaus",
    "advogado alvorada manaus",
    "advogado compensa manaus",
]

_DELAY_PAGE   = (1.5, 3.5)   # entre navegações individuais (aumentado)
_DELAY_TERM   = (4.0, 9.0)   # entre termos de busca (aumentado)
_DELAY_SCROLL = (1.0, 2.5)   # entre scrolls na lista (aumentado)

# 1 worker: mais lento, porém sem risco de padrão paralelo detectável.
# Aumente para 2 apenas se aceitar risco moderado.
MAX_WORKERS = 1

_COOKIES_FILE = Path(__file__).parent / ".browser_state.json"

# Script injetado em cada página para mascarar sinais de automação
_STEALTH_SCRIPT = """
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    Object.defineProperty(navigator, 'plugins',   { get: () => [1, 2, 3, 4, 5] });
    Object.defineProperty(navigator, 'languages', { get: () => ['pt-BR', 'pt', 'en-US', 'en'] });
    window.chrome = { runtime: {} };
"""

# Viewports comuns para variar o fingerprint
_VIEWPORTS = [
    {"width": 1280, "height": 800},
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1920, "height": 1080},
]

_VISIBLE_VIEWPORT = {"width": 960, "height": 700}
_VISIBLE_BROWSER_ARGS = [
    "--window-size=960,760",
    "--window-position=1400,80",
]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def scrape(
    max_records: int = 100,
    visited_urls: set = None,
    known_lead_keys: set = None,
    known_lead_names: set = None,
    on_lead=None,
    headless: bool = True,
) -> list[dict]:
    visited_urls = visited_urls or set()
    known_lead_keys = known_lead_keys or set()
    known_lead_names = known_lead_names or set()
    results: list[dict] = []
    seen_names: set[str] = set()
    seen_keys: set[str] = set()

    async with async_playwright() as p:
        launch_kwargs: dict = {"headless": headless}
        if not headless:
            launch_kwargs["args"] = _VISIBLE_BROWSER_ARGS
        browser = await p.chromium.launch(**launch_kwargs)

        # Carrega estado de cookies de execuções anteriores
        ctx_kwargs: dict = dict(
            locale="pt-BR",
            timezone_id="America/Manaus",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport=random.choice(_VIEWPORTS) if headless else _VISIBLE_VIEWPORT,
        )
        if _COOKIES_FILE.exists():
            ctx_kwargs["storage_state"] = str(_COOKIES_FILE)

        ctx = await browser.new_context(**ctx_kwargs)

        # Oculta sinais de automação em todas as páginas do contexto
        await ctx.add_init_script(_STEALTH_SCRIPT)

        nav_page = await ctx.new_page()

        for term in SEARCH_TERMS:
            remaining = max_records - len(results)
            if remaining <= 0:
                break

            print(f"\n[scraper] Buscando: '{term}'  (faltam {remaining} registros)")

            # Coleta candidatos extras porque muitos resultados do topo podem ser
            # conhecidos apenas por nome/telefone, especialmente em bancos antigos.
            candidate_limit = min(max(remaining * 4, remaining + 20), 120)
            new_urls, skipped = await _collect_place_urls(
                nav_page,
                term,
                limit=remaining,
                scan_limit=candidate_limit,
                visited_urls=visited_urls,
                known_lead_names=known_lead_names,
            )

            if skipped:
                tqdm.write(f"  ↩  {skipped} já mapeados — pulados durante o scroll")

            print(f"[scraper] {len(new_urls)} novas URLs para processar")

            async def accept_detail(detail: dict) -> bool:
                if len(results) >= max_records:
                    return False

                key = normalize_text(detail["nome"])
                identity_key = lead_identity_key(detail)
                if key in known_lead_names:
                    tqdm.write(f"    ↩ nome já conhecido no banco: {detail['nome']}")
                    return False
                if identity_key in known_lead_keys:
                    tqdm.write(f"    ↩ já conhecido no banco: {detail['nome']}")
                    return False
                if identity_key in seen_keys:
                    return False
                if key in seen_names:
                    return False

                seen_names.add(key)
                if identity_key:
                    seen_keys.add(identity_key)
                    known_lead_keys.add(identity_key)
                if key:
                    known_lead_names.add(key)
                if detail.get("place_url"):
                    visited_urls.add(detail["place_url"])

                results.append(detail)

                if on_lead:
                    callback_result = on_lead(detail)
                    if asyncio.iscoroutine(callback_result):
                        await callback_result

                print(f"  [{len(results):>3}] {detail['nome']}")
                return True

            await _fetch_details_concurrent(
                ctx,
                new_urls,
                term,
                on_detail=accept_detail,
                should_stop=lambda: len(results) >= max_records,
            )

            await _sleep(*_DELAY_TERM)

        # Persiste cookies para próxima execução parecer usuário recorrente
        await ctx.storage_state(path=str(_COOKIES_FILE))
        await browser.close()

    return results[:max_records]


# ---------------------------------------------------------------------------
# Concurrent detail fetching
# ---------------------------------------------------------------------------

async def _fetch_details_concurrent(
    ctx: BrowserContext,
    urls: list,
    term: str,
    on_detail=None,
    should_stop=None,
) -> list[dict]:
    sem = asyncio.Semaphore(MAX_WORKERS)
    lock = asyncio.Lock()
    results: list[dict] = []

    label = term[:28]
    bar = tqdm(
        total=len(urls),
        desc=f"  Detalhes",
        unit="lead",
        ncols=72,
        bar_format="{desc}: {percentage:3.0f}% |{bar}| {n}/{total} [{elapsed}<{remaining}, {rate_fmt}]",
        postfix={"termo": label},
    )

    async def worker(url: str) -> None:
        async with sem:
            if should_stop and should_stop():
                bar.update(1)
                return

            page = await ctx.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                await _sleep(*_DELAY_PAGE)

                if await _is_captcha(page):
                    tqdm.write("  ! CAPTCHA detectado — pausando 60s. Resolva manualmente no navegador.")
                    await asyncio.sleep(60)

                await _humanize(page)

                detail = await _extract_detail(page)
                if detail:
                    detail["origem"]    = term
                    detail["place_url"] = url
                    if on_detail:
                        accepted = on_detail(detail)
                        if asyncio.iscoroutine(accepted):
                            accepted = await accepted
                        if not accepted:
                            return
                    async with lock:
                        results.append(detail)
                        tqdm.write(f"    + {detail['nome']}")
            except Exception as exc:
                tqdm.write(f"  ! Erro: {exc}")
            finally:
                await page.close()
                bar.update(1)
                await _sleep(0.5, 1.2)

    await asyncio.gather(*[worker(url) for url in urls])
    bar.close()
    return results


# ---------------------------------------------------------------------------
# URL collection — scroll the results feed and gather place links
# ---------------------------------------------------------------------------

async def _collect_place_urls(
    page,
    term: str,
    limit: int,
    scan_limit: int = None,
    visited_urls: set = None,
    known_lead_names: set = None,
) -> tuple:
    """
    Rola a lista do Maps até encontrar `scan_limit` URLs *novas* (não presentes em visited_urls).
    Retorna (new_urls, skipped_count).
    O stall é detectado pelo crescimento do DOM total — assim continuamos rolando mesmo
    quando encontramos só URLs já conhecidas, e só paramos quando nada mais carrega.
    """
    visited_urls = visited_urls or set()
    known_lead_names = known_lead_names or set()
    scan_limit = scan_limit or limit

    query = term.replace(" ", "+")
    await page.goto(
        f"https://www.google.com/maps/search/{query}",
        wait_until="domcontentloaded",
        timeout=20000,
    )
    await _sleep(*_DELAY_PAGE)

    try:
        btn = page.locator("button", has_text=re.compile(r"Aceitar|Accept|Concordar", re.I))
        if await btn.first.is_visible(timeout=3000):
            await btn.first.click()
            await _sleep(1.0, 2.0)
    except Exception:
        pass

    if await _is_captcha(page):
        print("  ! CAPTCHA detectado na listagem — pausando 60s.")
        await asyncio.sleep(60)

    new_urls: list = []   # apenas URLs ainda não visitadas
    seen_all: set = set() # todas URLs já vistas no DOM (para stall e dedup)
    skipped = 0
    stalled = 0

    bar = tqdm(
        total=scan_limit,
        desc="  URLs",
        unit="url",
        ncols=72,
        bar_format="{desc}: {percentage:3.0f}% |{bar}| {n}/{total} [{elapsed}]",
    )

    max_scrolls = max(45, min(120, scan_limit))
    for _ in range(max_scrolls):
        scroll_amount = random.randint(600, 1100)
        await page.evaluate(
            "([sel, amount]) => { const el = document.querySelector(sel); if (el) el.scrollBy(0, amount); }",
            ['div[role="feed"]', scroll_amount],
        )
        await _sleep(*_DELAY_SCROLL)

        places: list = await page.eval_on_selector_all(
            'div[role="feed"] a[href*="/maps/place/"]',
            """
            els => {
                const seen = new Set();
                return els.flatMap((el) => {
                    const href = el.href;
                    if (!href || seen.has(href)) return [];
                    seen.add(href);

                    const card = el.closest('[role="article"]') || el.closest('.Nv2PK') || el.parentElement;
                    const name =
                        el.getAttribute('aria-label') ||
                        card?.querySelector('.qBF1Pd')?.textContent ||
                        card?.querySelector('.fontHeadlineSmall')?.textContent ||
                        el.textContent ||
                        '';

                    return [{ href, name: name.trim() }];
                });
            }
            """,
        )

        dom_before = len(seen_all)
        prev_new   = len(new_urls)

        for place in places:
            clean = re.sub(r"[?#].*$", "", place.get("href", ""))
            name_key = normalize_text(place.get("name", ""))
            if not clean:
                continue
            if clean not in seen_all:
                seen_all.add(clean)
                if clean in visited_urls:
                    skipped += 1
                elif name_key and name_key in known_lead_names:
                    skipped += 1
                else:
                    new_urls.append(clean)

        added = len(new_urls) - prev_new
        if added:
            bar.update(added)

        if len(new_urls) >= scan_limit:
            break

        end_marker = await page.query_selector("span.HlvSq")
        if end_marker:
            break

        # Stall baseado no DOM total — não nas novas — para não rolar para sempre
        stalled = (stalled + 1) if len(seen_all) == dom_before else 0
        if stalled >= 4:
            break

    bar.close()
    return new_urls[:scan_limit], skipped


# ---------------------------------------------------------------------------
# Detail extraction — reads data from an open place page
# ---------------------------------------------------------------------------

async def _extract_detail(page) -> Optional[dict]:
    detail: dict = {}

    try:
        raw = await page.locator("h1").first.text_content(timeout=6000)
        detail["nome"] = raw.strip()
    except PlaywrightTimeout:
        return None

    if not detail["nome"]:
        return None

    detail["endereco"] = await _first_text(
        page,
        [
            '[data-item-id="address"] .Io6YTe',
            'button[data-item-id="address"] .rogA2c',
            '[aria-label^="Endereço:"]',
            '[aria-label^="Address:"]',
        ],
    )

    raw_phone = await _first_text(
        page,
        [
            '[data-item-id^="phone:tel:"] .Io6YTe',
            'button[data-item-id^="phone:tel:"] .rogA2c',
            '[aria-label^="Telefone:"]',
            '[aria-label^="Phone:"]',
        ],
    )
    detail["telefone"] = normalize_phone(raw_phone) if raw_phone else None

    detail["website"] = await _first_text(
        page,
        [
            '[data-item-id="authority"] .Io6YTe',
            'a[data-item-id="authority"]',
            '[aria-label^="Site:"]',
            '[aria-label^="Website:"]',
        ],
    )

    try:
        body_text = await page.inner_text("body", timeout=3000)
    except Exception:
        body_text = ""

    detail["possui_presenca_digital"] = detect_social_media(body_text, detail.get("website"))
    detail["data_coleta"] = date.today().isoformat()

    return detail


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _is_captcha(page) -> bool:
    """Detecta página de CAPTCHA ou bloqueio do Google."""
    try:
        url = page.url
        content = await page.title()
        blocked = (
            "recaptcha" in url.lower()
            or "sorry/index" in url.lower()
            or "unusual traffic" in content.lower()
            or "nosso sistema detectou" in content.lower()
        )
        return blocked
    except Exception:
        return False


async def _humanize(page) -> None:
    """Movimentos aleatórios de mouse para simular presença humana."""
    for _ in range(random.randint(2, 4)):
        x = random.randint(200, 1000)
        y = random.randint(150, 650)
        await page.mouse.move(x, y)
        await asyncio.sleep(random.uniform(0.08, 0.25))


async def _first_text(page, selectors: list) -> Optional[str]:
    for sel in selectors:
        try:
            text = await page.locator(sel).first.text_content(timeout=2000)
            if text and text.strip():
                return text.strip()
        except Exception:
            continue
    return None


async def _sleep(lo: float, hi: Optional[float] = None) -> None:
    await asyncio.sleep(random.uniform(lo, hi if hi is not None else lo))
