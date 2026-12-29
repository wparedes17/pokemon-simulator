"""Flask server: serves the page and passes requests to one worker process per format and mode. Local use only."""
import json, os, shutil, subprocess, sys, threading
from pathlib import Path
from urllib.parse import urlsplit
from flask import Flask, jsonify, render_template, request

ROOT = Path(__file__).resolve().parent.parent.parent
FORMATS, MODES = ("singles", "doubles"), ("live", "practice")
SEED = ("stats.json", "team.json", "battle_model.json", "matches.jsonl", "seen_items.json")       # what a practice match borrows from the real data
LOCAL = ("127.0.0.1", "localhost")

class Worker:
    def __init__(self, fmt, data):
        self.fmt, self.base, self.dir = fmt, data, data / "doubles" if fmt == "doubles" else data
        self.lock, self.p, self.sig = threading.Lock(), None, None
    def signature(self):
        """data that workers cache: after a new download, build or training the worker must restart"""
        return [(f, (self.dir / f).stat().st_mtime_ns) for f in SEED[:3] if (self.dir / f).exists()]
    def stop(self):
        if self.p:
            self.p.stdin.close()
            try: self.p.wait(5)
            except subprocess.TimeoutExpired: self.p.kill(); self.p.wait()
            self.p.stdout.close(); self.p = None
    def ask(self, req):
        with self.lock:
            for f in SEED[:2]:
                if not (self.dir / f).exists():
                    d = "doubles " if self.fmt == "doubles" else ""; return dict(error=f"{self.dir / f} is missing. Run: python -m champs {d}{'download' if f == 'stats.json' else 'build'}")
            if self.p and (self.p.poll() is not None or self.signature() != self.sig): self.stop()
            if not self.p:
                env = {**os.environ, "CHAMPS_FORMAT": self.fmt, "CHAMPS_DATA": str(self.base), "PYTHONIOENCODING": "utf-8"}
                self.p = subprocess.Popen([sys.executable, "-m", "champs.ui.worker"], cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
            try: self.p.stdin.write(json.dumps(req) + "\n"); self.p.stdin.flush(); a = self.p.stdout.readline()
            except (BrokenPipeError, OSError): a = ""
            if not a: self.stop(); return dict(error="The engine stopped unexpectedly; see the terminal. Your match is saved: reload the page.")
            self.sig = self.signature(); return json.loads(a)

def seed_practice(src, dst):
    """fresh copy of the real data, so nothing done in practice reaches it"""
    dst.mkdir(parents=True, exist_ok=True)
    for f in SEED:
        if (src / f).exists(): shutil.copy2(src / f, dst / f)
        else: (dst / f).unlink(missing_ok=True)

def create_app(data=None, practice=None):
    data = Path(data or ROOT / "data"); practice = Path(practice or ROOT / "practice"); app = Flask(__name__)
    W = {(f, m): Worker(f, data if m == "live" else practice) for f in FORMATS for m in MODES}; app.workers = W

    @app.before_request
    def local_only():
        """other web pages must not be able to talk to this server"""
        if (urlsplit("//" + request.host).hostname or "") not in LOCAL: return jsonify(error="Local use only"), 403
        o = request.headers.get("Origin")
        if o and urlsplit(o).netloc != request.host: return jsonify(error="Wrong origin"), 403

    @app.get("/")
    def page(): return render_template("index.html")

    @app.post("/api/<fmt>/<mode>/<op>")
    def api(fmt, mode, op):
        if (fmt, mode) not in W: return jsonify(error="Unknown format or mode"), 404
        r = request.get_json()                                                   # 415 unless it is JSON
        if not isinstance(r, dict): return jsonify(error="Bad request"), 400
        w = W[(fmt, mode)]; real = W[(fmt, "live")]
        if mode == "practice" and (not (w.dir / "stats.json").exists() or op == "new" and (r.get("force") or not (w.dir / "live.json").exists())):
            with w.lock: seed_practice(real.dir, w.dir)
        a = w.ask({**r, "op": op}); return jsonify(a), 400 if "error" in a else 200

    @app.after_request
    def fresh(resp): resp.headers["Cache-Control"] = "no-store"; return resp
    return app

def run(port=5050, browser=True):
    from werkzeug.serving import make_server
    app = create_app()
    try: srv = make_server("127.0.0.1", port, app, threaded=True)
    except (OSError, SystemExit): raise SystemExit(f"Port {port} is busy. Try: python -m champs ui --port {port + 1}")
    url = f"http://127.0.0.1:{port}/"; print(f"Champs UI: {url}   (Ctrl+C to stop; a match in progress is kept)")
    if browser: import webbrowser; threading.Timer(.5, webbrowser.open, [url]).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: print("\nStopped.")
    finally:
        for w in app.workers.values(): w.stop()
