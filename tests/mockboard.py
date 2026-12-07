"""Start the host-compiled mock firmware on a pseudo-terminal; returns (process, port path)."""
import os
import subprocess
import tty

HERE = os.path.dirname(os.path.abspath(__file__))


def start(core=3, model=None, log=False):
    master, slave = os.openpty()
    tty.setraw(slave)
    tty.setraw(master)
    env = dict(os.environ, MOCK_FD=str(master))
    if model:
        env["MOCK_MODEL"] = model
    if log:
        env["MOCK_LOG"] = "1"
    exe = os.path.join(HERE, "mock", f"fw_mock_v{core}")
    p = subprocess.Popen([exe], env=env, pass_fds=(master,), stderr=None if log else subprocess.DEVNULL)
    os.close(master)
    port = os.ttyname(slave)
    return p, port, slave
