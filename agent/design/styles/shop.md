
## Design style: shop (shop or catalogue)
The products come first. Follow this structure; base.css already styles these classes.
- Palette: white or very light surface, crisp dark text, one bright confident accent. Type: a sturdy sans.
- Header: the name, a short nav, at most one button. First screen with products: `section.hero.hero--intro`, short: the name of what is sold as the headline and one line, at most one button. No eyebrow-and-two-buttons hero, no large picture there.
- Straight after it, the products: `ul.products > li.product` (never `.grid` or `.card` for products), each with `<h3>`, a short line, `<p class="product__price">` only if the person gave that price, and an order `<a class="button">` with a one- or two-word label only if the person gave a way to order. A product picture is `<img class="product__media">` and only the person's own photo whose caption names that product; never a stock photo, never an empty box. A product list the person named nothing of is removed in code; the products are asked for after publishing.
- With no products named by the person (never a product list, never made-up items), the page still looks like a shop, built from the stock photos:
  - First screen: `section.hero.hero--split`: the headline (what is sold, in the person's own words), one line and the order button, with the store or groceries stock photo in `<div class="hero__media">`.
  - Then the kinds of things sold as photo tiles: `ul.tiles > li.tile`, each `<img class="tile__media">` (one category stock photo, each used once), `<h3>` with the kind of thing in general words (Pantry, Cleaning, Toiletries) and at most one short line; no price, no button, no made-up item names. Three to six tiles; never `.products`, `.grid` or `.card` for them.
  - Then a bold band to order: `section.order-band` with `<h2>` ("Order on Telegram or WhatsApp", naming only what the person gave), one line and `.actions` with the person's own order links.
- After the grid (or the tiles): how to order or visit, short: the steps and the person's own order links. A stock photo may go beside that text with `.split`.
- Footer: the standard footer pattern.
