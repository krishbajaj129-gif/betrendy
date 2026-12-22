-- ============================================================================
-- BeTrendy — Migration 003: Full DB-Driven Men & Women Fashion Taxonomy
-- Run in Supabase Dashboard -> SQL Editor AFTER 001, 002, and 002b_grants_fix.
--
-- Design:
--   Hierarchy: Gender -> Category (7 Men + 7 Women) -> Group (subcategories) -> Type (keywords)
--   Indian search terms used throughout (e.g. chikankari kurti, organza saree,
--   nehru jacket, kolhapuri chappal, oversized t shirt, cargo pants).
--   Idempotent: safe to re-run without duplicating rows.
--
-- SerpApi Free Plan Quota Note (250 searches/month):
--   Flagship core items (~23 + 1 anchor "t shirt") are seeded with is_active = TRUE
--   (~6 batch queries per timeframe run = ~24/month weekly).
--   The full extended catalog is seeded with is_active = FALSE so it is visible in
--   menus/categories and can be toggled ON anytime via SQL or the Admin Panel.
-- ============================================================================

-- 1. CATEGORIES (7 Men + 7 Women = 14)
INSERT INTO public.categories (gender, name, slug, description, sort_order, is_active) VALUES
  -- Men
  ('men', 'Topwear',     'topwear',     'T-shirts, shirts, polos, and everyday tops for men in India.',        10, TRUE),
  ('men', 'Bottomwear',  'bottomwear',  'Pants, jeans, cargos, chinos, joggers, and shorts for men.',          20, TRUE),
  ('men', 'Ethnic',      'ethnic',      'Kurtas, kurta sets, Nehru jackets, sherwanis, and festive wear.',     30, TRUE),
  ('men', 'Winterwear',  'winterwear',  'Jackets, hoodies, sweatshirts, blazers, and cold-weather layers.',    40, TRUE),
  ('men', 'Activewear',  'activewear',  'Gym tees, training shorts, joggers, and athleisure essentials.',      50, TRUE),
  ('men', 'Footwear',    'footwear',    'Sneakers, loafers, boots, running shoes, slides, and ethnic flats.',  60, TRUE),
  ('men', 'Accessories', 'accessories', 'Caps, sunglasses, watches, bags, belts, and wallets.',                70, TRUE),
  -- Women
  ('women', 'Western',     'western',     'Tops, dresses, co-ord sets, jumpsuits, and contemporary styles.',   10, TRUE),
  ('women', 'Ethnic',      'ethnic',      'Kurtis, sarees, anarkalis, lehengas, shararas, and festive wear.',  20, TRUE),
  ('women', 'Bottomwear',  'bottomwear',  'Jeans, pants, palazzos, trousers, joggers, and skirts.',            30, TRUE),
  ('women', 'Winterwear',  'winterwear',  'Jackets, coats, blazers, cardigans, hoodies, and shawls.',          40, TRUE),
  ('women', 'Activewear',  'activewear',  'Sports bras, leggings, gym co-ords, and training tops.',            50, TRUE),
  ('women', 'Footwear',    'footwear',    'Heels, sneakers, flats, juttis, boots, and mules.',                 60, TRUE),
  ('women', 'Accessories', 'accessories', 'Bags, earrings, sunglasses, scarves, watches, and hair clips.',     70, TRUE)
ON CONFLICT (gender, slug) DO UPDATE SET
  name = EXCLUDED.name,
  description = EXCLUDED.description,
  sort_order = EXCLUDED.sort_order,
  is_active = TRUE;

