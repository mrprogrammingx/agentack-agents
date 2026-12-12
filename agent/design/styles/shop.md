
## Design style: shop (shop or catalogue)
The products come first. Follow this structure; base.css already styles these classes.
- Palette: white or very light surface, crisp dark text, one bright confident accent. Type: a sturdy sans.
- Header: the name, a short nav, at most one button. First screen: `section.hero.hero--intro`, short: the name of what is sold as the headline and one line, at most one button. No eyebrow-and-two-buttons hero, no large picture there.
- Straight after it, the products: `ul.products > li.product` (never `.grid` or `.card` for products), each with `<h3>`, a short line, `<p class="product__price">` only if the person gave that price, and an order `<a class="button">` with a one- or two-word label only if the person gave a way to order. A product picture is `<img class="product__media">` and only the person's own photo whose caption names that product; never a stock photo, never an empty box. With no products named by the person, there is no product list at all (no cards of kinds of things either): say in one line of the intro what kind of things are sold, in the person's own words, and go straight to how to order; the products are asked for after publishing. A product list the person named nothing of is removed in code.
- After the grid (or straight after the intro when there is none): how to order or visit, short: the steps and the person's own order links. A stock photo may go beside that text with `.split`.
- Footer: the standard footer pattern.
