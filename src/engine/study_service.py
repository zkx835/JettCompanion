"""Local timers and revision. No model, microphone or paid service required."""
import json
import random
import time
from .service_store import local_day
from .content import ITEMS

ENGLISH = []
for item in ITEMS:
    if item['category'] == '英语':
        ENGLISH.append({'id':'english:'+item['id'], 'title':item['title'], 'kind':'英语',
                        'text':item['text'], 'tip':'跟读时先找重读词，再把功能词轻读；保持语义清楚，不必强求模仿口音。',
                        'context':'适用于同学讨论、学习和日常交流。礼貌程度取决于具体语境。',
                        'source':'本地编写的英语练习，不是语音评分或自动纠错。'})
for title, text, tip, context in [
    ('No worries.', '意思：没关系／别担心。例：No worries. We can try again tomorrow.', 'worries 的结尾保留 /z/ 浊音。先把短句说自然，再逐渐加快。', '常见于轻松交流；正式致歉时可用更完整回应。'),
    ('It depends on…', '意思：这取决于……。例：It depends on the project deadline.', 'depends on 中 /z/ 与后续元音可自然连接，不需要停顿。', '用于给判断加上条件，适合技术与学习讨论。'),
    ("Could I get your take on this?", '意思：你能说说对这件事的看法吗？例：Could I get your take on this design?', 'get your 在自然语速下可能弱化连接；先保留清楚发音，不强求某一种连读。', '向同学或同事请教观点，口语色彩较强。'),
    ('a rough idea', '意思：大致的想法／了解。例：I have a rough idea of how the program works.', 'rough 的 gh 发 /f/，不是 /g/。', '强调尚未完全确定，适合项目初期讨论。'),
    ('break it down', '意思：把复杂内容分解。例：Let\'s break it down into three steps.', 'it 通常轻读；重音可落在 break 和 down 上。', '适合请人解释复杂概念或安排任务。'),
    ('on the same page', '意思：理解一致。例：Let\'s make sure we are on the same page.', 'same page 可作核心重读；不要逐字同样用力。', '团队交流中的比喻表达，不是在谈实际页码。'),
    ('work out', '意思随语境变化：解决、算出、锻炼。例：We can work out the details later.', 'work 末尾辅音与 out 开头元音可以连起来。', '注意上下文；单独 I work out 常指锻炼。'),
    ('That is a good point.', '意思：这个观点不错。例：That is a good point. We should test it.', 'a 可弱读为 /ə/；point 的结尾 /t/ 不必过度用力。', '适合承接别人的观点，再给出自己的建议。'),
]:
    ENGLISH.append({'id':'english-extra:'+str(len(ENGLISH)), 'title':title, 'kind':'英语', 'text':text,
                    'tip':tip, 'context':context, 'source':'本地编写的英语练习，发音现象随口音和语速变化。'})

KNOWLEDGE = [{'id':'knowledge:'+item['id'], 'title':item['title'], 'kind':'每日知识', 'text':item['text'],
              'tip':'用自己的话复述一句，再思考一个实际例子。', 'context':'科技与科学资料摘编',
              'source':item['source']} for item in ITEMS if item['category']=='知识']
for title, text, context in [
    ('百分比与百分点', '从 2% 到 3%，增加了 1 个百分点；相对增幅是 50%。二者表达的比较基准不同。', '金融与数据阅读：先问清“和什么比较”。'),
    ('分散与相关性', '把资金分到多个高度相关的对象，并不等于有效分散风险。这里只讨论概念，不提供个人投资建议。', '金融基础概念，建议结合课程教材学习。'),
    ('递归的两个问题', '分析递归函数时，先找结束条件，再找每次调用如何靠近结束条件。', 'C 语言学习提示。'),
    ('数组下标与边界', 'C 的数组下标从 0 开始。长度为 n 的数组，其有效下标为 0 到 n−1；越界访问没有语言层面的安全保证。', '编程基础；请用边界输入检查程序。'),
    ('相关不等于因果', '两个指标共同变化，不足以证明一个导致另一个；可能存在共同影响因素。', '统计与科学思维基础。'),
    ('历史解释也要找来源', '看到一个有趣的历史故事，先区分同时代史料、后世研究与网络转述，再判断可信程度。', '文化与历史阅读方法；这是一条学习建议。'),
]:
    KNOWLEDGE.append({'id':'knowledge-local:'+str(len(KNOWLEDGE)), 'title':title, 'kind':'每日知识',
                      'text':text,'tip':'这是本地学习卡片，不是当日新闻。','context':context,'source':'本地编写的基础概念／学习提示。'})

KNOWLEDGE.extend([
    {'id':'knowledge-culture:palaces','title':'北京故宫与沈阳故宫','kind':'每日知识',
     'text':'联合国教科文组织以“明清故宫”为同一世界遗产项目介绍北京故宫与沈阳故宫。两处遗产呈现不同阶段的宫廷建筑与文化。',
     'tip':'阅读文化信息时，区分建筑年代、遗产列入年代与扩展项目年代。',
     'context':'文化与历史资料摘编；制作时核验于 2026-10-15。',
     'source':'https://whc.unesco.org/en/list/439/'},
    {'id':'knowledge-history:palace-layout','title':'古代宫殿的空间秩序','kind':'每日知识',
     'text':'联合国教科文组织的遗产介绍指出，北京故宫的布局体现中轴线、对称安排以及前朝后寝等空间特征。建筑布局也可以成为理解社会与礼制的材料。',
     'tip':'挑一张平面图，先观察轴线和空间分区，再阅读解释。',
     'context':'历史与建筑阅读练习；资料不是当日新闻。',
     'source':'https://whc.unesco.org/en/list/439/'},
])