-- 2. SUBCATEGORIES (Groups within each Category — e.g. Bottomwear -> Pants, Jeans)
WITH group_seed (gender, category_slug, name, slug, description, sort_order) AS (
  VALUES
    -- Men > Topwear
    ('men', 'topwear', 'T-Shirts', 'men-t-shirts', 'Oversized, polo, graphic, and everyday tees.', 10),
    ('men', 'topwear', 'Shirts',   'men-shirts',   'Linen, formal, oxford, denim, and casual shirts.', 20),
    -- Men > Bottomwear
    ('men', 'bottomwear', 'Pants',  'men-pants',  'Cargo, baggy, straight fit, formal, slim fit, chinos, and joggers.', 10),
    ('men', 'bottomwear', 'Jeans',  'men-jeans',  'Baggy, straight fit, slim fit, skinny, bootcut, and relaxed jeans.', 20),
    ('men', 'bottomwear', 'Shorts', 'men-shorts', 'Cargo, denim, and chino shorts.', 30),
    -- Men > Ethnic
    ('men', 'ethnic', 'Kurtas',          'men-kurtas',          'Straight, short, Pathani, and chikankari kurtas.', 10),
    ('men', 'ethnic', 'Festive & Sets',  'men-festive-sets',    'Kurta sets, Nehru jackets, sherwanis, and bandhgalas.', 20),
    -- Men > Winterwear
    ('men', 'winterwear', 'Jackets & Coats',       'men-jackets',  'Bomber, denim, varsity, puffer, leather, and blazers.', 10),
    ('men', 'winterwear', 'Hoodies & Sweatshirts', 'men-hoodies',  'Hoodies, sweatshirts, and knit sweaters.', 20),
    -- Men > Activewear
    ('men', 'activewear', 'Training & Athleisure', 'men-training', 'Gym tees, compression wear, tracksuits, and joggers.', 10),
    -- Men > Footwear
    ('men', 'footwear', 'Sneakers & Boots', 'men-sneakers-boots', 'Chunky sneakers, white sneakers, and Chelsea boots.', 10),
    ('men', 'footwear', 'Formal & Casual',  'men-formal-casual',  'Loafers, formal shoes, running shoes, slides, and kolhapuris.', 20),
    -- Men > Accessories
    ('men', 'accessories', 'Everyday Essentials', 'men-everyday-accessories', 'Caps, sunglasses, watches, wallets, belts, and bags.', 10),

    -- Women > Western
    ('women', 'western', 'Tops',              'women-tops',        'Crop tops, corset tops, oversized shirts, and peplum tops.', 10),
    ('women', 'western', 'Dresses',           'women-dresses',     'Maxi, midi, mini, bodycon, and slip dresses.', 20),
    ('women', 'western', 'Co-ords & One-Piece','women-coords',     'Co-ord sets and jumpsuits.', 30),
    -- Women > Ethnic
    ('women', 'ethnic', 'Kurtis',          'women-kurtis',   'Straight, short, chikankari, and A-line kurtis.', 10),
    ('women', 'ethnic', 'Sarees',          'women-sarees',   'Cotton, silk, organza, georgette, and Banarasi sarees.', 20),
    ('women', 'ethnic', 'Festive & Suits', 'women-festive',  'Anarkalis, kurta sets, sharara sets, lehengas, and dupattas.', 30),
    -- Women > Bottomwear
    ('women', 'bottomwear', 'Jeans',  'women-jeans',  'Wide leg, baggy, mom fit, straight fit, flared, and high-waist jeans.', 10),
    ('women', 'bottomwear', 'Pants',  'women-pants',  'Cargo, palazzo, trousers, formal, straight fit, chinos, and joggers.', 20),
    ('women', 'bottomwear', 'Skirts', 'women-skirts', 'Pleated and denim skirts.', 30),
    -- Women > Winterwear
    ('women', 'winterwear', 'Jackets & Coats',    'women-jackets',  'Denim jackets, blazers, trench coats, puffers, and leather.', 10),
    ('women', 'winterwear', 'Knits & Hoodies',    'women-knits',    'Cardigans, oversized hoodies, and shawls.', 20),
    -- Women > Activewear
    ('women', 'activewear', 'Gym & Athleisure',   'women-gym',      'Sports bras, leggings, gym co-ord sets, and track pants.', 10),
    -- Women > Footwear
    ('women', 'footwear', 'Heels & Flats',        'women-heels-flats', 'Block heels, stilettos, ballet flats, mules, and juttis.', 10),
    ('women', 'footwear', 'Sneakers & Boots',     'women-sneakers-boots', 'Everyday sneakers and boots.', 20),
    -- Women > Accessories
    ('women', 'accessories', 'Bags & Jewellery',  'women-bags-jewellery', 'Totes, slingers, jhumkas, sunglasses, scarves, and watches.', 10)
)
INSERT INTO public.subcategories (category_id, name, slug, description, sort_order, is_active)
SELECT c.id, g.name, g.slug, g.description, g.sort_order, TRUE
FROM group_seed g
JOIN public.categories c ON c.gender = g.gender AND c.slug = g.category_slug
ON CONFLICT (slug) DO UPDATE SET
  category_id = EXCLUDED.category_id,
  name = EXCLUDED.name,
  description = EXCLUDED.description,
  sort_order = EXCLUDED.sort_order,
  is_active = TRUE;

