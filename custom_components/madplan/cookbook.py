"""Persistent cookbook and recipe library for Madplan."""

from __future__ import annotations

import datetime
import html
import logging
import os
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
import homeassistant.util.dt as dt_util

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "madplan_cookbook"
STORAGE_VERSION = 1
BASE_URL = "https://smart.e-cart.dk/local/opskrifter"


def _get_store(hass: HomeAssistant) -> Store:
    """Return storage instance."""
    return Store(hass, STORAGE_VERSION, STORAGE_KEY)


def _slugify(text: str) -> str:
    """Convert title to slug id."""
    clean = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"[-\s]+", "-", clean)


def _ensure_recipe_url(recipe: dict[str, Any]) -> dict[str, Any]:
    """Ensure the recipe dictionary has its public HTML URL populated."""
    r_id = recipe.get("id") or _slugify(recipe.get("titel", "opskrift"))
    recipe["id"] = r_id
    recipe["url"] = f"{BASE_URL}/{r_id}.html"
    return recipe


async def async_get_cookbook(hass: HomeAssistant) -> dict[str, Any]:
    """Load cookbook from disk."""
    store = _get_store(hass)
    data = await store.async_load()
    if not isinstance(data, dict):
        return {"opskrifter": [], "sidst_opdateret": None}
    if "opskrifter" not in data or not isinstance(data["opskrifter"], list):
        data["opskrifter"] = []

    for r in data["opskrifter"]:
        _ensure_recipe_url(r)

    return data


