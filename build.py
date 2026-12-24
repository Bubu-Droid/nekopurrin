# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow"]
# ///
"""Render posts.json into the post list in index.html and into sitemap.xml.

Also takes each post's title from the first <h1> on its page and writes it
into posts.json and the page's <title>, points each post page at the
blog's favicon, draws link-embed cards for the home page and each post and
adds the tags that show them, and ends every page with the credits footer.
Run after building or editing a post with bloops:
uv run build.py  (or python3 build.py, with Python 3.12+ and Pillow)

With --check (used by the pre-push hook), fail if anything had to be updated.
With --rebuild, first build every post's page again from its content.bbcode
with bloops, e.g., after updating bloops; set BLOOPS to run another bloops,
such as BLOOPS="uv run --project ../bloops bloops".
"""

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
from datetime import date
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import TypedDict, cast, final, override

try:
    from PIL import Image, ImageDraw, ImageFont
    from PIL.PngImagePlugin import PngInfo
except ImportError:
    raise SystemExit(
        "build.py needs Pillow: run it with 'uv run build.py', or install"
        + " Pillow with 'pip install pillow'"
    ) from None

ROOT = Path(__file__).parent
WORDS_PER_MINUTE = 200
START, END = "<!-- posts:start -->", "<!-- posts:end -->"
POST_LIST = re.compile(re.escape(START) + ".*?" + re.escape(END), re.DOTALL)
# keeps prettier from reformatting the list, which build.py owns
IGNORE = "<!-- prettier-ignore -->"

BLOOPS = shlex.split(os.environ.get("BLOOPS", "bloops"))

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TITLE = re.compile(r"<title>.*?</title>", re.DOTALL)
# the post's date, below its title
POST_DATE = re.compile(r'[ \t]*<p class="post-date">.*?</p>\n?', re.DOTALL)
# month names for spelled-out dates, the same in every locale
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# the link back to the home page, first in a post page's <body>
HOME_LINK = re.compile(r'[ \t]*<nav class="home-link">.*?</nav>\n?', re.DOTALL)
HOME_LINK_HTML = """    <nav class="home-link">
      <a href="../">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M19 12H5M12 19l-7-7 7-7" />
        </svg>
        Back to home
      </a>
    </nav>
"""
BODY_START = re.compile(r"<body[^>]*>\n?")
# what build.py adds to a page, left out of its reading time
NOT_READ = frozenset({"footer", "nav", "time"})
# the home page's description, below the blog's name
DESCRIPTION = re.compile(r'<p\s+class="description">(.*?)</p>', re.DOTALL)
TAG = re.compile(r"<[^>]*>")
ICON_LINK = re.compile(r'[ \t]*<link\s+rel="icon"[^>]*>\n?')
# a post page's link-embed tags, written after its favicon links
EMBED_TAG = re.compile(
    r'[ \t]*<meta\s+(?:property="og:|name="twitter:)[^>]*>\n?'
)
# the favicon links of a post page, which is one folder below the root
ICON_LINKS = """    <link rel="icon" href="../favicon.ico" sizes="any" />
    <link rel="icon" href="../favicon.svg" type="image/svg+xml" />
"""
CREDITS_FOOTER = re.compile(
    r'[ \t]*<footer class="credits">.*?</footer>\n?', re.DOTALL
)
# the last thing in every page's <body>
CREDITS = """    <footer class="credits">
      Made with <a href="https://github.com/Bubu-Droid/bloops">bloops</a>
      and the
      <a href="https://github.com/Bubu-Droid/nekopurrin">nekopurrin</a>
      template.
    </footer>
"""
# the address the blog is served at, for sitemap.xml; it starts as the
# template demo's, and build.py stops until a copy of the template sets its own
SITE_URL = "https://nekopurrin.vercel.app"
SITE_URL_FORM = re.compile(r"https?://[^/\s]+(/\S*)?")
# the template's own demo, and the repository it is built from
DEMO_URL = "https://nekopurrin.vercel.app"
TEMPLATE_REPO = re.compile(
    r"[:/]Bubu-Droid/nekopurrin(\.git)?/?$", re.IGNORECASE
)

