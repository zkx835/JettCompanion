"""Lightweight safe Qt chat and model profiles; all network is in ai_network."""
import json
import re
from dataclasses import replace
from PySide6.QtCore import Qt,Signal,QUrl,QTimer,QPoint
from PySide6.QtGui import QTextDocument,QDesktopServices,QColor
from PySide6.QtWidgets import (QApplication,QDialog,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QPushButton,
    QComboBox,QPlainTextEdit,QTextBrowser,QScrollArea,QListWidget,QLineEdit,QSpinBox,QCheckBox,QMessageBox,QFileDialog)
from .companion import STYLE,panel_position
from .ai_config import ModelProfile,KINDS,BASES,MODEL_PRESETS

AI_STYLE=STYLE+'''
QPlainTextEdit,QLineEdit,QSpinBox {background:white;border:1px solid #d8e3e8;border-radius:7px;padding:7px;}
QScrollArea {border:0;background:transparent;}
QWidget#bubble {background:white;border-radius:10px;}
QLabel#status {color:#577481;font-size:11px;}
QTextBrowser {border:0;border-radius:4px;padding:2px;background:transparent;}
'''

class ChatInput(QPlainTextEdit):
    send_requested=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self.composing=False
        self.setPlaceholderText('和捷风聊聊…  Enter 发送 · Shift+Enter 换行')
        self.setFixedHeight(96)
    def inputMethodEvent(self,event):
        self.composing=bool(event.preeditString());super().inputMethodEvent(event)
    def keyPressEvent(self,event):
        if event.key() in (Qt.Key_Return,Qt.Key_Enter) and not event.modifiers()&Qt.ShiftModifier and not self.composing:
            if not event.isAutoRepeat():self.send_requested.emit()
            event.accept();return
        super().keyPressEvent(event)

class SafeBrowser(QTextBrowser):
    def __init__(self,parent=None):
        super().__init__(parent);self.setOpenLinks(False);self.setOpenExternalLinks(False)
        self.document().setUndoRedoEnabled(False)
        self.anchorClicked.connect(self.open_link)
        self.document().setDefaultStyleSheet('pre{background:#eaf0f3;padding:8px;}code{font-family:Consolas;}')
    def loadResource(self,kind,url):return None # no network/file image loads from model Markdown
    def open_link(self,url):
        if url.scheme()=='https' and url.host() and not url.userName() and not url.password():QDesktopServices.openUrl(url)
    def display(self,text,streaming=False):
        if streaming:self.setPlainText(text)
        else:self.document().setMarkdown(text,QTextDocument.MarkdownDialectGitHub|QTextDocument.MarkdownNoHTML)

class MessageBubble(QWidget):
    def __init__(self,row,parent=None):
        super().__init__(parent);self.setObjectName('bubble');self.setAttribute(Qt.WA_StyledBackground,True);self.row=None;self.buttons=[]
        layout=QVBoxLayout(self);layout.setContentsMargins(11,9,11,9)
        head=QHBoxLayout();self.label=QLabel();self.label.setTextFormat(Qt.PlainText);head.addWidget(self.label,1)
        button=QPushButton('复制');button.setFixedWidth(55);button.clicked.connect(lambda:QApplication.clipboard().setText(self.row['content']))
        head.addWidget(button);layout.addLayout(head)
        self.browser=SafeBrowser();layout.addWidget(self.browser)
        self.code_row=QHBoxLayout();layout.addLayout(self.code_row)
        self.foot=QLabel();self.foot.setTextFormat(Qt.PlainText);self.foot.setObjectName('status');self.foot.setWordWrap(True);layout.addWidget(self.foot)
        self.set_row(row)
    def set_row(self,row):
        if self.row==row:return
        self.row=dict(row);status=row['status'];role='你' if row['role']=='user' else 'Jett'
        self.label.setText(role+(' · '+row['model'] if row['role']=='assistant' else ''))
        self.browser.display(row['content'][-40000:] or ('正在等待模型…' if status=='generating' else '（没有可见文本）'),status=='generating')
        self.browser.document().setTextWidth(max(180,self.width()-35))
        self.browser.setFixedHeight(max(44,min(560,int(self.browser.document().size().height())+18)))
        labels={'generating':'生成中','complete':'','stopped':'已停止','failed':'未完成','interrupted':'上次中断','superseded':'已重新生成（此版本不进入上下文）'}
        usage=json.loads(row.get('usage') or '{}');tokens=usage.get('total_tokens')
        info=labels.get(status,status)
        if row['role']=='assistant' and status!='generating':info+=(' · '+str(tokens)+' tokens（服务返回）') if tokens is not None else ' · 用量未提供'
        if len(row['content'])>40000:info+=' · 预览末40000字符，复制可获取全文'
        if row.get('error'):info+=' · '+row['error']
        self.foot.setText(info)
        for button in self.buttons:button.deleteLater()
        self.buttons=[]
        if status!='generating':
            for i,match in enumerate(re.finditer(r'^```[^\n]*\n(.*?)^```\s*$',row['content'],re.M|re.S)):
                if i>=20:break
                button=QPushButton('复制代码 '+str(i+1));code=match.group(1).rstrip('\n')
                button.clicked.connect(lambda checked=False,text=code:QApplication.clipboard().setText(text));self.code_row.addWidget(button);self.buttons.append(button)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.browser.document().setTextWidth(max(180,self.width()-30))
        self.browser.setFixedHeight(max(44,min(560,int(self.browser.document().size().height())+18)))

