# -*- coding: utf-8 -*-
"""
Interface web do Conversor Avançado (Flask).

Rotas finas: JSON in/out. A geração roda o core/pipeline.py numa thread
(sem subprocess); o log vai por SSE e o download é por job (sem
"arquivo mais recente da pasta").
"""
import io
import json
import logging
import os
import queue
import re
import threading
import time
import uuid

from flask import Flask, Response, jsonify, render_template, request, send_file

from core import db, schema, suggest
from core.config import RunConfig
from core.errors import ConversionError, ValidationFailed
from erps import registry

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILES_DIR = os.path.join(BASE_DIR, "profiles")
OUTPUT_DIR = os.path.join(BASE_DIR, "saida")
os.makedirs(PROFILES_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

app = Flask(__name__, template_folder="web/templates",
            static_folder="web/static")
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024   # upload de planilhas

# Segunda página: manipulação em massa de planilhas (/planilhas)
from planilhas.routes import bp as planilhas_bp  # noqa: E402
app.register_blueprint(planilhas_bp)

# jobs em memória: {id: {"queue": Queue, "done": bool, "summary": dict|None,
#                        "path": str|None, "error": str|None, "ts": float}}
JOBS: dict = {}
_JOB_TTL = 3600  # limpeza de jobs com mais de 1h


def _gc_jobs():
    now = time.time()
    for jid in [j for j, v in JOBS.items() if now - v["ts"] > _JOB_TTL]:
        JOBS.pop(jid, None)


class _QueueHandler(logging.Handler):
    def __init__(self, q):
        super().__init__()
        self.q = q

    def emit(self, record):
        try:
            self.q.put(self.format(record))
        except Exception:
            pass


def _run_job(job_id: str, config: RunConfig, kind: str):
    job = JOBS[job_id]
    handler = _QueueHandler(job["queue"])
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.setLevel(logging.INFO)
    loggers = [logging.getLogger("pipeline")] + [
        logging.getLogger(f"erp.{i['name']}") for i in registry.all_infos()]
    for lg in loggers:
        lg.setLevel(logging.INFO)
        lg.addHandler(handler)
    try:
        from core import pipeline
        runner = {"produtos": pipeline.run_produtos,
                  "clientes": pipeline.run_clientes,
                  "fornecedores": pipeline.run_fornecedores}[kind]
        summary = runner(config)
        job["summary"] = summary.to_dict()
        job["path"] = summary.output_path
    except ValidationFailed as e:
        job["error"] = "Validação bloqueou a geração:\n" + "\n".join(e.errors)
    except ConversionError as e:
        job["error"] = str(e)
    except Exception as e:  # noqa: BLE001
        import traceback
        job["error"] = f"{e}\n{traceback.format_exc(limit=3)}"
    finally:
        for lg in loggers:
            lg.removeHandler(handler)
        job["done"] = True
        job["queue"].put(None)  # sentinela


def _make_config(data: dict) -> RunConfig:
    opts = data.get("options") or {}
    return RunConfig(
        connection=data.get("connection") or {},
        erp=data.get("erp") or "generic",
        queries=data.get("queries") or {},
        clientes_query=data.get("clientes_query") or "",
        fornecedores_query=data.get("fornecedores_query") or "",
        numero_loja=int(opts.get("numero_loja") or 1),
        estado_id=(opts.get("estado_id") or "MG")[:2].upper(),
        filtro_ativo=opts.get("filtro_ativo") or "loja_selecionada",
        todos_produtos=bool(opts.get("todos_produtos")),
        todos_estoques=bool(opts.get("todos_estoques")),
        todos_clientes=bool(opts.get("todos_clientes")),
        remap_pesaveis=bool(opts.get("remap_pesaveis")),
        strict=bool(opts.get("strict", True)),
        output_dir=OUTPUT_DIR,
    )


def _start_job(kind: str):
    _gc_jobs()
    data = request.get_json(force=True)
    config = _make_config(data)
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"queue": queue.Queue(), "done": False, "summary": None,
                    "path": None, "error": None, "ts": time.time()}
    threading.Thread(target=_run_job, args=(job_id, config, kind),
                     daemon=True).start()
    return jsonify({"ok": True, "job_id": job_id})


# --------------------------------------------------------------------------- #
# Página e metadados
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    return render_template(
        "index.html",
        erps=registry.all_infos(),
        sheets=list(schema.SHEETS.keys()),
        sample_sql=schema.SAMPLE_SQL,
        clientes_sample_sql=schema.CLIENTES_SAMPLE_SQL,
    )


@app.route("/api/erps")
def api_erps():
    return jsonify({"ok": True, "erps": registry.all_infos()})


# --------------------------------------------------------------------------- #
# Conexão, preview, sandbox, introspecção
# --------------------------------------------------------------------------- #
@app.route("/api/test-connection", methods=["POST"])
def api_test_connection():
    return jsonify(db.test_connection(request.get_json(force=True)))


@app.route("/api/preview", methods=["POST"])
def api_preview():
    data = request.get_json(force=True)
    sheet = data.get("sheet", "dados")
    try:
        with db.engine_for(data["connection"]) as eng:
            cols, rows, total = db.run_query_preview(eng, data["sql"])
        if sheet in ("clientes", "fornecedores"):
            expected = schema.CLIENTES_COLUMNS
            required = set(schema.CLIENTES_REQUIRED)
        else:
            expected = schema.SHEETS.get(sheet, [])
            required = set(schema.REQUIRED.get(sheet, []))
        canon = [schema.ALIASES.get(c, c) for c in cols]
        returned = set(canon)
        validation = {
            "missing_required": sorted(required - returned),
            "missing_optional": sorted((set(expected) - required) - returned),
            "unknown": sorted(returned - set(expected)),
        }
        validation["ok"] = (not validation["missing_required"]
                            and not validation["unknown"])
        rows = [{c: ("" if v is None else str(v)) for c, v in r.items()}
                for r in rows]
        return jsonify({"ok": True, "columns": cols, "rows": rows,
                        "total": total, "validation": validation})
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "message": str(e)})


