"""Official-source adapters and transparent, rule-based relevance assessment."""
from __future__ import annotations
import hashlib
import html
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from .core import safe_url
from .net_service import NetworkError
from .service_store import CHINA, local_day

SOURCES = [
    dict(id='openai', name='OpenAI 官方', url='https://openai.com/news/rss.xml', kind='rss', category='AI与工具'),
    dict(id='huggingface', name='Hugging Face 官方', url='https://huggingface.co/blog/feed.xml', kind='rss', category='AI与工具'),
    dict(id='hkma', name='香港金融管理局', url='https://api.hkma.gov.hk/public/press-releases?lang=sc&offset=0', kind='hkma', category='金融科技'),
    dict(id='szu-lectures', name='深大微众金融科技学院', url='https://swift.szu.edu.cn/index/xsrl.htm', kind='campus', category='深圳与校园'),
    dict(id='szu-careers', name='深大金科学院职业发展', url='https://swift.szu.edu.cn/zyfz/zpxx/zxyyt.htm', kind='campus', category='实习与实践'),
    dict(id='szu-exchange', name='深大港澳台事务办公室', url='https://hmt.szu.edu.cn/', kind='campus', category='香港与升学'),
    dict(id='cuhk', name='香港中文大学研究生院', url='https://www.gs.cuhk.edu.hk/admissions/application-deadline', kind='cuhk', category='香港与升学'),
    dict(id='hk-events', name='InvestHK 金融科技活动日历', url='https://www.hongkong-fintech.hk/en/financial-services-fintech-and-sustainability-events-in-hong-kong/index.html', kind='events', category='金融科技'),
    dict(id='cs50', name='Harvard CS50', url='https://cs50.harvard.edu/x/', kind='resource', category='免费学习', expected='CS50', title='CS50：从 C 语言开始的计算机科学公开课', description='官方公开课程包含 C、数组、算法与内存等内容。可免费阅读学习材料；认证证书等另有规则。', requirements='可从入门内容开始；英语授课，建议配合当前 C 语言课程。'),
    dict(id='python', name='Python 官方文档', url='https://docs.python.org/3/tutorial/', kind='resource', category='免费学习', expected='Python', title='Python 官方教程', description='适合作为 AI 编程前的语言基础资料。先学习控制流与数据结构，再动手做一个小项目。', requirements='适合已有少量编程基础者；C 语言初学时可分阶段阅读。'),
    dict(id='tencent', name='腾讯招聘', url='https://careers.tencent.com/', kind='portal', category='实习与实践', expected='腾讯招聘', title='腾讯招聘官方入口（原站筛选岗位）', description='这是招聘入口，不代表存在适合大一的空缺。请在原站核对招聘类别、在读年级、技能和工作地点。', requirements='每个岗位条件不同；应届或高年级岗位以提前了解为主。'),
    dict(id='tianchi', name='阿里云天池', url='https://tianchi.aliyun.com/competition/entrance', kind='portal', category='竞赛', expected='天池', title='天池竞赛官方入口（需核对具体赛题）', description='按赛题原文核对报名资格、所需技能、数据使用规则和截止时间。先挑入门练习，不能把所有赛题都视为适合初学者。', requirements='具体赛题条件以原文为准；编程与数据处理入门后再选赛题。'),
    dict(id='cuhk-scholarships', name='香港中文大学奖助学金', url='https://www.gs.cuhk.edu.hk/admissions/scholarships-fees/scholarships', kind='resource', category='香港与升学', expected='Scholarship', title='香港中文大学研究生奖助学金官方概览', description='用于提前了解香港研究生资助体系。须区分授课型与研究型学位、本地与非本地资格；不能把所有资助都视为适用于内地学生。', requirements='大一仅作未来规划；各方案资格、所属年度与申请方式以原文为准。'),
]

class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.ignored = [], 0
    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.ignored += 1
        if tag in ('p', 'div', 'li', 'tr', 'br', 'h1', 'h2', 'h3', 'td'):
            self.parts.append('\n')
    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.ignored = max(0, self.ignored-1)
        if tag in ('p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'td'):
            self.parts.append('\n')
    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)

