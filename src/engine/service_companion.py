"""A new service layer; phase-one animation, interaction and pocket code stay unchanged."""
import math
import time
from PySide6.QtCore import QTimer
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QApplication
from .companion import Companion
from .legacy_runtime import PetMenu
from .service_store import ServiceStore
from .service_controller import ServiceController

class ServiceCompanion(Companion):
    def __init__(self, cfg, sheets, asset_dir, store):
        super().__init__(cfg, sheets, asset_dir, store)
        service_store=ServiceStore(cfg.pet_dir/'.companion'/'services.sqlite3')
        service_store.seed_public_cache(self.asset_dir.parents[1]/'initial-cache.sqlite3')
        self.services = ServiceController(self,service_store)
        self._service_panel = None
        self._thermal_until = 0
        self._thermal_mode = ''
        self._thermal_cache = {}
        if self._tray:
            self._tray.contextMenu().addAction('机会雷达', lambda:self.open_service('机会雷达'))
            self._tray.contextMenu().addAction('天气精灵', lambda:self.open_service('天气精灵'))
        if self.services.store.warning:
            QTimer.singleShot(1800, lambda:self.show_message('Jett',self.services.store.warning))

    def open_service(self, page='机会雷达'):
        from .service_ui import ServicePanel
        if self._service_panel is None:
            self._service_panel = ServicePanel(self)
        self._service_panel.navigate(page)
        self._service_panel.show()
        self._service_panel.raise_()
        if page=='天气精灵':
            from .weather_service import weather_key
            cached=self.services.store.cache(weather_key(self.services.prefs['city']))
            if cached['payload'] and not cached['error'] and time.time()-cached['fetched']<3600:self.weather_feedback(cached['payload'])
            else:self.play('curious',3)
        else:self.play('book' if page in ('英语搭子','番茄钟','每日知识') else 'phone',3)

    def _show_menu(self, pos):
        if not hasattr(self,'services'):
            return super()._show_menu(pos)
        menu = PetMenu(self)
        menu.setStyleSheet('QMenu{background:#f7fafb;color:#223c49;border:1px solid #dce5e8;padding:6px;}QMenu::item{padding:8px 18px;}QMenu::item:selected{background:#dceee9;}')
        menu.addAction('Jett · '+self.mood.name).setEnabled(False)
        for name in ('机会雷达','天气精灵','英语搭子'):
            menu.addAction(name,lambda checked=False,page=name:self.open_service(page))
        tools = menu.addMenu('学习与效率')
        for name in ('番茄钟','待办提醒','随手记录','每日知识','快捷入口'):
            tools.addAction(name,lambda checked=False,page=name:self.open_service(page))
        menu.addAction('神秘口袋 / 收藏 / 历史',self.open_pocket)
        settings = menu.addMenu('设置')
        settings.addAction('信息服务与通知',lambda:self.open_service('服务设置'))
        settings.addAction('角色外观与互动',self.open_settings)
        menu.addAction('角色动作与原有功能',lambda:super(ServiceCompanion,self)._show_menu(pos))
        menu.addSeparator()
        menu.addAction('隐藏到托盘',self._hide_to_tray)
        menu.addAction('退出',QApplication.instance().quit)
        menu.exec(pos)

    def _idle_action(self):
        if hasattr(self,'services') and self.services.focus_active:
            self.play('book',30)
            self._schedule_companion_idle()
        else:
            super()._idle_action()

    def weather_feedback(self, payload):
        if not self.services.prefs['weather_motion'] or self._dragging or self._motion or self.services.focus_active:
            return
        from .weather_service import weather_action
        action, mode = weather_action(payload)
        self._thermal_mode, self._thermal_until = mode, time.monotonic()+6
        self.play(action,6)

    def _current_pix(self, now):
        pix, key = super()._current_pix(now)
        if (getattr(self,'_thermal_mode','')=='cold' and now<self._thermal_until and
                self._action=='surprised' and self.store.prefs['skin']=='companion'):
            phase = int(now*14)%4
            cache_key = (pix.cacheKey(),phase)
            if cache_key not in self._thermal_cache:
                transformed = pix.transformed(QTransform().rotate((-.8,.4,.8,-.4)[phase]))
                if len(self._thermal_cache)>24:
                    self._thermal_cache.clear()
                self._thermal_cache[cache_key]=transformed
            return self._thermal_cache[cache_key], ('weather-cold',phase)
        return pix,key

    def _hide_panels(self):
        super()._hide_panels()
        panel = getattr(self,'_service_panel',None)
        if panel:
            panel.hide()
