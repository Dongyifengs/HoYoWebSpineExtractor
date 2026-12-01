"""Read news HTML, falling back to the public content endpoint used by the official page."""
import html
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from .urls import event_link, http_url

OFFICIAL_CONTENT = 'https://act-api-takumi-static.mihoyo.com/content_v2_user/app/16471662a82d418a/getContent'
MIYOUSHE_API = 'https://bbs-api.miyoushe.com/post/wapi/'
GENSHIN_UID = '75276539'


class SourceUnavailable(RuntimeError):
    pass


def article_url(row):
    match = re.fullmatch(r'genshin\.mys-(\d+)', row['key'])
    if match:
        return 'https://www.miyoushe.com/ys/article/' + match[1]
    match = re.fullmatch(r'genshin\.web_cn-(\d+)', row['key'])
    if not match:
        raise ValueError('新闻标识无效')
    return 'https://ys.mihoyo.com/main/news/detail/' + match[1]


def delta_blocks(raw):
    try:
        operations = json.loads(raw or '[]')
    except (ValueError, TypeError):
        return
    for op in operations if isinstance(operations, list) else ():
        if not isinstance(op, dict):
            continue
        yield op
        insert = op.get('insert')
        fold = insert.get('fold') if isinstance(insert, dict) else None
        if isinstance(fold, dict):
            for field in ('title', 'content'):
                yield from delta_blocks(fold.get(field))


def miyoushe_body(post):
    # The publisher embeds additional rich-text documents inside expandable blocks.
    parts = []
    for op in delta_blocks(post.get('structured_content')):
        value = op.get('insert')
        if isinstance(value, str):
            text = html.escape(value).replace('\n', '<br>')
            attrs = op.get('attributes') or {}
            link = attrs.get('link') if isinstance(attrs, dict) else None
            url = http_url(link) if isinstance(link, str) else None
            parts.append(f'<a href="{html.escape(url, quote=True)}">{text}</a>' if url else text)
        elif isinstance(value, dict) and isinstance(value.get('link_card'), dict):
            card = value['link_card']
            for field in ('origin_url', 'landing_url'):
                link = card.get(field)
                if isinstance(link, str) and (url := http_url(link)):
                    parts.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(card.get("title") or "")}</a>')
        elif isinstance(value, dict) and isinstance(value.get('image'), str):
            url = http_url(value['image'])
            if url:
                parts.append(f'<img src="{html.escape(url, quote=True)}">')
    return ''.join(parts)


async def miyoushe_events(fetcher, since):
    """Return events found on verified pages, with a notice if pagination stopped early."""
    rows = {}
    offset = ''
    seen = set()
    while offset not in seen:
        seen.add(offset)
        params = {'uid': GENSHIN_UID, 'size': 50, 'offset': offset}
        response = payload(await fetcher.get(MIYOUSHE_API + 'userPost?' + urlencode(params)))
        data = response.get('data') or {}
        entries = data.get('list') if isinstance(data, dict) else None
        if response.get('retcode') != 0 or not isinstance(entries, list):
            break
        dates = []
        for entry in entries:
            post = entry.get('post') or {}
            if str(post.get('uid')) != GENSHIN_UID or not isinstance(post.get('created_at'), int):
                continue
            published = datetime.fromtimestamp(post['created_at'], timezone.utc)
            dates.append(published)
            if published < since:
                continue
            title = post.get('subject') or ''
            if '网页活动' not in title and '网页活动' not in (post.get('content') or ''):
                continue
            post_id = str(post.get('post_id', ''))
            if not re.fullmatch(r'\d+', post_id):
                continue
            key = 'genshin.mys-' + post_id
            rows[key] = {'key': key, 'remoteId': post_id, 'title': title, 'tags': ['网页活动'],
                         'startTime': published.isoformat(), 'coverUrl': post.get('cover') or None,
                         'content': miyoushe_body(post)}
        # An old pinned post can precede newer posts. Stop only after a whole older page.
        if data.get('is_last') or (dates and max(dates) < since):
            return list(rows.values()), ''
        offset = str(data.get('next_offset') or '')
        if not entries or not offset:
            break
    return list(rows.values()), '米游社官方账号的帖子列表未完整读取，本次可能遗漏网页活动。'