# the link-embed cards, the images shown when a link to the blog is shared
CARD = "static/card.png"  # in each post's folder
HOME_CARD = "card.png"  # the home page's, at the root
CARD_SIZE = 1200, 630
CARD_MARGIN = 88
CARD_TITLE_TOP = 136  # where the capitals of the title's first line start
FONTS = ROOT / "fonts"
# catppuccin mocha, as in post.css: base, text, subtext0, and surface0
CARD_BASE, CARD_TEXT, CARD_SUBTEXT, CARD_RULE = (
    "#1e1e2e",
    "#cdd6f4",
    "#a6adc8",
    "#313244",
)
# bump after changing how cards look, so build.py draws every card again
CARD_DESIGN = 2
# the PNG text chunk holding a fingerprint of what the card shows
CARD_KEY = "nekopurrin-card"


class Post(TypedDict):
    """One entry of posts.json."""

    title: str
    slug: str
    date: str
    excerpt: str


@final
class PostText(HTMLParser):
    """Collect a built post's body text and its title."""

    def __init__(self) -> None:
        """Start outside <body> with nothing collected."""
        super().__init__()
        self.in_body = False
        self.in_title = False
        self.not_read = 0  # how many NOT_READ elements we are inside
        self.seen_title = False
        self.text: list[str] = []
        self.title_parts: list[str] = []

    @property
    def title(self) -> str:
        """Text of the page's first <h1>, or "" if it has none."""
        return " ".join("".join(self.title_parts).split())

    @override
    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        """Track <body>, what build.py adds, and the title."""
        if tag == "body":
            self.in_body = True
        elif tag in NOT_READ:
            self.not_read += 1
        elif tag == "h1" and not self.seen_title:
            self.in_title = self.seen_title = True

    @override
    def handle_endtag(self, tag: str) -> None:
        """Track leaving <body>, what build.py adds, and the title."""
        if tag == "body":
            self.in_body = False
        elif tag in NOT_READ:
            self.not_read = max(0, self.not_read - 1)
        elif tag == "h1":
            self.in_title = False

    @override
    def handle_data(self, data: str) -> None:
        """Collect the body text, minus build.py's, and the title alone."""
        if not self.in_body or self.not_read:
            return
        self.text.append(data)
        if self.in_title:
            self.title_parts.append(data)


def read_post(slug: str) -> PostText:
    """Parse the post's built index.html."""
    page = PostText()
    page.feed((ROOT / slug / "index.html").read_text(encoding="utf-8"))
    return page


def reading_minutes(page: PostText) -> int:
    """Estimate the reading time of the whole post."""
    words = len(" ".join(page.text).split())
    return max(1, math.ceil(words / WORDS_PER_MINUTE))


def string_field(fields: dict[str, object], key: str, where: str) -> str:
    """Return fields[key], which must be a non-empty string."""
    value = fields.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SystemExit(f"{where}: {key!r} must be a non-empty string")
    return value