def plain(text):
    parser = PlainText()
    parser.feed(text or '')
    return '\n'.join(re.sub(r'[ \t\xa0]+', ' ', line).strip() for line in ''.join(parser.parts).splitlines() if line.strip())

def canonical_url(url):
    parts = urlsplit(html.unescape(url))
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith(('utm_', 'fbclid', 'gclid'))]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip('/') or '/', urlencode(query), ''))

def iso_date(value):
    if not value:
        return None
    text = str(value).strip()
    match = re.search(r'(20\d{2})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})', text)
    if match:
        try:
            return datetime(*map(int, match.groups())).date().isoformat()
        except ValueError:
            return None
    match = re.search(r'\b(\d{1,2})(?:\s*[-–]\s*\d{1,2})?\s+(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\s+(20\d{2})\b', text, re.I)
    if match:
        try:
            months={'jan':1,'feb':2,'mar':3,'apr':4,'may':5,'jun':6,'jul':7,'aug':8,'sep':9,'oct':10,'nov':11,'dec':12}
            return datetime(int(match.group(3)),months[match.group(2)[:3].lower()],int(match.group(1))).date().isoformat()
        except ValueError:
            return None
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return None

def explicit_deadline(text):
    """Only a nearby explicit cutoff phrase can create a reminder date."""
    patterns = [r'(?:报名|申请|提交|注册)(?:截止(?:日期|时间)?|时间截至)[：:\s]*(20\d{2}[年/.-]\d{1,2}[月/.-]\d{1,2}日?)',
                r'(?:截止(?:日期|时间)?|截至)[：:\s]*(20\d{2}[年/.-]\d{1,2}[月/.-]\d{1,2}日?)',
                r'(?:application deadline|registration deadline|deadline)\s*[:：]?\s*(\d{1,2}\s+\w+\s+20\d{2})']
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match and iso_date(match.group(1)):
            return iso_date(match.group(1)), match.group(0)
    return None, ''

def assess(item):
    category = item['category']
    text = (item['title'] + ' ' + item.get('summary', '') + ' ' + item.get('requirements', '')).lower()
    level, value, actionability = '需核对条件', 65, '候选机会'
    reason = '与金融科技和 AI 学习方向相关；请先核对原文条件与所需时间。'
    reason_en = 'Relevant to fintech and AI; check eligibility and time commitment in the original source.'
    if category == '免费学习':
        level, value, actionability = '入门可学', 98 if item.get('source_id')=='cs50' else 90, '现在可学'
        reason = '适合目前的 C 语言与 AI 入门阶段，可分小节动手练习；无需为了入门购买模型服务。'
        reason_en = 'Suitable for early programming study. Start with small exercises and avoid unnecessary paid tools.'
    elif category == 'AI与工具':
        level, value, actionability = '阅读为主', 72, '了解趋势'
        reason = '了解 Agent 与工具的实际应用，再挑一个能用初学编程复现的小场景；产品发布不等于个人发展机会。'
        reason_en = 'Read for context, then pick a small project. A product launch is not automatically an opportunity.'
    elif category == '深圳与校园':
        level, value, actionability = '需核对开放范围', 88, '候选机会'
        reason = '来自本校金融科技学院，地点和专业关联较强；研究型讲座可先旁听概念，是否对本科生开放须看原文。'
        reason_en = 'Strong campus and subject relevance. Check whether undergraduates may attend.'
    elif category == '香港与升学':
        level, value, actionability = '未来规划', 62, '提前了解'
        reason = '硕士或研究学位需要后续学历与能力准备，大一阶段用来反推课程、英语和项目计划，不建议现在盲目申请。'
        reason_en = 'Use postgraduate requirements for long-term planning, not an immediate application recommendation.'
    elif category == '实习与实践':
        value = 76
        reason = '关注银行或科技企业的能力要求，但大一未必符合应届、年级或技术要求；没有明确资格时不标为可报名。'
    elif category == '竞赛':
        value = 80
        reason = '优先入门、允许本科生且组队规则清晰的赛题；先确认数据处理和编程门槛，不因奖项宣传盲目参赛。'
    elif category == '金融科技':
        level, value, actionability = '行业阅读', 74, '了解趋势'
        reason = '适合建立香港金融、银行与金融科技的行业背景；政策或机构公告不直接等于实习或投资建议。'
    if any(word in text for word in ('phd', '博士', '应届', '毕业生', '硕士', '工作经验', '三年经验')):
        level, actionability, value = '当前门槛偏高', '提前了解', min(value, 58)
    if item.get('kind') == 'portal':
        level, actionability, value = '原站筛选', '官方入口', min(value, 64)
    return dict(value=value, barrier=level, actionability=actionability, reason=reason, reason_en=reason_en)

