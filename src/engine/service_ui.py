"""One compact, movable service panel; all forms are backed by local services."""
from __future__ import annotations
import html
import os
import time
from datetime import datetime,timedelta
from pathlib import Path
from PySide6.QtCore import Qt, QPoint, QTimer, QDateTime, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication,QDialog,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QPushButton,
 QComboBox,QLineEdit,QTextBrowser,QTextEdit,QListWidget,QListWidgetItem,QStackedWidget,QCheckBox,
 QSpinBox,QDateTimeEdit,QDialogButtonBox,QFileDialog,QMessageBox,QScrollArea,QInputDialog)
from .companion import STYLE, panel_position
from .core import safe_url
from .radar_service import SOURCES,is_expired
from .weather_service import WEATHER_CODES,weather_key
from .service_store import stamp,CHINA,local_day

PAGES = ['机会雷达','天气精灵','英语搭子','番茄钟','待办提醒','随手记录','每日知识','快捷入口','服务设置']
UI_STYLE = STYLE + '''
QLineEdit,QTextEdit,QDateTimeEdit,QSpinBox {background:white;border:1px solid #d8e1e5;border-radius:7px;padding:6px;}
QScrollArea {border:0;background:transparent;}
QScrollArea>QWidget>QWidget {background:#f4f7f9;}
QStackedWidget {background:transparent;}
QLabel#clock {font-size:46px;font-weight:700;color:#157f78;padding:18px;}
'''

def button(text, callback, primary=False):
    widget=QPushButton(text)
    if primary: widget.setObjectName('primary')
    widget.clicked.connect(callback)
    return widget

def muted(text=''):
    widget=QLabel(text);widget.setObjectName('muted');widget.setWordWrap(True)
    return widget

def browser():
    widget=QTextBrowser();widget.setOpenLinks(False)
    widget.anchorClicked.connect(lambda url:QDesktopServices.openUrl(url) if safe_url(url.toString()) else None)
    return widget

def error_text(label, operation):
    try:
        result=operation();label.setText('');return result
    except Exception as exc:
        label.setText(str(exc)[:500]);return None

def esc(value): return html.escape(str(value if value is not None else '未提供'))

class LearningPage(QWidget):
    def __init__(self,panel,kind):
        super().__init__();self.panel=panel;self.kind=kind;self.card=None
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0)
        row=QHBoxLayout()
        row.addWidget(button('今日一条',lambda:self.draw(daily=True)))
        row.addWidget(button('随机学习',lambda:self.draw(),True))
        row.addWidget(button('复习收藏',lambda:self.draw(review=True)))
        layout.addLayout(row)
        self.body=browser();layout.addWidget(self.body,1)
        row=QHBoxLayout();self.favorite=button('收藏',self.toggle_favorite)
        row.addWidget(self.favorite);row.addWidget(button('复制',self.copy))
        self.mode=QComboBox();self.mode.addItems(['最近学习','收藏列表']);self.mode.currentTextChanged.connect(self.refresh_list)
        row.addWidget(self.mode);layout.addLayout(row)
        self.list=QListWidget();self.list.setMaximumHeight(145);self.list.itemClicked.connect(self.select);layout.addWidget(self.list)
        self.status=muted('本地内容，无付费模型；不采集声音，不做自动口语评分。');layout.addWidget(self.status)

    def ensure(self):
        if not self.card:self.draw(daily=True)

    def draw(self,daily=False,review=False):
        card=error_text(self.status,lambda:self.panel.controller.learning.draw(self.kind,daily,review))
        if card:self.show_card(card);self.refresh_list();self.panel.pet.play('book',4)

    def show_card(self,card):
        self.card=card
        source_html=f'<a href="{esc(card["source"])}">原始来源</a>' if safe_url(card['source']) else esc(card['source'])
        self.body.setHtml(f'<p style="color:#168980">{esc(self.kind)} · 本地学习卡片</p><h2>{esc(card["title"])}</h2>'
                          f'<p>{esc(card["text"])}</p><h4>练习 / 发音提示</h4><p>{esc(card["tip"])}</p>'
                          f'<h4>场景与背景</h4><p>{esc(card["context"])}</p><p style="color:#6c7d88">{source_html}</p>')
        favorites={item['id'] for item in self.panel.controller.learning.list(self.kind,True)}
        self.favorite.setText('★ 已收藏' if card['id'] in favorites else '收藏')

    def refresh_list(self):
        self.list.clear()
        service=self.panel.controller.learning
        cards=service.list(self.kind,True) if self.mode.currentIndex()==1 else service.history(self.kind)
        for card in cards[:50]:
            item=QListWidgetItem(card['title']);item.setData(Qt.UserRole,card);self.list.addItem(item)

    def select(self,item):self.show_card(item.data(Qt.UserRole))
    def toggle_favorite(self):
        if self.card:
            error_text(self.status,lambda:self.panel.controller.learning.favorite(self.card['id']))
            self.show_card(self.card);self.refresh_list()
    def copy(self):
        if self.card: QApplication.clipboard().setText(self.card['title']+'\n'+self.card['text'])