-- 3. UNIVERSAL ANCHOR KEYWORD (used to rescale multi-batch queries)
INSERT INTO public.keywords (subcategory_id, term, display_name, slug, gender, geo, is_anchor, is_active, data_status)
VALUES (NULL, 't shirt', 'T-Shirt (Anchor)', 't-shirt-anchor', 'unisex', 'IN', TRUE, TRUE, 'pending')
ON CONFLICT (term, geo) DO UPDATE SET
  is_anchor = TRUE,
  is_active = TRUE;

-- 4. TYPE KEYWORDS (Indian search terms; core flagship items active for SerpApi free tier)
WITH kw_seed (sub_slug, term, display_name, slug, gender, is_active) AS (
  VALUES
    -- MEN > TOPWEAR > T-SHIRTS
    ('men-t-shirts', 'oversized t shirt',     'Oversized T-Shirt',     'oversized-t-shirt',     'men', TRUE),
    ('men-t-shirts', 'polo t shirt',          'Polo T-Shirt',          'polo-t-shirt',          'men', TRUE),
    ('men-t-shirts', 'graphic t shirt',       'Graphic T-Shirt',       'graphic-t-shirt',       'men', FALSE),
    ('men-t-shirts', 'drop shoulder t shirt', 'Drop Shoulder T-Shirt', 'drop-shoulder-t-shirt', 'men', FALSE),
    ('men-t-shirts', 'henley t shirt',        'Henley T-Shirt',        'henley-t-shirt',        'men', FALSE),
    ('men-t-shirts', 'slim fit t shirt',      'Slim Fit T-Shirt',      'slim-fit-t-shirt',      'men', FALSE),

    -- MEN > TOPWEAR > SHIRTS
    ('men-shirts', 'linen shirt',           'Linen Shirt',           'linen-shirt',           'men', TRUE),
    ('men-shirts', 'formal shirt',          'Formal Shirt',          'formal-shirt',          'men', TRUE),
    ('men-shirts', 'oxford shirt',          'Oxford Shirt',          'oxford-shirt',          'men', FALSE),
    ('men-shirts', 'checked shirt',         'Checked Shirt',         'checked-shirt',         'men', FALSE),
    ('men-shirts', 'denim shirt',           'Denim Shirt',           'denim-shirt',           'men', FALSE),
    ('men-shirts', 'cuban collar shirt',    'Cuban Collar Shirt',    'cuban-collar-shirt',    'men', FALSE),
    ('men-shirts', 'mandarin collar shirt', 'Mandarin Collar Shirt', 'mandarin-collar-shirt', 'men', FALSE),
    ('men-shirts', 'oversized shirt men',   'Oversized Shirt',       'oversized-shirt-men',   'men', FALSE),

    -- MEN > BOTTOMWEAR > PANTS (includes all requested examples!)
    ('men-pants', 'cargo pants',          'Cargo Pants',        'cargo-pants',          'men', TRUE),
    ('men-pants', 'joggers',              'Joggers',            'joggers',              'men', TRUE),
    ('men-pants', 'track pants',          'Track Pants',        'track-pants',          'men', TRUE),
    ('men-pants', 'baggy pants',          'Baggy Pants',        'baggy-pants',          'men', FALSE),
    ('men-pants', 'straight fit pants',   'Straight Fit Pants', 'straight-fit-pants',   'men', FALSE),
    ('men-pants', 'formal pants',         'Formal Pants',       'formal-pants',         'men', FALSE),
    ('men-pants', 'slim fit pants',       'Slim Fit Pants',     'slim-fit-pants',       'men', FALSE),
    ('men-pants', 'chinos',               'Chinos',             'chinos',               'men', FALSE),
    ('men-pants', 'pleated trousers',     'Pleated Trousers',   'pleated-trousers',     'men', FALSE),
    ('men-pants', 'parachute pants',      'Parachute Pants',    'parachute-pants',      'men', FALSE),

    -- MEN > BOTTOMWEAR > JEANS
    ('men-jeans', 'baggy jeans',        'Baggy Jeans',        'baggy-jeans',        'men', TRUE),
    ('men-jeans', 'straight fit jeans', 'Straight Fit Jeans', 'straight-fit-jeans', 'men', FALSE),
    ('men-jeans', 'slim fit jeans',     'Slim Fit Jeans',     'slim-fit-jeans',     'men', FALSE),
    ('men-jeans', 'skinny jeans',       'Skinny Jeans',       'skinny-jeans',       'men', FALSE),
    ('men-jeans', 'relaxed fit jeans',  'Relaxed Fit Jeans',  'relaxed-fit-jeans',  'men', FALSE),
    ('men-jeans', 'bootcut jeans',      'Bootcut Jeans',      'bootcut-jeans',      'men', FALSE),
    ('men-jeans', 'cargo jeans',        'Cargo Jeans',        'cargo-jeans',        'men', FALSE),

    -- MEN > BOTTOMWEAR > SHORTS
    ('men-shorts', 'cargo shorts', 'Cargo Shorts', 'cargo-shorts', 'men', FALSE),
    ('men-shorts', 'chino shorts', 'Chino Shorts', 'chino-shorts', 'men', FALSE),
    ('men-shorts', 'denim shorts', 'Denim Shorts', 'denim-shorts', 'men', FALSE),

    -- MEN > ETHNIC > KURTAS & FESTIVE
    ('men-kurtas',       'kurta',             'Kurta',            'kurta',             'men', TRUE),
    ('men-kurtas',       'short kurta',       'Short Kurta',      'short-kurta',       'men', FALSE),
    ('men-kurtas',       'straight kurta',    'Straight Kurta',   'straight-kurta',    'men', FALSE),
    ('men-kurtas',       'pathani kurta',     'Pathani Kurta',    'pathani-kurta',     'men', FALSE),
    ('men-kurtas',       'chikankari kurta',  'Chikankari Kurta', 'chikankari-kurta',  'men', FALSE),
    ('men-festive-sets', 'kurta pajama set',  'Kurta Pajama Set', 'kurta-pajama-set',  'men', FALSE),
    ('men-festive-sets', 'nehru jacket',      'Nehru Jacket',     'nehru-jacket',      'men', FALSE),
    ('men-festive-sets', 'sherwani',          'Sherwani',         'sherwani',          'men', FALSE),
    ('men-festive-sets', 'bandhgala',         'Bandhgala',        'bandhgala',         'men', FALSE),

    -- MEN > WINTERWEAR
    ('men-jackets', 'bomber jacket',   'Bomber Jacket',   'bomber-jacket',   'men', TRUE),
    ('men-jackets', 'denim jacket',    'Denim Jacket',    'denim-jacket',    'unisex', TRUE),
    ('men-jackets', 'varsity jacket',  'Varsity Jacket',  'varsity-jacket',  'men', FALSE),
    ('men-jackets', 'puffer jacket',   'Puffer Jacket',   'puffer-jacket',   'men', FALSE),
    ('men-jackets', 'leather jacket',  'Leather Jacket',  'leather-jacket',  'men', FALSE),
    ('men-jackets', 'overshirt men',   'Overshirt',       'overshirt-men',   'men', FALSE),
    ('men-hoodies', 'hoodie',          'Hoodie',          'hoodie',          'men', TRUE),
    ('men-hoodies', 'sweatshirt men',  'Sweatshirt',      'sweatshirt-men',  'men', FALSE),
    ('men-hoodies', 'sweater men',     'Sweater',         'sweater-men',     'men', FALSE),

    -- MEN > ACTIVEWEAR
    ('men-training', 'gym t shirt',       'Gym T-Shirt',       'gym-t-shirt',       'men', FALSE),
    ('men-training', 'compression shirt', 'Compression Shirt', 'compression-shirt', 'men', FALSE),
    ('men-training', 'tracksuit men',     'Tracksuit',         'tracksuit-men',     'men', FALSE),
    ('men-training', 'gym shorts men',    'Training Shorts',   'gym-shorts-men',    'men', FALSE),

    -- MEN > FOOTWEAR
    ('men-sneakers-boots', 'chunky sneakers',  'Chunky Sneakers',  'chunky-sneakers',  'men', FALSE),
    ('men-sneakers-boots', 'white sneakers',   'White Sneakers',   'white-sneakers',   'men', FALSE),
    ('men-sneakers-boots', 'chelsea boots',    'Chelsea Boots',    'chelsea-boots',    'men', FALSE),
    ('men-formal-casual',  'loafers men',      'Loafers',          'loafers-men',      'men', FALSE),
    ('men-formal-casual',  'running shoes',    'Running Shoes',    'running-shoes',    'men', FALSE),
    ('men-formal-casual',  'formal shoes men', 'Formal Shoes',     'formal-shoes-men', 'men', FALSE),
    ('men-formal-casual',  'slides men',       'Slides',           'slides-men',       'men', FALSE),
    ('men-formal-casual',  'kolhapuri chappal','Kolhapuri Chappal','kolhapuri-chappal','men', FALSE),

    -- MEN > ACCESSORIES
    ('men-everyday-accessories', 'baseball cap',   'Baseball Cap',   'baseball-cap',   'men', FALSE),
    ('men-everyday-accessories', 'sunglasses men', 'Sunglasses',     'sunglasses-men', 'men', FALSE),
    ('men-everyday-accessories', 'watches men',    'Watches',        'watches-men',    'men', FALSE),
    ('men-everyday-accessories', 'crossbody bag',  'Crossbody Bag',  'crossbody-bag',  'men', FALSE),
    ('men-everyday-accessories', 'leather wallet', 'Leather Wallet', 'leather-wallet', 'men', FALSE),
    ('men-everyday-accessories', 'leather belt',   'Leather Belt',   'leather-belt',   'men', FALSE),
    ('men-everyday-accessories', 'backpack',       'Backpack',       'backpack',       'men', FALSE),

    -- WOMEN > WESTERN > TOPS
    ('women-tops', 'crop top',        'Crop Top',        'crop-top',        'women', TRUE),
    ('women-tops', 'oversized shirt', 'Oversized Shirt', 'oversized-shirt', 'women', TRUE),
    ('women-tops', 'corset top',      'Corset Top',      'corset-top',      'women', FALSE),
    ('women-tops', 'peplum top',      'Peplum Top',      'peplum-top',      'women', FALSE),
    ('women-tops', 'tank top women',  'Tank Top',        'tank-top-women',  'women', FALSE),
    ('women-tops', 'tube top',        'Tube Top',        'tube-top',        'women', FALSE),

    -- WOMEN > WESTERN > DRESSES
    ('women-dresses', 'maxi dress',    'Maxi Dress',    'maxi-dress',    'women', TRUE),
    ('women-dresses', 'midi dress',    'Midi Dress',    'midi-dress',    'women', FALSE),
    ('women-dresses', 'mini dress',    'Mini Dress',    'mini-dress',    'women', FALSE),
    ('women-dresses', 'bodycon dress', 'Bodycon Dress', 'bodycon-dress', 'women', FALSE),
    ('women-dresses', 'slip dress',    'Slip Dress',    'slip-dress',    'women', FALSE),

    -- WOMEN > WESTERN > CO-ORDS & JUMPSUITS
    ('women-coords', 'co ord set', 'Co-ord Set', 'co-ord-set', 'women', TRUE),
    ('women-coords', 'jumpsuit',   'Jumpsuit',   'jumpsuit',   'women', TRUE),

    -- WOMEN > ETHNIC > KURTIS
    ('women-kurtis', 'kurti',            'Kurti',            'kurti',            'women', TRUE),
    ('women-kurtis', 'chikankari kurti', 'Chikankari Kurti', 'chikankari-kurti', 'women', FALSE),
    ('women-kurtis', 'short kurti',      'Short Kurti',      'short-kurti',      'women', FALSE),
    ('women-kurtis', 'straight kurti',   'Straight Kurti',   'straight-kurti',   'women', FALSE),
    ('women-kurtis', 'a line kurti',     'A-Line Kurti',     'a-line-kurti',     'women', FALSE),

    -- WOMEN > ETHNIC > SAREES
    ('women-sarees', 'saree',          'Saree',          'saree',          'women', TRUE),
    ('women-sarees', 'organza saree',  'Organza Saree',  'organza-saree',  'women', FALSE),
    ('women-sarees', 'silk saree',     'Silk Saree',     'silk-saree',     'women', FALSE),
    ('women-sarees', 'cotton saree',   'Cotton Saree',   'cotton-saree',   'women', FALSE),
    ('women-sarees', 'georgette saree','Georgette Saree','georgette-saree','women', FALSE),
    ('women-sarees', 'banarasi saree', 'Banarasi Saree', 'banarasi-saree', 'women', FALSE),

    -- WOMEN > ETHNIC > FESTIVE & SUITS
    ('women-festive', 'anarkali',        'Anarkali',        'anarkali',        'women', TRUE),
    ('women-festive', 'sharara set',     'Sharara Set',     'sharara-set',     'women', FALSE),
    ('women-festive', 'lehenga choli',   'Lehenga Choli',   'lehenga-choli',   'women', FALSE),
    ('women-festive', 'kurta set women', 'Kurta Set',       'kurta-set-women', 'women', FALSE),
    ('women-festive', 'dupatta',         'Dupatta',         'dupatta',         'women', FALSE),

    -- WOMEN > BOTTOMWEAR > JEANS
    ('women-jeans', 'wide leg jeans',      'Wide Leg Jeans',    'wide-leg-jeans',      'women', TRUE),
    ('women-jeans', 'baggy jeans women',   'Baggy Jeans',       'baggy-jeans-women',   'women', FALSE),
    ('women-jeans', 'mom fit jeans',       'Mom Fit Jeans',     'mom-fit-jeans',       'women', FALSE),
    ('women-jeans', 'straight fit jeans w','Straight Fit Jeans','straight-fit-jeans-w','women', FALSE),
    ('women-jeans', 'flared jeans',        'Flared Jeans',      'flared-jeans',        'women', FALSE),
    ('women-jeans', 'high waist jeans',    'High Waist Jeans',  'high-waist-jeans',    'women', FALSE),

    -- WOMEN > BOTTOMWEAR > PANTS
    ('women-pants', 'palazzo pants',       'Palazzo Pants',     'palazzo-pants',       'women', TRUE),
    ('women-pants', 'cargo pants women',   'Cargo Pants',       'cargo-pants-women',   'women', FALSE),
    ('women-pants', 'formal trousers w',   'Formal Trousers',   'formal-trousers-w',   'women', FALSE),
    ('women-pants', 'joggers women',       'Joggers',           'joggers-women',       'women', FALSE),
    ('women-pants', 'korean pants women',  'Korean Pants',      'korean-pants-women',  'women', FALSE),
    ('women-pants', 'chinos women',        'Chinos',            'chinos-women',        'women', FALSE),

    -- WOMEN > BOTTOMWEAR > SKIRTS
    ('women-skirts', 'pleated skirt', 'Pleated Skirt', 'pleated-skirt', 'women', FALSE),
    ('women-skirts', 'denim skirt',   'Denim Skirt',   'denim-skirt',   'women', FALSE),

    -- WOMEN > WINTERWEAR
    ('women-jackets', 'blazer',              'Blazer',        'blazer',              'women', TRUE),
    ('women-jackets', 'trench coat',         'Trench Coat',   'trench-coat',         'women', FALSE),
    ('women-jackets', 'puffer jacket women', 'Puffer Jacket', 'puffer-jacket-women', 'women', FALSE),
    ('women-jackets', 'leather jacket w',    'Leather Jacket','leather-jacket-w',    'women', FALSE),
    ('women-knits',   'cardigan',            'Cardigan',      'cardigan',            'women', FALSE),
    ('women-knits',   'pashmina shawl',      'Pashmina Shawl','pashmina-shawl',      'women', FALSE),

    -- WOMEN > ACTIVEWEAR
    ('women-gym', 'sports bra',     'Sports Bra',     'sports-bra',     'women', FALSE),
    ('women-gym', 'gym leggings',   'Gym Leggings',   'gym-leggings',   'women', FALSE),
    ('women-gym', 'gym co ord set', 'Gym Co-ord Set', 'gym-co-ord-set', 'women', FALSE),

    -- WOMEN > FOOTWEAR
    ('women-heels-flats',    'block heels',     'Block Heels',    'block-heels',     'women', FALSE),
    ('women-heels-flats',    'punjabi jutti',   'Punjabi Jutti',  'punjabi-jutti',   'women', FALSE),
    ('women-heels-flats',    'ballet flats',    'Ballet Flats',   'ballet-flats',    'women', FALSE),
    ('women-heels-flats',    'mules women',     'Mules',          'mules-women',     'women', FALSE),
    ('women-sneakers-boots', 'sneakers women',  'Sneakers',       'sneakers-women',  'women', FALSE),
    ('women-sneakers-boots', 'boots women',     'Boots',          'boots-women',     'women', FALSE),

    -- WOMEN > ACCESSORIES
    ('women-bags-jewellery', 'tote bag',            'Tote Bag',            'tote-bag',            'women', FALSE),
    ('women-bags-jewellery', 'sling bag',           'Sling Bag',           'sling-bag',           'women', FALSE),
    ('women-bags-jewellery', 'jhumka earrings',     'Jhumka Earrings',     'jhumka-earrings',     'women', FALSE),
    ('women-bags-jewellery', 'claw clip',           'Claw Clip',           'claw-clip',           'women', FALSE),
    ('women-bags-jewellery', 'silk scarf',          'Silk Scarf',          'silk-scarf',          'women', FALSE),
    ('women-bags-jewellery', 'oxidised jewellery',  'Oxidised Jewellery',  'oxidised-jewellery',  'women', FALSE)
)
INSERT INTO public.keywords (subcategory_id, term, display_name, slug, gender, geo, is_anchor, is_active, data_status)
SELECT s.id, k.term, k.display_name, k.slug, k.gender, 'IN', FALSE, k.is_active, 'pending'
FROM kw_seed k
JOIN public.subcategories s ON s.slug = k.sub_slug
ON CONFLICT (term, geo) DO UPDATE SET
  subcategory_id = EXCLUDED.subcategory_id,
  display_name = EXCLUDED.display_name,
  gender = EXCLUDED.gender,
  is_active = EXCLUDED.is_active;
