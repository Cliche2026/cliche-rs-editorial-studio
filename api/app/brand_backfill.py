"""First fill of the brand library from existing Studio data (PR 35, owner point 11). Reads only the database: no
address is opened and no AI is called. Safe to run again; the owner's confirmations, rejections and edits stay.

Usage: python -m app.brand_backfill            (PREVIEW only: what would be written; nothing is written)
       python -m app.brand_backfill --all      (preview for every brand, not only the ten pilot brands)
       python -m app.brand_backfill --apply    (writes; asks to type UPIŠI; run only with the owner's approval)
"""
import json
import sys

from .services import brand_store


def main(argv: list[str]) -> int:
    pilot_only = "--all" not in argv
    p = brand_store.preview(pilot_only)
    brief = {k: p[k] for k in ("articles", "brands", "domains", "sources", "milica_urls", "milica_unique", "milica_media", "milica_kept",
                               "milica_product_pages", "regional", "press", "product_pages", "successful_pages", "approved_pages")}
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    for b in p["per_brand"]:
        print(f"- {b['brand']}: {b['domains']} domena, {b['press']} press, {b['regional']} regionalnih, "
              f"{b['product_pages']} stranica proizvoda ({b['successful_pages']} uspešnih), {b['articles']} tekstova")
    if "--apply" not in argv:
        print("\nPregled: ništa nije upisano.")
        return 0
    if "--yes" not in argv and input("Za upis u bazu upiši UPIŠI: ").strip() != "UPIŠI":
        print("Otkazano, ništa nije upisano.")
        return 1
    print("Upisano:", brand_store.apply(pilot_only))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