class ProfileDialog(QDialog):
    def __init__(self,pet,manager):
        super().__init__(pet,Qt.Tool);self.pet=pet;self.manager=manager;self.current=None;self.jobs=set()
        self.setWindowTitle('Jett · AI 模型配置');self.setStyleSheet(AI_STYLE);self.resize(610,560)
        layout=QVBoxLayout(self)
        title=QLabel('选择服务商 → 填入密钥 → 选择模型');title.setObjectName('heading');layout.addWidget(title)
        row=QHBoxLayout();self.profiles=QComboBox();self.profiles.setPlaceholderText('新配置（尚未保存）');row.addWidget(self.profiles,1)
        for label,callback in (('新增',self.new),('删除',self.remove)):
            b=QPushButton(label);b.clicked.connect(callback);row.addWidget(b)
        layout.addLayout(row)
        form=QFormLayout();layout.addLayout(form)
        self.name=QLineEdit();self.kind=QComboBox()
        for key,label in KINDS.items():self.kind.addItem(label,key)
        self.base=QLineEdit();self.base.setPlaceholderText('填写可信 API 地址，例如 https://your-service/v1')
        self.model=QComboBox();self.model.setEditable(True);self.model.setInsertPolicy(QComboBox.NoInsert)
        self.key=QLineEdit();self.key.setEchoMode(QLineEdit.Password);self.key.setPlaceholderText('留空保留已有密钥；新密钥仅保存至Windows凭据管理器')
        self.key.setMaxLength(2500)
        self.delete_key=QCheckBox('删除已保存密钥')
        self.timeout=QSpinBox();self.timeout.setRange(5,600);self.timeout.setSuffix(' 秒')
        self.maximum=QSpinBox();self.maximum.setRange(16,16384)
        self.context=QSpinBox();self.context.setRange(4000,128000);self.context.setSingleStep(1000)
        self.stream=QCheckBox('启用流式输出');self.usage=QCheckBox('兼容接口请求用量（不支持时关闭）')
        self.trusted=QCheckBox('明确信任此远程本地模型地址（HTTP可能明文传输）')
        self.limit=QComboBox()
        for text,value in (('按服务类型选择','auto'),('max_tokens','max_tokens'),('max_completion_tokens','max_completion_tokens')):self.limit.addItem(text,value)
        for label,widget in (('服务商',self.kind),('API Key',self.key),('模型',self.model)):form.addRow(label,widget)
        self.provider_help=QLabel();self.provider_help.setWordWrap(True);self.provider_help.setObjectName('status');self.provider_help.setOpenExternalLinks(True);layout.addWidget(self.provider_help)
        self.advanced_toggle=QCheckBox('高级设置（接口、用量上限与人格）');layout.addWidget(self.advanced_toggle)
        self.advanced=QScrollArea();self.advanced.setWidgetResizable(True);self.advanced.setMaximumHeight(290)
        advanced_body=QWidget();advanced_layout=QVBoxLayout(advanced_body);advanced_form=QFormLayout();advanced_layout.addLayout(advanced_form)
        self.advanced.setWidget(advanced_body);layout.addWidget(self.advanced);self.advanced.hide();self.advanced_toggle.toggled.connect(self.advanced.setVisible)
        for label,widget in (('配置名称',self.name),('API Base URL',self.base),('',self.delete_key),
             ('请求总超时',self.timeout),('最大输出 Token',self.maximum),('上下文字符上限',self.context),('长度参数',self.limit),('',self.stream),('',self.usage),('',self.trusted)):advanced_form.addRow(label,widget)
        personality=QHBoxLayout();self.persona=QComboBox();self.persona.addItem('捷风人格','jett');self.persona.addItem('普通AI助手','assistant')
        self.strength=QSpinBox();self.strength.setRange(0,3);self.strength.setPrefix('人格强度 ')
        self.persona.setCurrentIndex(max(0,self.persona.findData(manager.store.setting('persona','jett'))));self.strength.setValue(manager.store.setting('persona_strength',2))
        personality.addWidget(self.persona);personality.addWidget(self.strength);advanced_layout.addLayout(personality)
        self.privacy=QLabel('云端会将对话发往所选服务；本地模型通常在本机处理。测试连接会生成极短回复，可能消耗 API 额度。切换仅影响新请求，聊天记录保存在本机。修改接口地址后需重新填写密钥。')
        self.privacy.setWordWrap(True);self.privacy.setObjectName('status');layout.addWidget(self.privacy)
        actions=QHBoxLayout()
        self.test_buttons=[]
        for label,callback in (('保存并使用',self.save),('获取模型列表',self.discover),('测试连接（少量用量）',self.probe)):
            b=QPushButton(label);b.clicked.connect(callback);actions.addWidget(b);self.test_buttons.append(b)
        layout.addLayout(actions)
        self.status=QLabel();self.status.setTextFormat(Qt.PlainText);self.status.setWordWrap(True);self.status.setObjectName('status');layout.addWidget(self.status)
        self.profiles.currentIndexChanged.connect(self.load_selected);self.kind.currentIndexChanged.connect(self.type_changed)
        self.reload();panel_position(self,pet)
    def reload(self,selected=None):
        self.profiles.blockSignals(True);self.profiles.clear()
        for p in self.manager.store.profiles():self.profiles.addItem(p.name,p.id)
        self.profiles.setCurrentIndex(max(0,self.profiles.findData(selected or self.manager.store.setting('default_profile'))));self.profiles.blockSignals(False)
        if self.profiles.count():self.load_selected()
        else:self.new()
    def load_selected(self):
        p=self.manager.store.profile(self.profiles.currentData())
        if p:self.fill(p)
    def fill(self,p):
        self.current=p;self.kind.blockSignals(True);self.kind.setCurrentIndex(self.kind.findData(p.kind));self.kind.blockSignals(False)
        self.name.setText(p.name);self.base.setText(p.base_url);self.model.clear();self.model.addItems(MODEL_PRESETS.get(p.kind,()));self.model.setEditText(p.model)
        self.key.clear();self.delete_key.setChecked(False);self.timeout.setValue(p.timeout);self.maximum.setValue(p.max_output);self.context.setValue(p.context_chars)
        self.stream.setChecked(p.stream);self.usage.setChecked(p.include_usage);self.trusted.setChecked(p.trusted_remote);self.limit.setCurrentIndex(self.limit.findData(p.limit_field))
        try:saved=bool(self.manager.secrets.get(p.id))
        except OSError:saved=False
        self.status.setText('已保存系统凭据（不回显）' if saved else '填入 API Key，选好模型后点击“保存并使用”即可聊天。' if p.requires_key else '本机服务通常无需密钥；请先启动服务，再获取并选择模型。' if p.kind in ('ollama','lmstudio') else '填写可信接口、模型及服务要求的密钥。')
        self.provider_hint();self.advanced_toggle.setChecked(p.kind=='compatible' or p.base_url!=BASES[p.kind])
    def new(self):self.fill(ModelProfile.create(self.kind.currentData() or 'deepseek'))
    def type_changed(self):
        kind=self.kind.currentData();self.base.setText(BASES[kind]);self.model.clear();self.model.addItems(MODEL_PRESETS.get(kind,()));self.key.clear()
        self.name.setText(KINDS[kind]);self.provider_hint();self.advanced_toggle.setChecked(kind=='compatible')
    def provider_hint(self):
        kind=self.kind.currentData()
        if kind=='hunyuan':
            text='已预设腾讯云官方 TokenHub 地址和 Hy3。<a href="https://console.cloud.tencent.com/tokenhub/">申请 API Key</a>。使用在线推理 API Key；WorkBuddy 积分及 Token Plan 密钥不等同于此密钥。API 可能计费，免费额度以控制台为准。'
        elif kind in ('ollama','lmstudio'):
            text='已预设本机服务地址，通常无需 API Key。先在本机启动服务、加载模型，再点“获取模型列表”。'
        elif kind=='compatible':text='在高级设置中填写可信接口地址，然后填密钥并选择模型；支持其他官方或自有兼容服务。'
        else:text='已预设官方 API 地址。填入该服务商的 API Key，点击“获取模型列表”后选择模型；API 额度独立于聊天产品订阅。'
        self.provider_help.setText(text)
    def value(self):
        return ModelProfile(id=self.current.id,name=self.name.text().strip(),kind=self.kind.currentData(),base_url=self.base.text().strip().rstrip('/'),
           model=self.model.currentText().strip(),timeout=self.timeout.value(),max_output=self.maximum.value(),context_chars=self.context.value(),
           trusted_remote=self.trusted.isChecked(),stream=self.stream.isChecked(),limit_field=self.limit.currentData(),include_usage=self.usage.isChecked()).validate()
    def save(self):
        try:
            p=self.value()
            if not p.model:raise ValueError('请选择模型；可先点击“获取模型列表”')
            old=self.manager.store.profile(p.id)
            saved=self.manager.secrets.get(p.id) if old and old.endpoint_identity==p.endpoint_identity and not self.delete_key.isChecked() else ''
            if p.requires_key and not (self.key.text() or saved) and not (old and self.delete_key.isChecked()):raise ValueError('请填写此服务商的 API Key；不会自动复用 WorkBuddy 登录凭据')
            removed_key=self.delete_key.isChecked() and not self.key.text()
            self.manager.save_profile(p,self.key.text() or None,self.delete_key.isChecked())
            self.manager.select_profile(p.id);self.manager.store.set_setting('persona',self.persona.currentData());self.manager.store.set_setting('persona_strength',self.strength.value())
            self.reload(p.id);self.status.setText('已删除本机密钥，后续请求需重新填写。配置与聊天记录保留。' if removed_key else '已保存。新请求使用此配置；密钥保存在Windows凭据管理器。')
        except (ValueError,OSError) as e:self.status.setText(str(e))
    def remove(self):
        if not self.current or not self.manager.store.profile(self.current.id):self.new();return
        if QMessageBox.question(self,'删除模型配置','删除此配置及系统凭据？聊天记录保留。')!=QMessageBox.Yes:return
        try:self.manager.delete_profile(self.current.id);self.reload()
        except OSError as e:self.status.setText(str(e))
    def _test(self,models):
        if self.jobs:self.status.setText('连接测试正在进行，请稍候');return
        try:
            p=self.value();old=self.manager.store.profile(p.id)
            key=self.key.text() or (self.manager.secrets.get(p.id) if old and old.endpoint_identity==p.endpoint_identity and not self.delete_key.isChecked() else '')
            request=self.manager.probe(p,key,models);self.jobs.add(request);snapshot=p
            self.status.setText('正在异步检查所选地址… 不会发送聊天记录。')
            if models:
                def got(values):
                    try:
                        if self.value()!=snapshot:return
                    except ValueError:return
                    current=self.model.currentText();self.model.clear();self.model.addItems(values);self.model.setEditText(current or (values[0] if values else ''))
                    self.status.setText('连接成功，返回'+str(len(values))+'个模型。列表不等于模型推理已验证。')
                request.models_ready.connect(got)
            request.done.connect(lambda status,usage,error,r=request:self._test_done(r,status,error,models))
        except (ValueError,OSError) as e:self.status.setText(str(e))
    def _test_done(self,request,status,error,models):
        self.jobs.discard(request)
        try:
            current=self.value()
            if current.id!=request.profile.id or current.endpoint_identity!=request.profile.endpoint_identity:return
            if not models and current!=request.profile:return
        except ValueError:return
        if status!='complete':self.status.setText(error)
        elif not models:self.status.setText('模型已成功返回可见文字（测试输出预算16 tokens）；不保存为聊天。' if request.visible_chars else '接口已响应，但没有可见文字；思考模型可能需要更大输出预算或换普通对话模型。')
    def discover(self):self._test(True)
    def probe(self):self._test(False)
    def closeEvent(self,event):
        for job in tuple(self.jobs):job.cancel()
        super().closeEvent(event)
    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Escape:self.close()
        event.accept() # never propagate typing/custom F-keys into the pet

