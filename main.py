"""
FastAPI 应用入口点
支持通过 uvicorn main:app 命令启动

此文件作为 uvicorn 的入口点，从 src.web_ui 导入 FastAPI 应用实例。
这样可以支持标准的生产部署方式：uvicorn main:app --host 0.0.0.0 --port 8090

同时保留原有的启动方式：python src/web_ui.py
"""
import sys
from pathlib import Path

# 确保项目根目录在 Python 路径中
# 这样可以确保无论从哪个目录启动 uvicorn，导入都能正常工作
project_root = Path(__file__).resolve().parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

# 从 src.web_ui 导入 FastAPI 应用实例
# 这个导入会触发 src.web_ui 中的全局初始化代码
from src.web_ui import app

# 导出 app，供 uvicorn 使用
# uvicorn 会查找模块中的 'app' 变量
__all__ = ["app"]

