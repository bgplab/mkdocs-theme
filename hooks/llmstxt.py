#
# MkDocs hook: publish Markdown sources of documentation pages and generate
# llms.txt (https://llmstxt.org/) that AI agents can use to find them
#
# * The Markdown source of every documentation page is copied into the site
#   directory next to the generated HTML (docs/basic/1-session.md is published
#   as <site_url>/basic/1-session.md). The directory structure is the same as
#   in the docs directory, so the relative links and images in the Markdown
#   sources keep working.
# * Every HTML page gets a <link rel="alternate" type="text/markdown"> element
#   pointing to its Markdown source.
# * /llms.txt lists the pages in the site navigation (with links to their
#   Markdown sources and short descriptions)
#
# To use the hook, add it to mkdocs.yml of a site using this theme (the
# path is relative to mkdocs.yml) and set site_url (used to build the URLs):
#
# hooks:
# - _mkdocs_theme/hooks/llmstxt.py
#
# MkDocs does not copy *.py files from the theme directory into the site.
#
# A page's description in llms.txt is the 'description' field of its YAML
# front matter or (when the page has none) the first top-level paragraph of
# the rendered page:
#
# ---
# description: "Configure an EVPN MAC-VRF instance on two switches"
# ---
#
# Quote the description: a description containing ': ' is not valid YAML,
# and MkDocs then silently renders the whole front matter as page text.
#
# The hook also stores the description of pages without the 'description'
# field (shortened to 160 characters) in page.meta.description; the theme
# uses it in the description <meta> element of every page. Keep the
# front matter descriptions within 160 characters as well.
#
# Optional settings in mkdocs.yml:
#
# extra:
#   llmstxt:
#     intro: Markdown text added after the site description
#     optional: [ top-level navigation sections listed in the "Optional" section ]
#
import os
import typing
from html.parser import HTMLParser
from urllib.parse import quote

from mkdocs.config.defaults import MkDocsConfig
from mkdocs.structure.files import File, Files
from mkdocs.structure.nav import Navigation, Section
from mkdocs.structure.pages import Page

# MkDocs hooks are plain functions, so we have to keep the data collected
# while building individual pages in module-level variables
#
_nav: typing.Optional[Navigation] = None        # Site navigation (from on_nav)
_sources: typing.Dict[str, File] = {}           # Source files of rendered pages, indexed by source file name
_descriptions: typing.Dict[str, str] = {}       # Page descriptions, indexed by source file name

DESCRIPTION_MAX_LENGTH: typing.Final[int] = 250   # Page descriptions in llms.txt
META_MAX_LENGTH: typing.Final[int] = 160          # Description <meta> element (search-engine snippet)

# The 'smarty' Markdown extension replaces quotes and dashes with their
# typographic versions. We change them back to plain ASCII characters to
# match the Markdown sources, and remove the zero-width non-joiners that
# are used in a few pages
#
PLAIN_TEXT: typing.Final[dict] = str.maketrans({
  '\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"',
  '\u2013': '--', '\u2014': '---', '\u2026': '...', '\u200c': None })

class FirstParagraph(HTMLParser):
  '''
  Extract the text of the first top-level paragraph from an HTML page.

  We use the HTML rendered by MkDocs instead of parsing the Markdown source,
  so we don't have to deal with links, emphasis, or escaped characters.
  Paragraphs within admonitions, block quotes, lists, or tables are not
  top-level paragraphs, and we skip the footnote references (<sup> elements)
  and the author bylines (paragraphs with one of the SKIP_CLASSES classes).
  '''
  CONTAINERS: typing.Final[typing.Set[str]] = { 'div', 'blockquote', 'li', 'table' }
  SKIP_CLASSES: typing.Final[typing.Set[str]] = { 'author-byline' }

  def __init__(self) -> None:
    super().__init__()
    self.containers = 0             # Are we within an admonition, list, ...?
    self.in_para = False            # Are we within a top-level paragraph?
    self.in_sup = False             # Are we within a footnote reference?
    self.chunks: typing.List[str] = []
    self.text = ''                  # Text of the first non-empty paragraph

  def handle_starttag(self, tag: str, attrs: list) -> None:
    if tag in self.CONTAINERS:
      self.containers += 1
    elif tag == 'p' and not self.containers and not self.text:
      classes = (dict(attrs).get('class') or '').split()
      if self.SKIP_CLASSES.intersection(classes):
        return
      self.in_para = True
      self.chunks = []
    elif tag == 'sup':
      self.in_sup = True

  def handle_endtag(self, tag: str) -> None:
    if tag in self.CONTAINERS:
      self.containers -= 1
    elif tag == 'sup':
      self.in_sup = False
    elif tag == 'p' and self.in_para:
      self.in_para = False
      # Convert the text to plain ASCII and normalize whitespace. Paragraphs
      # without text (for example, an image) leave self.text empty, so we
      # keep looking.
      self.text = ' '.join(''.join(self.chunks).translate(PLAIN_TEXT).split())

  def handle_data(self, data: str) -> None:
    if self.in_para and not self.in_sup:
      self.chunks.append(data)

def shorten(text: str, max_length: int = DESCRIPTION_MAX_LENGTH) -> str:
  '''
  Shorten a page description to complete sentences that fit into max_length,
  or cut it (and add '...') if the first sentence is too long. The result
  (including the '...') is never longer than max_length.
  '''
  if len(text) <= max_length:
    return text
  cut = text.rfind('. ', 0, max_length)
  return text[:cut + 1] if cut > 0 else text[:max_length - 3].rstrip() + '...'

