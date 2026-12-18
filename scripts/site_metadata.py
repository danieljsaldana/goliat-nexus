"""Render crawlable sharing metadata from the public project profile."""
import argparse
import hashlib
import html
import json
import os
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
START, END = '<!-- project:metadata -->', '<!-- /project:metadata -->'


def project_profile():
    profile = json.loads((ROOT / 'site/content/project.json').read_text())
    profile['version'] = (ROOT / 'VERSION').read_text().strip()
    return profile


def versioned_asset(path):
    """Keep URLs stable until the contents of the public asset change."""
    if Path(path).parent != Path('assets'):
        raise ValueError('Expected a local file in site/assets.')
    digest = hashlib.sha256((ROOT / 'site' / path).read_bytes()).hexdigest()[:12]
    return f'{path}?v={digest}'


def icon_links(prefix=''):
    svg = versioned_asset('assets/favicon.svg')
    png = versioned_asset('assets/favicon-32.png')
    apple = versioned_asset('assets/apple-touch-icon.png')
    return '\n'.join([
        f'<link rel="icon" href="{prefix}{png}" type="image/png" sizes="32x32">',
        f'<link rel="icon" href="{prefix}{svg}" type="image/svg+xml" sizes="any">',
        f'<link rel="apple-touch-icon" href="{prefix}{apple}" sizes="180x180">',
    ])


def site_base(profile, site_url):
    base = site_url or os.environ.get('GOLIAT_SITE_URL') or profile['website']
    parsed = urlsplit(base)
    if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('GOLIAT_SITE_URL must be an absolute HTTPS URL without credentials, query or fragment.')
    return base.rstrip('/') + '/'


def sharing_tags(profile, image, title):
    fields = [
        ('property', 'og:type', 'website'), ('property', 'og:site_name', profile['name']),
        ('property', 'og:title', title), ('property', 'og:image', image),
        ('property', 'og:image:secure_url', image), ('property', 'og:image:type', 'image/png'),
        ('property', 'og:image:width', '1200'), ('property', 'og:image:height', '630'),
        ('property', 'og:image:alt', profile['social_image_alt']), ('name', 'twitter:card', 'summary_large_image'),
        ('name', 'twitter:title', title), ('name', 'twitter:image', image),
        ('name', 'twitter:image:alt', profile['social_image_alt']),
    ]
    return [f'<meta {kind}="{key}" content="{html.escape(value)}">' for kind, key, value in fields]


def brand_subpage(document, profile):
    """Keep the original title of each generated guide or diagram when shared."""
    title = html.unescape(re.search(r'<title>(.*?)</title>', document, re.S)[1])
    image = urljoin(site_base(profile, None), versioned_asset(profile['social_image']))
    tags = sharing_tags(profile, image, title) + [icon_links('../')]
    return document.replace('</head>', '\n'.join(tags) + '\n</head>', 1)


def render_head(profile, *, site_url=None):
    base = site_base(profile, site_url)
    image = urljoin(base, versioned_asset(profile['social_image']))
    title = profile['name'] + ' · Terraform para Azure'
    escape = lambda value: html.escape(str(value), quote=True)
    tags = [START, '<title>' + escape(title) + '</title>']
    fields = [('name', 'description', profile['description']), ('name', 'author', profile['author']['name']),
        ('name', 'theme-color', '#0078d4'),
        ('property', 'og:description', profile['description']), ('property', 'og:url', base),
        ('property', 'og:locale', profile['locale']), ('name', 'twitter:description', profile['description'])]
    tags += [f'<meta {kind}="{key}" content="{escape(value)}">' for kind, key, value in fields]
    tags += sharing_tags(profile, image, title)
    tags += [f'<link rel="canonical" href="{escape(base)}">', f'<link rel="author" href="{escape(profile["author"]["url"])}">',
        icon_links()]
    data = {'@context': 'https://schema.org', '@type': 'SoftwareSourceCode', 'name': profile['name'],
        'description': profile['description'], 'codeRepository': profile['repository'], 'url': base,
        'image': image, 'version': profile['version'], 'programmingLanguage': ['HCL', 'Python', 'JavaScript'],
        'author': {'@type': 'Person', **profile['author']},
        'license': profile['repository'] + '/blob/main/LICENSE'}
    tags += ['<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace('<', '\\u003c') + '</script>', END]
    return '\n'.join(tags)


def update_document(document, profile, *, site_url=None):
    block = render_head(profile, site_url=site_url)
    assert START in document and END in document
    document = re.sub(re.escape(START) + r'.*?' + re.escape(END), lambda match: block, document, count=1, flags=re.S)
    document = re.sub(r'src="(assets/[a-z0-9-]+\.svg)(?:\?v=[a-f0-9]+)?"',
                      lambda match: f'src="{versioned_asset(match[1])}"', document)
    return re.sub(r'(<code id="product-version"[^>]*>).*?(</code>)',
                  lambda match: match[1] + 'NEXUS · v' + html.escape(profile['version']) + match[2],
                  document, count=1, flags=re.S)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = ROOT / 'site/index.html'
    profile = project_profile()
    rendered = update_document(path.read_text(), profile, site_url=profile['website'])
    if args.check:
        if rendered != path.read_text():
            raise SystemExit('Sharing metadata is stale: run python3 scripts/site_metadata.py.')
    else:
        path.write_text(rendered)


if __name__ == '__main__':
    main()