class ChatPanel(QDialog):
    def __init__(self,pet,manager):
        super().__init__(pet,Qt.Tool);self.pet=pet;self.manager=manager;self.cid=None;self.bubbles={};self._bubble_pool=[];self.settings=None
        self.setWindowTitle('与捷风聊天');self.setStyleSheet(AI_STYLE);self.setMinimumSize(530,430);self.resize(680,650)
        outer=QVBoxLayout(self);heading=QHBoxLayout()
        title=QLabel('Jett · 风里见');title.setObjectName('heading');heading.addWidget(title,1)
        self.config=QPushButton('模型设置');self.config.clicked.connect(pet.open_ai_settings);heading.addWidget(self.config);outer.addLayout(heading)
        mid=QHBoxLayout();outer.addLayout(mid,1);left=QVBoxLayout();mid.addLayout(left)
        self.sessions=QListWidget();self.sessions.setFixedWidth(150);left.addWidget(self.sessions,1)
        for label,callback in (('＋ 新对话',self.new),('删除对话',self.remove),('导出全部记录',self.export)):
            button=QPushButton(label);button.clicked.connect(callback);left.addWidget(button)
        right=QVBoxLayout();mid.addLayout(right,1);self.models=QComboBox();self.models.setMinimumWidth(220);right.addWidget(self.models)
        self.badge=QLabel();self.badge.setObjectName('status');self.badge.setWordWrap(True);right.addWidget(self.badge)
        self.onboarding=QPushButton('首次使用：配置 AI 模型');self.onboarding.clicked.connect(pet.open_ai_settings);right.addWidget(self.onboarding)
        self.scroll=QScrollArea();self.scroll.setWidgetResizable(True);self.scroll.viewport().setObjectName('chatViewport')
        self.scroll.viewport().setStyleSheet('QWidget#chatViewport{background:#edf3f6;}')
        self.messages_widget=QWidget();self.messages_widget.setObjectName('messages');self.messages_widget.setAttribute(Qt.WA_StyledBackground,True)
        self.messages_widget.setStyleSheet('QWidget#messages{background:#edf3f6;}')
        self.message_layout=QVBoxLayout(self.messages_widget);self.message_layout.addStretch(1)
        self.scroll.setWidget(self.messages_widget);right.addWidget(self.scroll,1)
        self.status=QLabel();self.status.setTextFormat(Qt.PlainText);self.status.setObjectName('status');self.status.setWordWrap(True);right.addWidget(self.status)
        self.input=ChatInput();right.addWidget(self.input)
        actions=QHBoxLayout();self.retry=QPushButton('重新生成');self.stop=QPushButton('停止');self.send=QPushButton('发送');self.send.setObjectName('primary')
        self.retry.clicked.connect(lambda:self.submit(True));self.stop.clicked.connect(lambda:manager.stop(self.cid));self.send.clicked.connect(self.submit);self.input.send_requested.connect(self.submit)
        for widget in (self.retry,self.stop,self.send):actions.addWidget(widget)
        right.addLayout(actions)
        self.sessions.currentRowChanged.connect(self.switch);self.models.currentIndexChanged.connect(self.select_model)
        manager.changed.connect(self.changed);manager.profiles_changed.connect(self.reload_models)
        self.reload_models();self.reload_sessions()
        geometry=manager.store.setting('chat_geometry')
        if isinstance(geometry,list) and len(geometry)==4 and all(type(v)==int for v in geometry):
            self.resize(max(530,min(geometry[2],1100)),max(430,min(geometry[3],900)));self.move(geometry[0],geometry[1])
        else:panel_position(self,pet)
        self.clamp()
    def clamp(self):
        area=QApplication.screenAt(self.pos()).availableGeometry() if QApplication.screenAt(self.pos()) else self.pet.screen().availableGeometry()
        self.resize(min(self.width(),area.width()),min(self.height(),area.height()))
        self.move(max(area.left(),min(area.right()-self.width()+1,self.x())),max(area.top(),min(area.bottom()-self.height()+1,self.y())))
    def reload_models(self):
        self.models.blockSignals(True);self.models.clear()
        for p in self.manager.store.profiles():self.models.addItem(p.name+' · '+(p.model or '未选模型'),p.id)
        self.models.setCurrentIndex(self.models.findData(self.manager.store.setting('default_profile')));self.models.blockSignals(False);self.model_badge()
    def select_model(self):
        ident=self.models.currentData()
        if ident:self.manager.select_profile(ident)
        self.model_badge()
    def model_badge(self):
        p=self.manager.selected_profile()
        self.onboarding.setVisible(p is None)
        self.badge.setText(('本机服务 · 对话发送到回环地址' if p.local else '远程服务 · 对话发送到所选 API 地址')+' · 上下文最多'+str(p.context_chars)+'字符（非精确token数）' if p else '先配置模型：云端API或本地 Ollama / LM Studio。没有内置付费密钥。')
    def reload_sessions(self):
        rows=self.manager.store.conversations()
        if not rows:self.cid=self.manager.store.create();rows=self.manager.store.conversations()
        ids=[r['id'] for r in rows];selected=self.cid if self.cid in ids else ids[0]
        self.sessions.blockSignals(True);self.sessions.clear()
        for r in rows:self.sessions.addItem(r['title'])
        self.session_ids=ids;self.sessions.setCurrentRow(ids.index(selected));self.sessions.blockSignals(False);self.cid=selected;self.refresh()
    def switch(self,row):
        if 0<=row<len(self.session_ids):self.cid=self.session_ids[row];self.refresh()
    def new(self):self.cid=self.manager.store.create();self.reload_sessions();self.input.setFocus()
    def remove(self):
        if self.cid and QMessageBox.question(self,'删除对话','删除此对话及其消息？正在生成的请求会取消。')==QMessageBox.Yes:
            self.manager.delete(self.cid);self.cid=None;self.reload_sessions()
    def export(self):
        name,_=QFileDialog.getSaveFileName(self,'导出本地聊天记录','','JSON (*.json)')
        if name:
            try:self.manager.store.export(name);self.status.setText('已导出本地记录；文件含私人聊天，请自行保管。')
            except OSError:self.status.setText('导出失败，请检查路径与写入权限')
    def submit(self,regenerate=False):
        if self.manager.selected_profile() is None:
            self.status.setText('先选择服务商、填写 API Key 并保存模型；当前输入会保留。')
            self.pet.open_ai_settings();return
        try:
            self.manager.send(self.cid,self.input.toPlainText(),bool(regenerate))
            if not regenerate:self.input.clear()
            self.reload_sessions()
        except (ValueError,OSError) as e:self.status.setText(str(e))
    def changed(self,cid):
        if cid==self.cid and self.isVisible():self.refresh()
    def refresh(self):
        rows=[r for r in self.manager.store.messages(self.cid,120) if r['status']!='superseded']
        ids={r['id'] for r in rows}
        for key in list(self.bubbles):
            if key not in ids:
                widget=self.bubbles.pop(key);self.message_layout.removeWidget(widget);widget.hide()
                if len(self._bubble_pool)<4:self._bubble_pool.append(widget)
                else:widget.deleteLater()
        bar=self.scroll.verticalScrollBar();follow=bar.maximum()-bar.value()<40
        for row in rows:
            if row['id'] not in self.bubbles:
                if self._bubble_pool:
                    bubble=self._bubble_pool.pop();bubble.set_row(row)
                else:bubble=MessageBubble(row)
                self.bubbles[row['id']]=bubble;self.message_layout.insertWidget(self.message_layout.count()-1,bubble);bubble.show()
            else:self.bubbles[row['id']].set_row(row)
        if follow:QTimer.singleShot(0,lambda:bar.setValue(bar.maximum()))
        active=self.manager.active.get(self.cid)
        self.send.setEnabled(not active);self.retry.setEnabled(not active and any(r['role']=='user' for r in rows));self.stop.setEnabled(bool(active))
        if active:self.status.setText('生成中 · '+active.profile.name+' / '+active.profile.model+'（关闭窗口后继续，可随时停止）')
        elif rows:self.status.setText(rows[-1].get('error') or '已就绪 · 记录保存在本地')
        else:self.status.setText('你好，我在。先选好模型，再聊聊今天想做什么。')
    def showEvent(self,event):super().showEvent(event);self.clamp();self.refresh();self.input.setFocus()
    def hideEvent(self,event):
        if not self.manager.closing:self.manager.store.set_setting('chat_geometry',[self.x(),self.y(),self.width(),self.height()])
        super().hideEvent(event)
    def closeEvent(self,event):self.hide();event.ignore()
    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Escape:self.hide()
        event.accept()