def md_url(config: MkDocsConfig, src_uri: str) -> str:
  '''
  Get the URL of the published Markdown source of a documentation page.
  The file name is percent-encoded, so characters like '#' or '?' don't
  change the meaning of the URL.
  '''
  return config.site_url.rstrip('/') + '/' + quote(src_uri)

def on_pre_build(config: MkDocsConfig) -> None:
  '''
  Clear the data collected during the previous build (mkdocs serve rebuilds
  the site without reloading the hook)
  '''
  global _nav
  _nav = None
  _sources.clear()
  _descriptions.clear()

def on_nav(nav: Navigation, config: MkDocsConfig, files: Files) -> Navigation:
  '''
  Save the site navigation; we need it to build llms.txt after the pages
  have been rendered (and their titles are known)
  '''
  global _nav
  _nav = nav
  return nav

def on_page_content(html: str, page: Page, config: MkDocsConfig, files: Files) -> str:
  '''
  Remember the source file of every rendered page (we'll publish it) and use
  the 'description' front matter field or the first paragraph of the
  rendered page as the page description. The front matter description is
  used as-is (apart from normalizing whitespace); it's not shortened.

  The first-paragraph description is also saved (shortened to META_MAX_LENGTH)
  in page.meta.description (MkDocs renders the page template after this hook),
  so the theme can use it in the description <meta> element.

  MkDocs calls this function only for the pages it renders, so we skip the
  pages excluded with 'exclude_docs' or 'draft_docs' (in production builds)
  without having to check the MkDocs inclusion rules ourselves.
  '''
  _sources[page.file.src_uri] = page.file
  description = page.meta.get('description')
  if description:
    _descriptions[page.file.src_uri] = ' '.join(str(description).split())
    return html

  parser = FirstParagraph()
  parser.feed(html)
  _descriptions[page.file.src_uri] = shorten(parser.text)
  if parser.text:
    page.meta['description'] = shorten(parser.text, META_MAX_LENGTH)
  return html

def on_post_page(output: str, page: Page, config: MkDocsConfig) -> str:
  '''
  Add the link to the Markdown source to the HTML page header
  '''
  link = f'<link rel="alternate" type="text/markdown" href="{md_url(config, page.file.src_uri)}">'
  return output.replace('</head>', f'  {link}\n</head>', 1)

def collect_sections(
      config: MkDocsConfig,
      items: list,
      prefix: str,
      optional: bool,
      sections: typing.Dict[str, typing.List[str]],
      seen: typing.Set[str]) -> None:
  '''
  Flatten the navigation tree into {section title: [ llms.txt list entries ]}.

  llms.txt has a single level of sections, so the nested navigation sections
  are named 'Parent: Child'. Pages from optional sections (the 'optional'
  flag is set based on the top-level section title) go into the "Optional"
  section.

  Pages listed in more than one navigation section are added only to the
  first one. External links and pages that were not rendered are skipped.
  '''
  for item in items:
    if isinstance(item, Section):
      title = f'{prefix}: {item.title}' if prefix else item.title
      collect_sections(config, item.children, title, optional, sections, seen)
    elif isinstance(item, Page):
      src = item.file.src_uri
      if src in seen or src not in _sources:
        continue
      seen.add(src)
      entry = f'- [{item.title}]({md_url(config, src)})'
      desc = _descriptions.get(src)
      section = 'Optional' if optional else prefix or 'Overview'
      sections.setdefault(section, []).append(f'{entry}: {desc}' if desc else entry)

def copy_markdown_sources(config: MkDocsConfig) -> None:
  '''
  Copy the Markdown sources of all rendered pages into the site directory
  (including the pages that are not in the site navigation). We use the
  file content provided by MkDocs, so this also works for pages generated
  by MkDocs plugins (that have no file in the docs directory).
  '''
  for src_uri, file in _sources.items():
    dst = os.path.join(config.site_dir, src_uri)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, 'wb') as f:
      f.write(file.content_bytes)

def build_llmstxt(config: MkDocsConfig, nav: Navigation) -> str:
  '''
  Build llms.txt: site name, site description, introduction, and a section
  for every navigation section. Pages in the navigation sections listed in
  the 'optional' setting are moved into the "Optional" section (agents can
  skip it when they need a shorter context).
  '''
  settings = config.extra.get('llmstxt', {}) or {}
  optional = settings.get('optional', [])

  # Walk the top level of the navigation tree ourselves, so we can match
  # the top-level section titles against the 'optional' setting
  #
  sections: typing.Dict[str, typing.List[str]] = {}
  seen: typing.Set[str] = set()
  for item in nav.items:
    collect_sections(
      config, [ item ], '',
      isinstance(item, Section) and item.title in optional,
      sections, seen)

  lines = [f'# {config.site_name}', '']
  if config.site_description:
    lines += [f'> {config.site_description}', '']
  if settings.get('intro'):
    lines += [settings['intro'].strip(), '']

  # The "Optional" section has to be the last one (see https://llmstxt.org/)
  #
  opt_entries = sections.pop('Optional', [])
  for title, entries in sections.items():
    lines += [f'## {title}', ''] + entries + ['']

  if opt_entries:
    lines += ['## Optional', ''] + opt_entries + ['']

  return '\n'.join(lines)

def on_post_build(config: MkDocsConfig) -> None:
  '''
  After the site has been built, publish the Markdown sources and create llms.txt
  '''
  copy_markdown_sources(config)
  if _nav is None:
    return

  with open(os.path.join(config.site_dir, 'llms.txt'), 'w', encoding='utf-8') as f:
    f.write(build_llmstxt(config, _nav))
