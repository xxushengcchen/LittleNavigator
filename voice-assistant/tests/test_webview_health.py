"""原生窗口恢复与退出回归。默认回归不要求 Windows 桌面会话。"""
import json
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.desktop import OverlayController, build_close_handler
from app.webview_health import WebViewHealth, _script_runner


@pytest.mark.parametrize("result,parse_json,expected", [
    ('{"test":1}', True, {"test": 1}),
    ('{"test":1}', False, '{"test":1}'),
    ("听清楚了", True, "听清楚了"),
    (None, True, None),
    (True, True, True),
])
def test_webview_script_runner_handles_fault_then_recovery(
        monkeypatch, result, parse_json, expected):
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(Action=lambda f: f))
    view = Mock(InvokeRequired=True, IsDisposed=False)
    view.BeginInvoke.side_effect = lambda action: action()
    task = view.ExecuteScriptAsync.return_value
    task.Wait.side_effect = [False, RuntimeError("renderer gone"), True]
    task.Result = json.dumps(result)
    run = _script_runner(view)
    assert run("test()", parse_json) is None
    task.Wait.assert_called_once_with(2000)
    assert run("test()", parse_json) is None
    assert run("test()", parse_json) == expected
    view.InvokeRequired = False
    assert run("test()", parse_json) is None
    assert task.Wait.call_count == 3


def test_expired_ui_dispatch_never_executes_a_late_script(monkeypatch):
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(Action=lambda f: f))
    view = Mock(InvokeRequired=True, IsDisposed=False)
    monkeypatch.setattr(threading.Event, "wait", lambda event, timeout: False)
    assert _script_runner(view)("test()", False) is None
    view.BeginInvoke.call_args.args[0]()
    view.ExecuteScriptAsync.assert_not_called()


@pytest.fixture
def desktop():
    window = Mock(title="测试窗口", original_url="http://127.0.0.1:4567/")
    window.real_url = window.original_url
    window.events.loaded = threading.Event()
    window.events.loaded.set()
    service = SimpleNamespace(quit_requested=False)
    health = WebViewHealth(window, service, log=Mock())
    health._core = window.native.webview.CoreWebView2
    health._timer = Mock()
    health._deadline = float("inf")
    return window, service, health


@pytest.mark.parametrize("loaded,waited,result,quits", [
    (False, True, "true", True),
    (True, False, "true", True),
    (True, True, "false", True),
    (True, True, "null", True),
    (True, True, "true", False),
])
def test_native_close_waits_only_for_positive_ack(
        desktop, monkeypatch, loaded, waited, result, quits):
    window, service, health = desktop
    if not loaded:
        window.events.loaded.clear()
    task = health._core.ExecuteScriptAsync.return_value
    task.Wait.return_value = waited
    task.Result = result
    # 让等待线程确定性执行，避免用 sleep 猜测回调时序。
    monkeypatch.setattr(threading.Thread, "start", threading.Thread.run)
    close = build_close_handler(window, service, log=Mock())
    assert close() is False
    assert service.quit_requested is quits
    if loaded:
        task.Wait.assert_called_once_with(1500)
    else:
        health._core.ExecuteScriptAsync.assert_not_called()
    window.evaluate_js.assert_not_called()
    window.hide.assert_not_called()
    service.quit_requested = True
    assert close() is True


def test_repeated_close_while_js_busy_or_disposed(desktop, monkeypatch):
    window, service, health = desktop
    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    close = build_close_handler(window, service, log=Mock())
    assert close() is False and not service.quit_requested
    assert close() is False and service.quit_requested
    health._core.ExecuteScriptAsync.assert_called_once()
    service.quit_requested = False
    health._core.ExecuteScriptAsync.side_effect = RuntimeError("disposed")
    assert build_close_handler(window, service, log=Mock())() is False
    assert service.quit_requested


def test_broken_renderer_renavigates_only_its_own_url(desktop):
    window, service, health = desktop
    core = health._core
    health._failed(core, SimpleNamespace(ProcessFailedKind="RenderProcessExited"))
    core.Navigate.assert_not_called()
    health._tick()
    core.Navigate.assert_called_once_with(window.real_url)
    assert not window.events.loaded.is_set()
    assert not service.quit_requested
    core.ExecuteScriptAsync.return_value = SimpleNamespace(IsCompleted=True, Result="true")
    health._navigated(core, SimpleNamespace(IsSuccess=True))
    health._tick()
    health._timer.Stop.assert_not_called()
    window.events.loaded.set()
    health._tick()
    health._timer.Stop.assert_called_once()


@pytest.mark.parametrize("failure", ["BrowserProcessExited", "RenderProcessUnresponsive"])
def test_crashed_control_replaced_without_restarting_service(desktop, failure):
    window, service, health = desktop

    class Backend:
        def __init__(self, form, view_window, folder):
            assert form is window.native and view_window is window
            self.user_data_folder = folder
            self.webview = Mock()
            self.webview.CoreWebView2 = None
            self.webview.CoreWebView2InitializationCompleted = []

    form = window.native
    old = Backend(form, window, "private")
    form.browser = old
    form.webview = old.webview
    health._observe = Mock()
    core = health._core
    health._failed(core, SimpleNamespace(ProcessFailedKind="RenderProcessExited"))
    health._failed(core, SimpleNamespace(ProcessFailedKind=failure))
    old.webview.Dispose.assert_not_called()
    health._tick()
    old.webview.Dispose.assert_called_once()
    assert form.browser is not old and form.webview is form.browser.webview
    assert form.browser.user_data_folder == "private"
    assert not service.quit_requested
    health._observe.assert_called_once()
    health._failed(core, SimpleNamespace(ProcessFailedKind=failure))
    assert not health._reason  # 已销毁控件的晚到通知无效


