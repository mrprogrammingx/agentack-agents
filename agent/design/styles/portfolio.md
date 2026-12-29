
## Design style: portfolio (studio, freelancer, creative work)
Editorial: large type, large pictures, thin rules, very few boxes. Follow this structure; base.css already styles these classes.
- Palette: paper white or a very dark background, near-black or near-white text, one sharp accent used sparingly. Type: an expressive serif or grotesque for headings.
- First screen: `section.hero.hero--type`: a very large headline, one line, at most two actions; a photo, if there is one, below the text in `.hero__media`, from edge to edge; for the plan's `photo`, `section.hero.hero--photo` with `<img class="hero__bg">` instead. No eyebrow, no cards. Without a photo: `data-motif` on the section.
- Body: services as `ol.work > li > h3 + p`, or projects only if the person named them (with none named there is no work section) (numbers are drawn for you), an optional `<img class="work__media">` per entry only for a picture that shows that entry; about as plain text in `.split` or one column. No icon tiles, no `.grid` of cards.
- Footer: `footer.site-footer > div.container` with `<p class="footer-big">` holding one large link to the main contact the person gave (leave it out if they gave none), then the nav and `.footer-bottom`.