def load_posts() -> tuple[list[tuple[Post, PostText]], bool]:
    """Read posts.json and each post's page, taking titles from their <h1>.

    Returns:
        Each post with its parsed page, and whether any title in posts.json
        was missing or differed from the page's <h1>.

    Raises:
        SystemExit: On any bad entry, with a message saying what is wrong.
    """
    text = (ROOT / "posts.json").read_text(encoding="utf-8")
    raw = cast("object", json.loads(text))
    if not isinstance(raw, list):
        raise SystemExit("posts.json: expected a list of posts")

    posts: list[tuple[Post, PostText]] = []
    retitled = False
    for i, entry in enumerate(cast("list[object]", raw), start=1):
        where = f"posts.json, post {i}"
        if not isinstance(entry, dict):
            raise SystemExit(f"{where}: expected an object")
        fields = cast("dict[str, object]", entry)
        unknown = (
            fields.keys() - Post.__required_keys__ - Post.__optional_keys__
        )
        if unknown:
            raise SystemExit(f"{where}: unknown field(s) {sorted(unknown)}")

        old_title = (
            string_field(fields, "title", where) if "title" in fields else ""
        )
        post: Post = {
            "title": old_title,
            "slug": string_field(fields, "slug", where),
            "date": string_field(fields, "date", where),
            "excerpt": string_field(fields, "excerpt", where),
        }

        slug = post["slug"]
        if not SLUG.fullmatch(slug):
            raise SystemExit(f"{where}: slug must look like 'my-post-title'")
        if any(p["slug"] == slug for p, _ in posts):
            raise SystemExit(f"{where}: slug {slug!r} is used twice")
        try:
            valid_date = date.fromisoformat(post["date"]).isoformat()
        except ValueError:
            valid_date = None
        if valid_date != post["date"]:
            raise SystemExit(f"{where}: date must be a real yyyy-mm-dd date")
        if not (ROOT / slug / "index.html").is_file():
            raise SystemExit(f"{where}: {slug}/index.html missing, run bloops")

        page = read_post(slug)
        post["title"] = page.title or old_title
        if not post["title"]:
            raise SystemExit(
                f"{where}: {slug} has no [h1] title and no 'title'"
            )
        retitled |= post["title"] != old_title
        posts.append((post, page))
    return posts, retitled


def write_if_changed(path: Path, old: str, new: str) -> bool:
    """Write new to path unless it equals old; return whether it changed."""
    if new == old:
        return False
    _ = path.write_text(new, encoding="utf-8")
    return True


def with_credits(html: str, where: str) -> str:
    """End the page's <body> with the credits footer, replacing any old one.

    Raises:
        SystemExit: If the page has no </body>.
    """
    html = CREDITS_FOOTER.sub("", html)
    body_end = html.rfind("</body>")
    if body_end < 0:
        raise SystemExit(f"{where} has no </body>")
    line_start = html.rfind("\n", 0, body_end) + 1
    return html[:line_start] + CREDITS + html[line_start:]


def site_domain() -> str:
    """The blog's address without its scheme, such as 'my-blog.vercel.app'."""
    return SITE_URL.rstrip("/").split("://", 1)[1]


def embed_tags(
    kind: str, title: str, description: str, url: str, card: str
) -> str:
    """Render the tags that sites read to show a link to the page at url.

    The kind is its Open Graph type, and card is its card's path below url.
    A tag with an empty value, such as a missing description, is left out.
    """
    width, height = CARD_SIZE
    tags = [
        ("property", "og:type", kind),
        ("property", "og:site_name", site_domain()),
        ("property", "og:title", title),
        ("property", "og:description", description),
        ("property", "og:url", url),
        ("property", "og:image", url + card),
        ("property", "og:image:width", str(width)),
        ("property", "og:image:height", str(height)),
        ("property", "og:image:alt", title),
        ("name", "twitter:card", "summary_large_image"),
    ]
    return "".join(
        meta_tag(attr, key, escape(value))
        for attr, key, value in tags
        if value
    )


def meta_tag(attr: str, key: str, content: str) -> str:
    """Render one <meta> tag, broken over lines as prettier would break it."""
    line = f'    <meta {attr}="{key}" content="{content}" />\n'
    if len(line) <= 81:  # 80 columns and the newline
        return line
    return (
        f'    <meta\n      {attr}="{key}"\n      content="{content}"\n    />\n'
    )


def with_embed_tags(html: str, tags: str, where: str) -> str:
    """Put tags after the page's last favicon link, replacing any old ones.

    Raises:
        SystemExit: If the page has no favicon link.
    """
    html = EMBED_TAG.sub("", html)
    icons = list(ICON_LINK.finditer(html))
    if not icons:
        raise SystemExit(f"{where} has no favicon link")
    end = icons[-1].end()
    return html[:end] + tags + html[end:]