def make_item(source, title, url, summary='', published=None, deadline=None, evidence='', entity='', **extras):
    if not safe_url(url) or not title.strip():
        return None
    original_url = html.unescape(url)
    identity_url = canonical_url(original_url)
    item = dict(id=hashlib.sha256((identity_url+'|'+entity).encode()).hexdigest()[:24], title=plain(title)[:250],
                url=original_url, summary=plain(summary)[:700], category=source['category'], source_id=source['id'],
                source=source['name'], source_url=source['url'], published=iso_date(published),
                deadline=deadline, deadline_evidence=evidence, event_date=None,
                requirements='原始来源未完整列出；请打开原文核对。', verified_at=time.time(),
                kind=source['kind'])
    item.update(extras)
    item.update(assess(item))
    return item

def parse_rss(source, data):
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise NetworkError('不接受含外部实体的 XML')
    root = ET.fromstring(data)
    items = []
    for node in root.findall('./channel/item')[:18]:
        entry = make_item(source, node.findtext('title', ''), node.findtext('link', ''),
                          node.findtext('description', ''), node.findtext('pubDate', ''))
        if entry:
            items.append(entry)
    if not items:
        ns = {'a': 'http://www.w3.org/2005/Atom'}
        for node in root.findall('a:entry', ns)[:18]:
            link = node.find('a:link', ns)
            entry = make_item(source, node.findtext('a:title', '', ns), link.attrib.get('href', '') if link is not None else '',
                              node.findtext('a:summary', '', ns), node.findtext('a:published', '', ns))
            if entry:
                items.append(entry)
    if not items:
        raise NetworkError('RSS 没有可识别条目，未生成替代内容')
    return items

def parse_campus(source, document):
    items = []
    # VSB's anchor cards include a local date and title within the same anchor.
    for match in re.finditer(r'<a\b([^>]*\bhref=["\']([^"\']+)["\'][^>]*)>(.*?)</a>', document, re.S | re.I):
        href, block = match.group(2), match.group(3)
        if not re.search(r'/info/\d+/\d+\.htm', urljoin(source['url'], href)):
            continue
        title_match = re.search(r'class=["\'][^"\']*\btitle\b[^"\']*["\'][^>]*>(.*?)</', block, re.S)
        title_attr = re.search(r'\btitle=["\']([^"\']+)', match.group(1))
        title = plain(title_match.group(1)) if title_match else title_attr.group(1) if title_attr else plain(block)
        published = iso_date(plain(block))
        if not published:
            # For dated list items, only inspect the containing list item, never the whole page.
            start = document.rfind('<li', 0, match.start())
            end = document.find('</li>', match.end())
            if start >= 0 and end >= 0 and end-start < 1800:
                published = iso_date(plain(document[start:end]))
        title = re.sub(r'^20\d{2}[/.\-]\d{1,2}[/.\-]\d{1,2}\s*', '', title)
        if len(title) < 5:
            continue
        entry = make_item(source, title, urljoin(source['url'], href), '官方公告；报名条件与时间以原始页面为准。', published)
        if entry and entry['id'] not in {item['id'] for item in items}:
            items.append(entry)
    if not items:
        raise NetworkError('来源页面没有可识别公告（可能需要浏览器验证或结构已变）')
    return items[:10]

