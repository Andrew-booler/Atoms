"""测试套件根配置。

测试宿主 testing/studio_app.py 在模块导入时读取 DATABASE_URL（见其第 16 行）。
单元测试不连接数据库，仅需该变量存在即可导入；接口集成测试在 integration/conftest.py
中覆盖为真实 PostgreSQL 连接并探测可用性。默认值指向本机常见开发库，可用环境变量覆盖。

测试临时目录统一由 testing/temp_workspace.py 管理（约定见
docs/工程规范/测试组织与覆盖.md §9）：本文件负责把「所有测试共用的临时根」收敛到
单一目录，并在会话结束时整体永久删除。
"""
import os

import pytest

from testing import temp_workspace as tmpws

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/postgres",
)
# 认证测试统一注入固定密钥；生产环境缺失该变量会在启动阶段直接报错。
os.environ.setdefault("APP_AUTH_SECRET", "test-auth-secret")
# Phase 19：常规测试不启动真实浏览器；验收门禁专项用例显式开启并注入 fake runner。
os.environ.setdefault("STUDIO_ACCEPTANCE_MODE", "off")
# 沙箱工作区收敛到会话临时根（原先落在 %TEMP%/atoms_sandbox*，散落且不进统一清理）。
os.environ.setdefault("SANDBOX_ROOT", str(tmpws.session_subdir("sandbox")))
# 空 Git 模板：git init 不再写 13 个 hooks/*.sample，单仓条目从 42 降到 24。
# 产品约定 core.hooksPath 已指向不存在的路径，去掉模板钩子不改变任何行为。
os.environ.setdefault("GIT_TEMPLATE_DIR", str(tmpws.git_template_dir()))


@pytest.fixture(scope="session", autouse=True)
def atoms_test_tmp_root():
    """会话结束整体永久删除本会话的临时根（失败抛出，不静默）。"""
    yield
    tmpws.cleanup_session()