def spelled_date(day: str) -> str:
    """Spell out a yyyy-mm-dd date, as in 'October 28, 2026'."""
    when = date.fromisoformat(day)
    return f"{MONTHS[when.month - 1]} {when.day}, {when.year}"


def with_date(html: str, day: str) -> str:
    """Put the date below the page's first <h1>, replacing any old one.

    A page with no <h1>, whose title comes from posts.json, gets no date.
    """
    html = POST_DATE.sub("", html)
    title_end = html.find("</h1>")
    if title_end < 0:
        return html
    title_end += len("</h1>")
    spelled = spelled_date(day)
    line = (
        f'    <p class="post-date"><time datetime="{day}">{spelled}</time></p>'
    )
    return html[:title_end] + "\n" + line + html[title_end:]


def with_home_link(html: str, where: str) -> str:
    """Start the page's <body> with the home link, replacing any old one.

    Raises:
        SystemExit: If the page has no <body>.
    """
    html = HOME_LINK.sub("", html)
    body = BODY_START.search(html)
    if not body:
        raise SystemExit(f"{where} has no <body>")
    return html[: body.end()] + HOME_LINK_HTML + html[body.end() :]


def edit_page(post: Post, html: str) -> str:
    """Set the post page's <title> and favicon, and add build.py's parts.

    Those are its embed tags, home link, date, and credits footer. Bloops
    writes its own title and favicon, and none of the rest.

    Raises:
        SystemExit: If the page has no <title>, favicon link, <body>, or
            </body>.
    """
    where = f"{post['slug']}/index.html"
    title = f"<title>{escape(post['title'])}</title>"
    html, found = TITLE.subn(lambda _: title, html, count=1)
    if not found:
        raise SystemExit(f"{where} has no <title>")
    # the blog's links go where the first icon link was; the rest are dropped
    before, *after = ICON_LINK.split(html)
    if not after:
        raise SystemExit(f"{where} has no favicon link")
    html = before + ICON_LINKS + "".join(after)
    url = f"{SITE_URL.rstrip('/')}/{post['slug']}/"
    tags = embed_tags("article", post["title"], post["excerpt"], url, CARD)
    html = with_date(with_embed_tags(html, tags, where), post["date"])
    return with_credits(with_home_link(html, where), where)


def render_post(post: Post, page: PostText) -> str:
    """Render one post's list item."""
    return f"""        <li>
          <a class="title" href="{post["slug"]}/">{escape(post["title"])}</a>
          <div class="meta">
            <time datetime="{post["date"]}">{post["date"]}</time>
            <span class="minutes">{reading_minutes(page)} min</span>
          </div>
          <p class="excerpt">{escape(post["excerpt"])}</p>
        </li>"""


def render(posts: list[tuple[Post, PostText]]) -> str:
    """Render the post list, newest first."""
    if not posts:
        return '<p class="empty">Nothing here yet.</p>'
    newest_first = sorted(posts, key=lambda p: p[0]["date"], reverse=True)
    items = "\n".join(render_post(post, page) for post, page in newest_first)
    return f'<ul class="posts">\n{items}\n      </ul>'


def edit_home(html: str, posts: list[tuple[Post, PostText]]) -> str:
    """Set the home page's post list, embed tags, and credits footer.

    Raises:
        SystemExit: If the page is missing the post list's markers, an
            <h1>, a favicon link, or </body>.
    """
    block = f"{START}\n      {IGNORE}\n      {render(posts)}\n      {END}"
    # a function, so TeX backslashes in the block aren't read as escapes
    html, found = POST_LIST.subn(lambda _: block, html)
    if not found:
        raise SystemExit(f"index.html is missing the {START} / {END} markers")
    name, description = home_text(html)
    url = f"{SITE_URL.rstrip('/')}/"
    tags = embed_tags("website", name, description, url, HOME_CARD)
    return with_credits(
        with_embed_tags(html, tags, "index.html"), "index.html"
    )


