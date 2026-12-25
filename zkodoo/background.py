"""Fonctionnement en arrière-plan : icône près de l'horloge, démarrage avec Windows, instance unique."""
import os
import socket
import sys
import threading

APP_NAME = "ZK Odoo Sync"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
SINGLE_PORT = 47651  # port local réservé à la communication entre deux lancements du logiciel


# --- Démarrage avec Windows (registre de l'utilisateur, sans droits admin) ------------------
def startup_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --background'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    main = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    return f'"{pyw if os.path.exists(pyw) else exe}" "{main}" --background'


def startup_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            value, _ = winreg.QueryValueEx(k, APP_NAME)
            return bool(value)
    except OSError:
        return False


def set_startup(enabled):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


# --- Instance unique ---------------------------------------------------------------------
class SingleInstance:
    """Le premier lancement écoute sur un port local ; un second lancement lui demande d'afficher
    sa fenêtre puis s'arrête."""

    def __init__(self):
        self.sock = None

    def acquire(self, on_show):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", SINGLE_PORT))
        except OSError:
            s.close()
            return False
        s.listen(2)
        self.sock = s

        def serve():
            while True:
                try:
                    conn, _ = s.accept()
                except OSError:
                    return
                with conn:
                    try:
                        if conn.recv(16).startswith(b"show"):
                            on_show()
                    except OSError:
                        pass
        threading.Thread(target=serve, daemon=True).start()
        return True

    @staticmethod
    def wake_existing():
        try:
            with socket.create_connection(("127.0.0.1", SINGLE_PORT), timeout=3) as c:
                c.sendall(b"show")
            return True
        except OSError:
            return False

    def release(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass


# --- Icône près de l'horloge ---------------------------------------------------------------
class Tray:
    """Icône de notification. Les actions sont renvoyées à l'interface par `dispatch(nom)`,
    appelé depuis le fil de l'icône : l'interface doit le relayer dans son propre fil."""

    def __init__(self, icon_path, dispatch):
        self.icon = None
        self.ok = False
        try:
            import pystray
            from PIL import Image
        except Exception:
            return
        image = Image.open(icon_path)
        menu = pystray.Menu(
            pystray.MenuItem("Ouvrir ZK Odoo Sync", lambda: dispatch("show"), default=True),
            pystray.MenuItem("Synchroniser maintenant", lambda: dispatch("sync")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quitter", lambda: dispatch("quit")),
        )
        self.icon = pystray.Icon("ZKOdooSync", image, APP_NAME, menu)
        self.ok = True

    def start(self):
        if self.ok:
            self.icon.run_detached()

    def tooltip(self, text):
        if self.ok:
            try:
                self.icon.title = text[:120]
            except Exception:
                pass

    def notify(self, message, title=APP_NAME):
        if self.ok:
            try:
                self.icon.notify(message, title)
            except Exception:
                pass

    def stop(self):
        if self.ok:
            try:
                self.icon.stop()
            except Exception:
                pass
