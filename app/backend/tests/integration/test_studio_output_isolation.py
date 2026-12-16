"""回归：测试宿主的受控 provider 只在作用域内生效，退出后恢复。

混跑（integration + unit）时，若受控 provider 泄漏到全局，`tests/unit` 里
依赖真实 provider 的用例会失败。这里固定“作用域内安装、结束后恢复”的契约。
"""

from services import studio_output
from testing import studio_app


async def test_controlled_provider_active_inside_client_scope(client):
    """client 作用域内使用受控 provider，故障注入与调用记录才可用。"""
    assert isinstance(studio_output.get_provider(), studio_app.ControlledProvider)


def test_controlled_provider_restores_previous_value():
    """上下文管理器退出后必须恢复进入前的 provider（不依赖默认值）。"""
    previous = studio_output._provider
    with studio_app.controlled_provider() as controlled:
        assert studio_output.get_provider() is controlled
        assert isinstance(controlled, studio_app.ControlledProvider)
    assert studio_output._provider is previous


def test_importing_test_host_does_not_install_controlled_provider():
    """导入测试宿主不代表安装：provider 解析不受导入影响。"""
    import testing.studio_app  # noqa: F401 - 导入本身不得有副作用

    assert not isinstance(studio_output.get_provider(), studio_app.ControlledProvider)