def render_sitemap(posts: list[tuple[Post, PostText]]) -> str:
    """Render sitemap.xml: the home page, then every post, newest first.

    Each post's lastmod is its date; the home page's is the newest post's.
    """
    base = SITE_URL.rstrip("/")
    newest_first = sorted(
        (post for post, _ in posts), key=lambda p: p["date"], reverse=True
    )
    pages = [(f"{base}/", newest_first[0]["date"] if newest_first else "")]
    pages += [(f"{base}/{p['slug']}/", p["date"]) for p in newest_first]
    urls = "".join(
        f"  <url>\n    <loc>{escape(loc)}</loc>\n"
        + (f"    <lastmod>{lastmod}</lastmod>\n" if lastmod else "")
        + "  </url>\n"
        for loc, lastmod in pages
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n"
    )


def card_font(name: str, size: int, *axes: float) -> ImageFont.FreeTypeFont:
    """Load a font from fonts/ at a size, setting its variable-font axes.

    Raises:
        SystemExit: If the font is missing.
    """
    path = FONTS / name
    if not path.is_file():
        raise SystemExit(f"fonts/{name} is missing; cards are drawn with it")
    font = ImageFont.truetype(path, size)
    font.set_variation_by_axes(list(axes))
    return font


def ellipsize(
    line: str, font: ImageFont.FreeTypeFont, width: int, *, words: bool
) -> str:
    """Shorten line to fit in width, ending it with an ellipsis if cut.

    With words, cut between words where possible; otherwise, anywhere.
    """
    if font.getlength(line) <= width:
        return line
    if words:
        kept = line.split()
        while len(kept) > 1 and font.getlength(" ".join(kept) + "…") > width:
            _ = kept.pop()
        line = " ".join(kept)
    while line and font.getlength(line + "…") > width:
        line = line[:-1]
    return line.rstrip() + "…"