class TaskEditor(QDialog):
    def __init__(self,parent,task=None):
        super().__init__(parent);self.setWindowTitle('编辑待办' if task else '添加待办');self.setStyleSheet(UI_STYLE);self.setMinimumWidth(400)
        layout=QVBoxLayout(self);form=QFormLayout();self.title=QLineEdit((task or {}).get('title',''))
        self.note=QTextEdit((task or {}).get('note',''));self.note.setMaximumHeight(100)
        self.has_due=QCheckBox('启用到时提醒');self.has_due.setChecked(bool((task or {}).get('due')))
        self.due=QDateTimeEdit();self.due.setCalendarPopup(True);self.due.setDisplayFormat('yyyy-MM-dd HH:mm')
        self.due.setDateTime(QDateTime.fromSecsSinceEpoch(int(task['due'])) if task and task['due'] else QDateTime.currentDateTime().addSecs(3600))
        self.repeat=QComboBox()
        for label,value in [('不重复','none'),('每天','daily'),('每周','weekly')]:self.repeat.addItem(label,value)
        self.repeat.setCurrentIndex(max(0,self.repeat.findData((task or {}).get('repeat','none'))))
        form.addRow('任务',self.title);form.addRow('备注',self.note);form.addRow(self.has_due);form.addRow('提醒时间',self.due);form.addRow('重复',self.repeat)
        layout.addLayout(form);self.error=muted();layout.addWidget(self.error)
        box=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);box.accepted.connect(self.validate);box.rejected.connect(self.reject);layout.addWidget(box)

    def validate(self):
        if not self.title.text().strip():self.error.setText('请输入任务名称');return
        if self.repeat.currentData()!='none' and not self.has_due.isChecked():self.error.setText('重复提醒需要设置提醒时间');return
        self.accept()

