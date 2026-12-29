"""WebView2 的故障恢复。所有原生操作都在 WinForms UI 线程执行。"""
from __future__ import annotations

import json
import re
import threading
import time
import webbrowser


def _script_runner(view):
    """给当前 WebView2 控件提供与 pywebview 相同的返回格式和有限等待。

    pywebview 6.2.1 的 EdgeChrome.evaluate_js 依赖成功回调释放信号量。
    进程在 JS 桥初始化中退出时，回调可能永远不来，旧线程会一直占有
    Window._expose_lock，连重建后的新控件也无法注册窗口操作。
    """
    from System import Action

    def evaluate_js(script, parse_json):
        ready = threading.Event()
        task = None

        def execute():
            nonlocal task
            try:
                if not ready.is_set() and not view.IsDisposed:
                    task = view.ExecuteScriptAsync(script)
            except Exception:
                # 导航切换或控件已经关闭。异常不能逸出到 CLR。
                pass
            finally:
                ready.set()

        try:
            if not view.InvokeRequired:    # 禁止在 UI 线程等待自己的回调
                return None
            view.BeginInvoke(Action(execute))
            if not ready.wait(1.5):
                ready.set()                # 过期后不再执行这条脚本
                return None
            if task is None or not task.Wait(2000):
                return None
            result = json.loads(task.Result)
        except Exception:                  # .NET 任务被取消或故障
            return None
        if parse_json and isinstance(result, str):
            try:
                return json.loads(result)
            except ValueError:
                pass
        return result

    return evaluate_js


