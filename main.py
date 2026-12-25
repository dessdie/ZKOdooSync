"""ZK Odoo Sync : synchronisation des présences ZKBio Time → Odoo 18 / 19 / 20.

    python main.py                 ouvre le logiciel
    python main.py --sync          synchro des N derniers jours, sans fenêtre (tâche planifiée)
    python main.py --sync --from 2026-12-01 --to 2026-12-15
    python main.py --retry         relance les présences en échec
    python main.py --background    démarre caché, icône près de l'horloge (démarrage avec Windows)
"""
import argparse
import sys
from datetime import date


def main():
    parser = argparse.ArgumentParser(description="Synchronisation ZKBio Time → Odoo")
    parser.add_argument("--sync", action="store_true", help="synchroniser sans ouvrir la fenêtre")
    parser.add_argument("--retry", action="store_true", help="relancer les présences en échec")
    parser.add_argument("--from", dest="date_from", help="date de début AAAA-MM-JJ")
    parser.add_argument("--to", dest="date_to", help="date de fin AAAA-MM-JJ")
    parser.add_argument("--background", action="store_true",
                        help="démarrer en arrière-plan (icône près de l'horloge, fenêtre cachée)")
    parser.add_argument("--install-task", metavar="HH:MM", help="créer la tâche planifiée (administrateur)")
    parser.add_argument("--remove-task", action="store_true", help="supprimer la tâche planifiée (administrateur)")
    parser.add_argument("--run-task", action="store_true", help="lancer la tâche planifiée maintenant (administrateur)")
    args = parser.parse_args()

    if args.install_task or args.remove_task:
        # Lancé en administrateur (par le logiciel ou l'installateur). Une tâche SYSTÈME est invisible pour un
        # compte non élevé : on la vérifie ici, et on note le résultat dans la base partagée.
        from zkodoo import db, winTask
        db.init()
        return winTask.apply_elevated(args.install_task)

    if args.run_task:
        from zkodoo import db, winTask
        db.init()
        return winTask.run_direct()

    from zkodoo import db, sync
    db.init()

    if args.sync or args.retry:
        import getpass
        from zkodoo import winTask

        def echo(level, msg):
            try:
                print(f"[{level}] {msg}", flush=True)
            except Exception:
                pass

        # Trace de chaque lancement (utile pour vérifier que la tâche Windows se déclenche bien)
        winTask.log(f"synchro lancée en ligne de commande ({' '.join(sys.argv[1:])}) · compte {getpass.getuser()}")
        try:
            code = _sync_cli(args, db, sync, echo)
        except Exception as e:
            winTask.log(f"synchro en ligne de commande : ERREUR {type(e).__name__} : {e}")
            raise
        winTask.log(f"synchro en ligne de commande terminée · code {code}")
        return code

    # Fenêtre : une seule instance. Un 2e lancement réaffiche la fenêtre du logiciel déjà ouvert.
    from zkodoo import background
    instance = background.SingleInstance()
    holder = {}
    if not instance.acquire(lambda: holder["app"].events.put(("tray", "show")) if "app" in holder else None):
        if not args.background:
            background.SingleInstance.wake_existing()
        return 0
    from zkodoo.gui import App
    app = App(start_hidden=args.background)
    holder["app"] = app
    app.mainloop()
    instance.release()
    return 0


def _sync_cli(args, db, sync, echo):
    try:
        if args.retry:
            a, b = sync.failed_range()
            if not a:
                echo("INFO", "Aucune présence en échec.")
                return 0
            run_id = sync.run_sync(a, b, "relance (ligne de commande)", fetch=False, callback=echo, only_failed=True)
        else:
            d_from, d_to = sync.default_range(db.get_settings())
            if args.date_from:
                d_from = date.fromisoformat(args.date_from)
            if args.date_to:
                d_to = date.fromisoformat(args.date_to)
            trigger = "ligne de commande" if (args.date_from or args.date_to) else "planifié (tâche Windows)"
            run_id = sync.run_sync(d_from, d_to, trigger, callback=echo)
    except sync.SyncBusy as e:
        echo("WARN", str(e))
        return 2
    run = db.query("SELECT status FROM runs WHERE id=?", (run_id,))[0]
    return 1 if run["status"] == "erreur" else 0

if __name__ == "__main__":
    sys.exit(main())
