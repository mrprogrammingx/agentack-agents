
## Design style: local (food and neighbourhood businesses)
Warm and centred, like a printed menu. Follow this structure; base.css already styles these classes.
- Palette: warm off-white, warm tint, deep brown or near-black text, one rich accent (terracotta, olive, wine). Type: a characterful serif or display face for headings.
- First screen with a photo: `section.hero.hero--photo` with `<img class="hero__bg">`, the name or headline, one line and the actions, centred. Without a photo: `section.hero.hero--band`, a solid accent band with a big headline; no picture slot.
- What they make or do: `ul.menu > li`, each `<div class="menu__line"><span class="menu__name">…</span><span class="menu__dots" aria-hidden="true"></span><span class="menu__price">…</span></div><p class="menu__note">…</p>`. With no price given leave out both `menu__dots` and `menu__price`. No cards, no icon grid.
- Visit: `div.visit` with the address, hours and contact the person gave, centred. Photos beside text with `.split`.
- Footer: the standard footer pattern (base.css centres it).