def _generate_recipe_html(recipe: dict[str, Any]) -> str:
    """Generate a clean, responsive, mobile-first HTML document for a recipe."""
    titel = html.escape(str(recipe.get("titel") or "Opskrift"))
    kategori = html.escape(str(recipe.get("kategori") or "Hverdagsmad"))
    kok = html.escape(str(recipe.get("kok") or "Jacob"))
    personer = recipe.get("personer", 5)
    tid = recipe.get("tid_minutter", 30)
    kilde = html.escape(str(recipe.get("kilde") or ""))
    kilde_url = html.escape(str(recipe.get("kilde_url") or ""))
    status = recipe.get("status", "skal_proeves")
    rating = recipe.get("rating")
    noter = html.escape(str(recipe.get("noter") or ""))

    stars_str = ""
    if rating:
        try:
            r_int = int(rating)
            stars_str = "★" * r_int + "☆" * (5 - r_int)
        except (ValueError, TypeError):
            stars_str = ""

    status_label = "Ny – til afprøvning" if status == "skal_proeves" else "Afprøvet favorit"
    status_cls = "badge-new" if status == "skal_proeves" else "badge-proven"

    # Find frem
    find_frem = recipe.get("find_frem") or []
    find_frem_html = ""
    if find_frem:
        items_html = "\n".join(
            f'        <label class="checklist-item"><input type="checkbox"><span>{html.escape(str(item))}</span></label>'
            for item in find_frem
        )
        find_frem_html = f"""
    <section class="card">
      <h2>🛒 Find frem på bordet inden start</h2>
      <div class="checklist">
{items_html}
      </div>
    </section>
"""

    # Ingredienser
    ingredienser = recipe.get("ingredienser") or []
    ingr_html = ""
    if ingredienser:
        items_html = "\n".join(
            f"        <li>{html.escape(str(item))}</li>" for item in ingredienser
        )
        ingr_html = f"""
    <section class="card">
      <h2>📋 Ingredienser ({personer} personer)</h2>
      <ul class="ingredients-list">
{items_html}
      </ul>
    </section>
"""

    # Guide
    guide = recipe.get("guide") or []
    guide_html = ""
    if guide:
        steps_html = []
        for step in guide:
            s_tid = html.escape(str(step.get("tid") or ""))
            s_trin = html.escape(str(step.get("trin") or ""))
            steps_html.append(
                f"""        <div class="step-card">
          <div class="step-time">{s_tid}</div>
          <div class="step-text">{s_trin}</div>
        </div>"""
            )
        guide_html = f"""
    <section class="card">
      <h2>⏱️ Trin-for-trin guide mod spisetid</h2>
      <div class="timeline">
{"\n".join(steps_html)}
      </div>
    </section>
"""

    noter_html = ""
    if noter:
        noter_html = f"""
    <div class="note-box">
      <strong>Familiens noter:</strong> {noter}
    </div>
"""

    source_html = ""
    if kilde_url:
        kilde_label = f"Kilde: {kilde}" if kilde else "Åbn oprindelig kilde"
        source_html = f"""
    <a href="{kilde_url}" target="_blank" rel="noopener noreferrer" class="btn-source">
      🔗 {html.escape(kilde_label)}
    </a>
"""

    return f"""<!DOCTYPE html>
<html lang="da">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{titel} – Familiens Kogebog</title>
  <style>
    :root {{
      --bg: #f8fafc;
      --card-bg: #ffffff;
      --text: #0f172a;
      --text-muted: #64748b;
      --primary: #ea580c;
      --primary-light: #ffedd5;
      --border: #e2e8f0;
      --accent: #10b981;
      --star: #f59e0b;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0f172a;
        --card-bg: #1e293b;
        --text: #f8fafc;
        --text-muted: #94a3b8;
        --primary: #f97316;
        --primary-light: #431407;
        --border: #334155;
        --accent: #34d399;
        --star: #fbbf24;
      }}
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      padding: 16px 12px;
    }}
    .container {{
      max-width: 680px;
      margin: 0 auto;
    }}
    .back-nav {{
      margin-bottom: 14px;
    }}
    .back-nav a {{
      color: var(--primary);
      text-decoration: none;
      font-weight: 600;
      font-size: 14px;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }}
    .header-card {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 20px;
      margin-bottom: 16px;
      box-shadow: 0 4px 6px -1px rgba(0,0,0,0.04);
    }}
    .badge-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 12px;
    }}
    .badge {{
      font-size: 12px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 9999px;
      background: var(--primary-light);
      color: var(--primary);
    }}
    .badge-new {{
      background: #e0f2fe;
      color: #0284c7;
    }}
    .badge-proven {{
      background: #dcfce7;
      color: #166534;
    }}
    @media (prefers-color-scheme: dark) {{
      .badge-new {{ background: #082f49; color: #38bdf8; }}
      .badge-proven {{ background: #052e16; color: #4ade80; }}
    }}
    h1 {{
      font-size: 24px;
      line-height: 1.25;
      margin-bottom: 12px;
      font-weight: 800;
    }}
    .meta-grid {{
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
      padding-top: 14px;
      border-top: 1px solid var(--border);
      text-align: center;
    }}
    .meta-item .val {{
      font-size: 15px;
      font-weight: 700;
      color: var(--text);
    }}
    .meta-item .lbl {{
      font-size: 11px;
      color: var(--text-muted);
      text-transform: uppercase;
      letter-spacing: 0.5px;
      margin-top: 2px;
    }}
    .stars {{
      color: var(--star);
      font-size: 16px;
      letter-spacing: 1px;
    }}
    .card {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 20px;
      margin-bottom: 16px;
      box-shadow: 0 2px 4px rgba(0,0,0,0.02);
    }}
    h2 {{
      font-size: 17px;
      font-weight: 700;
      margin-bottom: 14px;
    }}
    .checklist {{
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .checklist-item {{
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 8px 10px;
      background: rgba(0,0,0,0.02);
      border-radius: 8px;
      cursor: pointer;
      font-size: 15px;
      user-select: none;
    }}
    .checklist-item input[type="checkbox"] {{
      width: 20px;
      height: 20px;
      accent-color: var(--primary);
      cursor: pointer;
    }}
    .checklist-item input[type="checkbox"]:checked + span {{
      text-decoration: line-through;
      color: var(--text-muted);
      opacity: 0.6;
    }}
    .ingredients-list {{
      list-style-type: disc;
      padding-left: 20px;
      font-size: 15px;
    }}
    .ingredients-list li {{
      padding: 5px 0;
    }}
    .timeline {{
      display: flex;
      flex-direction: column;
      gap: 12px;
    }}
    .step-card {{
      border-left: 4px solid var(--primary);
      padding: 12px 14px;
      background: rgba(234, 88, 12, 0.05);
      border-radius: 0 12px 12px 0;
    }}
    .step-time {{
      font-size: 13px;
      font-weight: 700;
      color: var(--primary);
      margin-bottom: 4px;
    }}
    .step-text {{
      font-size: 15px;
      line-height: 1.5;
    }}
    .note-box {{
      background: #fef3c7;
      border: 1px solid #fde68a;
      color: #92400e;
      border-radius: 12px;
      padding: 14px;
      font-size: 14px;
      margin-bottom: 16px;
    }}
    @media (prefers-color-scheme: dark) {{
      .note-box {{ background: #451a03; border-color: #78350f; color: #fde68a; }}
    }}
    .btn-source {{
      display: block;
      text-align: center;
      background: var(--card-bg);
      border: 1px solid var(--border);
      color: var(--text);
      padding: 12px;
      border-radius: 12px;
      font-size: 14px;
      font-weight: 600;
      text-decoration: none;
      margin-top: 8px;
    }}
    .footer-nav {{
      text-align: center;
      margin-top: 28px;
      margin-bottom: 24px;
    }}
    .footer-nav a {{
      color: var(--primary);
      text-decoration: none;
      font-weight: 600;
      font-size: 14px;
    }}
  </style>
</head>
<body>
  <div class="container">
    <div class="back-nav">
      <a href="index.html">← Tilbage til Kogebogen</a>
    </div>

    <header class="header-card">
      <div class="badge-row">
        <span class="badge">{kategori}</span>
        <span class="badge {status_cls}">{status_label}</span>
      </div>
      <h1>{titel}</h1>

      <div class="meta-grid">
        <div class="meta-item">
          <div class="val">{kok}</div>
          <div class="lbl">Kok</div>
        </div>
        <div class="meta-item">
          <div class="val">{personer} pers.</div>
          <div class="lbl">Mængde</div>
        </div>
        <div class="meta-item">
          <div class="val">{tid} min</div>
          <div class="lbl">Tid</div>
        </div>
        <div class="meta-item">
          <div class="val stars">{stars_str or '—'}</div>
          <div class="lbl">Bedømmelse</div>
        </div>
      </div>
    </header>

{noter_html}
{find_frem_html}
{ingr_html}
{guide_html}
{source_html}

    <div class="footer-nav">
      <a href="index.html">📖 Se alle opskrifter i Familiens Kogebog</a>
    </div>
  </div>
</body>
</html>
"""


