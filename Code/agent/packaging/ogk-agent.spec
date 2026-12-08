# -*- mode: python ; coding: utf-8 -*-
# Two executables (ogk-agent.exe console, ogk-helper.exe windowed) in ONE folder: dist/ogk-agent/
# Build: powershell -File packaging\build.ps1   (run from Code/agent)
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

HERE = os.path.abspath(SPECPATH)
PATHEX = [os.path.dirname(HERE), os.path.join(os.path.dirname(os.path.dirname(HERE)), "shared")]

hidden = [
    "win32timezone", "win32serviceutil", "win32service", "win32event", "win32api",
    "win32security", "win32net", "win32ts", "win32process", "win32profile",
    "servicemanager", "pywintypes", "ogk_shared.enums", "ogk_shared.policy_schema", "pystray._win32", "tzdata",
    "websockets.sync.client", "websockets.sync.connection", "websockets.extensions.permessage_deflate",
]
# websockets resolves part of its API lazily (websockets/__init__.py): bundle the whole package.
hidden += collect_submodules("websockets") + collect_submodules("dnslib")
datas = collect_data_files("tzdata")

a_agent = Analysis(
    [os.path.join(HERE, "agent_entry.py")], pathex=PATHEX,
    hiddenimports=hidden, datas=datas,
)
a_helper = Analysis(
    [os.path.join(HERE, "helper_entry.py")], pathex=PATHEX,
    hiddenimports=hidden, datas=datas,
)
MERGE((a_agent, "ogk-agent", "ogk-agent"), (a_helper, "ogk-helper", "ogk-helper"))

pyz_agent = PYZ(a_agent.pure)
pyz_helper = PYZ(a_helper.pure)

exe_agent = EXE(pyz_agent, a_agent.scripts, [], exclude_binaries=True,
                name="ogk-agent", console=True)
exe_helper = EXE(pyz_helper, a_helper.scripts, [], exclude_binaries=True,
                 name="ogk-helper", console=False)

COLLECT(exe_agent, a_agent.binaries, a_agent.datas,
        exe_helper, a_helper.binaries, a_helper.datas,
        name="ogk-agent")
