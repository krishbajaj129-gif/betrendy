# Image Asset & Licensing Log

BeTrendy does **not** scrape Myntra or any other retailer, and must never ship unlicensed retail photography.

## Commercially Safe Original Assets (100% Owned by BeTrendy)
- `static/images/default-item.svg` — Original BeTrendy SVG fallback visual (MIT / proprietary to BeTrendy).
- `static/images/logo.png`, `logo-black.png`, `logo-light-bg.png`, `favicon.png`, `favicon.ico` — BeTrendy brand assets.
- Generated graphic cards (`bomber-jacket.jpg`, `formal-shirt.jpg`, `maxi-dress.jpg`, `oversized-t-shirt.jpg`, `palazzo-pants.jpg`, `saree.jpg`) — generated locally by `create_images.py` using Pillow (no third-party photography).

## Legacy Photos Requiring License Verification / Replacement Before Public Launch
The following larger JPGs in `static/images/` pre-date the production upgrade and must either be verified for commercial-use licensing or replaced with commercially licensed photos (e.g., Unsplash / Pexels / Wikimedia CC0 / CC-BY with attribution, or original photography) before public launch:
- `anarkali.jpg`, `baggy-jeans.jpg`, `blazer.jpg`, `cargo-pants.jpg`, `co-ord-set.jpg`, `crop-top.jpg`, `denim-jacket.jpg`, `hoodie.jpg`, `joggers.jpg`, `jumpsuit.jpg`, `kurta.jpg`, `kurti.jpg`, `linen-shirt.jpg`, `oversized-shirt.jpg`, `polo-t-shirt.jpg`, `t-shirt.jpg`, `track-pants.jpg`, `wide-leg-jeans.jpg`

*(Duplicate underscore copies such as `baggy_jeans.jpg`, `cargo_pants.jpg`, etc. were removed in Phase 3 to cut repository bloat.)*

## Adding Licensed Photos
When adding or replacing any image for a catalog type:
1. Save it as `static/images/<slug>.jpg` (or upload to Supabase Storage and save `image_url`).
2. Record `image_license` (e.g., `Unsplash License`, `Pexels License`, `CC0`, `Original`) and `image_credit` in the `subcategories` table and log it below:

| File / Slug | Source URL | License | Credit |
| :--- | :--- | :--- | :--- |
| `default-item.svg` | Generated in-repo | Original (BeTrendy) | BeTrendy |