def _generate_index_html(recipes: list[dict[str, Any]]) -> str:
    """Generate the main catalog page listing all recipes with search & filter."""
    total = len(recipes)
    skal_proeves = len([r for r in recipes if r.get("status") == "skal_proeves"])
    favoritter = len([r for r in recipes if (r.get("rating") or 0) >= 4])

    # Collect unique categories
    kategorier = sorted(
        list({r.get("kategori", "Hverdagsmad") for r in recipes if r.get("kategori")})
    )

    cards_html = []
    for r in recipes:
        r_id = r.get("id") or _slugify(r.get("titel", "opskrift"))
        titel = html.escape(str(r.get("titel") or "Opskrift"))
        kategori = html.escape(str(r.get("kategori") or "Hverdagsmad"))
        kok = html.escape(str(r.get("kok") or "Jacob"))
        tid = r.get("tid_minutter", 30)
        status = r.get("status", "skal_proeves")
        rating = r.get("rating")

        stars_str = ""
        if rating:
            try:
                r_int = int(rating)
                stars_str = "★" * r_int + "☆" * (5 - r_int)
            except (ValueError, TypeError):
                stars_str = ""

        status_badge = (
            '<span class="badge badge-new">Ny – skal prøves</span>'
            if status == "skal_proeves"
            else '<span class="badge badge-proven">Afprøvet</span>'
        )

        ingr_keywords = html.escape(
            " ".join(str(i) for i in (r.get("ingredienser") or []))
        ).lower()

        cards_html.append(
            f"""      <a href="{r_id}.html" class="recipe-card" data-category="{kategori.lower()}" data-status="{status}" data-search="{titel.lower()} {ingr_keywords}">
        <div class="card-badges">
          <span class="badge">{kategori}</span>
          {status_badge}
        </div>
        <div class="card-title">{titel}</div>
        <div class="card-footer">
          <span>👨‍🍳 {kok} • ⏱️ {tid} min</span>
          <span class="card-stars">{stars_str}</span>
        </div>
      </a>"""
        )

    cat_pills = ['<button class="pill active" data-cat="all">Alle</button>']
    for cat in kategorier:
        cat_pills.append(
            f'<button class="pill" data-cat="{cat.lower()}">{html.escape(cat)}</button>'
        )

    return f"""<!DOCTYPE html>
<html lang="da">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Familiens Kogebog 📖</title>
  <style>
    :root {{
      --bg: #f8fafc;
      --card-bg: #ffffff;
      --text: #0f172a;
      --text-muted: #64748b;
      --primary: #ea580c;
      --primary-light: #ffedd5;
      --border: #e2e8f0;
      --accent: #10b981;
      --star: #f59e0b;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0f172a;
        --card-bg: #1e293b;
        --text: #f8fafc;
        --text-muted: #94a3b8;
        --primary: #f97316;
        --primary-light: #431407;
        --border: #334155;
        --accent: #34d399;
        --star: #fbbf24;
      }}
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      padding: 16px 12px;
    }}
    .container {{
      max-width: 680px;
      margin: 0 auto;
    }}
    header {{
      margin-bottom: 20px;
      text-align: center;
    }}
    h1 {{
      font-size: 26px;
      font-weight: 800;
      margin-bottom: 6px;
    }}
    .subtitle {{
      font-size: 14px;
      color: var(--text-muted);
    }}
    .search-box {{
      margin-bottom: 14px;
    }}
    .search-box input {{
      width: 100%;
      padding: 12px 16px;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: var(--card-bg);
      color: var(--text);
      font-size: 15px;
      outline: none;
      box-shadow: 0 2px 4px rgba(0,0,0,0.02);
    }}
    .search-box input:focus {{
      border-color: var(--primary);
    }}
    .filter-pills {{
      display: flex;
      gap: 8px;
      overflow-x: auto;
      padding-bottom: 8px;
      margin-bottom: 16px;
      scrollbar-width: none;
    }}
    .filter-pills::-webkit-scrollbar {{
      display: none;
    }}
    .pill {{
      padding: 6px 14px;
      border-radius: 9999px;
      border: 1px solid var(--border);
      background: var(--card-bg);
      color: var(--text);
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
    }}
    .pill.active {{
      background: var(--primary);
      color: #ffffff;
      border-color: var(--primary);
    }}
    .grid {{
      display: flex;
      flex-direction: column;
      gap: 12px;
    }}
    .recipe-card {{
      display: block;
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 16px;
      text-decoration: none;
      color: inherit;
      box-shadow: 0 2px 4px rgba(0,0,0,0.02);
      transition: transform 0.1s ease, border-color 0.1s ease;
    }}
    .recipe-card:active {{
      transform: scale(0.99);
      border-color: var(--primary);
    }}
    .card-badges {{
      display: flex;
      gap: 6px;
      margin-bottom: 8px;
    }}
    .badge {{
      font-size: 11px;
      font-weight: 600;
      padding: 3px 8px;
      border-radius: 9999px;
      background: var(--primary-light);
      color: var(--primary);
    }}
    .badge-new {{
      background: #e0f2fe;
      color: #0284c7;
    }}
    .badge-proven {{
      background: #dcfce7;
      color: #166534;
    }}
    @media (prefers-color-scheme: dark) {{
      .badge-new {{ background: #082f49; color: #38bdf8; }}
      .badge-proven {{ background: #052e16; color: #4ade80; }}
    }}
    .card-title {{
      font-size: 17px;
      font-weight: 700;
      margin-bottom: 8px;
      line-height: 1.3;
    }}
    .card-footer {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 13px;
      color: var(--text-muted);
      border-top: 1px solid var(--border);
      padding-top: 10px;
    }}
    .card-stars {{
      color: var(--star);
      font-weight: 700;
      letter-spacing: 1px;
    }}
    .empty-state {{
      text-align: center;
      padding: 40px 20px;
      color: var(--text-muted);
      font-size: 15px;
      display: none;
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>📖 Familiens Kogebog</h1>
      <div class="subtitle">{total} opskrifter • {skal_proeves} til afprøvning • {favoritter} favoritter</div>
    </header>

    <div class="search-box">
      <input type="text" id="searchInput" placeholder="Søg i opskrifter eller råvarer...">
    </div>

    <div class="filter-pills" id="filterPills">
{"\n".join(cat_pills)}
    </div>

    <div class="grid" id="recipeGrid">
{"\n".join(cards_html)}
    </div>

    <div class="empty-state" id="emptyState">
      Ingen opskrifter matchede din søgning.
    </div>
  </div>

  <script>
    const searchInput = document.getElementById('searchInput');
    const pills = document.querySelectorAll('.pill');
    const cards = document.querySelectorAll('.recipe-card');
    const emptyState = document.getElementById('emptyState');
    let currentCat = 'all';

    function filterRecipes() {{
      const query = searchInput.value.toLowerCase().trim();
      let visibleCount = 0;

      cards.forEach(card => {{
        const cardCat = card.getAttribute('data-category');
        const cardSearch = card.getAttribute('data-search');

        const matchesCat = (currentCat === 'all' || cardCat.includes(currentCat));
        const matchesQuery = !query || cardSearch.includes(query);

        if (matchesCat && matchesQuery) {{
          card.style.display = 'block';
          visibleCount++;
        }} else {{
          card.style.display = 'none';
        }}
      }});

      emptyState.style.display = visibleCount === 0 ? 'block' : 'none';
    }}

    searchInput.addEventListener('input', filterRecipes);

    pills.forEach(pill => {{
      pill.addEventListener('click', () => {{
        pills.forEach(p => p.classList.remove('active'));
        pill.classList.add('active');
        currentCat = pill.getAttribute('data-cat');
        filterRecipes();
      }});
    }});
  </script>
</body>
</html>
"""