class ServicePanel(QDialog):
    def __init__(self,pet):
        super().__init__(pet,Qt.Tool|Qt.WindowStaysOnTopHint|Qt.FramelessWindowHint)
        self.pet=pet;self.controller=pet.services;self.store=self.controller.store
        self.setStyleSheet(UI_STYLE);self.setWindowTitle('Jett · 信息与学习');self.resize(560,690);self.setMinimumSize(490,560)
        self._drag=None;self._folded=False;self._last_size=self.size();self.radar_selected=None;self.note_id=None
        layout=QVBoxLayout(self);layout.setContentsMargins(20,16,20,16);layout.setSpacing(10)
        header=QHBoxLayout();title=QLabel('JETT / YOUR LITTLE OPPORTUNITY DESK');title.setObjectName('eyebrow');header.addWidget(title,1)
        header.addWidget(button('收起',self.fold));header.addWidget(button('×',self.hide));layout.addLayout(header)
        self.navigation=QComboBox();self.navigation.addItems(PAGES);self.navigation.currentIndexChanged.connect(self.switch_page);layout.addWidget(self.navigation)
        self.stack=QStackedWidget();layout.addWidget(self.stack,1)
        self.build_radar();self.build_weather()
        self.english=LearningPage(self,'英语');self.stack.addWidget(self.english)
        self.build_focus();self.build_tasks();self.build_notes()
        self.knowledge=LearningPage(self,'每日知识');self.stack.addWidget(self.knowledge)
        self.build_shortcuts();self.build_settings()
        self.footer=muted('本地数据保存在 .companion；联网与通知均可独立关闭。');layout.addWidget(self.footer)
        self.controller.changed.connect(self.service_changed);self.controller.progress.connect(self.service_progress)
        self.display_timer=QTimer(self);self.display_timer.timeout.connect(self.render_clock)
        self.position_timer=QTimer(self);self.position_timer.setSingleShot(True);self.position_timer.timeout.connect(self.save_position)
        saved=self.store.setting('panel_position')
        if isinstance(saved,list) and len(saved)==2:self.move(*map(int,saved))
        else:panel_position(self,pet)
        self.clamp()
        self.render_radar();self.render_weather();self.render_tasks();self.render_notes();self.render_shortcuts();self.render_clock()

    def page(self,scroll=False):
        widget=QWidget();layout=QVBoxLayout(widget);layout.setContentsMargins(0,0,0,0);layout.setSpacing(10)
        if scroll:
            area=QScrollArea();area.setWidgetResizable(True);area.setWidget(widget);self.stack.addWidget(area)
        else:self.stack.addWidget(widget)
        return layout

    def navigate(self,name):
        self.navigation.setCurrentText(name)
        if self._folded:self.fold()
        self.switch_page(self.navigation.currentIndex())

    def switch_page(self,index):
        if index>=self.stack.count():return
        self.stack.setCurrentIndex(index)
        if not hasattr(self,'controller'):return
        name=PAGES[index]
        if name=='机会雷达' and hasattr(self,'radar_list'):
            self.render_radar()
            cache=self.store.cache('radar-refresh')
            if not cache['fetched'] or time.time()-cache['attempted']>=900:self.controller.refresh_radar(True)
        elif name=='天气精灵' and hasattr(self,'weather_body'):
            self.render_weather()
            cache=self.store.cache(weather_key(self.store.setting('city')))
            if not cache['fetched'] or time.time()-cache['attempted']>=900:self.controller.refresh_weather(False)
        elif name=='英语搭子' and hasattr(self,'english'):self.english.ensure()
        elif name=='每日知识' and hasattr(self,'knowledge'):self.knowledge.ensure()

    def build_radar(self):
        layout=self.page();layout.addWidget(muted('为深大金融科技大一、C 语言与 AI 入门、银行 / 大厂及香港升学筛选。评分是规则匹配，不是资格保证。'))
        row=QHBoxLayout();self.radar_category=QComboBox();self.radar_category.addItems(['全部分类']+sorted({s['category'] for s in SOURCES}));self.radar_category.currentIndexChanged.connect(self.render_radar)
        self.radar_mode=QComboBox();self.radar_mode.addItems(['当前与近期','全部资料','收藏','未读','浏览历史']);self.radar_mode.currentIndexChanged.connect(self.render_radar)
        row.addWidget(self.radar_category);row.addWidget(self.radar_mode);row.addWidget(button('手动刷新',lambda:self.controller.refresh_radar(True),True));layout.addLayout(row)
        self.radar_search=QLineEdit();self.radar_search.setPlaceholderText('搜索标题、摘要、来源或推荐理由');self.radar_search.textChanged.connect(self.render_radar);layout.addWidget(self.radar_search)
        self.radar_status=muted();layout.addWidget(self.radar_status)
        self.radar_list=QListWidget();self.radar_list.setMaximumHeight(180);self.radar_list.itemClicked.connect(self.select_radar);layout.addWidget(self.radar_list)
        self.radar_body=browser();layout.addWidget(self.radar_body,1)
        row=QHBoxLayout();self.radar_favorite=button('收藏 / 取消收藏',self.favorite_radar);row.addWidget(self.radar_favorite);row.addWidget(button('复制简报',self.copy_radar));row.addWidget(button('来源状态',self.show_source_status));layout.addLayout(row)

    def render_radar(self):
        if not hasattr(self,'radar_list'):return
        current=self.radar_selected['id'] if self.radar_selected else None
        self.radar_list.clear();mode=self.radar_mode.currentText();query=self.radar_search.text().casefold();category=self.radar_category.currentText()
        items=self.store.radar_history() if mode=='浏览历史' else self.store.radar_items()
        now=time.time();items.sort(key=lambda item:(item.get('value',0),item.get('published') or ''),reverse=True)
        displayed=[]
        for item in items:
            if category!='全部分类' and item['category']!=category:continue
            if query and query not in ' '.join(str(item.get(key,'')) for key in ('title','summary','source','reason')).casefold():continue
            if mode=='收藏' and not item.get('favorite'):continue
            if mode=='未读' and item.get('read_at'):continue
            historical=bool(item.get('published') and (datetime.fromisoformat(item['published']).date()<datetime.fromtimestamp(now,CHINA).date()-timedelta(days=45)))
            if mode=='当前与近期' and (is_expired(item,now) or historical and item.get('kind') not in ('resource','portal')):continue
            label=('★ ' if item.get('favorite') else '')+f'[{item["category"]} · {item["value"]}] '+item['title']
            if is_expired(item,now):label='[已过原文时间] '+label
            entry=QListWidgetItem(label);entry.setData(Qt.UserRole,item);self.radar_list.addItem(entry);displayed.append(item)
            if item['id']==current:self.radar_list.setCurrentItem(entry)
        enabled=self.store.setting('enabled_sources')
        cache=self.store.cache('radar-refresh');failed=[s for s in SOURCES if (enabled is None or s['id'] in enabled) and self.store.cache('source:'+s['id'])['error']]
        old=not cache['fetched'] or local_day(cache['fetched'])!=local_day()
        self.radar_status.setText(f'最近成功更新：{stamp(cache["fetched"])} · 显示 {len(displayed)} 条 · {len(failed)} 个来源异常'+(' · 旧缓存 / 待更新' if old else '')+(' · 联网关闭' if not self.store.setting('network') else '')+(' · '+cache['error'] if cache['error'] else ''))
        selected=next((item for item in displayed if item['id']==current),None)
        if selected:self.show_radar(selected)
        elif displayed:self.show_radar(displayed[0])
        else:self.radar_selected=None;self.radar_body.setPlainText('当前筛选下没有信息。可查看全部资料或手动刷新；不会生成虚假的机会。')

    def select_radar(self,entry):
        item=entry.data(Qt.UserRole);self.store.read_radar(item['id']);self.show_radar(item);self.pet.play('phone',3)

    def show_radar(self,item):
        self.radar_selected=item
        bilingual=self.store.setting('language')=='bilingual'
        published=item.get('published') or '原始来源未列出'
        deadline=item.get('deadline') or '未确认 / 不适用'
        freshness='原文时间已过，请勿按仍可报名理解。' if is_expired(item) else '检索成功不代表仍可报名；请复核原站。'
        summary=item.get('summary') or '来源仅提供标题和链接，请打开原文阅读。'
        body=f'<p style="color:#168980">{esc(item["category"])} · {esc(item["actionability"])}</p><h2>{esc(item["title"])}</h2>'
        body+=f'<p>{esc(summary).replace(chr(10),"<br>")}</p><p><b>规则匹配：</b>{item["value"]}/100 · <b>门槛：</b>{esc(item["barrier"])}</p>'
        body+=f'<p><b>推荐理由：</b>{esc(item["reason"])}</p>'
        if bilingual:body+=f'<p style="color:#657888"><b>Why it may matter:</b> {esc(item["reason_en"])}</p>'
        body+=f'<p><b>条件：</b>{esc(item["requirements"])}</p><p>发布：{esc(published)}<br>报名截止：{esc(deadline)}<br>活动日期：{esc(item.get("event_date") or "未确认 / 不适用")}<br>此条检索：{stamp(item["verified_at"])}</p>'
        if item.get('deadline_evidence'):body+=f'<p style="font-size:11px">截止依据：{esc(item["deadline_evidence"])}</p>'
        body+=f'<p><a href="{esc(item["url"])}">打开原始来源 · {esc(item["source"])}</a></p><p style="color:#657888">{freshness}<br>收藏后可接收已确认截止日期的临近提醒；研究生信息默认用于未来规划。</p>'
        self.radar_body.setHtml(body)

    def favorite_radar(self):
        if self.radar_selected:self.store.favorite_radar(self.radar_selected['id']);self.render_radar()

    def copy_radar(self):
        if not self.radar_selected:return
        item=self.radar_selected
        QApplication.clipboard().setText(f'{item["title"]}\n{item["summary"]}\n推荐：{item["reason"]}\n发布：{item.get("published") or "未列出"}；截止：{item.get("deadline") or "未确认"}\n{item["url"]}')

    def show_source_status(self):
        lines=[]
        for source in SOURCES:
            cache=self.store.cache('source:'+source['id'])
            lines.append(f'<p><b>{esc(source["name"])}</b> · 成功：{stamp(cache["fetched"])}<br>{esc(cache["error"] or "暂无错误记录")}<br><a href="{esc(source["url"])}">官方来源入口</a></p>')
        self.radar_body.setHtml('<h3>逐来源状态</h3>'+''.join(lines))

    def build_weather(self):
        layout=self.page();row=QHBoxLayout();self.city_input=QLineEdit();self.city_input.setPlaceholderText('城市名，如深圳 / Shenzhen');row.addWidget(self.city_input)
        row.addWidget(button('搜索城市',self.search_city));row.addWidget(button('城市级定位',self.locate));layout.addLayout(row)
        row=QHBoxLayout();self.city_results=QComboBox();row.addWidget(self.city_results,1);row.addWidget(button('使用此城市',self.use_city));layout.addLayout(row)
        self.weather_status=muted();layout.addWidget(self.weather_status)
        self.weather_body=browser();layout.addWidget(self.weather_body,1)
        layout.addWidget(button('刷新天气',lambda:self.controller.refresh_weather(True),True))
        layout.addWidget(muted('默认手动城市为深圳。定位需单独确认；降雨概率为模型预报，极端天气提示不替代官方预警。'))

    def search_city(self):
        name=self.city_input.text().strip()
        if not name:self.weather_status.setText('请输入城市');return
        self.controller.start_job('city_search',lambda signals:self.controller.weather.city_search(name))

    def locate(self):
        if not self.store.setting('location_consent'):
            choice=QMessageBox.question(self,'授权城市级定位','点击定位时将向 ipapi.co 发送一次城市级 IP 定位请求，服务商会看到当前公网 IP。只保存估算城市和经纬度，不保存 IP、不监控位置。可在服务设置撤销授权；代理可能使城市不准确。是否继续？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
            if choice!=QMessageBox.Yes:return
            self.store.set_setting('location_consent',True)
            self.location_consent.setChecked(True)
        self.controller.start_job('location',lambda signals:self.controller.weather.locate_once(consent=True))

    def use_city(self):
        city=self.city_results.currentData()
        if not city:self.weather_status.setText('请先搜索或授权定位');return
        self.store.set_setting('city',city);self.controller.reload_preferences();self.render_weather();self.controller.refresh_weather(True)

    def render_weather(self):
        if not hasattr(self,'weather_body'):return
        city=self.store.setting('city');cache=self.store.cache(weather_key(city));data=cache['payload']
        stale=bool(cache['error'] or not self.store.setting('network') or time.time()-cache['fetched']>3600)
        self.weather_status.setText(f'{city["name"]} · 最近成功获取：{stamp(cache["fetched"])}'+(' · 缓存 / 可能过期' if stale else '')+(' · '+cache['error'] if cache['error'] else ''))
        if not data:self.weather_body.setPlainText('尚无该城市的天气数据。请联网刷新；联网失败时不会填入示例天气。');return
        current=data['current'];code=current['weather_code'];condition=WEATHER_CODES.get(code,'天气代码 '+str(code))
        body=f'<p style="color:#168980">{esc(city["name"])} · {esc(condition)}</p><h1>{current["temperature_2m"]} °C</h1><p>体感 {current["apparent_temperature"]} °C · 风速 {current.get("wind_speed_10m","未提供")} km/h</p>'
        body+=f'<p>模型时刻：{esc(current["time"])} · {esc(data["timezone"])}</p><h3>未来数小时降雨概率</h3>'
        body+='<p>'+' · '.join(esc(when[-5:])+' '+str(probability)+'%' for when,probability in data['rain_next_hours'][:4])+'</p>'
        body+='<h3>未来天气</h3><table width="100%" cellpadding="5"><tr><th>日期</th><th>天气</th><th>低 / 高 °C</th><th>降雨概率</th></tr>'
        for day in data['forecast']:
            body+=f'<tr><td>{esc(day["date"])}</td><td>{esc(WEATHER_CODES.get(day["code"],"未知"))}</td><td>{esc(day["low"])} / {esc(day["high"])}</td><td>{esc(day["rain"])}%</td></tr>'
        body+=f'</table><p style="color:#657888">{esc(data["model_note"])}</p><a href="https://open-meteo.com/">Open-Meteo · 来源与署名</a>'
        self.weather_body.setHtml(body)

    def build_focus(self):
        layout=self.page();self.clock=QLabel('25:00');self.clock.setObjectName('clock');self.clock.setAlignment(Qt.AlignCenter);layout.addWidget(self.clock)
        self.clock_status=muted();layout.addWidget(self.clock_status);form=QFormLayout();self.focus_minutes=QSpinBox();self.focus_minutes.setRange(1,180);self.focus_minutes.setValue(25)
        self.rest_minutes=QSpinBox();self.rest_minutes.setRange(1,60);self.rest_minutes.setValue(5);form.addRow('专注（分钟）',self.focus_minutes);form.addRow('休息（分钟）',self.rest_minutes);layout.addLayout(form)
        row=QHBoxLayout();row.addWidget(button('开始新一轮',self.start_focus,True));row.addWidget(button('暂停 / 继续',lambda:self.focus_operation('pause_resume')));row.addWidget(button('停止',lambda:self.focus_operation('stop')));layout.addLayout(row)
        layout.addWidget(button('开始休息',lambda:self.focus_operation('start_rest')))
        self.focus_stats=muted();layout.addWidget(self.focus_stats);layout.addStretch()
        layout.addWidget(muted('计时基于时钟，不监控屏幕或实际学习行为。重启后仍可提醒；专注到时不会自动开始下一轮。统计仅累计完成的专注时段。'))

    def start_focus(self):
        error_text(self.clock_status,lambda:self.controller.focus.start(self.focus_minutes.value(),self.rest_minutes.value()))
        self.controller.focus_active=True;self.pet.play('book',30);self.render_clock()

    def focus_operation(self,name):
        getattr(self.controller.focus,name)();self.controller.focus_active=self.controller.focus.state['phase']=='focus';self.render_clock()
        if not self.controller.focus_active and self.pet._action=='book':self.pet._action=None

    def render_clock(self):
        if not hasattr(self,'clock'):return
        state=self.controller.focus.state;phase=state['phase']
        remaining=max(0,int(state['deadline']-time.time())) if phase in ('focus','rest') else int(state.get('remaining',0))
        if phase=='stopped':remaining=self.focus_minutes.value()*60
        self.clock.setText(f'{remaining//60:02d}:{remaining%60:02d}')
        names={'focus':'专注中','rest':'休息中','paused':'已暂停','await_rest':'专注完成，可以开始休息','stopped':'等待开始'}
        self.clock_status.setText(names.get(phase,phase))
        stats=self.store.focus_stats();self.focus_stats.setText('最近完成时段：\n'+'\n'.join(row['day']+f' · {row["seconds"]//60} 分钟' for row in stats[:7]) if stats else '尚无完成的专注时段')

    def build_tasks(self):
        layout=self.page();self.task_list=QListWidget();layout.addWidget(self.task_list,1)
        row=QHBoxLayout();row.addWidget(button('添加',lambda:self.edit_task(),True));row.addWidget(button('编辑',lambda:self.edit_task(True)));row.addWidget(button('完成 / 撤销',self.complete_task));row.addWidget(button('删除',self.delete_task));layout.addLayout(row)
        self.task_status=muted('时间到后进入本地通知队列；勿扰期间保留待提醒，重启后继续检查。重复提醒按原计划跳到下一次，不补发大量漏过提醒。');layout.addWidget(self.task_status)

    def render_tasks(self):
        if not hasattr(self,'task_list'):return
        self.task_list.clear()
        for task in self.store.tasks():
            label=('✓ ' if task['completed'] else '○ ')+task['title']+'\n'+(stamp(task['due']) if task['due'] else '不设提醒')+' · '+{'none':'单次','daily':'每天','weekly':'每周'}[task['repeat']]
            item=QListWidgetItem(label);item.setData(Qt.UserRole,task);self.task_list.addItem(item)

    def edit_task(self,existing=False):
        current=self.task_list.currentItem();task=current.data(Qt.UserRole) if existing and current else None
        if existing and task is None:return
        dialog=TaskEditor(self,task)
        if dialog.exec()!=QDialog.Accepted:return
        result=error_text(self.task_status,lambda:self.store.save_task(dialog.title.text(),dialog.note.toPlainText(),dialog.due.dateTime().toSecsSinceEpoch() if dialog.has_due.isChecked() else None,dialog.repeat.currentData(),task['id'] if task else None))
        if result:self.render_tasks()
    def complete_task(self):
        item=self.task_list.currentItem()
        if item:self.store.complete_task(item.data(Qt.UserRole)['id']);self.render_tasks()
    def delete_task(self):
        item=self.task_list.currentItem()
        if item:self.store.delete_task(item.data(Qt.UserRole)['id']);self.render_tasks()

    def build_notes(self):
        layout=self.page();self.note_search=QLineEdit();self.note_search.setPlaceholderText('搜索笔记');self.note_search.textChanged.connect(self.render_notes);layout.addWidget(self.note_search)
        self.note_list=QListWidget();self.note_list.setMaximumHeight(145);self.note_list.itemClicked.connect(self.select_note);layout.addWidget(self.note_list)
        self.note_title=QLineEdit();self.note_title.setPlaceholderText('标题（可留空）');layout.addWidget(self.note_title)
        self.note_body=QTextEdit();self.note_body.setPlaceholderText('记下想法、学习问题或灵感…');layout.addWidget(self.note_body,1)
        row=QHBoxLayout();row.addWidget(button('新建',self.new_note));row.addWidget(button('保存笔记',self.save_note,True));row.addWidget(button('删除选中笔记',self.delete_note));layout.addLayout(row)
        self.note_status=muted('笔记仅保存在本地；关闭面板前未保存的内容会保留为草稿。');layout.addWidget(self.note_status)
        self.draft_timer=QTimer(self);self.draft_timer.setSingleShot(True);self.draft_timer.timeout.connect(self.save_draft)
        self.note_title.textChanged.connect(lambda:self.draft_timer.start(800));self.note_body.textChanged.connect(lambda:self.draft_timer.start(800))
        draft=self.store.setting('note_draft',{})
        self.note_id=draft.get('id');self.note_title.setText(draft.get('title',''));self.note_body.setPlainText(draft.get('body',''))

    def render_notes(self):
        if not hasattr(self,'note_list'):return
        self.note_list.clear()
        for note in self.store.notes(self.note_search.text()):
            item=QListWidgetItem(note['title']+' · '+stamp(note['updated']));item.setData(Qt.UserRole,note);self.note_list.addItem(item)
    def select_note(self,item):
        note=item.data(Qt.UserRole);self.note_id=note['id'];self.note_title.setText(note['title']);self.note_body.setPlainText(note['body'])
    def new_note(self):
        self.note_id=None;self.note_title.clear();self.note_body.clear();self.save_draft()
    def save_note(self):
        error_text(self.note_status,lambda:self.store.save_note(self.note_title.text(),self.note_body.toPlainText(),self.note_id));self.render_notes()
        if self.note_id is None:
            matching=[note for note in self.store.notes() if note['body']==self.note_body.toPlainText()]
            if matching:self.note_id=matching[0]['id']
        self.save_draft()
    def delete_note(self):
        item=self.note_list.currentItem()
        if item:self.store.delete_note(item.data(Qt.UserRole)['id']);self.new_note();self.render_notes()
    def save_draft(self):
        self.store.set_setting('note_draft',{'id':self.note_id,'title':self.note_title.text(),'body':self.note_body.toPlainText()})

    def build_shortcuts(self):
        layout=self.page();self.shortcut_list=QListWidget();self.shortcut_list.itemDoubleClicked.connect(lambda item:self.open_shortcut());layout.addWidget(self.shortcut_list,1)
        row=QHBoxLayout();row.addWidget(button('添加网页',self.add_web,True));row.addWidget(button('软件 / 文件',self.add_file));row.addWidget(button('文件夹',self.add_folder));layout.addLayout(row)
        row=QHBoxLayout();row.addWidget(button('打开选中入口',self.open_shortcut));row.addWidget(button('删除',self.delete_shortcut));layout.addLayout(row)
        self.shortcut_status=muted('只有你主动点击才会打开目标；不扫描文件，也不自动运行软件。');layout.addWidget(self.shortcut_status)
    def render_shortcuts(self):
        if not hasattr(self,'shortcut_list'):return
        self.shortcut_list.clear()
        for shortcut in self.store.shortcuts():
            item=QListWidgetItem(shortcut['label']+'\n'+shortcut['target']);item.setData(Qt.UserRole,shortcut);self.shortcut_list.addItem(item)
    def add_web(self):
        target,ok=QInputDialog.getText(self,'添加网页','HTTPS 地址')
        if not ok:return
        if not safe_url(target):self.shortcut_status.setText('请输入有效的 HTTPS 网页地址');return
        self.add_shortcut(target,'web')
    def add_file(self):
        target,_=QFileDialog.getOpenFileName(self,'选择常用软件或文件')
        if target:self.add_shortcut(target,'file')
    def add_folder(self):
        target=QFileDialog.getExistingDirectory(self,'选择常用文件夹')
        if target:self.add_shortcut(target,'file')
    def add_shortcut(self,target,kind):
        label,ok=QInputDialog.getText(self,'入口名称','给它一个简短名称')
        if ok:error_text(self.shortcut_status,lambda:self.store.save_shortcut(label,target,kind));self.render_shortcuts()
    def open_shortcut(self):
        item=self.shortcut_list.currentItem()
        if not item:return
        shortcut=item.data(Qt.UserRole);target=shortcut['target']
        if shortcut['kind']=='web' and safe_url(target):QDesktopServices.openUrl(QUrl(target))
        elif shortcut['kind']=='file' and Path(target).exists():QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(target).resolve())))
        else:self.shortcut_status.setText('目标不存在或地址无效，请重新添加')
    def delete_shortcut(self):
        item=self.shortcut_list.currentItem()
        if item:self.store.delete_shortcut(item.data(Qt.UserRole)['id']);self.render_shortcuts()

    def build_settings(self):
        layout=self.page(scroll=True);layout.addWidget(muted('联网只向已选公开来源发请求，不上传你的待办、笔记、收藏或第一阶段数据。'))
        self.service_checks={}
        labels=[('network','允许信息服务联网'),('auto_refresh','每日机会自动更新 / 天气每 30 分钟更新'),('notifications','允许信息服务通知'),
                ('radar_alerts','新出现的重要候选机会提醒'),('deadline_alerts','收藏机会临近截止提醒'),('weather_alerts','降雨 / 模型极端天气提醒'),
                ('reminder_alerts','待办与番茄钟提醒'),('sound','信息服务通知音效'),('weather_motion','天气动作联动')]
        for key,label in labels:
            widget=QCheckBox(label);widget.setChecked(bool(self.store.setting(key)));self.service_checks[key]=widget;layout.addWidget(widget)
        self.language=QComboBox();self.language.addItem('中文说明 + 来源原文','zh');self.language.addItem('中英双语推荐说明','bilingual');self.language.setCurrentIndex(max(0,self.language.findData(self.store.setting('language'))));layout.addWidget(self.language)
        self.location_consent=QCheckBox('保留城市级定位授权（仍只在点击定位时请求）');self.location_consent.setChecked(self.store.setting('location_consent'));layout.addWidget(self.location_consent)
        layout.addWidget(muted('自动刷新仅在桌宠运行时执行；重启后补查。截止和任务通知会去重，勿扰期间保留必要的本地提醒。手动请求有 15 分钟冷却。'))
        layout.addWidget(QLabel('机会来源（可独立关闭）'));self.source_checks={};enabled=self.store.setting('enabled_sources')
        for source in SOURCES:
            widget=QCheckBox(source['name']);widget.setChecked(enabled is None or source['id'] in enabled);self.source_checks[source['id']]=widget;layout.addWidget(widget)
        self.settings_status=muted();layout.addWidget(self.settings_status);layout.addWidget(button('保存信息服务设置',self.save_settings,True));layout.addWidget(button('导出本地数据备份',self.export_data));layout.addStretch()

    def save_settings(self):
        changes={key:widget.isChecked() for key,widget in self.service_checks.items()};changes['language']=self.language.currentData();changes['location_consent']=self.location_consent.isChecked();changes['enabled_sources']=[key for key,widget in self.source_checks.items() if widget.isChecked()]
        try:self.store.set_settings(changes)
        except Exception as exc:self.settings_status.setText('未能保存：'+str(exc));return
        self.controller.reload_preferences();self.settings_status.setText('设置已保存');self.render_radar();self.render_weather()
    def export_data(self):
        path,_=QFileDialog.getSaveFileName(self,'导出本地信息服务备份','Jett-services-backup.sqlite3','SQLite database (*.sqlite3)')
        if not path:return
        if Path(path).resolve()==self.store.path.resolve():self.settings_status.setText('请选择不同于运行数据库的文件');return
        try:self.store.export(path);self.settings_status.setText('已导出：'+path+'（含本地笔记与提醒，请自行保管）')
        except Exception as exc:self.settings_status.setText('导出失败：'+str(exc))

    def service_changed(self,name,result):
        if name=='radar':
            self.render_radar();message=result.get('message',result.get('error',''))
            if message:self.radar_status.setText(self.radar_status.text()+'\n'+message)
        elif name=='weather':self.render_weather()
        elif name=='city_search':
            self.city_results.clear()
            if isinstance(result,list):
                for city in result:self.city_results.addItem(city['name'],city)
                self.weather_status.setText('选中城市后点“使用此城市”' if result else '没有找到城市，可尝试英文名')
            else:self.weather_status.setText(result.get('error','查询失败'))
        elif name=='location':
            if isinstance(result,dict) and result.get('latitude') is not None:self.city_results.clear();self.city_results.addItem(result['name'],result);self.weather_status.setText('这是 IP 城市估算；核对后点“使用此城市”')
            else:self.weather_status.setText(result.get('error','定位不可用，请手动选择城市'))
        elif name=='focus':self.render_clock()
    def service_progress(self,name,message):
        if name=='radar':self.radar_status.setText(message)
        elif name in ('weather','city_search','location'):self.weather_status.setText(message)
        else:self.footer.setText(message)

    def fold(self):
        self._folded=not self._folded
        if self._folded:self._last_size=self.size();self.stack.hide();self.footer.hide();self.setMinimumHeight(0);self.resize(self.width(),100)
        else:self.stack.show();self.footer.show();self.setMinimumHeight(560);self.resize(self._last_size)
    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and event.position().y()<58:self._drag=event.globalPosition().toPoint()-self.pos();event.accept()
        else:super().mousePressEvent(event)
    def mouseMoveEvent(self,event):
        if self._drag is not None and event.buttons()&Qt.LeftButton:self.move(event.globalPosition().toPoint()-self._drag);event.accept()
        else:super().mouseMoveEvent(event)
    def mouseReleaseEvent(self,event):
        if self._drag is not None:self._drag=None;self.clamp();self.position_timer.start(500)
        super().mouseReleaseEvent(event)
    def clamp(self):
        area=(self.screen() or QApplication.primaryScreen()).availableGeometry();self.move(max(area.left(),min(self.x(),area.right()-self.width()+1)),max(area.top(),min(self.y(),area.bottom()-self.height()+1)))
    def save_position(self):self.store.set_setting('panel_position',[self.x(),self.y()])
    def showEvent(self,event):self.display_timer.start(1000);self.clamp();super().showEvent(event)
    def hideEvent(self,event):
        self.display_timer.stop();self.save_position();self.save_draft();super().hideEvent(event)
    def closeEvent(self,event):self.hide();event.accept()