def wrap(text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """Break text into lines no wider than width, between words."""
    lines = [""]
    for word in text.split():
        line = f"{lines[-1]} {word}".lstrip()
        if lines[-1] and font.getlength(line) > width:
            lines.append(word)
        else:
            lines[-1] = line
    return lines


def wrap_title(
    title: str, width: int, most: int
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """Fit the title onto at most most lines, shrinking it if needed.

    A title still too long at the smallest size is cut with an ellipsis.
    """
    size = 84
    while True:
        # Literata's optical size axis stops at 72
        font = card_font("Literata-Italic.ttf", size, min(size, 72), 400)
        lines = wrap(title, font, width)
        fits = all(font.getlength(line) <= width for line in lines)
        if (len(lines) <= most and fits) or size <= 48:
            break
        size -= 4
    return font, clip(lines, most, font, width)


def clip(
    lines: list[str], count: int, font: ImageFont.FreeTypeFont, width: int
) -> list[str]:
    """Keep at most count lines, cutting the last one with an ellipsis."""
    if count <= 0:
        return []
    if len(lines) > count:
        lines = [*lines[: count - 1], " ".join(lines[count - 1 :])]
    return [ellipsize(line, font, width, words=True) for line in lines]


def draw_card(title: str, meta: str, description: str = "") -> Image.Image:
    """Draw a card: the title, any description, and meta at the foot."""
    width, height = CARD_SIZE
    inner = width - 2 * CARD_MARGIN
    card = Image.new("RGB", CARD_SIZE, CARD_BASE)
    draw = ImageDraw.Draw(card)
    # a title with a description below it leaves it room
    font, lines = wrap_title(title, inner, 2 if description else 3)
    # lines are placed by their baseline, one cap height below their top
    top = CARD_TITLE_TOP - font.getbbox("H", anchor="ls")[1]
    line_height = round(font.size * 1.22)
    for i, line in enumerate(lines):
        xy = (CARD_MARGIN, top + i * line_height)
        draw.text(xy, line, font=font, fill=CARD_TEXT, anchor="ls")
    rule = height - CARD_MARGIN - 46
    if description:
        # it starts a gap below the title and gets the lines that fit above
        # the rule, at most three
        body = card_font("Literata.ttf", 36, 36, 400)
        first = top + (len(lines) - 1) * line_height + 92
        count = min(3, int((rule - 40 - first) // 52) + 1)
        wrapped = clip(wrap(description, body, inner), count, body, inner)
        for i, line in enumerate(wrapped):
            xy = (CARD_MARGIN, first + i * 52)
            draw.text(xy, line, font=body, fill=CARD_SUBTEXT, anchor="ls")
    ends = [(CARD_MARGIN, rule), (width - CARD_MARGIN, rule)]
    draw.line(ends, fill=CARD_RULE, width=2)
    small = card_font("JetBrainsMono.ttf", 26, 400)
    meta = ellipsize(meta, small, inner, words=False)
    xy = (CARD_MARGIN, height - CARD_MARGIN - 18)
    draw.text(xy, meta, font=small, fill=CARD_SUBTEXT)
    return card


def write_card(
    path: Path, title: str, meta: str, description: str = ""
) -> bool:
    """Draw a card to path unless it is current; return whether it changed.

    A card is current when the fingerprint stored in it matches what it
    would show, so a newer Pillow drawing slightly different pixels does not
    count as a change.
    """
    shown = json.dumps([CARD_DESIGN, title, description, meta])
    fingerprint = hashlib.sha256(shown.encode()).hexdigest()
    try:
        with Image.open(path) as old:
            if old.info.get(CARD_KEY) == fingerprint:
                return False
    except OSError:  # missing or unreadable, so drawn again
        pass
    info = PngInfo()
    info.add_text(CARD_KEY, fingerprint)
    path.parent.mkdir(exist_ok=True)
    card = draw_card(title, meta, description)
    card.save(path, pnginfo=info, optimize=True)
    return True


def update_card(post: Post, page: PostText) -> bool:
    """Draw the post's card unless it is current; return whether it changed."""
    meta = f"{post['date']} · {reading_minutes(page)} min · {site_domain()}"
    return write_card(ROOT / post["slug"] / CARD, post["title"], meta)


def home_text(html: str) -> tuple[str, str]:
    """Read the blog's name and description from the home page.

    The name is the page's <h1>, and the description its
    <p class="description">, or "" if it has none.

    Raises:
        SystemExit: If the home page has no <h1>.
    """
    page = PostText()
    page.feed(html)
    if not page.title:
        raise SystemExit("index.html has no <h1> with the blog's name")
    match = DESCRIPTION.search(html)
    description = unescape(TAG.sub("", match[1])) if match else ""
    return page.title, " ".join(description.split())


def update_home_card(html: str, posts: int) -> bool:
    """Draw the home page's card unless it is current; return if it changed.

    It shows the blog's name and description, and the number of posts.
    """
    name, description = home_text(html)
    meta = f"{posts} post{'' if posts == 1 else 's'} · {site_domain()}"
    return write_card(ROOT / HOME_CARD, name, meta, description)


def is_template_repo() -> bool:
    """Whether this is the template's own repository, not a copy of it."""
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return False
    url = result.stdout.strip()
    return not result.returncode and bool(TEMPLATE_REPO.search(url))


def check_site_url() -> None:
    """Make sure SITE_URL is an http(s) address, and not the demo's in a copy.

    Raises:
        SystemExit: If it is not, saying how to set it.
    """
    if not SITE_URL:
        raise SystemExit(
            "build.py: set SITE_URL near the top of build.py to the blog's"
            " address, such as 'https://my-blog.vercel.app'"
        )
    if not SITE_URL_FORM.fullmatch(SITE_URL):
        raise SystemExit(
            "build.py: SITE_URL must look like 'https://my-blog.vercel.app'"
            f", not {SITE_URL!r}"
        )
    if SITE_URL.rstrip("/") == DEMO_URL and not is_template_repo():
        raise SystemExit(
            "build.py: SITE_URL is still the nekopurrin demo's address; set it"
            " to your blog's, such as 'https://my-blog.vercel.app'"
        )


def check_robots() -> None:
    """Make sure robots.txt points crawlers at the sitemap at SITE_URL.

    Raises:
        SystemExit: If it does not, giving the line it needs.
    """
    line = f"Sitemap: {SITE_URL.rstrip('/')}/sitemap.xml"
    robots = ROOT / "robots.txt"
    text = robots.read_text(encoding="utf-8") if robots.is_file() else ""
    if line not in text.splitlines():
        raise SystemExit(f"robots.txt: its Sitemap: line must be {line!r}")


def update_file(name: str, text: str) -> bool:
    """Write text to the file at the root; return whether it changed."""
    path = ROOT / name
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    return write_if_changed(path, old, text)


def rebuild_pages() -> None:
    """Build every post's index.html again from its content.bbcode.

    Raises:
        SystemExit: If bloops cannot be run or fails on a post.
    """
    for source in sorted(ROOT.glob("*/content.bbcode")):
        folder = source.parent
        print(f"bloops: {folder.name}")
        try:
            result = subprocess.run(
                [*BLOOPS, "-i", str(folder)],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            raise SystemExit(
                f"{BLOOPS[0]!r} not found: install bloops, or set BLOOPS"
            ) from None
        if result.returncode:
            raise SystemExit(
                f"bloops failed on {folder.name}:\n"
                + (result.stderr or result.stdout).strip()
            )


def main() -> None:
    """Sync titles, then update the post pages, home page, and sitemap."""
    parser = argparse.ArgumentParser(
        description="Update the post list in index.html and each post's page."
    )
    mode = parser.add_mutually_exclusive_group()
    _ = mode.add_argument(
        "--check",
        action="store_true",
        help="fail if anything had to be updated (used by the pre-push hook)",
    )
    _ = mode.add_argument(
        "--rebuild",
        action="store_true",
        help="first rebuild every post's page from its content.bbcode",
    )
    args = parser.parse_args()
    check = cast("bool", args.check)
    check_site_url()
    check_robots()
    if cast("bool", args.rebuild):
        rebuild_pages()
    posts, retitled = load_posts()
    changed: list[str] = []
    if retitled:
        posts_json = json.dumps(
            [p for p, _ in posts], indent=2, ensure_ascii=False
        )
        _ = (ROOT / "posts.json").write_text(
            posts_json + "\n", encoding="utf-8"
        )
        changed.append("posts.json")
    for post, page in posts:
        if update_card(post, page):
            changed.append(f"{post['slug']}/{CARD}")
    for post, _ in posts:
        name = f"{post['slug']}/index.html"
        page = ROOT / name
        html = page.read_text(encoding="utf-8")
        if write_if_changed(page, html, edit_page(post, html)):
            changed.append(name)
    index = ROOT / "index.html"
    html = index.read_text(encoding="utf-8")
    if update_home_card(html, len(posts)):
        changed.append(HOME_CARD)
    if write_if_changed(index, html, edit_home(html, posts)):
        changed.append("index.html")
    print(f"index.html: {len(posts)} post(s)")
    not_found = ROOT / "404.html"
    html = not_found.read_text(encoding="utf-8")
    if write_if_changed(not_found, html, with_credits(html, "404.html")):
        changed.append("404.html")
    if update_file("sitemap.xml", render_sitemap(posts)):
        changed.append("sitemap.xml")
    print(f"sitemap.xml: {len(posts) + 1} page(s)")
    if changed and check:
        raise SystemExit(
            "build.py updated "
            + ", ".join(changed)
            + "; commit the changes and push again"
        )


if __name__ == "__main__":
    main()