def test_faults_while_quitting_and_unrelated_processes_do_not_reload(desktop):
    _, service, health = desktop
    health._failed(health._core, SimpleNamespace(ProcessFailedKind="GpuProcessExited"))
    service.quit_requested = True
    health._failed(health._core, SimpleNamespace(ProcessFailedKind="BrowserProcessExited"))
    health._navigated(health._core, SimpleNamespace(IsSuccess=False))
    assert not health._reason
    health._timer.Start.assert_not_called()


def test_only_this_windows_pinned_document_can_use_bridge(desktop):
    window, _, health = desktop
    view, backend = window.native.webview, window.native.browser
    view.Source = window.original_url + "#dash"
    for number, url in enumerate(("about:blank", window.original_url + "overlay",
                                  window.original_url + "?next=", "http://127.0.0.1:4568/",
                                  "https://example.invalid/")):
        nav = SimpleNamespace(Uri=url, NavigationId=number, Cancel=False)
        health._starting(view, nav)
        assert nav.Cancel
        health._navigated(health._core, SimpleNamespace(NavigationId=number, IsSuccess=False))
        assert not health._reason
        health._message(view, SimpleNamespace(Source=url))
    health._message(Mock(), SimpleNamespace(Source=view.Source))
    backend.on_script_notify.assert_not_called()
    health._message(view, SimpleNamespace(Source=view.Source))
    backend.on_script_notify.assert_called_once()
    health._bridge(view, SimpleNamespace(IsSuccess=False))
    backend.on_navigation_completed.assert_not_called()
    health._bridge(view, SimpleNamespace(IsSuccess=True))
    backend.on_navigation_completed.assert_called_once()


def test_only_user_initiated_project_release_opens_external_browser(desktop, monkeypatch):
    window, _, health = desktop
    health._core.Source = window.original_url
    monkeypatch.setattr(threading.Thread, "start", threading.Thread.run)
    opened = []
    monkeypatch.setattr("app.webview_health.webbrowser.open", opened.append)
    releases = "https://github.com/xxushengcchen/LittleNavigator/releases/"
    for target in ("latest", "tag/v2.1.0", "../issues", "latest?data=0", "tag/v2.1.0#x"):
        args = SimpleNamespace(Uri=releases + target, IsUserInitiated=True, Handled=False)
        health._new_window(health._core, args)
        assert args.Handled
    args = SimpleNamespace(Uri=releases + "latest", IsUserInitiated=False)
    health._new_window(health._core, args)
    args.IsUserInitiated = True
    health.overlay = True
    health._new_window(health._core, args)
    assert opened == [releases + "latest", releases + "tag/v2.1.0"]


@pytest.mark.parametrize("retry", [True, False])
def test_exhausted_recovery_offers_native_retry_or_quit(desktop, monkeypatch, retry):
    _, service, health = desktop
    forms = Mock()
    forms.MessageBox.Show.return_value = forms.DialogResult.Retry if retry else object()
    monkeypatch.setitem(sys.modules, "System.Windows.Forms", forms)
    health._attempts = [1, 2]
    health._pause()
    assert service.quit_requested is not retry
    assert health._paused is not retry
    assert health._rebuild is retry
    if retry:
        assert not health._attempts


@pytest.mark.parametrize("overlay", [False, True])
def test_blank_page_recovery_stops_after_two_retries(desktop, overlay):
    window, service, health = desktop
    health.overlay = overlay
    health._pause = Mock()
    core = health._core
    core.ExecuteScriptAsync.return_value = SimpleNamespace(IsCompleted=True, Result="false")
    for _ in range(3):
        health._navigated(core, SimpleNamespace(IsSuccess=True))
        health._tick()
        health._tick()
    assert ("ov-card" if overlay else "ira-app") in core.ExecuteScriptAsync.call_args.args[0]
    assert core.Navigate.call_count == 2
    health._pause.assert_called_once()
    assert not service.quit_requested


def test_timeout_escalates_without_waiting_for_absent_javascript(desktop):
    _, _, health = desktop
    health._probe = SimpleNamespace(IsCompleted=False)
    health._deadline = 0
    health._tick()
    assert health._reason and health._rebuild


def test_overlay_reload_keeps_disabled_window_hidden_and_layout_editable(desktop):
    window, _, _ = desktop
    controller = OverlayController(window, {})
    controller._force_transparent = Mock()
    controller._push_layout_mode = Mock()
    controller.page_loaded()
    window.hide.assert_called_once()
    controller._visible = True
    controller._layout_mode = True
    controller.page_loaded()
    window.hide.assert_called_once()
    controller._push_layout_mode.assert_called_once_with(True)