class LearningService:
    def __init__(self, store):
        self.store = store
        self.cards = {card['id']:card for card in ENGLISH+KNOWLEDGE}
        with store.connect() as db:
            for card in self.cards.values():
                db.execute('INSERT INTO learning(id,payload) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',
                           (card['id'], json.dumps(card, ensure_ascii=False)))

    def draw(self, kind='英语', daily=False, review=False, now=None):
        now = time.time() if now is None else now
        cards = self.list(kind, favorites=review)
        if not cards:
            raise ValueError('还没有可复习的收藏卡片')
        if daily:
            index = int(local_day(now).replace('-', '')) % len(cards)
            card = sorted(cards, key=lambda entry: entry['id'])[index]
        elif review:
            card = min(cards, key=lambda entry:entry['reviewed'])
        else:
            last = self.store.setting('last_learning:'+kind)
            choices = [card for card in cards if card['id']!=last] or cards
            card = random.choice(choices)
        with self.store.connect() as db:
            db.execute('UPDATE learning SET last_seen=?,reviewed=? WHERE id=?', (now, now if review else card['reviewed'], card['id']))
            db.execute('INSERT INTO learning_history(item_id,seen) VALUES(?,?)', (card['id'], now))
            db.execute('DELETE FROM learning_history WHERE sequence NOT IN (SELECT sequence FROM learning_history ORDER BY sequence DESC LIMIT 400)')
        self.store.set_setting('last_learning:'+kind, card['id'])
        return card

    def list(self, kind='英语', favorites=False):
        with self.store.connect() as db:
            rows = db.execute('SELECT * FROM learning'+(' WHERE favorite=1' if favorites else '')).fetchall()
        return [{**json.loads(row['payload']), 'favorite':bool(row['favorite']), 'reviewed':row['reviewed'], 'last_seen':row['last_seen']}
                for row in rows if json.loads(row['payload'])['kind']==kind]

    def favorite(self, item_id):
        with self.store.connect() as db:
            db.execute('UPDATE learning SET favorite=1-favorite WHERE id=?', (item_id,))

    def history(self, kind='英语'):
        with self.store.connect() as db:
            rows = db.execute('SELECT l.payload,h.seen FROM learning_history h JOIN learning l ON l.id=h.item_id ORDER BY h.sequence DESC LIMIT 400').fetchall()
        return [{**json.loads(row['payload']), 'seen':row['seen']} for row in rows if json.loads(row['payload'])['kind']==kind]

class FocusTimer:
    def __init__(self, store):
        self.store = store

    @property
    def state(self):
        return self.store.setting('focus', {'phase':'stopped','focus':1500,'rest':300,'remaining':0,'deadline':0,'session':''})

    def start(self, focus_minutes=25, rest_minutes=5, now=None):
        now = time.time() if now is None else now
        if not 1 <= focus_minutes <= 180 or not 1 <= rest_minutes <= 60:
            raise ValueError('专注 1–180 分钟，休息 1–60 分钟')
        state = {'phase':'focus','focus':int(focus_minutes*60),'rest':int(rest_minutes*60),
                 'remaining':int(focus_minutes*60),'deadline':now+focus_minutes*60,
                 'session':str(time.time_ns()),'started':now}
        self.store.set_setting('focus', state)
        return state

    def pause_resume(self, now=None):
        now = time.time() if now is None else now
        state = self.state
        if state['phase'] in ('focus','rest'):
            state['resume_phase'] = state['phase']
            state['remaining'] = max(0, state['deadline']-now)
            state['phase'] = 'paused'
        elif state['phase']=='paused':
            state['phase'] = state.get('resume_phase','focus')
            state['deadline'] = now+state['remaining']
        self.store.set_setting('focus', state)

    def stop(self):
        state = self.state
        state.update(phase='stopped',deadline=0,remaining=0)
        with self.store.connect() as db:
            db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('focus',json.dumps(state)))
            db.execute('DELETE FROM notifications WHERE delivered=0 AND id LIKE ?',('focus:'+state['session']+':%',))

    def start_rest(self, now=None):
        now = time.time() if now is None else now
        state = self.state
        previous_session=state['session']
        if state['phase']!='await_rest':state['session']=str(time.time_ns())
        state.update(phase='rest',deadline=now+state['rest'],remaining=state['rest'])
        with self.store.connect() as db:
            db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('focus',json.dumps(state)))
            db.execute('DELETE FROM notifications WHERE delivered=0 AND id=?',('focus:'+previous_session+':focus',))

    def tick(self, now=None):
        now = time.time() if now is None else now
        state = self.state
        if state['phase'] not in ('focus','rest') or now < state['deadline']:
            return False
        phase = state['phase']
        # Completion, statistics and the queued notice commit in one transaction.
        with self.store.connect() as db:
            if phase=='focus':
                state['phase'] = 'await_rest'
                db.execute('INSERT INTO focus_stats(day,seconds,finished) VALUES(?,?,?)', (local_day(now),state['focus'],now))
                title, body = '专注时段结束', '做得不错，起来活动一下。点番茄钟开始休息。'
            else:
                state['phase'] = 'stopped'
                title, body = '休息时间到', '准备好再开启下一轮，不会自动替你开始计时。'
            state['remaining'] = 0
            db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', ('focus',json.dumps(state)))
            db.execute('INSERT OR IGNORE INTO notifications(id,title,body,kind,created) VALUES(?,?,?,?,?)',
                       ('focus:'+state['session']+':'+phase,title,body,'focus',now))
        return True
