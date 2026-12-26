# -*- mode: python ; coding: utf-8 -*-
"""捷易理（Jeily）打包脚本 —— 文件夹版（onedir）。

不再压成单文件：dist\\Jeily\\ 里是 Jeily.exe + _internal\\（Qt 的 dll、各模块的
.pyc 都在里面），启动时只按需加载用到的模块（书桌面板、任务栏小方块、配置面板、
自检开关都是第一次用到才 import）。好处是启动快、杀毒软件不容易误报、改一个小
模块不用整包重打；坏处是安装位置得留一个文件夹（整个文件夹一起拷走就能跑）。
"""

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('assets', 'assets')],
    hiddenimports=[
        'desk_config',
        'deskbook',
        'desk_dnd',
        'desk_icons',
        'hotkey',
        'icon_layout',
        'main',
        'prefs',
        'selftest',
        'service',
        'shell_menu',
        'taskbar_pin',
        'ui_bits',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'PIL', 'numpy', 'pytest', 'setuptools', 'pip'],
    noarchive=True,      # 各模块单独落成文件，按需加载
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Jeily',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Jeily',
)
