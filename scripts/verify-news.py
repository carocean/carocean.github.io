#!/usr/bin/env python3
"""Check the bilingual news output contract without pinning a date or headline."""
import json
import hashlib
import html
import re
import sys
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree

BASE = 'https://carocean.github.io/'
LANGUAGES = (('', 'en'), ('zh/', 'zh-CN'))
NS = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
CATEGORIES = {'news': 'news-general.html', 'development': 'news-development.html'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def normal(text):
    return ' '.join(text.split())


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__(convert_charrefs=True)
        self.path = path
        self.articles = []
        self.links = []
        self.canonicals = []
        self.alternates = []
        self.schemas = []
        self.lang = None
        self.stylesheets = []
        self.category_active = []
        self.article = None
        self.capture = None
        self.schema = None
        self.markup = path.read_text(encoding='utf-8')
        self.feed(self.markup)
        self.close()

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        classes = set(attrs.get('class', '').split())
        if tag == 'html':
            self.lang = attrs.get('lang')
        elif tag == 'link':
            if attrs.get('rel') == 'stylesheet':
                self.stylesheets.append(attrs.get('href'))
            if attrs.get('rel') == 'canonical':
                self.canonicals.append(attrs.get('href'))
            elif attrs.get('rel') == 'alternate':
                self.alternates.append((attrs.get('hreflang'), attrs.get('href')))
        elif tag == 'script' and attrs.get('type') == 'application/ld+json':
            self.schema = []
        elif tag == 'article' and classes & {'news-preview', 'research-news'}:
            self.article = {'kind': next(iter(classes & {'news-preview', 'research-news'})),
                            'id': attrs.get('id'), 'category': attrs.get('data-category'), 'dates': [], 'links': [],
                            'progress': 0, 'progress_summary': 0, 'meta_count': 0, 'meta_separator': 0,
                            'headline': '', 'lead': ''}
            self.articles.append(self.article)
        elif tag == 'a' and 'href' in attrs:
            self.links.append(attrs['href'])
            if self.article is not None:
                self.article['links'].append(attrs['href'])
        if self.article is not None:
            if 'news-meta' in classes:
                self.article['meta_count'] += 1
            if 'news-meta-separator' in classes:
                self.article['meta_separator'] += 1
            if 'news-progress' in classes:
                self.article['progress'] += 1
            if 'news-progress-summary' in classes:
                self.article['progress_summary'] += 1
            if tag == 'time':
                self.article['dates'].append(attrs.get('datetime'))
            elif tag in ('h1', 'h3'):
                self.capture = (tag, 'headline')
            elif tag == 'p' and ('news-lead' in classes or self.article['kind'] == 'news-preview'):
                self.capture = (tag, 'lead')

    def handle_data(self, data):
        if self.schema is not None:
            self.schema.append(data)
        if self.article is not None and self.capture is not None:
            self.article[self.capture[1]] += data

    def handle_endtag(self, tag):
        if tag == 'script' and self.schema is not None:
            self.schemas.append(json.loads(''.join(self.schema)))
            self.schema = None
        if self.article is not None:
            if self.capture is not None and tag == self.capture[0]:
                self.capture = None
            if tag == 'article':
                self.article = None


def page_metadata(page, prefix, path, lang, kind):
    url = BASE + prefix + path
    require(page.lang == lang, f'{page.path}: wrong HTML language')
    require(page.canonicals == [url], f'{page.path}: wrong canonical URL')
    require(sorted(page.alternates) == sorted(
        [(language, BASE + p + path) for p, language in LANGUAGES]),
        f'{page.path}: wrong bilingual hreflang links')
    require(len(page.schemas) == 1 and isinstance(page.schemas[0], dict),
            f'{page.path}: expected exactly one JSON-LD object')
    schema = page.schemas[0]
    require(schema.get('@context') == 'https://schema.org'
            and schema.get('@type') == kind
            and schema.get('url') == url and schema.get('inLanguage') == lang,
            f'{page.path}: invalid {kind} metadata')
    return schema


def date_and_id(article, where):
    identifier = article['id']
    require(isinstance(identifier, str) and re.fullmatch(r'news-[A-Za-z0-9][A-Za-z0-9._-]*', identifier),
            f'{where}: invalid news id: {identifier!r}')
    dates = article['dates']
    require(len(dates) == 1 and isinstance(dates[0], str), f'{where}: missing/duplicate date: {identifier}')
    published = date.fromisoformat(dates[0])
    require(published.isoformat() == dates[0], f'{where}: date must be YYYY-MM-DD: {identifier}')
    require(normal(article['headline']) and normal(article['lead']),
            f'{where}: empty headline or summary: {identifier}')
    require(article['meta_count']==1 and article['meta_separator']==1, f'{where}: category/date layout wrapper or separator missing: {identifier}')
    return identifier, published.isoformat()


def detail_path(identifier):
    if identifier == 'news-isolation':
        return 'news-isolation.html'
    return 'news/' + identifier.removeprefix('news-') + '.html'


def verify_news_styles(page):
    require(any(h and urlsplit(h).path.endswith('/news-progress-v7.css') or h == 'news-progress-v7.css' for h in page.stylesheets),
            f'{page.path}: current versioned news stylesheet missing')

def verify_isolation_player(page):
    film = re.search(r'data-film="([\w-]+)"', page.markup)
    sources = re.findall(r'<iframe\b[^>]*\bid="isolation-video"[^>]*\bsrc="([^"]+)"', page.markup)
    require(film and len(sources) == 1, f'{page.path}: expected one preloaded isolation player')
    source = urlsplit(html.unescape(sources[0]))
    params = parse_qs(source.query)
    require(source.netloc == 'www.youtube-nocookie.com' and source.scheme == 'https'
            and source.path == '/embed/' + film[1], f'{page.path}: wrong preloaded film')
    require(params.get('enablejsapi') == ['1'] and params.get('playsinline') == ['1']
            and params.get('origin') == [BASE.rstrip('/')] and params.get('autoplay', ['0']) == ['0'],
            f'{page.path}: incorrect player configuration')
    controls = re.findall(r'<button type="button" class="(launch|ends|cue)" data-start="(\d+)"[^>]*>', page.markup)
    require(len(controls)==31 and controls[:2]==[('launch','0'),('ends','0')]
            and controls[-1][0]=='ends' and all(k=='cue' for k,_ in controls[2:-1]),
            f'{page.path}: all 31 player actions must use buttons')
    times=[int(t) for _,t in controls[1:]]
    require(times==sorted(set(times)) and times[-1]<3416, f'{page.path}: bad chapter time')
    require(not re.search(r'<a\b[^>]*data-start=',page.markup) and
            re.findall(r'<a\b[^>]*href="https://youtu\.be/[^"]+"[^>]*>',page.markup)==
            [f'<a id="watch-external" hidden href="https://youtu.be/{film[1]}" target="_blank" rel="noopener">'],
            f'{page.path}: only explicit external watch may leave the page')


def verify_category_nav(page, prefix, active=None):
    nav=re.search(r'<div class="news-category-nav"[^>]*>(.*?)</div>',page.markup,re.S)
    require(nav is not None, f'{page.path}: category navigation missing')
    markup=nav.group(1)
    links=re.findall(r'<a href="([^"]+)"([^>]*)>',markup)
    expected=[BASE+prefix+p for p in ('news.html',*CATEGORIES.values(),'news-isolation.html')]
    require([url for url,_ in links]==expected, f'{page.path}: incorrect navigation links')
    selected=[url for url,attrs in links if 'aria-current="page"' in attrs]
    require(selected==([BASE+prefix+active] if active else []), f'{page.path}: incorrect category active state')
    require('</a> <a ' in markup, f'{page.path}: missing fallback separation between categories')

def verify_rd_flash(home, articles, prefix, lang):
    latest=next((a for a in articles if a['category']=='development'),None)
    banners=re.findall(r'<aside class="rd-flash(?: [^"]*)?"[^>]*>.*?</aside>',home.markup,re.S)
    portal='portal-v19.css' in home.markup
    require(len(banners)==(1 if (articles if portal else latest) else 0),f'{home.path}: wrong number of latest R&D strips')
    require(any(h and urlsplit(h).path.endswith('/rd-flash-v2.css') or h=='rd-flash-v2.css' for h in home.stylesheets),f'{home.path}: R&D strip stylesheet missing')
    if not banners:
        return
    flash=banners[0]
    require('</header>' in home.markup and home.markup.index('</header>')<home.markup.index(flash)<home.markup.index('<section class="hero">'),f'{home.path}: R&D strip must appear between navigation and hero')
    if 'portal-v19.css' in home.markup:
        # Permanent editorial rule: latest development leads, even when general news is newer.
        news=next((a for a in articles if a['category']=='news'),None)
        isolation=next(a for a in articles if a['category']=='isolation')
        expected=[article for article in (latest,isolation,news) if article is not None]
        links=re.findall(r'<a\b([^>]*)>(.*?)</a>',flash,re.S)
        require(len(links)==len(expected),f'{home.path}: wrong number of rotating updates')
        require(flash.count('data-announcement-prev')==1 and flash.count('data-announcement-next')==1, f'{home.path}: missing/duplicate manual controls')
        for index,((attrs,body),article) in enumerate(zip(links,expected)):
            dest=BASE+prefix+detail_path(article['id'])
            require(re.findall(r'\bhref="([^"]+)"',attrs)==[dest] and 'data-announcement-item' in attrs, f'{home.path}: announcement order must prioritize R&D, followed by isolation and news')
            require(bool(re.search(r'\s hidden(?:\s|$)',attrs,re.X)) == (index>0),f'{home.path}: wrong initial announcement visibility')
            require(re.findall(r'<time datetime="([^"]+)"',body)==article['dates'],f'{home.path}: announcement date mismatch')
            title=re.search(r'<span class="rd-flash-title">(.*?) <span aria-hidden="true">↗</span></span>',body,re.S)
            require(title is not None and normal(html.unescape(title.group(1)))==normal(article['headline']),f'{home.path}: announcement headline mismatch')
            label=('研发快讯' if lang=='zh-CN' else 'R&D update') if article['category']=='development' else ('新闻' if lang=='zh-CN' else 'News')
            if article['category']=='isolation':
                label='隔离测试' if lang=='zh-CN' else 'Isolation Tests'
            require(f'<strong class="rd-flash-label">{html.escape(label)}</strong>' in body or f'<strong class="rd-flash-label">{label}</strong>' in body,f'{home.path}: wrong announcement category label')
        print(f'{lang}: R&D-first announcement strip verified ({len(expected)} updates)')
        return
    dest=BASE+prefix+detail_path(latest['id'])
    require(re.findall(r'<a [^>]*href="([^"]+)"',flash)==[dest],f'{home.path}: R&D strip must link directly to latest development article')
    require(re.findall(r'<time datetime="([^"]+)"',flash)==latest['dates'],f'{home.path}: R&D strip date differs from latest R&D archive record')
    title=re.search(r'<span class="rd-flash-title">(.*?) <span class="rd-flash-arrow" aria-hidden="true">›</span></span>',flash,re.S)
    require(title is not None and normal(html.unescape(title.group(1)))==normal(latest['headline']),f'{home.path}: R&D strip headline differs from latest R&D archive record')
    label='研发快讯' if lang=='zh-CN' else 'R&D Update'
    require(f'<strong class="rd-flash-label">{html.escape(label)}</strong>' in flash,f'{home.path}: incorrect R&D strip language')
    print(f'{lang}: homepage R&D strip={latest["id"]}')


def verify(root):
    flash_css=(root/'rd-flash-v2.css').read_text(encoding='utf-8')
    for rule in ('.home .rd-flash .rd-flash-link{display:flex','justify-content:center','background:#f3f5f5','@media(max-width:760px)','overflow-wrap:anywhere','focus-visible'):
        require(rule in flash_css,f'Missing R&D strip layout/accessibility rule: {rule}')
    css=(root/'news-progress-v7.css').read_text(encoding='utf-8')
    for rule in ('.home .news-category-nav a[aria-current="page"]','.home .news-meta time','.home .news-list{padding-top:24px}','border-bottom:2px solid transparent','border-bottom-color:#277d79','.home .news-list .news-preview{margin-top:22px;margin-bottom:32px;padding-bottom:24px;border-bottom:'):
        require(rule in css, f'Current news stylesheet missing layout rule: {rule}')
    sitemap = ElementTree.parse(root / 'sitemap.xml')
    locations = [e.text for e in sitemap.findall('s:url/s:loc', NS)]
    entries=sitemap.findall('s:url', NS)
    require(all(urlsplit(u).netloc==urlsplit(BASE).netloc and not urlsplit(u).query and not urlsplit(u).fragment for u in locations), 'sitemap: noncanonical URLs')
    hns='{http://www.w3.org/1999/xhtml}'
    alternates={e.find('s:loc',NS).text: {a.get('hreflang'):a.get('href') for a in e.findall(hns+'link')} for e in entries}
    for url,pairs in alternates.items():
        if pairs:
            require(url in pairs.values() and all(alternates.get(href)==pairs for href in pairs.values()), f'sitemap: non-reciprocal alternate links: {url}')
    lastmods={e.find('s:loc',NS).text:e.findtext('s:lastmod',None,NS) for e in entries}
    for prefix,_ in LANGUAGES:
        for path in ('','research-theory.html','research-engineering.html','news.html','news-general.html','news-development.html'):
            u=BASE+prefix+path
            require(set(alternates.get(u,{})) >= {'en','zh-CN'},f'sitemap: missing bilingual links: {u}')
    # Public reproduction pages share the same language and discovery contract.
    report_name = 'field-guidance-reproduction.html'
    kit = 'downloads/FieldGuidance_Reproduction_1.0.0.zip'
    digest = hashlib.sha256((root/kit).read_bytes()).hexdigest()
    for prefix,lang in LANGUAGES:
        report_url = BASE+prefix+report_name
        chapter = BASE+('zh/' if prefix else 'en/')+'07-engineering/field-guidance/54.html'
        require(set(alternates.get(report_url,{})) >= {'en','zh-CN'}, 'Missing bilingual reproduction report')
        report = (root/prefix/report_name).read_text(encoding='utf-8')
        require(digest in report and BASE+kit in report and
                all('id="r'+i+'"' in report for i in '067 071 093 097 368 378 392 394'.split()),
                'Incomplete reproduction report or kit digest mismatch: '+report_url)
        for url in (BASE+prefix, BASE+prefix+'research-engineering.html', chapter):
            rel = url[len(BASE):]
            markup = (root/(rel+'index.html' if url.endswith('/') else rel)).read_text(encoding='utf-8')
            links = {urljoin(url,html.unescape(h)) for h in re.findall(r'<a\b[^>]* href="([^"]+)"',markup)}
            require({BASE+kit,report_url} <= links, 'Missing Field Guidance download or report: '+url)
    print('Field Guidance: 2 reports, 6 entry pages, ZIP SHA-256 '+digest)
    expected_robots = ['User-agent: *', 'Allow: /', 'Sitemap: '+BASE+'sitemap.xml']
    core_path = root/'sitemap-core.xml'
    if core_path.is_file():
        expected_robots.append('Sitemap: '+BASE+'sitemap-core.xml')
        core_entries = ElementTree.parse(core_path).findall('s:url', NS)
        core_expected = {BASE, BASE+'zh/', BASE+'overview.html', BASE+'zh/overview.html'}
        core_by_url = {e.find('s:loc', NS).text:ElementTree.tostring(e) for e in core_entries}
        full_by_url = {e.find('s:loc', NS).text:ElementTree.tostring(e) for e in entries}
        require(len(core_entries)==4 and set(core_by_url)==core_expected,
                'core sitemap: expected four official entry pages')
        require(all(full_by_url.get(u)==core_by_url[u] for u in core_expected),
                'core sitemap: entry differs from complete sitemap')
    require((root/'robots.txt').read_text(encoding='utf-8').splitlines()==expected_robots,
            'robots.txt: wrong crawl rules/sitemap')

    require(len(locations) == len(set(locations)), 'sitemap: duplicate URLs')
    expected_news_urls = set()
    bilingual_records = []
    for prefix, lang in LANGUAGES:
        isolation = Page(root / prefix / 'news-isolation.html')
        page_metadata(isolation, prefix, 'news-isolation.html', lang, 'WebPage')
        verify_category_nav(isolation, prefix, 'news-isolation.html')
        verify_isolation_player(isolation)
        require(BASE+prefix+'news-isolation.html' in locations, 'Isolation tests missing from sitemap')
        require('data-film="' in isolation.markup and 'class="cue"' in isolation.markup,
                'Isolation test player or test navigation missing')
        archive_url = BASE + prefix + 'news.html'
        home_url = BASE + prefix
        archive = Page(root / prefix / 'news.html')
        page_metadata(archive, prefix, 'news.html', lang, 'WebPage')
        verify_news_styles(archive)
        require('class="rd-flash' not in archive.markup,f'{archive.path}: homepage R&D strip duplicated into archive')
        verify_category_nav(archive,prefix,'news.html')
        require('class="topic-intro"' in archive.markup and 'class="news-archive news-list"' in archive.markup and 'class="news-cover"' not in archive.markup and 'news-editorial-grid' not in archive.markup, f'{archive.path}: expected original text-first research list')
        require(archive_url in locations, f'{archive.path}: archive missing from sitemap')
        articles = archive.articles
        require(articles and all(a['kind'] == 'news-preview' for a in articles),
                f'{archive.path}: expected a nonempty news-preview archive')
        records = [date_and_id(a, archive.path) for a in articles]
        ids = [identifier for identifier, _ in records]
        require(len(ids) == len(set(ids)), f'{archive.path}: duplicate news IDs')
        require([d for _, d in records] == sorted((d for _, d in records), reverse=True),
                f'{archive.path}: news must be ordered newest first')
        require([a['id'] for a in articles if a['category']=='isolation']==['news-isolation'],
                f'{archive.path}: isolation test missing or duplicated')
        require(all(a['category'] in (*CATEGORIES,'isolation') for a in articles), f'{archive.path}: missing or invalid category')
        bilingual_records.append([(identifier, d, a['category']) for a, (identifier, d) in zip(articles, records)])
        category_pages=[]
        for category, path in CATEGORIES.items():
            category_page=Page(root / prefix / path)
            page_metadata(category_page, prefix, path, lang, 'WebPage')
            verify_news_styles(category_page)
            require('class="rd-flash' not in category_page.markup,f'{category_page.path}: homepage R&D strip duplicated into category archive')
            verify_category_nav(category_page,prefix,path)
            require('class="topic-intro"' in category_page.markup and 'class="news-archive news-list"' in category_page.markup and 'class="news-cover"' not in category_page.markup and 'news-editorial-grid' not in category_page.markup, f'{category_page.path}: expected original text-first research list')
            require(BASE + prefix + path in locations, f'{category_page.path}: missing from sitemap')
            subset=[a for a in articles if a['category']==category]
            require([(a['id'],a['dates'],a['category']) for a in category_page.articles] == [(a['id'],a['dates'],a['category']) for a in subset], f'{category_page.path}: category archive mismatch')
            require([normal(a['headline']) for a in category_page.articles] == [normal(a['headline']) for a in subset], f'{category_page.path}: headline mismatch')
            require(all(BASE+prefix+detail_path(a['id']) in a['links'] for a in category_page.articles), f'{category_page.path}: missing article links')
            require(all(BASE+prefix+p in category_page.links for p in ('news.html',*CATEGORIES.values())), f'{category_page.path}: missing category navigation')
            category_pages.append((category_page,BASE+prefix+path))

        home = Page(root / prefix / 'index.html')
        verify_news_styles(home)
        verify_category_nav(home,prefix)
        verify_rd_flash(home,articles,prefix,lang)
        require(lastmods[home_url]>=records[0][1], f'{home.path}: sitemap lastmod older than latest research news')
        for category,path in CATEGORIES.items():
            latest=next((d for a,(_,d) in zip(articles,records) if a['category']==category),None)
            require(not latest or lastmods[BASE+prefix+path]>=latest,f'{archive.path}: stale category sitemap date')
        require(home.lang == lang and home.canonicals == [home_url], f'{home.path}: wrong home metadata')
        modern='portal-v19.css' in home.markup
        if modern:
            expected=[articles[0]]
            for category in ('development','news','isolation'):
                article=next((a for a in articles if a['category']==category),None)
                if article is not None and article not in expected:
                    expected.append(article)
            expected += [a for a in articles if a not in expected][:max(0,3-len(expected))]
            require(len(home.articles)==len(expected), f'{home.path}: wrong homepage preview count')
            for shown, source in zip(home.articles,expected):
                require(shown['kind']=='news-preview' and date_and_id(shown,home.path)==date_and_id(source,archive.path)
                        and shown['category']==source['category'] and normal(shown['headline'])==normal(source['headline'])
                        and normal(shown['lead'])==normal(source['lead']) and shown['progress_summary']==source['progress_summary']
                        and BASE+prefix+detail_path(source['id']) in shown['links'],
                        f'{home.path}: homepage preview differs from archive: {source["id"]}')
        else:
            require(len(home.articles) == 1 and home.articles[0]['kind'] == 'news-preview',
                    f'{home.path}: expected exactly one latest news preview')
        require(date_and_id(home.articles[0], home.path) == records[0],
                f'{home.path}: preview does not match latest archive record')
        require(normal(home.articles[0]['headline']) == normal(articles[0]['headline'])
                and normal(home.articles[0]['lead']) == normal(articles[0]['lead']),
                f'{home.path}: latest headline/summary differs from archive')
        require(archive_url in home.links, f'{home.path}: missing archive link')
        require(home.articles[0]['category']==articles[0]['category'], f'{home.path}: latest preview category mismatch')
        require(all(BASE+prefix+p in home.links and BASE+prefix+p in archive.links for p in CATEGORIES.values()), f'{home.path}: missing category navigation')
        require(BASE + prefix + detail_path(ids[0]) in home.articles[0]['links'],
                f'{home.path}: latest preview missing detail link')

        expected_files = {detail_path(i) for i in ids if i!='news-isolation'}
        actual_files = {p.relative_to(root / prefix).as_posix()
                        for p in (root / prefix / 'news').rglob('*.html')}
        require(actual_files == expected_files,
                f'{archive.path}: detail files differ from archive: {actual_files ^ expected_files}')
        details = []
        for article, (identifier, published) in zip(articles, records):
            path = detail_path(identifier)
            url = BASE + prefix + path
            if article['category']!='isolation':
                expected_news_urls.add(url)
            require(url in article['links'], f'{archive.path}: missing article link: {identifier}')
            require(url in locations, f'sitemap: missing article URL: {url}')
            require(set(alternates[url])=={'en','zh-CN'} and lastmods[url]>=published,f'sitemap: article date or bilingual link mismatch: {url}')
            if article['category']=='isolation':
                require(path=='news-isolation.html' and normal(article['headline']) in isolation.markup and
                        normal(article['lead']) in isolation.markup and not article['progress_summary'] and
                        published.replace('-','.') in isolation.markup, f'{url}: inconsistent isolation record')
                for page in (archive,home):
                    card=next(a for a in page.articles if a['id']==identifier)
                    require(url in card['links'] and any(link.endswith('/report.html') and link in isolation.links for link in card['links']),
                            f'{page.path}: missing isolation film or report')
                continue
            detail = Page(root / prefix / path)
            details.append((detail, url))
            schema = page_metadata(detail, prefix, path, lang, 'NewsArticle')
            verify_news_styles(detail)
            require('class="rd-flash' not in detail.markup,f'{detail.path}: homepage R&D strip duplicated into article')
            require({'home','topic-page','news-detail-page'} <= set(re.search(r'<body class="([^"]+)"',detail.markup).group(1).split()), f'{detail.path}: missing reading layout')
            require(len(detail.articles) == 1 and detail.articles[0]['kind'] == 'research-news',
                    f'{detail.path}: expected exactly one full news article')
            full = detail.articles[0]
            require(date_and_id(full, detail.path) == (identifier, published),
                    f'{detail.path}: article ID/date differs from archive')
            category=article['category']
            require(full['category']==category, f'{detail.path}: category differs from archive')
            require(full['progress']==(1 if category=='development' else 0), f'{detail.path}: wrong dated progress snapshot count')
            require(article['progress_summary']==(1 if category=='development' else 0), f'{archive.path}: wrong progress preview count')
            require(BASE+prefix+CATEGORIES[category] in detail.links, f'{detail.path}: missing category backlink')
            require(schema.get('articleSection') in ({'News','新闻'} if category=='news' else {'R&D Updates','研发进展'}), f'{detail.path}: wrong articleSection')
            headline = normal(article['headline'])
            lead = normal(article['lead'])
            require(normal(full['headline']) == headline and normal(full['lead']) == lead,
                    f'{detail.path}: article headline/summary differs from archive')
            require(schema.get('headline') == headline and schema.get('name') == headline
                    and schema.get('description') == lead and schema.get('datePublished') == published
                    and schema.get('mainEntityOfPage') == url,
                    f'{detail.path}: inconsistent NewsArticle JSON-LD')
            require(archive_url in detail.links, f'{detail.path}: missing archive backlink')

        # Landing and research-topic links to historical items must not point
        # at a home fragment that disappears when the next item is promoted.
        for page, current_url in ((home, home_url), (archive, archive_url),
                                  (Page(root / prefix / 'research-engineering.html'),
                                   BASE + prefix + 'research-engineering.html'),
                                  (Page(root / prefix / 'research-theory.html'),
                                   BASE + prefix + 'research-theory.html'), *category_pages, *details):
            for href in page.links:
                target = urlsplit(urljoin(current_url, href))
                if target.netloc != urlsplit(BASE).netloc:
                    continue
                if (target.path in ('/', '/zh/', '/index.html', '/zh/index.html') and
                        target.fragment.startswith('news-')):
                    require(target.fragment == ids[0],
                            f'{page.path}: broken historical home-news anchor: {href}')
                if re.fullmatch(r'/(?:zh/)?news(?:/.*)?\.html', target.path):
                    require(urljoin(BASE, target.path) in locations,
                            f'{page.path}: broken news page link: {href}')
        print(f'{lang}: latest={ids[0]}; {len(records)} archived and verified detail page(s)')
    require(bilingual_records[0] == bilingual_records[1], 'English/Chinese news IDs, dates, categories or order differ')
    actual_news_urls = {url for url in locations if url and
                        re.fullmatch(r'/(?:zh/)?news/.*\.html', urlsplit(url).path)}
    require(actual_news_urls == expected_news_urls, 'sitemap: news URLs differ from bilingual archive')
    print(f'News verification passed: {len(bilingual_records[0])} bilingual record(s), '
          f'{len(expected_news_urls)} detail URLs and 2 archive URLs.')


if __name__ == '__main__':
    try:
        verify(Path(sys.argv[1] if len(sys.argv) > 1 else '_site'))
    except (OSError, ValueError, TypeError, ElementTree.ParseError) as exc:
        sys.exit(f'News verification failed: {exc}')

