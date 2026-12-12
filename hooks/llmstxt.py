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
# Optional settings in mkdocs.yml:
#
# extra:
#   llmstxt:
#     intro: Markdown text added after the site description
#     optional: [ top-level navigation sections listed in the "Optional" section ]
#
import os
import shutil
import typing
from html.parser import HTMLParser

from mkdocs.config.defaults import MkDocsConfig
from mkdocs.structure.files import Files
from mkdocs.structure.nav import Navigation, Section
from mkdocs.structure.pages import Page

# MkDocs hooks are plain functions, so we have to keep the data collected
# while building individual pages in module-level variables
#
_nav: typing.Optional[Navigation] = None        # Site navigation (from on_nav)
_descriptions: typing.Dict[str, str] = {}       # Page descriptions, indexed by source file name

DESCRIPTION_MAX_LENGTH: typing.Final[int] = 250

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
  top-level paragraphs, and we skip the footnote references (<sup> elements).
  '''
  CONTAINERS: typing.Final[typing.Set[str]] = { 'div', 'blockquote', 'li', 'table' }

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

def shorten(text: str) -> str:
  '''
  Shorten a page description to complete sentences that fit into
  DESCRIPTION_MAX_LENGTH, or cut it at that length if the first sentence
  is too long
  '''
  if len(text) <= DESCRIPTION_MAX_LENGTH:
    return text
  cut = text.rfind('. ', 0, DESCRIPTION_MAX_LENGTH)
  return text[:cut + 1] if cut > 0 else text[:DESCRIPTION_MAX_LENGTH].rstrip() + '...'

def md_url(config: MkDocsConfig, src_uri: str) -> str:
  '''
  Get the URL of the published Markdown source of a documentation page
  '''
  return config.site_url.rstrip('/') + '/' + src_uri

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
  Use the first paragraph of the rendered page as the page description
  '''
  parser = FirstParagraph()
  parser.feed(html)
  _descriptions[page.file.src_uri] = shorten(parser.text)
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
      sections: typing.Dict[str, typing.List[str]],
      seen: typing.Set[str]) -> None:
  '''
  Flatten the navigation tree into {section title: [ llms.txt list entries ]}.

  llms.txt has a single level of sections, so the nested navigation sections
  are named 'Parent: Child'. Pages listed in more than one navigation section
  are added only to the first one, and external links are skipped.
  '''
  for item in items:
    if isinstance(item, Section):
      title = f'{prefix}: {item.title}' if prefix else item.title
      collect_sections(config, item.children, title, sections, seen)
    elif isinstance(item, Page):
      src = item.file.src_uri
      if src in seen:
        continue
      seen.add(src)
      entry = f'- [{item.title}]({md_url(config, src)})'
      desc = _descriptions.get(src)
      sections.setdefault(prefix or 'Overview', []).append(f'{entry}: {desc}' if desc else entry)

def copy_markdown_sources(config: MkDocsConfig) -> None:
  '''
  Copy all Markdown files from the docs directory into the site directory
  (including the pages that are not in the site navigation)
  '''
  for root, _, fnames in os.walk(config.docs_dir):
    for fname in fnames:
      if not fname.endswith('.md'):
        continue
      src = os.path.join(root, fname)
      dst = os.path.join(config.site_dir, os.path.relpath(src, config.docs_dir))
      os.makedirs(os.path.dirname(dst), exist_ok=True)
      shutil.copyfile(src, dst)

def build_llmstxt(config: MkDocsConfig, nav: Navigation) -> str:
  '''
  Build llms.txt: site name, site description, introduction, and a section
  for every navigation section. Pages in the navigation sections listed in
  the 'optional' setting are moved into the "Optional" section (agents can
  skip it when they need a shorter context).
  '''
  sections: typing.Dict[str, typing.List[str]] = {}
  collect_sections(config, nav.items, '', sections, set())

  settings = config.extra.get('llmstxt', {}) or {}
  optional = settings.get('optional', [])

  lines = [f'# {config.site_name}', '']
  if config.site_description:
    lines += [f'> {config.site_description}', '']
  if settings.get('intro'):
    lines += [settings['intro'].strip(), '']

  opt_entries: typing.List[str] = []
  for title, entries in sections.items():
    if title.split(': ')[0] in optional:          # Match on the top-level section name
      opt_entries += entries
    else:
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

  with open(os.path.join(config.site_dir, 'llms.txt'), 'w') as f:
    f.write(build_llmstxt(config, _nav))
