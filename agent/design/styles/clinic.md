
## Design style: clinic (professional services)
Calm, light and roomy. Follow this structure; base.css already styles these classes.
- Palette: a near-white background and surface, a very pale tint, dark text, one cool or quiet accent (blue, teal, deep green). Type: clean and legible (a humanist sans, or a soft serif for headings).
- First screen (the plan's `beside` or `bold`): `section.hero.hero--split` with the text in `.hero__content` (a headline stating the visitor's benefit, one line, main and secondary action; for `bold` at most six words and the phone number as the first button) and the photo beside it in `.hero__media`. Never a photo behind the words. Without a photo: put beside the text an `<aside class="hero__panel">` with an `<h2>` and a `.contact-list` of the real contact details the person gave; if they gave none, one column, no panel, and `data-motif` on the section.
- Body: services as `ul.rows > li > h3 + p` (not icon cards); how a visit or booking works as `ol.steps > li > h3 + p` (numbers are drawn for you); photos beside text with `.split`; one sentence said large as `p.big-words` where the person gave something worth it; one `.section--dark` band repeating the main action.
- Footer: the standard footer pattern.
