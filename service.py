# -*- coding: utf-8 -*-
"""捷易理（Jeily）守护服务：纯 ctypes，不依赖 pywin32。

以 LocalSystem 身份常驻，每 5 秒看一眼当前登录的交互式会话里有没有 Jeily.exe；
没有就用该用户的 token 在 winsta0\\default 上把它拉起来 —— 开机自启就是靠这个，
比注册表 Run 稳：不撞开机竞态，被管家/清理工具杀掉也能自己回来。

用户从托盘点「退出」时写一个 pause 标记，服务同一开机周期内闭嘴（下次开机或
手动打开时清零）。
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

SERVICE_NAME = "JeilyService"
SERVICE_DISPLAY = "捷易理 桌面面板守护"
SERVICE_DESC = "捷易理：开机或在当前用户会话被结束后自动拉起桌面面板，轮询 5 秒"
POLL_SECONDS = 5
GUI_EXE = "Jeily.exe"

if os.name == "nt":
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
else:  # 非 Windows 当空壳
    wintypes = None
    advapi32 = kernel32 = wtsapi32 = userenv = None


# ---------------------------------------------------------------- 常量

SC_MANAGER_CONNECT = 0x0001
SC_MANAGER_CREATE_SERVICE = 0x0002
SERVICE_QUERY_STATUS = 0x0004
SERVICE_ALL_ACCESS = 0xF01FF
SERVICE_WIN32_OWN_PROCESS = 0x10
SERVICE_AUTO_START = 0x2
SERVICE_ERROR_NORMAL = 0x1
SERVICE_CONTROL_STOP = 0x1
SERVICE_CONTROL_INTERROGATE = 0x4
SERVICE_CONTROL_SHUTDOWN = 0x5
SERVICE_STOPPED = 0x1
SERVICE_START_PENDING = 0x2
SERVICE_STOP_PENDING = 0x3
SERVICE_RUNNING = 0x4
SERVICE_ACCEPT_STOP = 0x1
SERVICE_ACCEPT_SHUTDOWN = 0x4
CREATE_UNICODE_ENVIRONMENT = 0x00000400
SC_STATUS_PROCESS_INFO = 0
WTS_CURRENT_SERVER_HANDLE = 0
WTSActive = 0
TH32CS_SNAPPROCESS = 0x00000002


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def log(msg: str) -> None:
    """服务没有控制台，全写文件。"""
    try:
        path = app_dir() / "service.log"
        if path.exists() and path.stat().st_size > 512 * 1024:
            path.replace(path.with_name("service.old.log"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 暂停标记

def _boot_time() -> float:
    return time.time() - kernel32.GetTickCount64() / 1000.0


def pause_path() -> Path:
    return app_dir() / ".service_pause"


def set_pause() -> None:
    """用户主动退出面板：同一开机周期内别拉起。"""
    try:
        pause_path().write_text(
            json.dumps({"boot": round(_boot_time(), 1)}), encoding="utf-8"
        )
    except Exception:
        pass


def clear_pause() -> None:
    try:
        if pause_path().exists():
            pause_path().unlink()
    except Exception:
        pass


def paused() -> bool:
    try:
        data = json.loads(pause_path().read_text("utf-8"))
        return abs(float(data.get("boot", 0)) - _boot_time()) < 120
    except Exception:
        return False


# ---------------------------------------------------------------- 结构体

if os.name == "nt":
    class SERVICE_STATUS(ctypes.Structure):
        _fields_ = [
            ("dwServiceType", wintypes.DWORD),
            ("dwCurrentState", wintypes.DWORD),
            ("dwControlsAccepted", wintypes.DWORD),
            ("dwWin32ExitCode", wintypes.DWORD),
            ("dwServiceSpecificExitCode", wintypes.DWORD),
            ("dwCheckPoint", wintypes.DWORD),
            ("dwWaitHint", wintypes.DWORD),
        ]

    class SERVICE_STATUS_PROCESS(ctypes.Structure):
        _fields_ = [
            ("dwServiceType", wintypes.DWORD),
            ("dwCurrentState", wintypes.DWORD),
            ("dwControlsAccepted", wintypes.DWORD),
            ("dwWin32ExitCode", wintypes.DWORD),
            ("dwServiceSpecificExitCode", wintypes.DWORD),
            ("dwCheckPoint", wintypes.DWORD),
            ("dwWaitHint", wintypes.DWORD),
            ("dwProcessId", wintypes.DWORD),
            ("dwServiceFlags", wintypes.DWORD),
        ]

    class WTS_SESSION_INFOW(ctypes.Structure):
        _fields_ = [
            ("SessionId", wintypes.DWORD),
            ("pWinStationName", wintypes.LPWSTR),
            ("State", ctypes.c_int),
        ]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    class SERVICE_DESCRIPTIONW(ctypes.Structure):
        _fields_ = [("lpDescription", wintypes.LPWSTR)]


# ---------------------------------------------------------------- 函数原型

if os.name == "nt":
    HANDLER_FN = ctypes.WINFUNCTYPE(None, wintypes.DWORD)
    SERVICE_MAIN_FN = ctypes.WINFUNCTYPE(None, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR))

    class SERVICE_TABLE_ENTRYW(ctypes.Structure):
        _fields_ = [("lpServiceName", wintypes.LPWSTR), ("lpServiceProc", SERVICE_MAIN_FN)]

    advapi32.OpenSCManagerW.restype = wintypes.HANDLE
    advapi32.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    advapi32.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    advapi32.CreateServiceW.restype = wintypes.HANDLE
    advapi32.CreateServiceW.argtypes = [
        wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
        wintypes.LPCWSTR, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.LPCWSTR,
    ]
    advapi32.OpenServiceW.restype = wintypes.HANDLE
    advapi32.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    advapi32.StartServiceW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    advapi32.ControlService.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(SERVICE_STATUS)]
    advapi32.DeleteService.argtypes = [wintypes.HANDLE]
    advapi32.ChangeServiceConfigW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.LPCWSTR,
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
    ]
    advapi32.ChangeServiceConfig2W.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    advapi32.QueryServiceStatusEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.RegisterServiceCtrlHandlerW.restype = wintypes.HANDLE
    advapi32.RegisterServiceCtrlHandlerW.argtypes = [wintypes.LPCWSTR, HANDLER_FN]
    advapi32.SetServiceStatus.argtypes = [wintypes.HANDLE, ctypes.POINTER(SERVICE_STATUS)]
    advapi32.StartServiceCtrlDispatcherW.argtypes = [ctypes.POINTER(SERVICE_TABLE_ENTRYW)]
    advapi32.CreateProcessAsUserW.argtypes = [
        wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p,
        wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
    ]
    wtsapi32.WTSEnumerateSessionsW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(WTS_SESSION_INFOW)), ctypes.POINTER(wintypes.DWORD),
    ]
    wtsapi32.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    wtsapi32.WTSQueryUserToken.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    userenv.CreateEnvironmentBlock.argtypes = [
        ctypes.POINTER(wintypes.LPVOID), wintypes.HANDLE, wintypes.BOOL,
    ]
    userenv.CreateEnvironmentBlock.restype = wintypes.BOOL
    userenv.DestroyEnvironmentBlock.argtypes = [wintypes.LPVOID]
    userenv.DestroyEnvironmentBlock.restype = wintypes.BOOL
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


# ---------------------------------------------------------------- 查询 / 安装 / 卸载

def installed() -> bool:
    if os.name != "nt":
        return False
    hscm = advapi32.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not hscm:
        return False
    hsvc = advapi32.OpenServiceW(hscm, SERVICE_NAME, SERVICE_QUERY_STATUS)
    ok = bool(hsvc)
    if hsvc:
        advapi32.CloseServiceHandle(hsvc)
    advapi32.CloseServiceHandle(hscm)
    return ok


def state() -> tuple[int, str]:
    """返回 (状态码, 文本)；状态码 4 = 正在运行。"""
    if os.name != "nt":
        return 0, "不支持"
    hscm = advapi32.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not hscm:
        return 0, "打不开服务管理器"
    hsvc = advapi32.OpenServiceW(hscm, SERVICE_NAME, SERVICE_QUERY_STATUS)
    if not hsvc:
        advapi32.CloseServiceHandle(hscm)
        return 0, "未安装"
    info = SERVICE_STATUS_PROCESS()
    size = wintypes.DWORD(ctypes.sizeof(info))
    ok = advapi32.QueryServiceStatusEx(
        hsvc, SC_STATUS_PROCESS_INFO, ctypes.byref(info), size, ctypes.byref(size)
    )
    advapi32.CloseServiceHandle(hsvc)
    advapi32.CloseServiceHandle(hscm)
    if not ok:
        return 0, "查询失败"
    names = {1: "已停止", 2: "启动中", 3: "停止中", 4: "运行中"}
    return int(info.dwCurrentState), names.get(int(info.dwCurrentState), "状态 %s" % info.dwCurrentState)


def install(exe_cmd: str) -> tuple[bool, str]:
    """exe_cmd 形如 "<程序目录>\\Jeily.exe" --service-run"""
    if os.name != "nt":
        return False, "只支持 Windows"
    hscm = advapi32.OpenSCManagerW(None, None, SC_MANAGER_CREATE_SERVICE)
    if not hscm:
        return False, "打开服务管理器失败（错误 %s，需要管理员）" % ctypes.get_last_error()
    hsvc = advapi32.CreateServiceW(
        hscm, SERVICE_NAME, SERVICE_DISPLAY, SERVICE_ALL_ACCESS,
        SERVICE_WIN32_OWN_PROCESS, SERVICE_AUTO_START, SERVICE_ERROR_NORMAL,
        exe_cmd, None, None, None, None, None,
    )
    err = ctypes.get_last_error()
    if not hsvc and err == 1073:  # ERROR_SERVICE_EXISTS
        hsvc = advapi32.OpenServiceW(hscm, SERVICE_NAME, SERVICE_ALL_ACCESS)
        if hsvc:
            advapi32.ChangeServiceConfigW(
                hsvc, SERVICE_WIN32_OWN_PROCESS, SERVICE_AUTO_START,
                SERVICE_ERROR_NORMAL, exe_cmd, None, None, None, None, None, SERVICE_DISPLAY,
            )
    if not hsvc:
        advapi32.CloseServiceHandle(hscm)
        return False, "创建服务失败（错误 %s）" % (ctypes.get_last_error() or err)

    desc = SERVICE_DESCRIPTIONW(SERVICE_DESC)
    advapi32.ChangeServiceConfig2W(hsvc, 1, ctypes.byref(desc))
    started = advapi32.StartServiceW(hsvc, 0, None)
    start_err = ctypes.get_last_error()
    advapi32.CloseServiceHandle(hsvc)
    advapi32.CloseServiceHandle(hscm)
    if not started and start_err != 1056:  # 1056 = 已经在运行
        return True, "服务已安装，但启动失败（错误 %s）" % start_err
    return True, "服务已安装并启动"


def uninstall() -> tuple[bool, str]:
    if os.name != "nt":
        return False, "只支持 Windows"
    hscm = advapi32.OpenSCManagerW(None, None, SC_MANAGER_CREATE_SERVICE)
    if not hscm:
        return False, "打开服务管理器失败（错误 %s，需要管理员）" % ctypes.get_last_error()
    hsvc = advapi32.OpenServiceW(
        hscm, SERVICE_NAME, 0x0020 | SERVICE_QUERY_STATUS | 0x10000
    )
    if not hsvc:
        err = ctypes.get_last_error()
        advapi32.CloseServiceHandle(hscm)
        if err == 1060:  # 不存在
            return True, "服务本来就没装"
        return False, "打开服务失败（错误 %s，需要管理员）" % err
    st = SERVICE_STATUS()
    advapi32.ControlService(hsvc, SERVICE_CONTROL_STOP, ctypes.byref(st))
    for _ in range(20):
        time.sleep(0.25)
        info = SERVICE_STATUS_PROCESS()
        size = wintypes.DWORD(ctypes.sizeof(info))
        if not advapi32.QueryServiceStatusEx(
            hsvc, SC_STATUS_PROCESS_INFO, ctypes.byref(info), size, ctypes.byref(size)
        ):
            break
        if info.dwCurrentState == SERVICE_STOPPED:
            break
    ok = advapi32.DeleteService(hsvc)
    err = ctypes.get_last_error()
    advapi32.CloseServiceHandle(hsvc)
    advapi32.CloseServiceHandle(hscm)
    if not ok:
        return False, "删除服务失败（错误 %s）" % err
    return True, "服务已停止并删除"


# ---------------------------------------------------------------- 在用户会话里拉起面板

def _enable_privileges() -> None:
    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", ctypes.c_long)]

    class LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)
    ):
        return
    for name in ("SeAssignPrimaryTokenPrivilege", "SeIncreaseQuotaPrivilege"):
        luid = LUID()
        if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            continue
        tp = TOKEN_PRIVILEGES(1, (LUID_AND_ATTRIBUTES * 1)(LUID_AND_ATTRIBUTES(luid, 0x2)))
        advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
    kernel32.CloseHandle(token)


def _sessions() -> list[tuple[int, int]]:
    count = wintypes.DWORD()
    ptr = ctypes.POINTER(WTS_SESSION_INFOW)()
    if not wtsapi32.WTSEnumerateSessionsW(
        wintypes.HANDLE(WTS_CURRENT_SERVER_HANDLE), 0, 1, ctypes.byref(ptr), ctypes.byref(count)
    ):
        return []
    out = []
    for i in range(count.value):
        item = ptr[i]
        out.append((int(item.SessionId), int(item.State)))
    wtsapi32.WTSFreeMemory(ptr)
    return out


def _process_running(exe_name: str, session_id: int) -> bool:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or int(snap) & 0xFFFFFFFFFFFFFFFF == 0xFFFFFFFFFFFFFFFF:
        return False
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    found = False
    try:
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                if str(entry.szExeFile).lower() == exe_name.lower():
                    sid = wintypes.DWORD()
                    if kernel32.ProcessIdToSessionId(entry.th32ProcessID, ctypes.byref(sid)):
                        if int(sid.value) == session_id and int(entry.th32ProcessID) != os.getpid():
                            found = True
                            break
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return found


def _user_env(token):
    """用用户 token 生成环境块，让子进程拿到自己的 TEMP/TMP。

    服务是 LocalSystem，lpEnvironment 传 NULL 时子进程继承 SYSTEM 环境，
    TEMP 指向 C:\\Windows\\Temp；PyInstaller onefile 解包的 _MEIxxxx 在那边，
    普通用户加载 python3xx.dll 会被拒绝访问（“Failed to load Python DLL”）。
    """
    if not userenv:
        return None, False
    env = wintypes.LPVOID()
    if userenv.CreateEnvironmentBlock(ctypes.byref(env), token, False):
        return env, True
    return None, False


def _launch_in_session(session_id: int, exe: str, args: list[str], workdir: str) -> tuple[bool, str]:
    token = wintypes.HANDLE()
    if not wtsapi32.WTSQueryUserToken(session_id, ctypes.byref(token)):
        return False, "WTSQueryUserToken 失败 %s" % ctypes.get_last_error()
    env, env_ok = _user_env(token)
    try:
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = "winsta0\\default"
        pi = PROCESS_INFORMATION()
        cmd = " ".join(['"%s"' % exe] + ['"%s"' % a if " " in a else a for a in args])
        buf = ctypes.create_unicode_buffer(cmd)
        ok = advapi32.CreateProcessAsUserW(
            token, str(exe), buf, None, None, False,
            CREATE_UNICODE_ENVIRONMENT if env_ok else 0,
            env if env_ok else None, workdir,
            ctypes.byref(si), ctypes.byref(pi),
        )
        err = ctypes.get_last_error()
        if ok:
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)
            return True, "pid=%s env=%s" % (pi.dwProcessId, "user" if env_ok else "inherit")
        return False, "CreateProcessAsUser 失败 %s" % err
    finally:
        if env_ok:
            userenv.DestroyEnvironmentBlock(env)
        kernel32.CloseHandle(token)


def gui_target() -> tuple[str, list[str], str]:
    """服务该拉起的 exe / 参数 / 工作目录 —— 和 service binPath 是同一个 exe。"""
    exe = Path(sys.executable).resolve()
    if not getattr(sys, "frozen", False):
        # 源码调试：pythonw main.py
        pyw = exe.with_name("pythonw.exe")
        if pyw.exists():
            exe = pyw
        return str(exe), [str(app_dir() / "main.py")], str(app_dir())
    return str(exe), [], str(exe.parent)


def ensure_running() -> None:
    if paused():
        return
    exe, args, workdir = gui_target()
    name = Path(exe).name
    for sid, st in _sessions():
        if st != WTSActive:
            continue
        if _process_running(name, sid):
            continue
        ok, msg = _launch_in_session(sid, exe, args, workdir)
        log("拉起 sid=%s ok=%s %s" % (sid, ok, msg))


# ---------------------------------------------------------------- 服务本体

_stop = threading.Event()
_status_handle = None


def _report(current: int, accepted: int = 0) -> None:
    if not _status_handle:
        return
    st = SERVICE_STATUS(SERVICE_WIN32_OWN_PROCESS, current, accepted, 0, 0, 0, 3000)
    advapi32.SetServiceStatus(_status_handle, ctypes.byref(st))


def _on_control(ctrl: int) -> None:
    if ctrl in (SERVICE_CONTROL_STOP, SERVICE_CONTROL_SHUTDOWN):
        _report(SERVICE_STOP_PENDING, SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN)
        _stop.set()
    elif ctrl == SERVICE_CONTROL_INTERROGATE:
        _report(SERVICE_RUNNING, SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN)


_control_cb = None
_service_main_cb = None


def _service_main(argc, argv) -> None:
    global _status_handle
    _status_handle = advapi32.RegisterServiceCtrlHandlerW(SERVICE_NAME, _control_cb)
    if not _status_handle:
        log("RegisterServiceCtrlHandler 失败 %s" % ctypes.get_last_error())
        return
    _report(SERVICE_START_PENDING)
    _enable_privileges()
    _report(SERVICE_RUNNING, SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN)
    log("服务启动，目标 %s" % (gui_target()[0],))
    while not _stop.is_set():
        try:
            ensure_running()
        except Exception as exc:  # noqa: BLE001
            log("检查出错：%r" % (exc,))
        _stop.wait(POLL_SECONDS)
    _report(SERVICE_STOPPED)
    log("服务已停止")


def run_service() -> int:
    """由 SCM 调用：进入服务分发循环。"""
    global _control_cb, _service_main_cb
    if os.name != "nt":
        print("只有 Windows 支持服务模式")
        return 1
    _control_cb = HANDLER_FN(_on_control)
    _service_main_cb = SERVICE_MAIN_FN(_service_main)
    table = (SERVICE_TABLE_ENTRYW * 2)()
    table[0].lpServiceName = SERVICE_NAME
    table[0].lpServiceProc = _service_main_cb
    table[1].lpServiceName = None
    table[1].lpServiceProc = SERVICE_MAIN_FN()
    if not advapi32.StartServiceCtrlDispatcherW(table):
        err = ctypes.get_last_error()
        print("StartServiceCtrlDispatcher 失败 %s（这个参数只能由服务管理器调用）" % err)
        return 1
    return 0


# ---------------------------------------------------------------- 提权安装 / 卸载

def self_command(args: list[str]) -> tuple[str, str]:
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), " ".join(args)
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    if pyw.exists():
        exe = pyw
    return str(exe), " ".join(['"%s"' % (app_dir() / "main.py")] + args)


def elevate(args: list[str]) -> bool:
    """以管理员身份重新启动自己跑 args，返回是否成功拉起（用户点了 UAC）。"""
    if os.name != "nt":
        return False
    exe, params = self_command(args)
    shell32 = ctypes.WinDLL("shell32")
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.LPCWSTR, ctypes.c_int,
    ]
    rc = shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    return bool(rc) and int(rc) > 32


def service_command_line() -> str:
    """写进服务 binPath 的命令行：同一 exe + --service-run（源码运行时带 main.py）。"""
    exe, params = self_command(["--service-run"])
    return ('"%s" %s' % (exe, params)).strip()
