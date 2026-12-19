import os
import re
from io import BytesIO
from urllib.parse import urljoin

import requests
from atproto import Client, client_utils, models
from bs4 import BeautifulSoup
from PIL import Image

BLUESKY_HANDLE = os.environ.get("BLUESKY_HANDLE")
BLUESKY_APP_PASSWORD = os.environ.get("BLUESKY_APP_PASSWORD")
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"

PROMO_CATALOG_URL = "https://shop.canaries.co.uk/gifts-accessories/promotions/"
PROMO_TERMS_URL = "https://shop.canaries.co.uk/page/discountsandpromotions"
IMAGE_PATH = "ncfcshop.png"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9",
}


def fetch_soup(url: str) -> BeautifulSoup | None:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "html.parser")
    except Exception as exc:
        print(f"Fetch error for {url}: {exc}")
        return None


def extract_catalog_deals(soup: BeautifulSoup) -> list[tuple[str, str]]:
    """Return up to 4 (deal_label, product_url) pairs from the promotions catalog."""
    deals: list[tuple[str, str]] = []
    seen_labels: set[str] = set()

    # Look for product cards/tiles containing multi-buy or discount labels
    cards = soup.select(
        ".product, .product-item, .product-tile, .grid-item, article, li"
    )
    bundle_re = re.compile(
        r"(\d+\s*(?:for|@)\s*£\d+(?:\.\d{2})?|\d+\s*%\s*off|save\s*£?\d+)",
        re.IGNORECASE,
    )

    for card in cards:
        text = " ".join(card.get_text(" ", strip=True).split())
        if not text or len(text) > 260:
            continue

        match = bundle_re.search(text)
        if not match:
            continue

        link = card.find("a", href=True)
        href = urljoin(PROMO_CATALOG_URL, link["href"]) if link else PROMO_CATALOG_URL

        # Prefer a short title/heading inside the card if available
        title_el = card.find(["h2", "h3", "h4", ".product-title", ".name"])
        title = " ".join(title_el.get_text(" ", strip=True).split()) if title_el else ""

        bundle = match.group(1).strip()
        if title and title.lower() not in bundle.lower():
            label = f"{bundle} — {title[:45]}"
        else:
            label = bundle

        key = label.lower()
        if key not in seen_labels:
            seen_labels.add(key)
            deals.append((label, href))

        if len(deals) >= 4:
            break

    return deals


def get_promotions() -> tuple[str, str]:
    """Return (formatted_deals_text, target_url)."""
    catalog_soup = fetch_soup(PROMO_CATALOG_URL)
    if catalog_soup:
        deals = extract_catalog_deals(catalog_soup)
        if deals:
            lines = [f"• {label}" for label, _ in deals]
            return "\n".join(lines), PROMO_CATALOG_URL

    terms_soup = fetch_soup(PROMO_TERMS_URL)
    if terms_soup:
        content = (
            terms_soup.find(id="promotions")
            or terms_soup.find("div", class_="page-body")
            or terms_soup
        )
        keywords = ("off", "%", "free", "sale", "bundle", "save")
        blocked = ("unique", "retrospective", "terms", "condition", "entitles")
        found: list[str] = []

        for raw in content.get_text("\n").splitlines():
            line = " ".join(raw.split())
            if 12 <= len(line) <= 75:
                low = line.lower()
                if any(k in low for k in keywords) and not any(b in low for b in blocked):
                    if line not in found:
                        found.append(line)
            if len(found) >= 3:
                break

        if found:
            return "\n".join(f"• {item}" for item in found), PROMO_TERMS_URL

    return "• Check official shop offers & bundles.", PROMO_CATALOG_URL


def build_post_text(promo_text: str) -> client_utils.TextBuilder:
    header = "🔰 NCFC Shop - Weekly Deals\n\n"
    footer = "\n\n"
    tags = ["#NCFC", "#OTBC"]
    tag_overhead = len(" ".join(tags))

    # Leave room for header, footer, and hashtags under Bluesky's 300-char limit
    max_body = max(40, 295 - len(header) - len(footer) - tag_overhead)
    body = promo_text.strip()
    if len(body) > max_body:
        body = body[: max_body - 3].rstrip() + "..."

    tb = client_utils.TextBuilder()
    tb.text(header)
    tb.text(body)
    tb.text(footer)
    tb.tag(tags[0], "NCFC")
    tb.text(" ")
    tb.tag(tags[1], "OTBC")
    return tb


def load_thumbnail_jpeg() -> bytes | None:
    if not os.path.exists(IMAGE_PATH):
        return None
    with Image.open(IMAGE_PATH) as img:
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        img.thumbnail((1200, 800))
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=82, optimize=True)
        return buf.getvalue()


def post_to_bluesky(promo_text: str, target_url: str) -> None:
    tb = build_post_text(promo_text)

    if DRY_RUN:
        print("[DRY RUN] Would post:")
        print(tb.build_text())
        print(f"[DRY RUN] Embed URI: {target_url}")
        return

    if not BLUESKY_HANDLE or not BLUESKY_APP_PASSWORD:
        raise RuntimeError("Missing BLUESKY_HANDLE or BLUESKY_APP_PASSWORD")

    client = Client()
    client.login(BLUESKY_HANDLE, BLUESKY_APP_PASSWORD)

    thumb_blob = None
    jpeg_bytes = load_thumbnail_jpeg()
    if jpeg_bytes:
        thumb_blob = client.upload_blob(jpeg_bytes).blob

    embed_external = models.AppBskyEmbedExternal.Main(
        external=models.AppBskyEmbedExternal.External(
            title="NCFC Shop Promotions",
            description="Official Norwich City FC store offers, bundles, and promotions.",
            uri=target_url,
            thumb=thumb_blob,
        )
    )

    client.send_post(text=tb, embed=embed_external)
    print("Post Successful!")


if __name__ == "__main__":
    deals_text, url = get_promotions()
    post_to_bluesky(deals_text, url)
