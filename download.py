import sys
import os
import subprocess
import importlib.util

# 获取 Blender 内置 Python
def get_blender_python_exe():
    return os.path.join(sys.prefix, "bin", "python.exe")

# 检查库是否已安装
def is_package_installed(import_name):
    try:
        __import__(import_name)
        return True
    except ImportError:
        return False

# 新开 CMD 安装
def install_package(python_exe, package):
    cmd = f'"{python_exe}" -m pip install {package}'
    subprocess.Popen(cmd, shell=True, creationflags=subprocess.CREATE_NEW_CONSOLE)

# 主逻辑：检查 + 安装
def check_and_install_dependencies():
    python_exe = get_blender_python_exe()
    if not os.path.exists(python_exe):
        return "❌ 错误：找不到 Blender Python"

    packages = [
        ("flask", "Flask"),
        ("websockets", "websockets")
    ]

    installed_count = 0
    need_install = []

    for imp_name, install_name in packages:
        if is_package_installed(imp_name):
            installed_count += 1
        else:
            need_install.append((imp_name, install_name))

    # 安装未安装的库
    for imp_name, install_name in need_install:
        install_package(python_exe, install_name)

    # ========== 安装完成提示逻辑 ==========
    if len(need_install) == 0:
        return "✅ 所有依赖已安装，无需重复安装"
    else:
        return "✅ 依赖安装已启动，请等待CMD窗口执行完成"