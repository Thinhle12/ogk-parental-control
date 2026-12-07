"""The Windows service wrapper around ``run_agent``."""
from __future__ import annotations

import logging
import os
import threading

import servicemanager
import win32service
import win32serviceutil

from ogk_agent.service.main import run_agent
from ogk_agent.service.session import WtsSessions

log = logging.getLogger(__name__)

SERVICE_NAME = "OGKAgent"
DISPLAY_NAME = "OGK Agent"
DESCRIPTION = "OGK parental time management agent"


class OgkService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = DISPLAY_NAME
    _svc_description_ = DESCRIPTION

    def __init__(self, args):
        super().__init__(args)
        self._stop = threading.Event()
        self._sessions: WtsSessions | None = None

    def GetAcceptedControls(self):
        return super().GetAcceptedControls() | win32service.SERVICE_ACCEPT_SESSIONCHANGE

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self._stop.set()

    def SvcShutdown(self):
        self.SvcStop()

    def SvcOtherEx(self, control, event_type, data):
        if control == win32service.SERVICE_CONTROL_SESSIONCHANGE and self._sessions is not None:
            session_id = data[0] if isinstance(data, tuple) else data
            self._sessions.on_session_change(event_type, session_id)

    def _set_sessions(self, sessions: WtsSessions) -> None:
        self._sessions = sessions

    def SvcDoRun(self):
        try:
            run_agent(self._stop, dev=False, on_sessions=self._set_sessions)
        except SystemExit as e:
            if e.code:
                # Die without reporting SERVICE_STOPPED so the SCM recovery actions restart us.
                logging.shutdown()
                os._exit(int(e.code))
        except Exception:  # noqa: BLE001
            log.exception("agent crashed")
            logging.shutdown()
            os._exit(1)


def dispatch() -> None:
    """Entry point when the SCM starts the frozen ``ogk-agent.exe`` with no arguments."""
    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(OgkService)
    servicemanager.StartServiceCtrlDispatcher()
