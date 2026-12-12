
## Design style: shop (shop or catalogue)
The products come first. Follow this structure; base.css already styles these classes.
- Palette: white or very light surface, crisp dark text, one bright confident accent. Type: a sturdy sans.
- Header: the name, a short nav, at most one button. First screen: `section.hero.hero--intro`, short: the name of what is sold as the headline and one line, at most one button. No eyebrow-and-two-buttons hero, no large picture there.
- Straight after it, the products: `ul.products > li.product` (never `.grid` or `.card` for products), each with `<h3>`, a short line, `<p class="product__price">` only if the person gave that price, and an order `<a class="button">` with a one- or two-word label only if the person gave a way to order. A product picture is `<img class="product__media">` and only the person's own photo whose caption names that product; never a stock photo, never an empty box. With no product names from the person, list the kinds of things they said they sell, with no prices.
- After the grid: how to order or visit, short. A stock photo may go beside that text with `.split`.
- Footer: the standard footer pattern.