class WebViewHealth:
    """每个窗口独立恢复，不重启遥测、语音和本机服务。

    两个窗口共享浏览器进程。渲染器退出可重新导航，浏览器进程退出则
    所有受影响的 WebView2 控件均已失效，需要逐个重新创建。
    """

    def __init__(self, window, service, *, overlay=False, interactive=True, log=print):
        self.window = window
        self._document = window.original_url
        self.service = service
        self.overlay = overlay
        self.interactive = interactive
        self.log = log
        self._timer = None
        self._core = None
        self._probe = None
        self._reason = ""
        self._rebuild = False
        self._attempts = []
        self._paused = False
        self._cancelled = None

    def start(self):
        # pywebview 6.2.1 在 WinForms 线程同步发出 before_show，此时控件
        # 已经创建，但 WebView2 的异步初始化未必完成。
        native = self.window.native
        if not hasattr(getattr(native, "webview", None), "CoreWebView2"):
            return
        from System.Windows.Forms import Timer
        self._timer = Timer()
        self._timer.Interval = 250
        self._timer.Tick += self._tick
        native.FormClosed += self._stop
        self._observe()

    def _stop(self, *_):
        self._paused = True
        self._timer.Stop()
        self._timer.Dispose()

    def _observe(self):
        view = self.window.native.webview
        backend = self.window.native.browser
        # 仅替换本窗口后端实例的执行器，不修改第三方库或全局类。
        backend.evaluate_js = _script_runner(view)
        # 原生桥只交给启动时确定的本机文档。错误页、跨窗口导航、旧控件
        # 的晚到事件不能注册或调用窗口操作。
        view.NavigationStarting += self._starting
        view.NavigationCompleted -= backend.on_navigation_completed
        view.NavigationCompleted += self._bridge
        view.WebMessageReceived -= backend.on_script_notify
        view.WebMessageReceived += self._message
        self._cancelled = None
        self._deadline = time.monotonic() + 15
        self._timer.Start()
        if view.CoreWebView2 is None:
            view.CoreWebView2InitializationCompleted += self._initialized
        else:
            self._connect(view.CoreWebView2)

    def _initialized(self, sender, args):
        if self._paused or sender != self.window.native.webview:
            return
        try:
            if not args.IsSuccess:
                self._schedule("初始化失败", rebuild=True)
                return
            self._connect(sender.CoreWebView2)
        except Exception as exc:  # 不让异常穿过 pythonnet 回调
            self._schedule(type(exc).__name__, rebuild=True)

    def _connect(self, core):
        self._core = core
        core.NewWindowRequested -= self.window.native.browser.on_new_window_request
        core.NewWindowRequested += self._new_window
        core.FrameNavigationStarting += self._block_frame
        core.ProcessFailed += self._failed
        core.NavigationCompleted += self._navigated

    def _trusted(self, uri):
        return str(uri).partition("#")[0] == self._document

    def _starting(self, sender, args):
        if sender != self.window.native.webview or not self._trusted(args.Uri):
            args.Cancel = True
            self._cancelled = args.NavigationId

    @staticmethod
    def _block_frame(_sender, args):
        args.Cancel = True

    def _bridge(self, sender, args):
        try:
            if (args.IsSuccess and not self._paused and not self.service.quit_requested
                    and sender == self.window.native.webview and self._trusted(sender.Source)):
                self.window.native.browser.on_navigation_completed(sender, args)
        except Exception as exc:
            self._schedule(type(exc).__name__, rebuild=True)

    def _message(self, sender, args):
        try:
            if (not self._paused and not self.service.quit_requested
                    and sender == self.window.native.webview
                    and self._trusted(args.Source) and self._trusted(sender.Source)):
                self.window.native.browser.on_script_notify(sender, args)
        except Exception as exc:
            self.log(f"[WebView2] 窗口消息已忽略：{type(exc).__name__}")

    def _new_window(self, sender, args):
        args.Handled = True
        if self.overlay or self._paused or sender != self._core or self.service.quit_requested:
            return
        try:
            uri = str(args.Uri)
            if (args.IsUserInitiated and self._trusted(sender.Source) and re.fullmatch(
                    r"https://github\.com/xxushengcchen/LittleNavigator/releases/"
                    r"(?:latest|tag/v[0-9]+\.[0-9]+\.[0-9]+)", uri)):
                threading.Thread(target=webbrowser.open, args=(uri,), daemon=True).start()
        except Exception as exc:
            self.log(f"[WebView2] 无法打开发布页：{type(exc).__name__}")

    def _failed(self, sender, args):
        if sender != self._core or self._paused:
            return
        kind = str(args.ProcessFailedKind)
        if kind in ("BrowserProcessExited", "RenderProcessUnresponsive"):
            self._schedule(kind, rebuild=True)
        elif kind == "RenderProcessExited":
            self._schedule(kind)
        # GPU 等辅助进程退出由运行时自行处理，不清空用户未保存的表单。

    def _navigated(self, sender, args):
        if self._paused or sender != self._core or self.service.quit_requested:
            return
        try:
            if self._cancelled is not None and args.NavigationId == self._cancelled:
                self._cancelled = None
                return
            if not args.IsSuccess:
                self._schedule("导航失败")
                return
            # loaded 事件也可能来自空白页或 Edge 错误页。核对实际 DOM 与脚本。
            probe = ("!!(document.getElementById('ov-card') && "
                     "typeof window.ovSetLayoutMode === 'function')" if self.overlay else
                     "!!(document.getElementById('ira-app') && "
                     "typeof window.__lnClosePrompt === 'function')")
            self._probe = sender.ExecuteScriptAsync(probe)
            self._deadline = time.monotonic() + 5
            self._timer.Start()
        except Exception as exc:
            self._schedule(type(exc).__name__, rebuild=True)

    def _schedule(self, reason, *, rebuild=False):
        if self._paused or self.service.quit_requested:
            return
        # 不能在 ProcessFailed 回调内销毁发送事件的控件。等下一次消息循环，
        # 同一轮的多次失败合并，优先执行控件重建。
        self._reason = reason
        self._rebuild |= rebuild
        self._timer.Start()

    def _tick(self, *_):
        if self.service.quit_requested or self._paused:
            self._timer.Stop()
            return
        try:
            if self._reason:
                self._recover()
            elif self._probe is not None and self._probe.IsCompleted:
                if self._probe.Result != "true":
                    self._probe = None
                    self._schedule("页面内容缺失")
                elif self.window.events.loaded.is_set():
                    self._probe = None
                    self._timer.Stop()   # 正常使用时不轮询页面
                elif time.monotonic() >= self._deadline:
                    self._schedule("窗口操作初始化超时", rebuild=True)
            elif time.monotonic() >= self._deadline:
                self._schedule("页面加载超时", rebuild=True)
        except Exception as exc:
            self._schedule(type(exc).__name__, rebuild=True)

    def _recover(self):
        reason, self._reason = self._reason, ""
        rebuild, self._rebuild = self._rebuild, False
        now = time.monotonic()
        self._attempts = [t for t in self._attempts if now - t < 60]
        if len(self._attempts) >= 2:
            self._pause()
            return
        self._attempts.append(now)
        self._probe = None
        self._deadline = now + 15
        action = "重建控件" if rebuild else "重新加载"
        self.log(f"[WebView2] {self.window.title} {reason}，{action}")
        self.window.events.loaded.clear()
        if not rebuild:
            # 只回到启动时确定的本机地址，不能重载未知页面。
            self._core.Navigate(self._document)
            return
        self._core = None
        native = self.window.native
        self.window.real_url = self._document
        # 复用当前 pywebview WinForms 后端的构造器，保留原窗体、窗口句柄、
        # JS 绑定与私有用户目录。后端实例是 WinForms 各操作的委派目标。
        old = native.browser
        old.webview.Dispose()
        browser = type(old)(native, self.window, old.user_data_folder)
        native.browser = browser
        native.webview = browser.webview
        self._observe()

    def _pause(self):
        self._timer.Stop()
        self._paused = True
        self.log(f"[WebView2] {self.window.title} 连续恢复失败，停止自动重试")
        if self.overlay:
            self.window.native.Hide()
            return
        if not self.interactive:
            self.service.quit_requested = True
            return
        from System.Windows.Forms import MessageBox, MessageBoxButtons, DialogResult
        answer = MessageBox.Show(self.window.native,
                                 "主窗口连续加载失败。重试可重新加载界面，取消将退出程序。",
                                 self.window.title, MessageBoxButtons.RetryCancel)
        if answer == DialogResult.Retry:
            self._attempts.clear()
            self._paused = False
            self._schedule("用户重试", rebuild=True)
        else:
            self.service.quit_requested = True