def parse_cuhk(source, document, now=None):
    today = local_day(now)
    items = []
    pattern = r'<div class="title-bg[^\"]*">(.*?)</div>\s*<div class="content-bg[^\"]*">(.*?)</div>'
    for title_html, block in re.findall(pattern, document, re.S):
        title = plain(title_html)
        if not any(word in title.lower() for word in ('financial technology', 'artificial intelligence', 'digital economy', 'finance', 'information engineering')):
            continue
        text = plain(block)
        dates = sorted({iso_date(match.group()) for match in re.finditer(r'\b\d{1,2}\s+\w+\s+20\d{2}\b', text) if iso_date(match.group())})
        future = [date for date in dates if date >= today]
        deadline = future[0] if future else None
        entry = make_item(source, title, source['url'], text[:600], deadline=deadline,
                          evidence='官方该项目栏次：'+text[:350], entity=title,
                          requirements='研究生项目；大一仅作升学规划。各项目学历、英语与先修要求须另查官方项目页。')
        if entry:
            items.append(entry)
    if not items:
        raise NetworkError('研究生截止页面结构变化，未推测项目或日期')
    return items

def parse_events(source, document):
    items = []
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', document, re.S | re.I):
        columns = re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.S | re.I)
        if len(columns) < 3:
            continue
        date_text, category, title = map(plain, columns[:3])
        links = re.findall(r'href=["\'](https://[^"\']+)', row, re.I)
        if not title or not links or 'event' in title.lower() and title.lower() == 'event':
            continue
        event_date = iso_date(date_text)
        # Abbreviated months/ranges are shown verbatim when no unambiguous parser exists.
        entry = make_item(source, title, links[-1], '官方日历时间：'+date_text+'；类别：'+category,
                          event_date=event_date, entity=title+'|'+date_text,
                          requirements='参与资格、费用及报名截止须在活动原站核对；日历时间不是报名截止。')
        if entry:
            items.append(entry)
    if not items:
        raise NetworkError('活动日历未返回可识别表格')
    return items[:16]

def fetch_source(client, source, now=None):
    kind = source['kind']
    if kind == 'rss':
        return parse_rss(source, client.get(source['url']))
    if kind == 'hkma':
        data = client.json(source['url'])
        if not data.get('header', {}).get('success'):
            raise NetworkError('香港金管局接口返回失败')
        items = []
        for row in data.get('result', {}).get('records', [])[:30]:
            # Routine bond-auction results are downfiltered for this user's interests.
            title = row.get('title', '')
            if not any(word in title.lower() for word in ('金融科技', '银行', '人才', '科技', '数码', '数字', '实习', 'fintech', '稳定币')):
                continue
            entry = make_item(source, title, row.get('link', ''), '香港金管局官方发布；请阅读原文了解适用对象与背景。', row.get('date'))
            if entry:
                items.append(entry)
        return items
    document = client.text(source['url'])
    if '__tst_status' in document or 'captcha' in document[:1500].lower():
        raise NetworkError('来源要求浏览器验证，未绕过验证')
    if kind == 'campus':
        items = parse_campus(source, document)
        # Detail fetches are bounded and same-origin only.
        for item in items[:3]:
            if urlsplit(item['url']).hostname != urlsplit(source['url']).hostname:
                continue
            try:
                detail = client.text(item['url'])
                body_match = re.search(r'<div[^>]*class=["\'][^"\']*v_news_content[^"\']*["\'][^>]*>(.*?)</div>', detail, re.S)
                if not body_match:
                    continue  # Do not mistake dates in navigation/related stories for this notice.
                text = plain(body_match.group(1))
                deadline, evidence = explicit_deadline(text)
                item['deadline'], item['deadline_evidence'] = deadline, evidence
                if body_match:
                    item['summary'] = text[:600]
                event_match = re.search(r'(?:时间|Date\s*&?\s*Time)[：:\s]*([^\n]{0,70})', text, re.I)
                if event_match:
                    item['event_date'] = iso_date(event_match.group(1))
                condition = re.search(r'(?:报名条件|申请条件|面向对象|参加对象|申请资格)[：:\s]*([^\n]{4,240})', text)
                if condition:
                    item['requirements'] = condition.group(1)
                item.update(assess(item))
            except NetworkError:
                item['summary'] += '\n详情抓取失败，请打开原文核对条件与截止。'
        return items
    if kind == 'cuhk':
        return parse_cuhk(source, document, now)
    if kind == 'events':
        return parse_events(source, document)
    if source.get('expected', '') not in plain(document):
        raise NetworkError('来源内容不符合预期，未生成入口卡片')
    return [make_item(source, source['title'], source['url'], source['description'], requirements=source['requirements'])]