def activity_links(content, base):
    soup = BeautifulSoup(content, 'html.parser')
    links = list(dict.fromkeys(url for a in soup.select('a[href]')
                               if (url := http_url(urljoin(base, a['href'])))))
    events = [url for url in links if event_link(url) and '/event/' in urlsplit(url).path]
    return events or [url for url in links if event_link(url) or urlsplit(url).hostname in {'mhyurl.cn', 'hoyo.link'}]


def payload(resource):
    try:
        value = json.loads(resource.body) if resource else {}
        return value if isinstance(value, dict) else {}
    except (ValueError, UnicodeError):
        return {}


def valid_body(content):
    if not isinstance(content, str) or not content.strip():
        return False
    soup = BeautifulSoup(content, 'html.parser')
    for tag in soup.select('script, style'):
        tag.decompose()
    text = soup.get_text(strip=True)
    return bool(text or soup.select_one('img[src], a[href]')) and not text.startswith('新闻加载失败')


async def fetch_article(fetcher, row, refresh_post=False):
    article = article_url(row)
    if row['key'].startswith('genshin.mys-'):
        if refresh_post or not valid_body(row.get('content')):
            post_id = row['key'].rsplit('-', 1)[1]
            endpoint = MIYOUSHE_API + 'getPostFull?' + urlencode({'gids': 2, 'post_id': post_id, 'read': 1})
            response = payload(await fetcher.get(endpoint, article))
            data = response.get('data') or {}
            post = ((data.get('post') or {}).get('post') or {}) if isinstance(data, dict) else {}
            if (response.get('retcode') != 0 or str(post.get('post_id')) != post_id
                    or str(post.get('uid')) != GENSHIN_UID):
                raise SourceUnavailable('米游社官方正文读取失败，可打开原文核对：' + article)
            row = {**row, 'content': miyoushe_body(post), 'title': post['subject'], 'coverUrl': post.get('cover'),
                   'startTime': datetime.fromtimestamp(post['created_at'], timezone.utc).isoformat()}
        if not valid_body(row.get('content')):
            raise SourceUnavailable('米游社帖子缺少完整正文，可打开原文核对：' + article)
        return {**row, 'articleUrl': article, 'contentSource': article, 'sourceType': 'miyoushe'}
    detail_url = 'https://news-api.amarea.cn/news/detail/' + row['key']
    response = payload(await fetcher.get(detail_url))
    detail = response.get('data') if isinstance(response.get('data'), dict) else {}
    if response.get('code') == 200 and detail.get('key') == row['key'] and valid_body(detail.get('content')):
        return {**row, **detail, 'articleUrl': article, 'contentSource': detail_url, 'sourceType': 'news-api'}

    # Prefer HTML already rendered by the official website, when available.
    page = await fetcher.get(article)
    soup = BeautifulSoup(page.text, 'html.parser') if page else BeautifulSoup('', 'html.parser')
    body = soup.select_one('.article__content')
    if body and valid_body(str(body)):
        return {**row, 'content': str(body), 'articleUrl': article, 'contentSource': article, 'sourceType': 'official-page'}

    # The Nuxt page normally renders its body from this public, unauthenticated GET.
    endpoint = OFFICIAL_CONTENT + '?' + urlencode({'iAppId': 43, 'iInfoId': row['key'].rsplit('-', 1)[1], 'sLangKey': 'zh-cn', 'iAround': 0})
    response = payload(await fetcher.get(endpoint, article))
    data = response.get('data') if isinstance(response.get('data'), dict) else {}
    if response.get('retcode') != 0 or str(data.get('iInfoId')) != row['key'].rsplit('-', 1)[1] or not valid_body(data.get('sContent')):
        raise SourceUnavailable('新闻接口与官方正文均读取失败，可打开原文核对：' + article)
    content = data['sContent']
    cover = row.get('coverUrl') or next((i.get('src') for i in BeautifulSoup(content, 'html.parser').select('img[src]')), None)
    published = data.get('dtStartTime')
    return {**row, 'title': data.get('sTitle') or row['title'], 'content': content, 'coverUrl': cover,
            'startTime': row.get('startTime') or (published.replace(' ', 'T') + '+08:00' if published else ''),
            'articleUrl': article, 'contentSource': endpoint, 'sourceType': 'official-page'}


def content_fingerprint_data(detail):
    # Provider/provenance changes must not make an unchanged article a new task.
    return {key: detail.get(key) for key in ('title', 'content', 'coverUrl', 'startTime')}
