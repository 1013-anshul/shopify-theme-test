#!/usr/bin/env python3
"""Check that the facts we type by hand for AI crawlers still match the store.

Two places hold hand-typed product facts, because Shopify can't fill them in:
  - templates/agents.md.liquid  (served as /agents.md, /llms.txt, /llms-full.txt)
  - snippets/vura-product-schema.liquid  (the product JSON-LD on the PDP and homepage)

Default (no flags): compares the theme files with each other. Fast, offline; the pre-push hook runs it.
  - full ingredient (INCI) list: schema snippet = agents.md = vura-ingredients section (product + home)
  - bottle size, price-per-ml arithmetic, COD fee, return window, dispatch/delivery days

--live: also reads the live store (about 6 requests, spaced out):
  - typed prices in agents.md vs live variant prices (/products/<handle>.json)
  - the deployed /agents.md is the same as the theme file's prices
  - the product JSON-LD on the PDP and homepage: one block with price, rating, shipping, returns
  - Journal: every published post is listed in agents.md (missing ones are a WARNING, since the
    Journal engine publishes new posts on its own), and every listed post still exists (FAIL)

Exit code 1 on any FAIL. Warnings print but do not fail, unless --strict.
"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HANDLE = "vura-mineral-underarm-spray"
STORE = "https://vuraskincare.in"
UA = "Mozilla/5.0 (compatible; VuraFactCheck/1.0; +https://vuraskincare.in)"

# Policy facts. If a policy changes, change it here, in the snippet and in agents.md together.
COD_FEE = 0      # cash on delivery has no extra charge (was ₹20 until Nov 2026)
COD_TEXT = {"agents.md": "Cash on delivery has no extra charge",
            "schema snippet": "Cash on delivery (no extra charge)"}
RETURN_DAYS = 7
HANDLING_DAYS = (1, 2)   # ships within 1-2 business days
DELIVERY_DAYS = (4, 7)   # delivered in 4-7 days

fails, warns = [], []


def fail(msg):
    fails.append(msg)


def warn(msg):
    warns.append(msg)


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def norm_inci(s):
    return [x.strip().rstrip(".").strip().lower() for x in s.strip().rstrip(".").split(",") if x.strip()]


def money(x):
    return float(str(x).replace(",", ""))


def offline():
    agents = read("templates/agents.md.liquid")
    snippet = read("snippets/vura-product-schema.liquid")

    # INCI everywhere
    m = re.search(r"assign inci = '([^']+)'", snippet)
    snip_inci = norm_inci(m.group(1)) if m else None
    m = re.search(r"\*\*Full ingredients \(INCI\):\*\*\s*(.+)", agents)
    agents_inci = norm_inci(m.group(1)) if m else None
    if not snip_inci:
        fail("schema snippet: no `assign inci = '...'` line found")
    if not agents_inci:
        fail("agents.md: no '**Full ingredients (INCI):**' line found")
    for tpl in ("templates/product.json", "templates/index.json"):
        hits = re.findall(r'"full_list"\s*:\s*"([^"]+)"', read(tpl))
        if not hits:
            warn(f"{tpl}: no vura-ingredients full_list found (section removed?)")
        for h in hits:
            if snip_inci and norm_inci(h) != snip_inci:
                fail(f"INCI differs: {tpl} full_list vs snippets/vura-product-schema.liquid")
    if snip_inci and agents_inci and snip_inci != agents_inci:
        fail("INCI differs: templates/agents.md.liquid vs snippets/vura-product-schema.liquid")

    # Bottle size
    m = re.search(r"assign bottle_ml = (\d+)", snippet)
    bottle = int(m.group(1)) if m else None
    if not bottle:
        fail("schema snippet: no `assign bottle_ml = N` line")
    elif f"**Bottle:** {bottle} ml" not in agents:
        fail(f"agents.md: '**Bottle:** {bottle} ml' not found (bottle size differs from the snippet?)")

    # Pack prices and per-ml arithmetic in agents.md
    packs = {}
    m1 = re.search(r"\*\*1-Pack:\*\* one (\d+) ml bottle, ₹([\d,]+)\. That is ₹([\d.]+) per ml", agents)
    m3 = re.search(r"\*\*3-Pack:\*\* three (\d+) ml bottles \((\d+) ml\), ₹([\d,]+)\. That is ₹([\d.]+) per ml, and ₹([\d,]+) a bottle", agents)
    if not m1 or not m3:
        fail("agents.md: the 1-Pack / 3-Pack price lines are missing or reworded (the check can't read them)")
    else:
        ml1, p1, pml1 = int(m1.group(1)), money(m1.group(2)), money(m1.group(3))
        ml3b, ml3, p3, pml3, pb3 = int(m3.group(1)), int(m3.group(2)), money(m3.group(3)), money(m3.group(4)), money(m3.group(5))
        packs = {"1-Pack": p1, "3-Pack": p3}
        if bottle and (ml1 != bottle or ml3b != bottle or ml3 != 3 * bottle):
            fail("agents.md: pack sizes don't match the bottle size")
        if abs(p1 / ml1 - pml1) > 0.01:
            fail(f"agents.md: 1-Pack per-ml is wrong (₹{p1:g} / {ml1} ml = ₹{p1 / ml1:.2f}, text says ₹{pml1:g})")
        if abs(p3 / ml3 - pml3) > 0.01:
            fail(f"agents.md: 3-Pack per-ml is wrong (₹{p3:g} / {ml3} ml = ₹{p3 / ml3:.2f}, text says ₹{pml3:g})")
        if abs(p3 / 3 - pb3) > 0.01:
            fail(f"agents.md: 3-Pack per-bottle is wrong (₹{p3:g} / 3 = ₹{p3 / 3:.2f}, text says ₹{pb3:g})")
        if f"₹{pml1:g} per ml for the 1-Pack and ₹{pml3:g} per ml for the 3-Pack" not in agents:
            fail("agents.md: the 'Notes for AI assistants' per-ml line doesn't match the pack prices")

    # Policy numbers
    for label, text in (("agents.md", agents), ("schema snippet", snippet)):
        want = f"₹{COD_FEE} extra" if COD_FEE else COD_TEXT[label]
        if want not in text:
            fail(f"{label}: COD wording '{want}' not found")
        if not COD_FEE and re.search(r"(?i)(cash on delivery|\bcod\b)[^.]{0,40}₹\s*\d+\s*(extra|fee)", text):
            fail(f"{label}: still mentions a COD fee")
    if f"within {RETURN_DAYS} days of delivery" not in agents:
        fail(f"agents.md: return window '{RETURN_DAYS} days of delivery' not found")
    if f'"merchantReturnDays": {RETURN_DAYS}' not in snippet:
        fail(f"schema snippet: merchantReturnDays is not {RETURN_DAYS}")
    h = re.search(r'"handlingTime":\s*\{[^}]*"minValue":\s*(\d+),\s*"maxValue":\s*(\d+)', snippet)
    t = re.search(r'"transitTime":\s*\{[^}]*"minValue":\s*(\d+),\s*"maxValue":\s*(\d+)', snippet)
    if not h or not t:
        fail("schema snippet: handlingTime / transitTime not found")
    else:
        hmin, hmax, tmin, tmax = map(int, (h.group(1), h.group(2), t.group(1), t.group(2)))
        if (hmin, hmax) != HANDLING_DAYS or (hmin + tmin, hmax + tmax) != DELIVERY_DAYS:
            fail(f"schema snippet: dispatch {hmin}-{hmax} + transit {tmin}-{tmax} days doesn't give "
                 f"dispatch {HANDLING_DAYS[0]}-{HANDLING_DAYS[1]} and delivery {DELIVERY_DAYS[0]}-{DELIVERY_DAYS[1]}")
    return agents, packs


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(15)
                continue
            raise
        finally:
            time.sleep(1.5)


def jsonld_blocks(html):
    out = []
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            out.append(json.loads(m.group(1)))
        except ValueError:
            fail("a JSON-LD block on the page is not valid JSON")
    return out


def check_schema(html, where, live_prices):
    groups = [b for b in jsonld_blocks(html) if isinstance(b, dict) and b.get("@type") == "ProductGroup"]
    if len(groups) != 1:
        fail(f"{where}: expected 1 ProductGroup JSON-LD block, found {len(groups)}")
        return
    g = groups[0]
    if not g.get("aggregateRating"):
        fail(f"{where}: product JSON-LD has no aggregateRating")
    if not any(p.get("name") == "Full ingredients (INCI)" for p in g.get("additionalProperty", [])):
        fail(f"{where}: product JSON-LD has no full ingredient list (old Shopify block still live?)")
    for v in g.get("hasVariant", []):
        title = v.get("name", "").rsplit(" - ", 1)[-1]
        offer = v.get("offers", {})
        if not offer.get("shippingDetails") or not offer.get("hasMerchantReturnPolicy"):
            fail(f"{where}: {title} offer lacks shippingDetails or hasMerchantReturnPolicy")
        if title in live_prices and abs(money(offer.get("price", 0)) - live_prices[title]) > 0.001:
            fail(f"{where}: {title} JSON-LD price {offer.get('price')} != live price {live_prices[title]:g}")


def live(agents, packs):
    prod = json.loads(get(f"{STORE}/products/{HANDLE}.json"))["product"]
    live_prices = {v["title"]: money(v["price"]) for v in prod["variants"]}
    for title, typed in packs.items():
        if title not in live_prices:
            fail(f"live store has no '{title}' variant, but agents.md lists it")
        elif abs(live_prices[title] - typed) > 0.001:
            fail(f"PRICE CHANGED: {title} is ₹{live_prices[title]:g} live but ₹{typed:g} in agents.md "
                 "(update agents.md: price, per-ml, per-bottle, the 'Notes' line and the 'last checked' date)")
    for title in live_prices:
        if title not in packs:
            fail(f"live variant '{title}' is not described in agents.md")

    served = get(f"{STORE}/agents.md")
    for title, typed in packs.items():
        if f"**{title}:**" in served and f"₹{typed:,.0f}." not in served:
            warn(f"deployed /agents.md shows a different {title} price than the theme file (not pushed yet?)")

    check_schema(get(f"{STORE}/products/{HANDLE}"), "PDP", live_prices)
    check_schema(get(f"{STORE}/"), "homepage", live_prices)

    # Journal posts: sitemap vs agents.md
    index = get(f"{STORE}/sitemap.xml")
    blog_maps = re.findall(r"<loc>([^<]*sitemap_(?:articles|blogs)[^<]*)</loc>", index)
    published = set()
    for sm in blog_maps:
        published |= set(re.findall(r"/blogs/journal/([a-z0-9ऀ-ॿ%-]+)</loc>", get(sm.replace("&amp;", "&"))))
    listed = set(re.findall(r"/blogs/journal/([a-z0-9-]+)\)", agents))
    if not published:
        warn("could not read any Journal posts from the sitemap")
    else:
        for h in sorted(published - listed):
            warn(f"Journal post not listed in agents.md: {STORE}/blogs/journal/{h}")
        for h in sorted(listed - published):
            try:
                get(f"{STORE}/blogs/journal/{h}")
                warn(f"Journal post is live but not in the sitemap yet (Shopify lag?): {h}")
            except urllib.error.HTTPError as e:
                fail(f"agents.md links a Journal post that returns {e.code} (deleted or renamed?): {h}")


def main():
    agents, packs = offline()
    if "--live" in sys.argv:
        try:
            live(agents, packs)
        except Exception as e:  # network trouble is not a copy problem
            warn(f"live check could not finish: {e}")
    for w in warns:
        print("WARN ", w)
    for f in fails:
        print("FAIL ", f)
    if fails or ("--strict" in sys.argv and warns):
        print(f"\n{len(fails)} problem(s), {len(warns)} warning(s). Update agents.md.liquid / vura-product-schema.liquid.")
        return 1
    print(f"AI facts match ({len(warns)} warning(s)).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