def _write_cookbook_html_sync(www_dir: str, recipes: list[dict[str, Any]]) -> None:
    """Synchronous file writing for HTML files."""
    opskrifter_dir = os.path.join(www_dir, "opskrifter")
    os.makedirs(opskrifter_dir, exist_ok=True)

    # Write each recipe HTML
    existing_slugs = set()
    for r in recipes:
        r_id = r.get("id") or _slugify(r.get("titel", "opskrift"))
        existing_slugs.add(f"{r_id}.html")
        file_path = os.path.join(opskrifter_dir, f"{r_id}.html")
        html_content = _generate_recipe_html(r)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)

    # Write index.html
    index_path = os.path.join(opskrifter_dir, "index.html")
    index_html = _generate_index_html(recipes)
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(index_html)

    _LOGGER.info(
        "Kogebog HTML opdateret i %s: %d opskrifter + index.html genereret",
        opskrifter_dir,
        len(recipes),
    )


async def async_build_cookbook_html(hass: HomeAssistant) -> None:
    """Build or rebuild all HTML files in www/opskrifter/."""
    try:
        data = await async_get_cookbook(hass)
        opskrifter = data.get("opskrifter", [])
        www_dir = hass.config.path("www")
        await hass.async_add_executor_job(_write_cookbook_html_sync, www_dir, opskrifter)
    except Exception as err:
        _LOGGER.warning("Kunne ikke generere kogebog HTML filer: %s", err)