@app.route("/api/run-sql", methods=["POST"])
def api_run_sql():
    data = request.get_json(force=True)
    limit = min(int(data.get("limit") or 100), 1000)
    try:
        with db.engine_for(data["connection"]) as eng:
            cols, rows = db.run_query_rows(eng, data["sql"], limit=limit)
        rows = [{c: ("" if v is None else str(v)) for c, v in r.items()}
                for r in rows]
        return jsonify({"ok": True, "columns": cols, "rows": rows})
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "message": str(e)})


@app.route("/api/inspect/tables", methods=["POST"])
def api_inspect_tables():
    try:
        with db.engine_for(request.get_json(force=True)["connection"]) as eng:
            return jsonify(db.inspect_tables(eng))
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "message": str(e)})


@app.route("/api/inspect/columns", methods=["POST"])
def api_inspect_columns():
    data = request.get_json(force=True)
    try:
        with db.engine_for(data["connection"]) as eng:
            return jsonify(db.inspect_columns(eng, data["table"],
                                              data.get("schema")))
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "message": str(e)})


@app.route("/api/inspect/sample", methods=["POST"])
def api_inspect_sample():
    data = request.get_json(force=True)
    try:
        with db.engine_for(data["connection"]) as eng:
            return jsonify(db.sample_table(eng, data["table"],
                                           data.get("schema")))
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "message": str(e)})


@app.route("/api/suggest-select", methods=["POST"])
def api_suggest_select():
    data = request.get_json(force=True)
    try:
        return jsonify(suggest.suggest_select(
            data["sheet"], data["source_columns"], data.get("table", "t"),
            data.get("schema")))
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "message": str(e)})


# --------------------------------------------------------------------------- #
# Geração (produtos = planilha principal; clientes e fornecedores = uma
# planilha separada cada, mesmo layout)
# --------------------------------------------------------------------------- #
@app.route("/api/generate", methods=["POST"])
def api_generate():
    return _start_job("produtos")


@app.route("/api/generate-clientes", methods=["POST"])
def api_generate_clientes():
    return _start_job("clientes")


@app.route("/api/generate-fornecedores", methods=["POST"])
def api_generate_fornecedores():
    return _start_job("fornecedores")


@app.route("/api/stream/<job_id>")
def api_stream(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"ok": False, "message": "Job não encontrado."}), 404

    def gen():
        while True:
            try:
                line = job["queue"].get(timeout=30)
            except queue.Empty:
                yield "event: ping\ndata: {}\n\n"
                continue
            if line is None:
                payload = {"summary": job["summary"], "error": job["error"],
                           "download": bool(job["path"])}
                yield f"event: done\ndata: {json.dumps(payload)}\n\n"
                break
            yield f"data: {json.dumps({'line': line})}\n\n"

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"})


@app.route("/api/download/<job_id>")
def api_download(job_id):
    job = JOBS.get(job_id)
    if not job or not job.get("path") or not os.path.exists(job["path"]):
        return jsonify({"ok": False, "message": "Arquivo não disponível."}), 404
    return send_file(job["path"], as_attachment=True,
                     download_name=os.path.basename(job["path"]))


@app.route("/api/template")
def api_template():
    from output.writer import build_empty_template
    return send_file(io.BytesIO(build_empty_template()), as_attachment=True,
                     download_name="template_produtos.xlsx")


# --------------------------------------------------------------------------- #
# Perfis por cliente (JSON). A senha só é salva se save_password=true.
# --------------------------------------------------------------------------- #
def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\- ]", "_", (name or "").strip())[:60]


def _profile_path(name: str) -> str:
    return os.path.join(PROFILES_DIR, f"{_safe_name(name)}.json")


@app.route("/api/profiles")
def api_list_profiles():
    names = sorted(os.path.splitext(f)[0] for f in os.listdir(PROFILES_DIR)
                   if f.endswith(".json"))
    return jsonify({"ok": True, "profiles": names})


@app.route("/api/profiles/<name>")
def api_get_profile(name):
    path = _profile_path(name)
    if not os.path.exists(path):
        return jsonify({"ok": False, "message": "Perfil não encontrado."}), 404
    with open(path, encoding="utf-8") as f:
        return jsonify({"ok": True, "profile": json.load(f)})


@app.route("/api/profiles", methods=["POST"])
def api_save_profile():
    data = request.get_json(force=True)
    name = _safe_name(data.get("name"))
    if not name:
        return jsonify({"ok": False, "message": "Nome de perfil inválido."})
    profile = {
        "name": name,
        "erp": data.get("erp", "generic"),
        "connection": dict(data.get("connection") or {}),
        "queries": data.get("queries") or {},
        "clientes_query": data.get("clientes_query") or "",
        "fornecedores_query": data.get("fornecedores_query") or "",
        "options": data.get("options") or {},
    }
    if not data.get("save_password"):
        profile["connection"].pop("password", None)
    with open(_profile_path(name), "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    return jsonify({"ok": True})


@app.route("/api/profiles/<name>", methods=["DELETE"])
def api_delete_profile(name):
    path = _profile_path(name)
    if os.path.exists(path):
        os.remove(path)
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