class RadarService:
    def __init__(self, store, client):
        self.store, self.client = store, client

    def refresh(self, force=False, progress=lambda *_: None, now=None):
        now = time.time() if now is None else now
        previous = self.store.cache('radar-refresh')
        if not self.store.setting('network'):
            return {'cached': True, 'message': '联网已关闭；展示已有缓存', 'success': 0, 'failed': 0}
        if previous['attempted'] and now-previous['attempted'] < 900:
            return {'cached': True, 'message': '为避免频繁请求，15 分钟内使用缓存', 'success': 0, 'failed': 0}
        was_empty = not self.store.radar_items()
        self.store.cache_failure('radar-refresh', '刷新进行中', now)
        enabled = self.store.setting('enabled_sources')
        sources = [source for source in SOURCES if enabled is None or source['id'] in enabled]
        if not sources:
            self.store.cache_failure('radar-refresh','未启用机会来源，请在服务设置选择来源',now)
            return {'cached':True,'success':0,'failed':0,'message':'未启用机会来源；保留已有资料，不发送请求'}
        results, errors, new_items = [], [], []
        def fetch_one(source):
            cache_key = 'source:'+source['id']
            cache = self.store.cache(cache_key)
            if not force and cache['fetched'] and local_day(cache['fetched']) == local_day(now):
                return source, cache['payload'] or [], True
            return source, fetch_source(self.client, source, now), False
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix='jett-public-source') as pool:
            futures = {pool.submit(fetch_one, source): source for source in sources}
            for future in as_completed(futures):
                source = futures[future]
                try:
                    _, items, cached = future.result()
                    items = [item for item in items if item and (not item['published'] or item['published'] <= local_day(now+86400))]
                    if not cached:
                        self.store.cache_success('source:'+source['id'], items, now)
                        new_items.extend(self.store.ingest_radar(items, now))
                    results.append(source['id'])
                    progress(source['name'], '缓存' if cached else f'更新 {len(items)} 条')
                except Exception as exc:
                    self.store.cache_failure('source:'+source['id'], str(exc), now)
                    errors.append(source['name']+': '+str(exc))
                    progress(source['name'], '失败，保留缓存')
        report = {'cached': False, 'success': len(results), 'failed': len(errors), 'errors': errors,
                  'updated': now, 'new': len(new_items), 'message': f'{len(results)} 个来源可用，{len(errors)} 个来源失败；失败来源保留旧缓存'}
        if results:
            self.store.cache_success('radar-refresh', report, now)
        else:
            self.store.cache_failure('radar-refresh', '全部来源失败；保留缓存', now)
        if not was_empty and self.store.setting('radar_alerts'):
            cutoff=(datetime.fromtimestamp(now,CHINA).date()-timedelta(days=45)).isoformat()
            important = [item for item in new_items if item['value'] >= 85 and item['actionability'] == '候选机会' and not is_expired(item, now)
                         and (item['kind']!='campus' or item.get('published') and item['published']>=cutoff)]
            if important:
                self.store.enqueue('radar:'+local_day(now), '机会雷达有新发现', important[0]['title']+'；共 '+str(len(important))+' 条待核对机会', 'radar', now)
        return report

    def check_deadlines(self, now=None):
        now = time.time() if now is None else now
        if not self.store.setting('deadline_alerts'):
            return
        today = datetime.fromtimestamp(now, CHINA).date()
        for item in self.store.radar_items():
            if not item.get('favorite') or not item.get('deadline') or not item.get('deadline_evidence'):
                continue
            days = (datetime.fromisoformat(item['deadline']).date()-today).days
            if days in (0, 1, 3):
                key = f'deadline:{item["id"]}:{item["deadline"]}:{days}'
                self.store.enqueue(key, '收藏机会临近截止', item['title']+f' · 距原文所列截止 {days} 天；请复核原站是否有变更', 'deadline', now)

def is_expired(item, now=None):
    today = local_day(now)
    return bool(item.get('deadline') and item['deadline'] < today or item.get('event_date') and item['event_date'] < today)
