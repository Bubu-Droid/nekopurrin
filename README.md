# <img src="favicon.svg" alt="" width="40" align="absmiddle"> nekopurrin

A static blog template. Posts are written in BBCode and turned into HTML by
[bloops](https://github.com/Bubu-Droid/bloops); the site itself is plain HTML,
CSS, and a little JavaScript, with no framework and nothing running on the
server.

**Live demo:** <https://nekopurrin.vercel.app>

![A math post in light mode and a code post in dark mode, split diagonally](assets/preview.png)

*The posts shown are examples, not part of the template.*

## Features

- Light and dark themes that follow the reader's system, with a toggle
- Math through MathJax, highlighted code, Asymptote diagrams compiled to SVG,
  theorem boxes, and sidenotes
- A home page post list with dates, reading times, and excerpts, generated
  from `posts.json`
- Post pages with their date below the title and a link back to the home page
- Link-embed cards for the home page and every post, drawn by `build.py` with
  the blog's name and description or the post's title, date, and reading time,
  so shared links show a preview
- A pre-push git hook that checks the post list, page titles, and cards are up
  to date
- A purring Catppuccin cat as the favicon, easy to swap for your own
- A footer on every page crediting bloops and this template
- A `sitemap.xml` for search engines, built from the blog's address in
  `build.py`, and a `robots.txt` that points crawlers at it
- A 404 page for addresses that don't exist
- Deploys to Vercel as-is, with no build step

## The home page

![The home page's post list, in light mode and dark mode, split diagonally](assets/home.png)

*Every post gets its title, date, reading time, and excerpt, newest first.*

## Quick start

1. Create a repository from this template and clone it.
2. Install the tools and the git hook:

   ```bash
   uv tool install bloops
   uv tool install prek   # or: pip install bloops prek pillow
   prek install
   ```

3. Write a post: make a folder such as `my-post/`, copy the `static/` stubs from
   an existing post into it, and write `my-post/content.bbcode`, starting with
   the title as `[h1]My Post[/h1]`. Then build it:

   ```bash
   bloops -pc -i my-post   # live preview while writing
   bloops -i my-post       # build once
   ```

4. Change `SITE_URL` near the top of `build.py` from the template demo's
   address to your blog's, such as `https://my-blog.vercel.app`, and set the
   `Sitemap:` line of `robots.txt` to match, as in
   `Sitemap: https://my-blog.vercel.app/sitemap.xml`. The script stops until
   both are done. Then add the post to `posts.json` and update the home page
   and sitemap:

   ```json
   { "slug": "my-post", "date": "2026-10-28", "excerpt": "What the post is about." }
   ```

   ```bash
   uv run build.py   # or: python3 build.py, with Python 3.12+ and Pillow
   ```

5. Preview the whole site by running `python3 -m http.server` from the blog's
   root folder (or `python3 -m http.server -d path/to/blog` from anywhere else)
   and opening <http://localhost:8000>. Then commit and push; Vercel deploys
   every push.

After updating bloops, rebuild every post from its BBCode in one go with
`uv run build.py --rebuild`.

## Documentation

The [Getting Started](getting-started/content.bbcode) post covers all of this in
detail: the folder layout, every command, what `build.py` checks, and
publishing. Read it rendered at <http://localhost:8000/getting-started/> after
starting the local server.
