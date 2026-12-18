# -*- coding: utf-8 -*-
"""测试共享 fixtures。

sse_starlette 的 AppStatus.should_exit_event 是包级共享 Event，会被第一个
SSE 流测试绑定到当时的事件循环；后续测试换了事件循环再等它就会报
"is bound to a different event loop"。这里在每个测试前后把它重置为 None，
让每条 SSE 流在当前循环里各自新建。
"""
import pytest
from sse_starlette.sse import AppStatus


@pytest.fixture(autouse=True)
def _reset_sse_app_status():
    if hasattr(AppStatus, "should_exit_event"):
        AppStatus.should_exit_event = None
    yield
    if hasattr(AppStatus, "should_exit_event"):
        AppStatus.should_exit_event = None
