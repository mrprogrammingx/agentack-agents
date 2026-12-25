
## Design style: local (food and neighbourhood businesses)
Warm and light, like a good printed menu on a sunny table. The sections take turns between a heading beside the list (`.section--aside`), a photo with text and a centred block. Follow this structure; base.css already styles these classes.
- Palette: warm off-white, warm tint, deep brown or near-black text, one rich accent (terracotta, olive, wine). Type: a characterful serif or display face for headings.
- First screen, as the plan's `first_screen` says. `beside`: `section.hero.hero--split`, the words in `.hero__content` and the photo in `.hero__media`, in its true colours. `wide`: `section.hero.hero--wide`, a large headline and one wide photo under it. `photo`: `section.hero.hero--photo` with `<img class="hero__bg">`, the words low at the start side, not centred. `words`, or no photo: `section.hero.hero--band`, a solid accent band with a very big headline and `data-motif`; no picture slot. The headline is about the place, never its name alone.
- What they make or do: `ul.menu > li`, each `<div class="menu__line"><span class="menu__name">…</span><span class="menu__dots" aria-hidden="true"></span><span class="menu__price">…</span></div><p class="menu__note">…</p>`. With no price given leave out both `menu__dots` and `menu__price`. No cards, no icon grid.
- What sets the place apart (dogs welcome, the window seats, bridal hair): a `.split` of its own with a photo, or `p.big-words`, in the person's own facts.
- Visit: `div.visit` with the address, hours and contact the person gave, centred. Photos beside text with `.split`.
- Footer: the standard footer pattern (base.css centres it).
