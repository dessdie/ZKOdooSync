"""Interface Tkinter de ZK Odoo Sync."""
import csv
import json
import os
import queue
import sys
import threading
import tkinter as tk
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox, ttk

from . import __version__, background, db, sync, winTask
from .biotime import BioTimeClient
from .odoo import PROTOCOLS, OdooClient

APP_NAME = "ZK Odoo Sync"
PRIMARY = "#714B67"
PRIMARY_DARK = "#5A3B52"
BG = "#F4F5F7"
CARD = "#FFFFFF"
TEXT = "#1F2328"
MUTED = "#6B7280"
GREEN = "#1A7F37"
RED = "#C62828"
ORANGE = "#B7791F"
GREY = "#8A8F98"

STATUS_COLORS = {sync.STATUS_OK: GREEN, sync.STATUS_FAIL: RED, sync.STATUS_IGNORED: GREY,
                 sync.STATUS_PENDING: ORANGE}
RUN_COLORS = {"succès": GREEN, "partiel": ORANGE, "erreur": RED, "en cours": PRIMARY, "interrompue": GREY}
LEVEL_COLORS = {"INFO": TEXT, "WARN": ORANGE, "ERROR": RED}
MAX_ROWS = 3000


def asset(name):
    """Chemin d'un fichier de assets/, dans le code source comme dans l'exe PyInstaller."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", name)


def parse_date(text):
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Date invalide : « {text} » (format JJ/MM/AAAA)")


def fr(d):
    return d.strftime("%d/%m/%Y") if d else ""


def fr_dt(s):
    """« 2026-12-21 08:03:00 » → « 21/12/2026 08:03 »."""
    if not s:
        return ""
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return s


def hm(s):
    return s[11:16] if s and len(s) >= 16 else ""


class App(tk.Tk):
    def __init__(self, start_hidden=False, use_tray=True):
        super().__init__()
        if start_hidden:
            self.withdraw()
        self.title(f"{APP_NAME} {__version__}")
        self.geometry("1220x760")
        self.minsize(1000, 640)
        self.configure(bg=BG)
        self._set_icon()
        self.events = queue.Queue()
        self.busy = False
        self.task_info = winTask.status()
        self._style()
        self._header()

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.tab_dash = DashboardTab(self.nb, self)
        self.tab_att = AttendanceTab(self.nb, self)
        self.tab_emp = EmployeesTab(self.nb, self)
        self.tab_dev = DevicesTab(self.nb, self)
        self.tab_punch = PunchTab(self.nb, self)
        self.tab_logs = LogsTab(self.nb, self)
        self.tab_settings = SettingsTab(self.nb, self)
        for tab, label in ((self.tab_dash, "Tableau de bord"), (self.tab_att, "Présences"),
                           (self.tab_emp, "Employés"), (self.tab_dev, "Appareils"),
                           (self.tab_punch, "Pointages ZKBio Time"), (self.tab_logs, "Journaux"),
                           (self.tab_settings, "Paramètres")):
            self.nb.add(tab, text=f"  {label}  ")
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.refresh_current())

        self.refresh_all()
        if not db.get_settings().get("odoo_url"):
            self.nb.select(self.tab_settings)

        # Arrière-plan : icône près de l'horloge, fermeture = réduction
        self.tray = background.Tray(asset("logo_64.png"), lambda action: self.events.put(("tray", action))) \
            if use_tray else None
        if self.tray and self.tray.ok:
            self.tray.start()
            self._update_tray()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        s = db.get_settings()
        if getattr(sys, "frozen", False) and s.get("start_with_windows") == "1" and not background.startup_enabled():
            background.set_startup(True)  # version installée : démarrage avec Windows activé par défaut
        self.after(200, self._poll)
        self.after(5000, self._scheduler)
        self._last_seen = self._runs_signature()
        self.after(5000, self._watch_runs)

    # --- Synchros faites par la tâche Windows (autre processus) ---------
    @staticmethod
    def _runs_signature():
        r = db.query("SELECT MAX(id) m, (SELECT status FROM runs ORDER BY id DESC LIMIT 1) s FROM runs")[0]
        return (r["m"], r["s"])

    def _watch_runs(self):
        """Rafraîchit l'affichage dès qu'une synchro apparaît ou se termine, même lancée hors du logiciel."""
        try:
            sig = self._runs_signature()
            if sig != self._last_seen:
                self._last_seen = sig
                if not self.busy:
                    self.refresh_all()
                    self._update_tray()
        finally:
            self.after(5000, self._watch_runs)

    # --- Arrière-plan ------------------------------------------------------
    def has_tray(self):
        return bool(self.tray and self.tray.ok)

    def on_close(self):
        if self.has_tray() and db.get_settings().get("close_to_tray", "1") == "1":
            self.hide_to_tray()
        else:
            self.quit_app()

    def hide_to_tray(self):
        self.withdraw()
        s = db.get_settings()
        if s.get("tray_hint_shown") != "1":
            db.save_settings({"tray_hint_shown": "1"})
            self.tray.notify("Le logiciel continue en arrière-plan. Retrouvez-le près de l'horloge, "
                             "clic droit sur l'icône pour le quitter.")

    def show_window(self):
        self.deiconify()
        self.state("normal")
        self.lift()
        self.attributes("-topmost", True)
        self.after(300, lambda: self.attributes("-topmost", False))
        self.focus_force()
        self.refresh_all()

    def quit_app(self):
        if self.busy and not messagebox.askyesno(APP_NAME, "Une synchronisation est en cours. Quitter quand même ?"):
            return
        if self.has_tray():
            self.tray.stop()
        self.destroy()

    def is_hidden(self):
        return self.state() == "withdrawn"

    def _update_tray(self):
        if not self.has_tray():
            return
        last = db.query("SELECT status, started_at FROM runs ORDER BY id DESC LIMIT 1")
        text = f"{APP_NAME} · dernière synchro : {fr_dt(last[0]['started_at'])} ({last[0]['status']})" if last \
            else f"{APP_NAME} · aucune synchro pour l'instant"
        self.tray.tooltip(text)

    def _tray_action(self, action):
        if action == "show":
            self.show_window()
        elif action == "quit":
            if self.busy:
                self.show_window()
            self.quit_app()
        elif action == "sync":
            if sync.missing_settings(db.get_settings()):
                self.show_window()
            d_from, d_to = sync.default_range(db.get_settings())
            self.start_sync(d_from, d_to, "manuel (icône)")

    # --- Apparence -------------------------------------------------------
    def _set_icon(self):
        self.logo_small = None
        try:
            if sys.platform == "win32":
                # Icône propre dans la barre des tâches (sinon Windows montre celle de Python)
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ZKOdooSync.App")
                self.iconbitmap(default=asset("logo.ico"))
            self.iconphoto(True, tk.PhotoImage(file=asset("logo_256.png")))
            self.logo_small = tk.PhotoImage(file=asset("logo_64.png")).subsample(2, 2)
        except Exception:
            pass

    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        font = ("Segoe UI", 10)
        self.option_add("*Font", font)
        st.configure(".", background=BG, foreground=TEXT, font=font)
        st.configure("TFrame", background=BG)
        st.configure("Card.TFrame", background=CARD)
        st.configure("TLabel", background=BG, foreground=TEXT)
        st.configure("Card.TLabel", background=CARD)
        st.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        st.configure("H2.TLabel", background=BG, font=("Segoe UI Semibold", 12))
        st.configure("CardTitle.TLabel", background=CARD, font=("Segoe UI Semibold", 11))
        st.configure("TLabelframe", background=CARD, bordercolor="#E3E5E8", relief="solid")
        st.configure("TLabelframe.Label", background=CARD, foreground=PRIMARY, font=("Segoe UI Semibold", 11))
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background="#E6E1E5", foreground=TEXT, padding=(10, 7), borderwidth=0)
        st.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", PRIMARY)])
        st.configure("TButton", padding=(12, 6), background="#E9E6EA", borderwidth=0)
        st.map("TButton", background=[("active", "#DCD4DA"), ("disabled", "#EEEEEE")])
        st.configure("Primary.TButton", background=PRIMARY, foreground="white")
        st.map("Primary.TButton", background=[("active", PRIMARY_DARK), ("disabled", "#B9A8B4")],
               foreground=[("disabled", "#F2F2F2")])
        st.configure("Treeview", rowheight=26, background=CARD, fieldbackground=CARD, borderwidth=0)
        st.configure("Treeview.Heading", background="#ECEAEC", font=("Segoe UI Semibold", 9), padding=(6, 5))
        st.map("Treeview", background=[("selected", "#E7D9E3")], foreground=[("selected", TEXT)])
        st.configure("TCheckbutton", background=CARD)
        st.configure("TEntry", padding=4)
        st.configure("TCombobox", padding=4)

    def _header(self):
        bar = tk.Frame(self, bg=PRIMARY, height=56)
        bar.pack(fill="x")
        if self.logo_small:
            tk.Label(bar, image=self.logo_small, bg=PRIMARY).pack(side="left", padx=(16, 0), pady=8)
        tk.Label(bar, text=f"v{__version__}", bg=PRIMARY, fg="#D9C7D4", font=("Segoe UI", 9)).pack(
            side="right", padx=(0, 16))
        tk.Label(bar, text="ZK Odoo Sync", bg=PRIMARY, fg="white", font=("Segoe UI Semibold", 15)).pack(
            side="left", padx=(10, 10), pady=10)
        tk.Label(bar, text="Synchronisation des présences ZKBio Time", bg=PRIMARY, fg="#E8DCE5",
                 font=("Segoe UI", 10)).pack(side="left", pady=10)
        self.header_status = tk.Label(bar, text="", bg=PRIMARY, fg="white", font=("Segoe UI", 10))
        self.header_status.pack(side="right", padx=18)
        tk.Frame(self, height=12, bg=BG).pack(fill="x")

    # --- Rafraîchissement -------------------------------------------------
    def refresh_current(self):
        tab = self.nametowidget(self.nb.select())
        if hasattr(tab, "refresh"):
            tab.refresh()

    def refresh_all(self):
        for tab in (self.tab_dash, self.tab_att, self.tab_emp, self.tab_dev, self.tab_punch, self.tab_logs):
            tab.refresh()
        self._update_header()

    def _update_header(self):
        s = db.get_settings()
        if self.task_info:
            self.header_status.config(text=f"Synchro quotidienne à {self.task_info.get('time') or s['auto_time']}"
                                           " · tâche Windows active")
        elif s.get("auto_enabled") == "1":
            self.header_status.config(text=f"Synchro quotidienne à {s.get('auto_time')} (logiciel ouvert)")
        else:
            self.header_status.config(text="Synchro automatique désactivée")

    # --- Lancement d'une synchro en arrière-plan --------------------------
    def start_sync(self, d_from, d_to, trigger="manuel", fetch=True, only_failed=False):
        if self.busy:
            messagebox.showinfo(APP_NAME, "Une synchronisation est déjà en cours.")
            return
        missing = sync.missing_settings(db.get_settings())
        if missing:
            if trigger.startswith("planifié"):
                return  # synchro automatique : rien à faire tant que ce n'est pas configuré
            messagebox.showwarning(APP_NAME, "Le logiciel n'est pas encore configuré. À renseigner dans "
                                             "Paramètres :\n\n• " + "\n• ".join(missing) +
                                   "\n\nPensez à tester les connexions puis à cliquer sur Enregistrer.")
            self.nb.select(self.tab_settings)
            return
        self.busy = True
        self.tab_dash.set_busy(True)
        self.tab_dash.console_clear()

        def cb(level, msg):
            self.events.put(("log", level, msg))

        def work():
            try:
                run_id = sync.run_sync(d_from, d_to, trigger, fetch=fetch, callback=cb, only_failed=only_failed)
                self.events.put(("done", run_id, None))
            except Exception as e:
                self.events.put(("done", None, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def run_in_thread(self, fn, on_done):
        """Exécute fn() hors de l'interface puis on_done(résultat, erreur) dans l'interface."""
        def work():
            try:
                self.events.put(("call", on_done, fn(), None))
            except Exception as e:
                self.events.put(("call", on_done, None, e))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "log":
                    self.tab_dash.console_write(ev[1], ev[2])
                elif ev[0] == "done":
                    self.busy = False
                    self.tab_dash.set_busy(False)
                    if ev[2]:
                        self.tab_dash.console_write("ERROR", ev[2])
                    self.refresh_all()
                    self._update_tray()
                    if self.has_tray() and self.is_hidden():
                        self._notify_run(ev[1], ev[2])
                elif ev[0] == "tray":
                    self._tray_action(ev[1])
                elif ev[0] == "call":
                    ev[1](ev[2], ev[3])
        except queue.Empty:
            pass
        self.after(200, self._poll)

    def _notify_run(self, run_id, error):
        if error or not run_id:
            self.tray.notify(f"Synchronisation impossible : {error}")
            return
        r = db.query("SELECT * FROM runs WHERE id=?", (run_id,))[0]
        if r["status"] == "erreur":
            self.tray.notify(f"Synchronisation en erreur : {r['message']}")
        else:
            self.tray.notify(f"Synchronisation terminée : {r['created']} créée(s), {r['updated']} mise(s) à jour, "
                             f"{r['failed']} en échec.")

    def _scheduler(self):
        """Synchro automatique quotidienne tant que le logiciel est ouvert."""
        try:
            s = db.get_settings()
            # Si la tâche Windows existe, c'est elle qui synchronise : le logiciel ne double pas.
            if s.get("auto_enabled") == "1" and not self.busy and not self.task_info:
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                if now.strftime("%H:%M") >= (s.get("auto_time") or "23:59") and s.get("last_auto_date") != today:
                    db.save_settings({"last_auto_date": today})
                    d_from, d_to = sync.default_range(s)
                    self.start_sync(d_from, d_to, "planifié (logiciel)")
        finally:
            self.after(30000, self._scheduler)


# =============================================================================
class Card(tk.Frame):
    def __init__(self, master, title, color=TEXT):
        super().__init__(master, bg=CARD, highlightthickness=1, highlightbackground="#E3E5E8")
        tk.Label(self, text=title, bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=(12, 0))
        self.value = tk.Label(self, text="—", bg=CARD, fg=color, font=("Segoe UI Semibold", 22))
        self.value.pack(anchor="w", padx=16)
        self.sub = tk.Label(self, text="", bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        self.sub.pack(anchor="w", padx=16, pady=(0, 12))


class DashboardTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=16)
        self.app = app
        # Bandeau affiché tant que les accès ZKBio Time / Odoo ne sont pas renseignés
        self.banner = tk.Frame(self, bg="#FFF4E5", highlightthickness=1, highlightbackground="#F5C77E")
        self.banner_lbl = tk.Label(self.banner, bg="#FFF4E5", fg="#7A4B00", justify="left", anchor="w",
                                   font=("Segoe UI", 10))
        self.banner_lbl.pack(side="left", fill="x", expand=True, padx=14, pady=10)
        ttk.Button(self.banner, text="Ouvrir les Paramètres", style="Primary.TButton",
                   command=lambda: app.nb.select(app.tab_settings)).pack(side="right", padx=12, pady=8)
        cards = ttk.Frame(self)
        cards.pack(fill="x")
        self.cards = cards
        self.c_ok = Card(cards, "Présences validées dans Odoo", GREEN)
        self.c_fail = Card(cards, "Présences en échec", RED)
        self.c_ign = Card(cards, "Ignorées (pointage unique)", GREY)
        self.c_emp = Card(cards, "Employés reliés à Odoo", PRIMARY)
        self.c_punch = Card(cards, "Pointages reçus", PRIMARY)
        self.c_last = Card(cards, "Dernière synchronisation")
        for c in (self.c_emp, self.c_emp.value, self.c_emp.sub):
            c.bind("<Button-1>", lambda e: app.nb.select(app.tab_emp))
            c.config(cursor="hand2")
        for i, c in enumerate((self.c_ok, self.c_fail, self.c_ign, self.c_emp, self.c_punch, self.c_last)):
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            cards.columnconfigure(i, weight=1)
        self.c_last.value.config(font=("Segoe UI Semibold", 14))

        box = ttk.LabelFrame(self, text="Synchroniser", padding=14)
        box.pack(fill="x", pady=16)
        self.btn_quick = ttk.Button(box, text="Synchroniser les derniers jours", style="Primary.TButton",
                                    command=self.quick)
        self.btn_quick.grid(row=0, column=0, padx=(0, 18))
        ttk.Label(box, text="Du", style="Card.TLabel").grid(row=0, column=1)
        self.e_from = ttk.Entry(box, width=12)
        self.e_from.grid(row=0, column=2, padx=6)
        ttk.Label(box, text="au", style="Card.TLabel").grid(row=0, column=3)
        self.e_to = ttk.Entry(box, width=12)
        self.e_to.grid(row=0, column=4, padx=6)
        self.btn_range = ttk.Button(box, text="Synchroniser la période", command=self.range_sync)
        self.btn_range.grid(row=0, column=5, padx=(6, 18))
        self.btn_retry = ttk.Button(box, text="Relancer les échecs", command=self.retry)
        self.btn_retry.grid(row=0, column=6)
        self.lbl_hint = ttk.Label(box, text="", style="Muted.TLabel")
        self.lbl_hint.grid(row=1, column=0, columnspan=7, sticky="w", pady=(10, 0))
        yesterday = date.today() - timedelta(days=1)
        self.e_from.insert(0, fr(yesterday))
        self.e_to.insert(0, fr(yesterday))

        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Label(head, text="Déroulement", style="H2.TLabel").pack(side="left")
        self.progress = ttk.Progressbar(head, mode="indeterminate", length=180)
        self.progress.pack(side="right")
        frame = tk.Frame(self, bg=CARD, highlightthickness=1, highlightbackground="#E3E5E8")
        frame.pack(fill="both", expand=True, pady=(8, 0))
        self.console = tk.Text(frame, bg=CARD, fg=TEXT, relief="flat", font=("Consolas", 9), wrap="word",
                               padx=10, pady=8, state="disabled")
        sb = ttk.Scrollbar(frame, command=self.console.yview)
        self.console.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.console.pack(fill="both", expand=True)
        for lvl, col in LEVEL_COLORS.items():
            self.console.tag_configure(lvl, foreground=col)
        self.console.tag_configure("ts", foreground=MUTED)

    def refresh(self):
        counts = {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) n FROM attendances GROUP BY status")}
        self.c_ok.value.config(text=str(counts.get(sync.STATUS_OK, 0)))
        self.c_fail.value.config(text=str(counts.get(sync.STATUS_FAIL, 0)))
        self.c_ign.value.config(text=str(counts.get(sync.STATUS_IGNORED, 0)))
        e = db.query("SELECT COUNT(DISTINCT p.emp_code) seen, COUNT(DISTINCT CASE WHEN e.mapped=1 THEN p.emp_code END) ok, "
                     "COUNT(DISTINCT CASE WHEN e.mapped=0 THEN p.emp_code END) ko FROM punches p "
                     "LEFT JOIN employees e ON e.emp_code = p.emp_code")[0]
        self.c_emp.value.config(text=f"{e['ok']} / {e['seen']}")
        self.c_emp.sub.config(text=f"{e['ko']} non relié(s), écarté(s) sans bloquer" if e["ko"]
                              else "Voir l'onglet Employés")
        n = db.query("SELECT COUNT(*) n, MAX(punch_time) m FROM punches")[0]
        self.c_punch.value.config(text=str(n["n"]))
        self.c_punch.sub.config(text=f"Dernier : {fr_dt(n['m'])}" if n["m"] else "")
        today = db.query("SELECT COUNT(*) n FROM attendances WHERE status=? AND synced_at >= date('now','localtime')",
                         (sync.STATUS_OK,))[0]["n"]
        self.c_ok.sub.config(text=f"{today} envoyée(s) aujourd'hui")
        self.c_fail.sub.config(text="À corriger puis relancer" if counts.get(sync.STATUS_FAIL) else "Rien à corriger")
        last = db.query("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
        if last:
            r = last[0]
            self.c_last.value.config(text=r["status"].capitalize(), fg=RUN_COLORS.get(r["status"], TEXT))
            self.c_last.sub.config(text=f"{fr_dt(r['started_at'])} · {r['trigger']}")
        else:
            self.c_last.value.config(text="Jamais", fg=MUTED)
        s = db.get_settings()
        missing = sync.missing_settings(s)
        if missing:
            self.banner_lbl.config(text="⚠  Configuration incomplète : renseignez " + ", ".join(missing) +
                                        " avant de synchroniser.")
            self.banner.pack(fill="x", pady=(0, 14), before=self.cards)
        else:
            self.banner.pack_forget()
        d_from, d_to = sync.default_range(s)
        self.btn_quick.config(text=f"Synchroniser les {s.get('catchup_days')} derniers jours")
        self.lbl_hint.config(text=f"Les derniers jours = du {fr(d_from)} au {fr(d_to)}. "
                                  "Relancer une synchro ne crée jamais de doublon dans Odoo.")

    def set_busy(self, busy):
        state = "disabled" if busy else "normal"
        for b in (self.btn_quick, self.btn_range, self.btn_retry):
            b.config(state=state)
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def console_clear(self):
        self.console.config(state="normal")
        self.console.delete("1.0", "end")
        self.console.config(state="disabled")

    def console_write(self, level, msg):
        self.console.config(state="normal")
        self.console.insert("end", datetime.now().strftime("%H:%M:%S  "), "ts")
        self.console.insert("end", msg + "\n", level if level in LEVEL_COLORS else "INFO")
        self.console.see("end")
        self.console.config(state="disabled")

    def quick(self):
        d_from, d_to = sync.default_range(db.get_settings())
        self.app.start_sync(d_from, d_to)

    def range_sync(self):
        try:
            d_from, d_to = parse_date(self.e_from.get()), parse_date(self.e_to.get())
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        if d_from > d_to:
            messagebox.showerror(APP_NAME, "La date de début doit précéder la date de fin.")
            return
        self.app.start_sync(d_from, d_to)

    def retry(self):
        a, b = sync.failed_range()
        if not a:
            messagebox.showinfo(APP_NAME, "Aucune présence en échec.")
            return
        self.app.start_sync(a, b, "relance des échecs", fetch=False, only_failed=True)


# =============================================================================
class TableMixin:
    def make_tree(self, parent, columns):
        frame = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground="#E3E5E8")
        tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", selectmode="browse")
        for key, label, width, anchor in columns:
            tree.heading(key, text=label, command=lambda k=key: self.sort(tree, k))
            tree.column(key, width=width, anchor=anchor, stretch=key in ("error", "message", "name"))
        ys = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        xs = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)
        return frame, tree

    def sort(self, tree, col):
        rows = [(tree.set(i, col), i) for i in tree.get_children("")]
        rev = getattr(tree, "_rev", {}).get(col, False)

        def key(v):
            try:
                return (0, float(v[0]))
            except ValueError:
                return (1, v[0].lower())
        rows.sort(key=key, reverse=rev)
        for idx, (_, i) in enumerate(rows):
            tree.move(i, "", idx)
        tree._rev = {col: not rev}


def filters_bar(parent):
    bar = ttk.Frame(parent)
    bar.pack(fill="x", pady=(0, 10))
    return bar


class AttendanceTab(ttk.Frame, TableMixin):
    COLS = [("day", "Date", 90, "center"), ("code", "Code", 70, "center"), ("name", "Employé", 200, "w"),
            ("in", "Entrée", 70, "center"), ("out", "Sortie", 70, "center"), ("hours", "Durée", 70, "center"),
            ("status", "Statut", 90, "center"), ("origin", "Origine", 110, "center"),
            ("place", "Pointeuse", 120, "w"), ("odoo", "ID Odoo", 70, "center"),
            ("synced", "Envoyée le", 130, "center"), ("tries", "Essais", 55, "center"),
            ("error", "Erreur / note", 320, "w")]
    ORIGINS = {"fusion": "Fusion Odoo", "pointeuse": "Pointeuse"}

    def __init__(self, master, app):
        super().__init__(master, padding=16)
        self.app = app
        bar = filters_bar(self)
        ttk.Label(bar, text="Statut").pack(side="left")
        self.f_status = ttk.Combobox(bar, state="readonly", width=12,
                                     values=["Tous", sync.STATUS_OK, sync.STATUS_FAIL, sync.STATUS_IGNORED])
        self.f_status.set("Tous")
        self.f_status.pack(side="left", padx=(6, 14))
        ttk.Label(bar, text="Du").pack(side="left")
        self.f_from = ttk.Entry(bar, width=12)
        self.f_from.pack(side="left", padx=6)
        ttk.Label(bar, text="au").pack(side="left")
        self.f_to = ttk.Entry(bar, width=12)
        self.f_to.pack(side="left", padx=(6, 14))
        ttk.Label(bar, text="Recherche").pack(side="left")
        self.f_q = ttk.Entry(bar, width=22)
        self.f_q.pack(side="left", padx=6)
        ttk.Button(bar, text="Filtrer", command=self.refresh).pack(side="left", padx=6)
        ttk.Button(bar, text="Exporter CSV", command=self.export).pack(side="right")
        self.f_from.insert(0, fr(date.today() - timedelta(days=30)))
        self.f_to.insert(0, fr(date.today()))
        for w in (self.f_from, self.f_to, self.f_q):
            w.bind("<Return>", lambda e: self.refresh())
        self.f_status.bind("<<ComboboxSelected>>", lambda e: self.refresh())

        frame, self.tree = self.make_tree(self, self.COLS)
        frame.pack(fill="both", expand=True)
        for st, col in STATUS_COLORS.items():
            self.tree.tag_configure(st, foreground=col)
        self.tree.bind("<Double-1>", self.detail)
        self.info = ttk.Label(self, text="", foreground=MUTED)
        self.info.pack(anchor="w", pady=(8, 0))
        self.rows = []

    def _where(self):
        sql, params = [], []
        if self.f_status.get() != "Tous":
            sql.append("status = ?")
            params.append(self.f_status.get())
        try:
            if self.f_from.get().strip():
                sql.append("work_date >= ?")
                params.append(str(parse_date(self.f_from.get())))
            if self.f_to.get().strip():
                sql.append("work_date <= ?")
                params.append(str(parse_date(self.f_to.get())))
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
        q = self.f_q.get().strip()
        if q:
            sql.append("(emp_code = ? OR employee_name LIKE ? OR error LIKE ? OR note LIKE ? "
                       "OR in_device LIKE ? OR out_device LIKE ?)")
            params += [q] + [f"%{q}%"] * 5
        return (" WHERE " + " AND ".join(sql)) if sql else "", params

    def refresh(self):
        where, params = self._where()
        self.rows = db.query(f"SELECT * FROM attendances{where} ORDER BY work_date DESC, check_in_local DESC "
                             f"LIMIT {MAX_ROWS}", params)
        self.tree.delete(*self.tree.get_children())
        for r in self.rows:
            dur = ""
            if r["check_out_local"]:
                secs = (datetime.strptime(r["check_out_local"], sync.FMT) -
                        datetime.strptime(r["check_in_local"], sync.FMT)).total_seconds()
                dur = f"{int(secs // 3600)}h{int(secs % 3600 // 60):02d}"
            place = " / ".join(dict.fromkeys(filter(None, [r["in_device"], r["out_device"]])))
            self.tree.insert("", "end", iid=str(r["id"]), tags=(r["status"],), values=(
                fr(date.fromisoformat(r["work_date"])), r["emp_code"], r["employee_name"] or "",
                hm(r["check_in_local"]), hm(r["check_out_local"]), dur, r["status"],
                self.ORIGINS.get(r["origin"] or "pointeuse", r["origin"]), place, r["odoo_id"] or "",
                fr_dt(r["synced_at"]), r["attempts"], r["error"] or r["note"] or ""))
        total = db.query(f"SELECT status, COUNT(*) n FROM attendances{where} GROUP BY status", params)
        parts = [f"{t['n']} {t['status']}" for t in total]
        self.info.config(text=f"{len(self.rows)} ligne(s) affichée(s)"
                              f"{' (limite atteinte)' if len(self.rows) >= MAX_ROWS else ''} · " + ", ".join(parts)
                              + " · Double-cliquez sur une ligne pour le détail.")

    def detail(self, _event):
        sel = self.tree.selection()
        if not sel:
            return
        r = next((x for x in self.rows if str(x["id"]) == sel[0]), None)
        if not r:
            return
        punches = db.query("SELECT punch_time, terminal_alias, terminal_sn FROM punches WHERE emp_code=? "
                           "AND punch_time LIKE ? ORDER BY punch_time", (r["emp_code"], r["work_date"] + "%"))
        lines = [f"Employé : {r['employee_name'] or '?'} (code {r['emp_code']}, id Odoo {r['employee_id'] or '—'})",
                 f"Jour : {fr(date.fromisoformat(r['work_date']))}",
                 f"Entrée : {r['check_in_local']} (UTC {r['check_in_utc']})",
                 f"Sortie : {r['check_out_local'] or '—'} (UTC {r['check_out_utc'] or '—'})",
                 f"Statut : {r['status']} · présence Odoo n° {r['odoo_id'] or '—'} · {r['attempts']} essai(s)",
                 f"Origine : {self.ORIGINS.get(r['origin'] or 'pointeuse', r['origin'])}"
                 f" · pointeuse entrée : {r['in_device'] or '—'} · sortie : {r['out_device'] or '—'}",
                 f"Erreur : {r['error'] or 'aucune'}"]
        if r["note"]:
            lines.append(f"Note : {r['note']}")
        if r["odoo_before"]:
            try:
                before = json.loads(r["odoo_before"])
                lines.append("Valeurs dans Odoo avant la fusion : " + ", ".join(
                    f"{k} = {v}" for k, v in before.items() if v not in (None, False, "")))
            except ValueError:
                pass
        lines += ["", "Pointages du jour :"]
        lines += [f"  {fr_dt(p['punch_time'])}  {p['terminal_alias'] or p['terminal_sn'] or ''}" for p in punches]
        messagebox.showinfo("Détail de la présence", "\n".join(lines))

    def export(self):
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")],
                                            initialfile=f"presences_{date.today()}.csv")
        if not path:
            return
        cols = ["work_date", "emp_code", "employee_id", "employee_name", "check_in_local", "check_out_local",
                "check_in_utc", "check_out_utc", "status", "origin", "in_device", "out_device", "odoo_id",
                "attempts", "synced_at", "error", "note", "odoo_before"]
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(cols)
            for r in self.rows:
                w.writerow([r[c] if r[c] is not None else "" for c in cols])
        messagebox.showinfo(APP_NAME, f"{len(self.rows)} ligne(s) exportée(s).")


class EmployeesTab(ttk.Frame, TableMixin):
    """Correspondance des codes ZKBio Time avec les employés Odoo, et bilan des synchros par employé."""
    COLS = [("code", "Code ZK", 70, "center"), ("bt_name", "Nom dans ZKBio Time", 190, "w"),
            ("state", "Correspondance", 110, "center"), ("odoo_id", "ID Odoo", 70, "center"),
            ("name", "Nom dans Odoo", 200, "w"), ("punches", "Pointages", 75, "center"),
            ("ok", "Validées", 70, "center"), ("fail", "Échecs", 65, "center"),
            ("ignored", "Ignorées", 70, "center"), ("last_sync", "Dernier envoi", 130, "center"),
            ("last_punch", "Dernier pointage", 130, "center"), ("checked", "Vérifié le", 130, "center")]
    FILTERS = ["Tous", "Reliés", "Non reliés", "Archivés dans Odoo", "Avec échecs", "Non vérifiés"]
    STATE_COLORS = {"Relié": GREEN, "Non relié": ORANGE, "Archivé": RED, "Non vérifié": GREY}

    def __init__(self, master, app):
        super().__init__(master, padding=16)
        self.app = app
        bar = filters_bar(self)
        ttk.Label(bar, text="Afficher").pack(side="left")
        self.f_state = ttk.Combobox(bar, state="readonly", width=18, values=self.FILTERS)
        self.f_state.set("Tous")
        self.f_state.pack(side="left", padx=(6, 14))
        ttk.Label(bar, text="Code ou nom").pack(side="left")
        self.f_q = ttk.Entry(bar, width=22)
        self.f_q.pack(side="left", padx=6)
        ttk.Button(bar, text="Filtrer", command=self.refresh).pack(side="left", padx=6)
        self.btn_check = ttk.Button(bar, text="Vérifier dans Odoo", command=self.check)
        self.btn_check.pack(side="right")
        self.f_state.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.f_q.bind("<Return>", lambda e: self.refresh())

        frame, self.tree = self.make_tree(self, self.COLS)
        frame.pack(fill="both", expand=True)
        for st, col in self.STATE_COLORS.items():
            self.tree.tag_configure(st, foreground=col)
        self.tree.bind("<Double-1>", self.open_attendances)
        self.info = ttk.Label(self, text="", foreground=MUTED, wraplength=1100, justify="left")
        self.info.pack(anchor="w", pady=(8, 0))
        self.rows = []

    @staticmethod
    def state(r):
        if r["mapped"] is None:
            return "Non vérifié"
        if not r["mapped"]:
            return "Non relié"
        return "Archivé" if r["odoo_active"] == 0 else "Relié"

    def refresh(self):
        rows = db.query(
            "SELECT p.emp_code, COALESCE(MAX(p.emp_name), e.bt_name) bt_name, COUNT(*) punches, "
            "MAX(p.punch_time) last_punch, e.mapped, e.odoo_id, e.odoo_name, e.odoo_active, e.checked_at, "
            "COALESCE(a.ok, 0) ok, COALESCE(a.fail, 0) fail, COALESCE(a.ign, 0) ignored, a.last_sync "
            "FROM punches p LEFT JOIN employees e ON e.emp_code = p.emp_code "
            "LEFT JOIN (SELECT emp_code, SUM(status=?) ok, SUM(status=?) fail, SUM(status=?) ign, "
            "           MAX(synced_at) last_sync FROM attendances GROUP BY emp_code) a ON a.emp_code = p.emp_code "
            "GROUP BY p.emp_code", (sync.STATUS_OK, sync.STATUS_FAIL, sync.STATUS_IGNORED))
        f, q = self.f_state.get(), self.f_q.get().strip().lower()
        want = {"Reliés": "Relié", "Non reliés": "Non relié", "Archivés dans Odoo": "Archivé",
                "Non vérifiés": "Non vérifié"}.get(f)
        counts = {k: 0 for k in self.STATE_COLORS}
        shown = []
        for r in rows:
            st = self.state(r)
            counts[st] += 1
            if want and st != want:
                continue
            if f == "Avec échecs" and not r["fail"]:
                continue
            if q and q not in " ".join(str(r[k] or "") for k in ("emp_code", "bt_name", "odoo_name")).lower():
                continue
            shown.append((r, st))
        shown.sort(key=lambda t: (0, int(t[0]["emp_code"])) if t[0]["emp_code"].isdigit() else (1, t[0]["emp_code"]))
        self.rows = [r for r, _ in shown]
        self.tree.delete(*self.tree.get_children())
        for r, st in shown:
            self.tree.insert("", "end", iid=r["emp_code"], tags=(st,), values=(
                r["emp_code"], r["bt_name"] or "", st, r["odoo_id"] or "", r["odoo_name"] or "", r["punches"],
                r["ok"], r["fail"], r["ignored"], fr_dt(r["last_sync"]), fr_dt(r["last_punch"]),
                fr_dt(r["checked_at"])))
        self.info.config(text=(
            f"{len(rows)} employé(s) vus dans ZKBio Time : {counts['Relié']} relié(s), {counts['Non relié']} non "
            f"relié(s), {counts['Archivé']} archivé(s) dans Odoo, {counts['Non vérifié']} non vérifié(s). "
            "Les non reliés sont écartés de la synchro sans la bloquer, et pris en compte dès qu'ils existent "
            "dans Odoo. Double-cliquez sur un employé pour voir ses présences."))

    def check(self):
        self.btn_check.config(state="disabled", text="Vérification…")

        def done(res, err):
            self.btn_check.config(state="normal", text="Vérifier dans Odoo")
            if err:
                messagebox.showerror(APP_NAME, f"Vérification impossible :\n\n{err}")
                return
            self.refresh()
            ok, ko = res
            messagebox.showinfo(APP_NAME, f"{ok} employé(s) relié(s) à Odoo, {ko} non relié(s)."
                                if ok or ko else "Aucun pointage reçu de ZKBio Time pour l'instant.")
        self.app.run_in_thread(sync.check_employees, done)

    def open_attendances(self, _event):
        sel = self.tree.selection()
        if not sel:
            return
        t = self.app.tab_att
        t.f_status.set("Tous")
        t.f_q.delete(0, "end")
        t.f_q.insert(0, sel[0])
        t.f_from.delete(0, "end")
        self.app.nb.select(t)
        t.refresh()


class DevicesTab(ttk.Frame, TableMixin):
    """Pointeuses vues dans ZKBio Time et nom écrit comme lieu de pointage dans Odoo."""
    COLS = [("sn", "N° de série", 160, "center"), ("alias", "Nom dans ZKBio Time", 180, "w"),
            ("label", "Nom affiché", 180, "w"), ("place", "Lieu écrit dans Odoo", 240, "w"),
            ("punches", "Pointages", 80, "center"), ("emps", "Employés", 80, "center"),
            ("first", "Premier pointage", 130, "center"), ("last", "Dernier pointage", 130, "center")]

    def __init__(self, master, app):
        super().__init__(master, padding=16)
        self.app = app
        bar = filters_bar(self)
        ttk.Button(bar, text="Renommer la pointeuse", style="Primary.TButton", command=self.rename).pack(side="left")
        ttk.Button(bar, text="Reprendre le nom de ZKBio Time", command=self.reset).pack(side="left", padx=8)
        ttk.Button(bar, text="Actualiser", command=self.refresh).pack(side="right")
        frame, self.tree = self.make_tree(self, self.COLS)
        frame.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.rename())
        self.info = ttk.Label(self, text="", foreground=MUTED, wraplength=1100, justify="left")
        self.info.pack(anchor="w", pady=(8, 0))

    def refresh(self):
        sync.register_devices()
        s = db.get_settings()
        fields = sync.location_fields(s)
        template = s.get("location_template") or "Pointeuse {appareil}"
        rows = db.query(
            "SELECT d.*, COUNT(p.id) n, COUNT(DISTINCT p.emp_code) e, MIN(p.punch_time) a, MAX(p.punch_time) b "
            "FROM devices d LEFT JOIN punches p ON p.terminal_sn = d.sn GROUP BY d.sn ORDER BY d.sn")
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            label = r["label"] or r["alias"] or r["sn"]
            try:
                place = template.format(appareil=label, sn=r["sn"])
            except (KeyError, IndexError, ValueError):
                place = f"Pointeuse {label}"
            self.tree.insert("", "end", iid=r["sn"], values=(
                r["sn"], r["alias"] or "", label, place if fields else "(lieu non écrit)", r["n"], r["e"],
                fr_dt(r["a"]), fr_dt(r["b"])))
        keep = [i for i in keep if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        where = f"{fields[0]} / {fields[1]}" if fields else "aucun champ (désactivé)"
        self.info.config(text=(
            f"{len(rows)} pointeuse(s). Le lieu est écrit dans Odoo, champs {where}, seulement pour l'entrée "
            "ou la sortie prise sur la pointeuse : le lieu d'un pointage fait dans Odoo (télétravail…) reste. "
            "Modèle du texte et champs : onglet Paramètres. Double-cliquez sur une pointeuse pour la renommer."))

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Sélectionnez d'abord une pointeuse dans la liste.")
            return None
        return sel[0]

    def rename(self):
        sn = self._selected()
        if not sn:
            return
        current = self.tree.set(sn, "label")
        from tkinter import simpledialog
        name = simpledialog.askstring(APP_NAME, f"Nom affiché pour la pointeuse {sn} :", initialvalue=current,
                                      parent=self)
        if name is None:
            return
        db.execute("UPDATE devices SET label=? WHERE sn=?", (name.strip() or None, sn))
        self.refresh()

    def reset(self):
        sn = self._selected()
        if sn:
            db.execute("UPDATE devices SET label=alias WHERE sn=?", (sn,))
            self.refresh()


class PunchTab(ttk.Frame, TableMixin):
    COLS = [("time", "Date et heure", 140, "center"), ("code", "Code", 80, "center"),
            ("name", "Nom dans ZKBio Time", 220, "w"), ("state", "État", 110, "center"),
            ("terminal", "Pointeuse", 180, "w"), ("sn", "N° de série", 160, "center"),
            ("bid", "ID ZKBio", 80, "center"), ("fetched", "Reçu le", 140, "center")]

    def __init__(self, master, app):
        super().__init__(master, padding=16)
        bar = filters_bar(self)
        ttk.Label(bar, text="Du").pack(side="left")
        self.f_from = ttk.Entry(bar, width=12)
        self.f_from.pack(side="left", padx=6)
        ttk.Label(bar, text="au").pack(side="left")
        self.f_to = ttk.Entry(bar, width=12)
        self.f_to.pack(side="left", padx=(6, 14))
        ttk.Label(bar, text="Code ou nom").pack(side="left")
        self.f_q = ttk.Entry(bar, width=22)
        self.f_q.pack(side="left", padx=6)
        ttk.Button(bar, text="Filtrer", command=self.refresh).pack(side="left", padx=6)
        self.f_from.insert(0, fr(date.today() - timedelta(days=7)))
        self.f_to.insert(0, fr(date.today()))
        for w in (self.f_from, self.f_to, self.f_q):
            w.bind("<Return>", lambda e: self.refresh())
        frame, self.tree = self.make_tree(self, self.COLS)
        frame.pack(fill="both", expand=True)
        self.info = ttk.Label(self, text="", foreground=MUTED)
        self.info.pack(anchor="w", pady=(8, 0))

    def refresh(self):
        sql, params = [], []
        try:
            if self.f_from.get().strip():
                sql.append("punch_time >= ?")
                params.append(f"{parse_date(self.f_from.get())} 00:00:00")
            if self.f_to.get().strip():
                sql.append("punch_time <= ?")
                params.append(f"{parse_date(self.f_to.get())} 23:59:59")
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
        q = self.f_q.get().strip()
        if q:
            sql.append("(emp_code LIKE ? OR emp_name LIKE ?)")
            params += [f"%{q}%"] * 2
        where = (" WHERE " + " AND ".join(sql)) if sql else ""
        rows = db.query(f"SELECT * FROM punches{where} ORDER BY punch_time DESC LIMIT {MAX_ROWS}", params)
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            self.tree.insert("", "end", values=(fr_dt(r["punch_time"]), r["emp_code"], r["emp_name"] or "",
                                                r["punch_state"] or "", r["terminal_alias"] or "",
                                                r["terminal_sn"] or "", r["biotime_id"] or "", fr_dt(r["fetched_at"])))
        self.info.config(text=f"{len(rows)} pointage(s) affiché(s). Ce sont les données brutes reçues de "
                              "ZKBio Time, avant calcul des présences.")


class LogsTab(ttk.Frame, TableMixin):
    RUN_COLS = [("id", "N°", 50, "center"), ("start", "Début", 130, "center"), ("end", "Fin", 130, "center"),
                ("trigger", "Origine", 150, "w"), ("period", "Période", 170, "center"),
                ("status", "Statut", 90, "center"), ("fetched", "Pointages", 80, "center"),
                ("created", "Créées", 65, "center"), ("updated", "MàJ", 55, "center"),
                ("skipped", "Inchangées", 80, "center"), ("failed", "Échecs", 65, "center"),
                ("ignored", "Ignorées", 70, "center"), ("message", "Message", 260, "w")]
    LOG_COLS = [("ts", "Heure", 140, "center"), ("level", "Niveau", 70, "center"), ("message", "Message", 900, "w")]

    def __init__(self, master, app):
        super().__init__(master, padding=16)
        bar = filters_bar(self)
        ttk.Label(bar, text="Historique des synchronisations (sélectionnez-en une pour voir son journal)",
                  style="H2.TLabel").pack(side="left")
        ttk.Button(bar, text="Actualiser", command=self.refresh).pack(side="right")
        ttk.Button(bar, text="Exporter le journal", command=self.export).pack(side="right", padx=8)
        pane = ttk.PanedWindow(self, orient="vertical")
        pane.pack(fill="both", expand=True)
        f1, self.runs = self.make_tree(pane, self.RUN_COLS)
        f2, self.logs = self.make_tree(pane, self.LOG_COLS)
        pane.add(f1, weight=2)
        pane.add(f2, weight=3)
        for st, col in RUN_COLORS.items():
            self.runs.tag_configure(st, foreground=col)
        for lvl, col in LEVEL_COLORS.items():
            self.logs.tag_configure(lvl, foreground=col)
        self.runs.bind("<<TreeviewSelect>>", lambda e: self.show_logs())

    def refresh(self):
        keep = self.runs.selection()
        self.runs.delete(*self.runs.get_children())
        for r in db.query("SELECT * FROM runs ORDER BY id DESC LIMIT 500"):
            period = f"{fr(date.fromisoformat(r['date_from']))} → {fr(date.fromisoformat(r['date_to']))}" \
                if r["date_from"] else ""
            self.runs.insert("", "end", iid=str(r["id"]), tags=(r["status"],), values=(
                r["id"], fr_dt(r["started_at"]), fr_dt(r["finished_at"]), r["trigger"], period, r["status"],
                r["fetched"], r["created"], r["updated"], r["skipped"], r["failed"], r["ignored"], r["message"] or ""))
        children = self.runs.get_children()
        target = keep[0] if keep and keep[0] in children else (children[0] if children else None)
        if target:
            self.runs.selection_set(target)
        self.show_logs()

    def show_logs(self):
        self.logs.delete(*self.logs.get_children())
        sel = self.runs.selection()
        if not sel:
            return
        for r in db.query("SELECT * FROM logs WHERE run_id=? ORDER BY id", (int(sel[0]),)):
            self.logs.insert("", "end", tags=(r["level"],), values=(fr_dt(r["ts"]) + r["ts"][16:19], r["level"],
                                                                     r["message"]))

    def export(self):
        sel = self.runs.selection()
        if not sel:
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Texte", "*.txt")],
                                            initialfile=f"synchro_{sel[0]}.txt")
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            for r in db.query("SELECT * FROM logs WHERE run_id=? ORDER BY id", (int(sel[0]),)):
                f.write(f"{r['ts']}  [{r['level']}]  {r['message']}\n")


# =============================================================================
class SettingsTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.vars = {}
        self.s = db.get_settings()

        # Pied fixe (Enregistrer) + zone défilante pour le formulaire
        foot = tk.Frame(self, bg=BG)
        foot.pack(side="bottom", fill="x", padx=16, pady=(8, 12))
        ttk.Button(foot, text="Enregistrer", style="Primary.TButton", command=self.save).pack(side="left")
        ttk.Button(foot, text="Ouvrir le dossier des données", command=lambda: os.startfile(db.data_dir())).pack(
            side="left", padx=10)
        self.saved_lbl = ttk.Label(foot, text="", foreground=GREEN)
        self.saved_lbl.pack(side="left", padx=10)

        holder = ttk.Frame(self)
        holder.pack(side="top", fill="both", expand=True)
        self.canvas = tk.Canvas(holder, bg=BG, highlightthickness=0)
        vsb = ttk.Scrollbar(holder, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        cols = ttk.Frame(self.canvas, padding=16)
        win = self.canvas.create_window((0, 0), window=cols, anchor="nw")
        cols.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(win, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        cols.columnconfigure(0, weight=1, uniform="c")
        cols.columnconfigure(1, weight=1, uniform="c")

        # --- Synchronisation quotidienne (en premier : c'est le réglage le plus important)
        auto = ttk.LabelFrame(cols, text="Synchronisation quotidienne", padding=14)
        auto.grid(row=0, column=0, columnspan=2, sticky="nsew", pady=(0, 10))
        self.vars["auto_enabled"] = tk.StringVar(value=self.s.get("auto_enabled", "1"))
        line = ttk.Frame(auto, style="Card.TFrame")
        line.grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(line, text="Synchroniser automatiquement chaque jour à", onvalue="1", offvalue="0",
                        variable=self.vars["auto_enabled"]).pack(side="left")
        hh, mm = (self.s.get("auto_time") or "23:59").split(":")
        self.vars["auto_time"] = tk.StringVar(value=f"{hh}:{mm}")
        self.hour = tk.StringVar(value=hh)
        self.minute = tk.StringVar(value=mm)
        spin = dict(width=3, wrap=True, format="%02.0f", font=("Segoe UI Semibold", 12), justify="center",
                    state="readonly", readonlybackground="white", relief="solid", bd=1)
        tk.Spinbox(line, from_=0, to=23, textvariable=self.hour, **spin).pack(side="left", padx=(10, 2))
        tk.Label(line, text=":", bg=CARD, font=("Segoe UI Semibold", 12)).pack(side="left")
        tk.Spinbox(line, from_=0, to=59, textvariable=self.minute, **spin).pack(side="left", padx=(2, 10))
        self.hour.set(hh)
        self.minute.set(mm)
        ttk.Label(line, text="(par défaut 23:59)", style="Muted.TLabel").pack(side="left")
        status_line = ttk.Frame(auto, style="Card.TFrame")
        status_line.grid(row=1, column=0, sticky="we", pady=(10, 0))
        self.task_lbl = tk.Label(status_line, text="", bg=CARD, fg=MUTED, justify="left", anchor="w",
                                 wraplength=640, font=("Segoe UI", 9))
        self.task_lbl.pack(side="left", fill="x", expand=True)
        self.btn_test_task = ttk.Button(status_line, text="Tester la tâche maintenant", command=self.test_task)
        self.btn_test_task.pack(side="right", padx=(10, 0))
        ttk.Button(status_line, text="Diagnostic", command=self.show_task_log).pack(side="right")
        ttk.Label(auto, text="À l'enregistrement, une tâche planifiée Windows est créée ou mise à jour : la synchro "
                             "tourne même logiciel fermé et sans session ouverte. Windows demande une fois les droits "
                             "administrateur. Chaque synchro reprend les derniers jours, aujourd'hui inclus.",
                  style="Muted.TLabel", wraplength=900, justify="left").grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Separator(auto).grid(row=3, column=0, sticky="we", pady=12)
        bg = ttk.Frame(auto, style="Card.TFrame")
        bg.grid(row=4, column=0, sticky="w")
        ttk.Label(bg, text="Arrière-plan", style="CardTitle.TLabel").pack(anchor="w")
        self.vars["close_to_tray"] = tk.StringVar(value=self.s.get("close_to_tray", "1"))
        self.vars["start_with_windows"] = tk.StringVar(
            value="1" if background.startup_enabled() else self.s.get("start_with_windows", "1"))
        ttk.Checkbutton(bg, text="Fermer la fenêtre garde le logiciel actif en arrière-plan (icône près de l'horloge)",
                        onvalue="1", offvalue="0", variable=self.vars["close_to_tray"]).pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(bg, text="Démarrer avec Windows, directement en arrière-plan", onvalue="1", offvalue="0",
                        variable=self.vars["start_with_windows"]).pack(anchor="w", pady=(4, 0))
        ttk.Label(bg, text="Clic sur l'icône : ouvrir · clic droit : Synchroniser maintenant ou Quitter. Une "
                           "notification résume chaque synchro faite en arrière-plan.",
                  style="Muted.TLabel", wraplength=900, justify="left").pack(anchor="w", pady=(6, 0))

        od = ttk.LabelFrame(cols, text="Odoo", padding=14)
        od.grid(row=1, column=0, rowspan=2, sticky="nsew", padx=(0, 10))
        self.combo(od, 0, "Version d'Odoo", "odoo_version", {"18": "Odoo 18", "19": "Odoo 19", "20": "Odoo 20"})
        self.combo(od, 1, "Protocole de l'API", "odoo_protocol", PROTOCOLS)
        self.entry(od, 2, "URL d'Odoo", "odoo_url", hint="ex. https://monentreprise.odoo.com")
        self.entry(od, 4, "Base de données", "odoo_db", hint="obligatoire en JSON-RPC")
        self.entry(od, 6, "Identifiant (e-mail)", "odoo_login", hint="utilisé en JSON-RPC (Odoo 18)")
        self.entry(od, 8, "Clé API", "odoo_key", secret=True, hint="Mon profil › Sécurité du compte")
        self.combo(od, 10, "Code ZKBio Time = champ Odoo", "odoo_match_field", sync.MATCH_FIELDS)
        self.proto_hint = ttk.Label(od, text="", style="Muted.TLabel", wraplength=460, justify="left")
        self.proto_hint.grid(row=12, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(od, text="Tester la connexion Odoo", command=self.test_odoo).grid(
            row=13, column=0, columnspan=2, sticky="w", pady=(12, 0))
        self.vars["odoo_version"].trace_add("write", lambda *a: self._proto_hint())
        self.vars["odoo_protocol"].trace_add("write", lambda *a: self._proto_hint())

        bt = ttk.LabelFrame(cols, text="ZKBio Time", padding=14)
        bt.grid(row=1, column=1, sticky="nsew")
        self.entry(bt, 0, "URL de ZKBio Time", "bt_url", hint="ex. http://localhost:8081")
        self.entry(bt, 2, "Utilisateur (superutilisateur)", "bt_user", hint="compte dédié, ex. api_odoo")
        self.entry(bt, 4, "Mot de passe", "bt_password", secret=True)
        ttk.Button(bt, text="Tester la connexion ZKBio Time", command=self.test_bt).grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(12, 0))

        sy = ttk.LabelFrame(cols, text="Règles de calcul", padding=14)
        sy.grid(row=2, column=1, sticky="nsew", pady=(10, 0))
        self.combo(sy, 0, "Règle de calcul", "rule", sync.RULES)
        self.entry(sy, 1, "Fuseau horaire des pointeuses", "timezone", width=20, inline=True)
        self.entry(sy, 2, "Écart minimum entre 2 pointages (min)", "min_gap_minutes", width=6, inline=True)
        self.entry(sy, 3, "Jours repris à chaque synchro", "catchup_days", width=6, inline=True)

        sp = ttk.LabelFrame(cols, text="Jour avec un seul pointage", padding=14)
        sp.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        self.entry(sp, 0, "Heure limite (HH:MM)", "single_cutoff", width=8, inline=True)
        self.combo(sp, 1, "Pointage avant l'heure limite", "single_before", sync.SINGLE_BEFORE)
        self.combo(sp, 2, "Pointage à partir de l'heure limite", "single_after", sync.SINGLE_AFTER)
        ttk.Label(sp, style="Muted.TLabel", wraplength=900, justify="left", text=(
            "Odoo (18, 19 et 20) exige toujours une heure d'entrée : une sortie seule est impossible. "
            "Une entrée seule reste ouverte dans Odoo, qui n'accepte qu'une présence ouverte par employé : "
            "activez le « départ automatique » dans Odoo › Présences › Configuration pour la fermer. "
            "Si la sortie arrive plus tard, la présence est complétée.")).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))

        mg = ttk.LabelFrame(cols, text="Présences déjà pointées dans Odoo (à distance, télétravail…)", padding=14)
        mg.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        self.vars["merge_enabled"] = tk.StringVar(value=self.s.get("merge_enabled", "1"))
        ttk.Checkbutton(mg, text="Fusionner avec les pointages de l'appareil le même jour", onvalue="1",
                        offvalue="0", variable=self.vars["merge_enabled"]).grid(row=0, column=0, columnspan=2,
                                                                                sticky="w", pady=(0, 6))
        self.combo(mg, 1, "Entrée", "merge_in", sync.MERGE_IN)
        self.combo(mg, 2, "Sortie", "merge_out", sync.MERGE_OUT)
        self.combo(mg, 3, "Présence Odoo terminée avant l'arrivée", "merge_closed_before", sync.MERGE_BEFORE)
        ttk.Label(mg, style="Muted.TLabel", wraplength=900, justify="left", text=(
            "Exemple : entrée faite dans Odoo à 09:00 (télétravail), puis pointeuse à 11:00 et 17:05 → la présence Odoo "
            "est gardée et reçoit la sortie 17:05 avec le lieu de la pointeuse. Un seul pointage sur l'appareil "
            "suit l'heure limite : avant = arrivée sur place (rien ne change), après = sortie. Une sortie "
            "« départ automatique » d'Odoo est toujours remplacée par l'appareil. Chaque modification est notée "
            "dans l'onglet Présences (origine « Fusion Odoo », avec les valeurs d'avant).")).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

        lc = ttk.LabelFrame(cols, text="Lieu de pointage écrit dans Odoo", padding=14)
        lc.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        self.entry(lc, 0, "Texte du lieu", "location_template", width=34, inline=True)
        self.combo(lc, 1, "Champs Odoo", "location_field", sync.LOCATION_FIELDS)
        self.combo(lc, 2, "Mode de pointage écrit", "device_mode", sync.DEVICE_MODES)
        ttk.Label(lc, style="Muted.TLabel", wraplength=900, justify="left", text=(
            "{appareil} est remplacé par le nom de la pointeuse (onglet Appareils), ex. « Pointeuse {appareil} » → "
            "« Pointeuse Mariste ». Odoo 18 a les champs in_city/out_city ; Odoo 19 et 20 les ont remplacés par "
            "in_location/out_location. Le mode « Kiosque » permet de filtrer dans Odoo les présences venant "
            "de la pointeuse.")).grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self._proto_hint()
        self._task_status()

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    # --- Champs -------------------------------------------------------------
    def entry(self, parent, row, label, key, secret=False, hint=None, width=48, inline=False):
        var = tk.StringVar(value=self.s.get(key, ""))
        self.vars[key] = var
        if inline:
            ttk.Label(parent, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(parent, textvariable=var, width=width).grid(row=row, column=1, sticky="w", pady=4)
            return
        head = ttk.Frame(parent, style="Card.TFrame")
        head.grid(row=row, column=0, columnspan=2, sticky="we", pady=(8, 2))
        ttk.Label(head, text=label, style="Card.TLabel").pack(side="left")
        if hint:
            ttk.Label(head, text=hint, style="Muted.TLabel").pack(side="right")
        box = ttk.Frame(parent, style="Card.TFrame")
        box.grid(row=row + 1, column=0, columnspan=2, sticky="we")
        parent.columnconfigure(1, weight=1)
        e = ttk.Entry(box, textvariable=var, width=width, show="•" if secret else "")
        e.pack(side="left", fill="x", expand=True)
        if secret:
            shown = tk.BooleanVar(value=False)
            ttk.Checkbutton(box, text="Afficher", variable=shown,
                            command=lambda: e.config(show="" if shown.get() else "•")).pack(side="left", padx=8)

    def combo(self, parent, row, label, key, choices):
        ttk.Label(parent, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=4, padx=(0, 10))
        var = tk.StringVar(value=self.s.get(key, ""))
        self.vars[key] = var
        labels = list(choices.values())
        cb = ttk.Combobox(parent, state="readonly", values=labels, width=44)
        cb.set(choices.get(var.get(), labels[0]))
        cb.grid(row=row, column=1, sticky="we", pady=4)
        cb.bind("<<ComboboxSelected>>",
                lambda e: var.set(next(k for k, v in choices.items() if v == cb.get())))

    def values(self):
        try:
            self.vars["auto_time"].set(f"{int(self.hour.get()):02d}:{int(self.minute.get()):02d}")
        except ValueError:
            pass
        return {k: v.get().strip() for k, v in self.vars.items()}

    def _proto_hint(self):
        from .odoo import resolve_protocol
        p = resolve_protocol(self.vars["odoo_version"].get(), self.vars["odoo_protocol"].get())
        if p == "json2":
            txt = ("JSON-2 : clé API envoyée en jeton « bearer » sur /json/2/<modèle>/<méthode>. "
                   "Recommandé pour Odoo 19 et 20 (JSON-RPC y est déprécié).")
        else:
            txt = ("JSON-RPC : authentification avec base + identifiant + clé API sur /jsonrpc. "
                   "Recommandé pour Odoo 18. Sur Odoo Online, l'accès API demande le plan Custom.")
        self.proto_hint.config(text=txt)

    # --- Actions ------------------------------------------------------------
    def validate(self, v):
        try:
            int(v["min_gap_minutes"] or 0)
            if int(v["catchup_days"]) < 1:
                raise ValueError
        except ValueError:
            raise ValueError("Écart minimum et jours repris doivent être des nombres entiers (jours ≥ 1).")
        try:
            datetime.strptime(v["auto_time"], "%H:%M")
        except ValueError:
            raise ValueError("L'heure de synchro doit être au format HH:MM, ex. 23:59.")
        if sync.norm_hhmm(v["single_cutoff"], None) is None:
            raise ValueError("L'heure limite du pointage seul doit être au format HH:MM, ex. 13:00.")
        v["single_cutoff"] = sync.norm_hhmm(v["single_cutoff"])
        v["location_template"] = v.get("location_template") or "Pointeuse {appareil}"
        try:
            v["location_template"].format(appareil="Test", sn="SN")
        except (KeyError, IndexError, ValueError):
            raise ValueError("Texte du lieu : seuls {appareil} et {sn} sont autorisés entre accolades.")
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(v["timezone"])
        except Exception:
            raise ValueError(f"Fuseau horaire inconnu : {v['timezone']} (ex. Africa/Dakar).")

    def save(self, quiet=False):
        v = self.values()
        try:
            self.validate(v)
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return False
        db.save_settings(v)
        if v["start_with_windows"] == "1" and not background.startup_enabled() or \
                v["start_with_windows"] != "1" and background.startup_enabled():
            if not background.set_startup(v["start_with_windows"] == "1"):
                messagebox.showwarning(APP_NAME, "Le démarrage avec Windows n'a pas pu être modifié.")
        self.app.refresh_all()
        if not quiet:
            self.saved_lbl.config(text="Paramètres enregistrés.")
            self.after(6000, lambda: self.saved_lbl.config(text=""))
        self._apply_schedule(v, quiet)
        return True

    def test_odoo(self):
        v = self.values()

        def go():
            c = OdooClient(v["odoo_url"], v["odoo_db"], v["odoo_login"], v["odoo_key"], v["odoo_version"],
                           v["odoo_protocol"])
            ver, n = c.test()
            return c.protocol, ver, n

        def done(res, err):
            if err:
                messagebox.showerror("Test Odoo", f"Échec de la connexion :\n\n{err}")
            else:
                proto, ver, n = res
                messagebox.showinfo("Test Odoo", f"Connexion réussie en {proto.upper()}.\n\n"
                                                 f"Version du serveur : {ver or 'non communiquée'}\n"
                                                 f"Employés accessibles : {n}\n"
                                                 "Accès aux présences (hr.attendance) : OK")
        self.app.run_in_thread(go, done)

    def test_bt(self):
        v = self.values()

        def go():
            return BioTimeClient(v["bt_url"], v["bt_user"], v["bt_password"]).test()

        def done(res, err):
            if err:
                messagebox.showerror("Test ZKBio Time", f"Échec de la connexion :\n\n{err}")
            else:
                messagebox.showinfo("Test ZKBio Time", "Connexion réussie, jeton obtenu.\n\n"
                                                       f"Pointages disponibles dans ZKBio Time : {res}")
        self.app.run_in_thread(go, done)

    def _apply_schedule(self, v, quiet):
        """Crée, met à jour ou supprime la tâche Windows selon les réglages (droits admin demandés si besoin)."""
        want = v["auto_enabled"] == "1"
        current = winTask.status()
        if want and (not current or current.get("time") != v["auto_time"]):
            action, fn = "create", lambda: winTask.install(v["auto_time"])
        elif not want and current:
            action, fn = "remove", winTask.remove
        else:
            self._task_status(current)
            return

        def done(res, err):
            ok, msg = res if res else (False, str(err))
            if not ok:
                if action == "create":
                    messagebox.showwarning(APP_NAME, "La tâche planifiée Windows n'a pas pu être créée.\n\n"
                                                     f"{msg}\n\nLa synchro de {v['auto_time']} se fera seulement "
                                                     "si le logiciel est ouvert. Réessayez en enregistrant de "
                                                     "nouveau et en acceptant les droits administrateur.")
                else:
                    messagebox.showwarning(APP_NAME, f"La tâche planifiée n'a pas pu être supprimée.\n\n{msg}")
            elif not quiet:
                self.saved_lbl.config(text="Paramètres enregistrés · synchro quotidienne à " + v["auto_time"]
                                      if action == "create" else "Paramètres enregistrés · synchro auto désactivée")
            self._task_status()
            self.app.refresh_all()
        self.app.run_in_thread(fn, done)

    def test_task(self):
        """Lance la vraie tâche Windows, puis attend qu'une synchro apparaisse dans les journaux."""
        if not winTask.status():
            messagebox.showinfo(APP_NAME, "Aucune tâche Windows : cochez la synchro automatique puis Enregistrer.")
            return
        before = (db.query("SELECT MAX(id) m FROM runs")[0]["m"] or 0)
        self.btn_test_task.config(state="disabled", text="Test en cours…")

        def done(res, err):
            ok, msg = res if res else (False, str(err))
            if not ok:
                self.btn_test_task.config(state="normal", text="Tester la tâche maintenant")
                messagebox.showerror(APP_NAME, msg)
                return
            self._wait_task_run(before, 0)
        self.app.run_in_thread(winTask.run_now, done)

    def _wait_task_run(self, before, waited):
        rows = db.query("SELECT * FROM runs WHERE id > ? AND trigger LIKE 'planifié%' ORDER BY id DESC LIMIT 1",
                        (before,))
        if rows and rows[0]["status"] != "en cours":
            r = rows[0]
            self.btn_test_task.config(state="normal", text="Tester la tâche maintenant")
            self.app.refresh_all()
            messagebox.showinfo(APP_NAME, "La tâche Windows fonctionne : elle a lancé une synchronisation.\n\n"
                                          f"Résultat : {r['status']} — {r['message'] or 'aucun message'}\n"
                                          f"{r['created']} créée(s), {r['failed']} en échec.\n\n"
                                          "Elle est visible dans l'onglet Journaux.")
            return
        if waited >= 120:
            self.btn_test_task.config(state="normal", text="Tester la tâche maintenant")
            messagebox.showwarning(APP_NAME, "La tâche a été lancée mais aucune synchronisation n'est apparue "
                                             "après 2 minutes.\n\nDiagnostic :\n" + winTask.log_tail(10))
            return
        self.after(3000, lambda: self._wait_task_run(before, waited + 3))

    def show_task_log(self):
        text = winTask.log_tail(25) or "Journal vide pour l'instant."
        messagebox.showinfo("Diagnostic de la tâche planifiée", f"{winTask.log_path()}\n\n{text}")

    def _task_status(self, info=None):
        info = info if info is not None else winTask.status()
        self.app.task_info = info
        enabled = self.vars["auto_enabled"].get() == "1"
        if info:
            last = f" · dernière : {info['last']} (code {info['result']})" if info.get("last") and \
                "N/A" not in info["last"] and "1999" not in info["last"] else ""
            self.task_lbl.config(text=f"✔  Tâche Windows active : chaque jour à {info.get('time') or '?'} · "
                                      f"prochaine exécution : {info.get('next') or '?'}{last}", fg=GREEN)
        elif enabled:
            self.task_lbl.config(text="⚠  Tâche Windows pas encore créée : cliquez sur Enregistrer. En attendant, "
                                      "la synchro ne se fait que si le logiciel est ouvert.", fg=ORANGE)
        else:
            self.task_lbl.config(text="Synchro automatique désactivée : utilisez les boutons du tableau de bord.",
                                 fg=MUTED)