async def async_save_cookbook(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Save cookbook to disk and rebuild HTML pages."""
    store = _get_store(hass)
    data["sidst_opdateret"] = dt_util.now().isoformat()
    await store.async_save(data)

    # Rebuild HTML pages
    await async_build_cookbook_html(hass)


async def async_add_or_update_recipe(
    hass: HomeAssistant, recipe: dict[str, Any]
) -> dict[str, Any]:
    """Add new recipe or update existing one in cookbook."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])

    now = dt_util.now()
    titel = str(recipe.get("titel") or recipe.get("ret") or "").strip()
    if not titel:
        raise ValueError("Opskriften skal have en titel")

    recipe_id = recipe.get("id") or _slugify(titel)

    # Check for existing
    existing_idx = -1
    for idx, item in enumerate(opskrifter):
        if item.get("id") == recipe_id or item.get("titel", "").lower() == titel.lower():
            existing_idx = idx
            break

    # Clean rating
    rating = recipe.get("rating")
    if rating is not None:
        try:
            rating = max(1, min(5, int(rating)))
        except (ValueError, TypeError):
            rating = None

    status = recipe.get("status", "skal_proeves" if rating is None else "afproevet")

    cleaned_recipe = {
        "id": recipe_id,
        "titel": titel,
        "kategori": recipe.get("kategori", "Hverdagsmad"),
        "kok": recipe.get("kok", "Jacob"),
        "personer": recipe.get("personer", 5),
        "tid_minutter": recipe.get("tid_minutter", 35),
        "kilde": recipe.get("kilde", "Sociale medier"),
        "kilde_url": recipe.get("kilde_url", ""),
        "status": status,
        "rating": rating,
        "noter": recipe.get("noter", ""),
        "ingredienser": recipe.get("ingredienser", []),
        "find_frem": recipe.get("find_frem", []),
        "guide": recipe.get("guide", []),
        "oprettet_dato": recipe.get("oprettet_dato", now.strftime("%Y-%m-%d")),
        "sidst_aendret": now.isoformat(),
        "url": f"{BASE_URL}/{recipe_id}.html",
    }

    if existing_idx >= 0:
        cleaned_recipe["oprettet_dato"] = opskrifter[existing_idx].get(
            "oprettet_dato", cleaned_recipe["oprettet_dato"]
        )
        opskrifter[existing_idx] = cleaned_recipe
        _LOGGER.info("Opdaterede opskrift '%s' i kogebogen", titel)
    else:
        opskrifter.append(cleaned_recipe)
        _LOGGER.info("Tilføjede ny opskrift '%s' til kogebogen", titel)

    data["opskrifter"] = opskrifter
    await async_save_cookbook(hass, data)
    return cleaned_recipe


async def async_rate_recipe(
    hass: HomeAssistant, identifier: str, rating: int, noter: str = ""
) -> dict[str, Any] | None:
    """Rate an existing recipe and optionally add notes."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])

    clean_id = identifier.lower().strip()
    target_recipe: dict[str, Any] | None = None

    for item in opskrifter:
        if (
            item.get("id", "").lower() == clean_id
            or item.get("titel", "").lower() == clean_id
            or clean_id in item.get("titel", "").lower()
        ):
            target_recipe = item
            break

    if not target_recipe:
        _LOGGER.warning("Kunne ikke finde opskrift '%s' til bedømmelse", identifier)
        return None

    try:
        r_val = max(1, min(5, int(rating)))
    except (ValueError, TypeError):
        r_val = 5

    target_recipe["rating"] = r_val
    target_recipe["status"] = "afproevet"
    if noter:
        existing_notes = target_recipe.get("noter", "")
        if existing_notes:
            target_recipe["noter"] = f"{existing_notes} | {noter}"
        else:
            target_recipe["noter"] = noter

    target_recipe["sidst_aendret"] = dt_util.now().isoformat()
    _ensure_recipe_url(target_recipe)
    await async_save_cookbook(hass, data)
    _LOGGER.info(
        "Gav opskrift '%s' %d stjerner: %s", target_recipe["titel"], r_val, noter
    )
    return target_recipe


async def async_delete_recipe(hass: HomeAssistant, identifier: str) -> bool:
    """Delete a recipe from the cookbook."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])
    clean_id = identifier.lower().strip()

    initial_len = len(opskrifter)
    opskrifter = [
        item
        for item in opskrifter
        if item.get("id", "").lower() != clean_id
        and item.get("titel", "").lower() != clean_id
    ]

    if len(opskrifter) < initial_len:
        data["opskrifter"] = opskrifter
        await async_save_cookbook(hass, data)
        _LOGGER.info("Slettede opskrift '%s' fra kogebogen", identifier)
        return True

    return False
